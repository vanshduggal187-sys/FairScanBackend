"""Dummy companies for the admin panel: brands, products, batches, QR labels, scans and revoked labels.

    .venv\\Scripts\\python scripts\\dummy_companies.py --admin-id <platform_admin_id>

Seeds supabase/seed/dummy_companies.sql, then goes through the same services as the API: generates
labels (CodeJobService), scans part of them from made-up phones (DeviceService, ScanService), scans
some again from another phone (copies, which raise duplicate-scan alerts), revokes two "lost" print
jobs, and finally applies dummy_companies_final.sql (inactive / suspended companies, recalls).

Safe to run again: a print job that already exists is skipped, so an interrupted run is completed by
running it again (each job is generated and scanned before the next one). The label tokens stay in memory and
are never written anywhere, so these labels can be counted and listed but never printed. Scans come
from documentation-only IP addresses (203.0.113.0/24, 198.51.100.0/24). The admin must be ACTIVE with
role SUPER_ADMIN or OPERATIONS (the database checks it).
"""

import argparse
import csv
import io
import random
import secrets
import sys
import time
import zipfile
from collections import defaultdict
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from app.core.config import Settings  # noqa: E402  (needs the project root on sys.path)
from app.database import Database  # noqa: E402
from app.main import FairScanApplication  # noqa: E402
from app.schemas.admin_auth import AdminPrincipal  # noqa: E402
from app.schemas.code_jobs import CodeJobRequest, CodeJobRevokeRequest  # noqa: E402
from app.schemas.companies import CompanyListQuery  # noqa: E402
from app.schemas.devices import DeviceRegisterRequest  # noqa: E402
from app.schemas.scans import Location, VerifyRequest  # noqa: E402
from app.services import RequestContext, ServiceContainer, ServiceError  # noqa: E402


@dataclass(frozen=True, slots=True)
class LabelPlan:
    """One print job: how many labels, what share customers verify, what share is scanned again."""

    product_id: UUID
    batch_id: UUID
    quantity: int
    verified_share: float
    copied_share: float
    revoke: bool = False  # a "lost" print file: revoked after its scans


@dataclass(frozen=True, slots=True)
class Scan:
    token: str
    context: RequestContext
    device_id: UUID | None
    location: Location | None


class DemoIds:
    """The fixed ids of dummy_companies.sql."""

    def __init__(self) -> None:
        self._prefix = "d0c0a000-0000-4000-8000-000000000"

    def of(self, number: int) -> UUID:
        return UUID(f"{self._prefix}{number:03d}")


class ScanCrowd:
    """Made-up customers: phones, documentation-only IPs, browsers and Indian cities."""

    def __init__(self, rng: random.Random) -> None:
        self._rng = rng
        self.ips = [f"203.0.113.{n}" for n in range(1, 255)] + [f"198.51.100.{n}" for n in range(1, 255)]
        self._agents = [
            "Mozilla/5.0 (Linux; Android 14; SM-A546E) AppleWebKit/537.36 Chrome/131.0 Mobile Safari/537.36",
            "Mozilla/5.0 (Linux; Android 13; Redmi Note 12) AppleWebKit/537.36 Chrome/130.0 Mobile Safari/537.36",
            "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 Version/18.1 Mobile Safari/604.1",
            "Mozilla/5.0 (Linux; Android 14; CPH2581) AppleWebKit/537.36 Chrome/131.0 Mobile Safari/537.36",
        ]
        self._cities = [(19.0760, 72.8777), (28.6139, 77.2090), (12.9716, 77.5946), (13.0827, 80.2707),
                        (22.5726, 88.3639), (18.5204, 73.8567), (17.3850, 78.4867), (26.9124, 75.7873)]
        self.devices: list[UUID] = []

    def context(self) -> RequestContext:
        return RequestContext(ip_address=self._rng.choice(self.ips), user_agent=self._rng.choice(self._agents),
                              request_id=f"dummy-scan-{uuid4().hex[:12]}")

    def device(self) -> UUID | None:
        return self._rng.choice(self.devices) if self.devices and self._rng.random() < 0.8 else None

    def location(self) -> Location | None:
        if self._rng.random() < 0.3:  # the customer did not share a location
            return None
        lat, lon = self._rng.choice(self._cities)
        return Location(latitude=round(lat + self._rng.uniform(-0.08, 0.08), 6),
                        longitude=round(lon + self._rng.uniform(-0.08, 0.08), 6),
                        accuracy_m=round(self._rng.uniform(5, 60), 1))


class DummyCompanies:
    def __init__(self, application: FairScanApplication, *, seed: int = 20261219) -> None:
        self._application = application
        self._rng = random.Random(seed)  # the same shares and choices on every run
        self._crowd = ScanCrowd(self._rng)
        ids = DemoIds()
        self._catalog = PROJECT_ROOT / "supabase" / "seed" / "dummy_companies.sql"
        self._final = PROJECT_ROOT / "supabase" / "seed" / "dummy_companies_final.sql"
        plan = [  # product, batch, labels, verified share, copied share
            (201, 301, 300, 0.55, 0.04), (201, 302, 150, 0.20, 0.00), (202, 303, 120, 0.45, 0.03),
            (203, 304, 200, 0.35, 0.02), (204, 305, 250, 0.50, 0.12), (205, 306, 150, 0.40, 0.02),
            (206, 307, 80, 0.60, 0.00), (207, 308, 400, 0.45, 0.05), (207, 309, 200, 0.10, 0.00),
            (208, 310, 150, 0.30, 0.02), (209, 311, 100, 0.40, 0.03), (209, 312, 60, 0.25, 0.00),
            (210, 313, 180, 0.50, 0.06), (211, 314, 120, 0.30, 0.02), (212, 315, 100, 0.40, 0.15),
            (213, 316, 90, 0.35, 0.05), (214, 317, 60, 0.70, 0.00), (215, 318, 40, 0.50, 0.00),
            (216, 319, 80, 0.45, 0.05),
        ]
        self._plan = [LabelPlan(ids.of(p), ids.of(b), q, v, c) for p, b, q, v, c in plan] + [
            LabelPlan(ids.of(210), ids.of(313), 40, 0.10, 0.0, revoke=True),
            LabelPlan(ids.of(212), ids.of(315), 30, 0.0, 0.0, revoke=True),
        ]

    def run(self, admin_id: UUID) -> None:
        settings = self._settings()
        db = self._application.database(settings)
        db.connect()
        try:
            self._seed(db, self._catalog)
            services = ServiceContainer(db, settings)
            admin = AdminPrincipal(platform_admin_id=admin_id, session_id=uuid4(), role="SUPER_ADMIN")
            pending, unrevoked = self._pending(db)
            if pending:
                self._register_devices(services)
            for step in pending:
                job_id = self._generate_and_scan(services, admin, step)
                if step.revoke:
                    unrevoked.append(job_id)
            for job_id in unrevoked:
                self._revoke(services, admin, job_id)
            if not pending and not unrevoked:
                print("every dummy print job exists already: nothing generated")
            self._seed(db, self._final)
            self._report(services)
        finally:
            db.close()

    def _settings(self) -> Settings:
        """The app's settings with the in-memory limits raised for this one process: it sends a
        thousand scans in a minute on purpose. The database and the running API keep their limits."""
        settings = self._application.settings()
        return settings.model_copy(update={"scan_limit_per_ip_per_minute": 10_000,
                                           "scan_limit_per_device_per_minute": 10_000,
                                           "device_register_limit_per_ip_per_minute": 10_000})

    def _seed(self, db: Database, sql_file: Path) -> None:
        with db.transaction(), db.acquire() as conn:
            conn.execute(sql_file.read_text(encoding="utf-8"))  # type: ignore[arg-type]

    def _pending(self, db: Database) -> tuple[list[LabelPlan], list[UUID]]:
        """The plan steps whose print job does not exist yet, and "lost" jobs not revoked yet.

        The n-th step for a batch is done when that batch has at least n jobs, oldest first, so a batch
        with two steps (or a normal job and a lost one) is completed after an interrupted run.
        """
        existing: dict[UUID, list[tuple[UUID, str]]] = defaultdict(list)
        with db.acquire() as conn:
            rows = conn.execute(
                "SELECT job_id, batch_id, status FROM public.code_generation_jobs "
                "WHERE batch_id = ANY(%(batches)s) ORDER BY created_at, job_id",
                {"batches": sorted({step.batch_id for step in self._plan})},
            ).fetchall()
        for row in rows:
            existing[row["batch_id"]].append((row["job_id"], row["status"]))
        seen: dict[UUID, int] = defaultdict(int)
        pending: list[LabelPlan] = []
        unrevoked: list[UUID] = []
        for step in self._plan:
            index = seen[step.batch_id]
            seen[step.batch_id] += 1
            if index >= len(existing[step.batch_id]):
                pending.append(step)
            elif step.revoke and existing[step.batch_id][index][1] != "CANCELLED":
                unrevoked.append(existing[step.batch_id][index][0])
        return pending, unrevoked

    def _register_devices(self, services: ServiceContainer) -> None:
        for n in range(120):
            response = services.devices.register(
                DeviceRegisterRequest(device_fingerprint=secrets.token_urlsafe(24),
                                      platform="IOS" if n % 4 == 0 else "ANDROID"),
                self._crowd.context())
            self._crowd.devices.append(response.device_id)
        print(f"registered {len(self._crowd.devices)} phones")

    def _generate_and_scan(self, services: ServiceContainer, admin: AdminPrincipal, step: LabelPlan) -> UUID:
        pack = services.code_jobs.create(
            CodeJobRequest(product_id=step.product_id, batch_id=step.batch_id, quantity=step.quantity,
                           include_png=False),
            admin, RequestContext(request_id=f"dummy-job-{uuid4().hex[:8]}"))
        tokens = list(self._tokens(pack.content, pack.job_reference))
        self._rng.shuffle(tokens)
        verified = tokens[: round(len(tokens) * step.verified_share)]
        scans = [self._scan_of(token) for token in verified]
        # a copy: the same label scanned again later, from another phone, once or twice
        for token in verified[: round(len(tokens) * step.copied_share)]:
            scans += [self._scan_of(token) for _ in range(self._rng.choice((1, 1, 2)))]
        print(f"generated {pack.job_reference}: {step.quantity} labels", end=", ")
        self._scan(services, scans)
        return UUID(pack.job_id)

    def _revoke(self, services: ServiceContainer, admin: AdminPrincipal, job_id: UUID) -> None:
        result = services.code_jobs.revoke(job_id, CodeJobRevokeRequest(reason="Print file lost in transit"), admin,
                                           RequestContext(request_id=f"dummy-revoke-{uuid4().hex[:8]}"))
        print(f"revoked lost print job {job_id}: {result.codes_revoked} labels")

    def _tokens(self, archive: bytes, job_reference: str) -> Iterator[str]:
        with zipfile.ZipFile(io.BytesIO(archive)) as files:
            rows = csv.DictReader(io.StringIO(files.read(f"{job_reference}/codes.csv").decode("utf-8")))
            for row in rows:
                yield row["verify_url"].rsplit("/", 1)[1]

    def _scan_of(self, token: str) -> Scan:
        return Scan(token, self._crowd.context(), self._crowd.device(), self._crowd.location())

    def _scan(self, services: ServiceContainer, scans: list[Scan]) -> None:
        # first scans before repeats, so a copy is always the second scan of its label
        first, repeats = self._split_repeats(scans)
        started = time.perf_counter()
        results: dict[str, int] = {}
        for batch in (first, repeats):
            with ThreadPoolExecutor(max_workers=8) as pool:
                for result in pool.map(lambda scan: self._verify(services, scan), batch):
                    results[result] = results.get(result, 0) + 1
        print(f"scanned {len(scans)} times in {time.perf_counter() - started:.1f} s: {results}")

    def _split_repeats(self, scans: list[Scan]) -> tuple[list[Scan], list[Scan]]:
        seen: set[str] = set()
        first, repeats = [], []
        for scan in scans:
            (repeats if scan.token in seen else first).append(scan)
            seen.add(scan.token)
        self._rng.shuffle(first)
        self._rng.shuffle(repeats)
        return first, repeats

    def _verify(self, services: ServiceContainer, scan: Scan) -> str:
        try:
            response = services.scans.verify(
                VerifyRequest(token=scan.token, device_id=scan.device_id, location=scan.location,
                              scan_channel="WEB"),
                scan.context, idempotency_key=secrets.token_urlsafe(16))
            return response.result
        except ServiceError as error:
            return f"refused {error.code}"

    def _report(self, services: ServiceContainer) -> None:
        page = services.companies.list_companies(CompanyListQuery(limit=100))
        print(f"\n{'company':<26}{'status':<11}{'products':>9}{'labels':>8}{'verified':>10}{'copies?':>9}{'revoked':>9}")
        for item in page.items:
            labels = item.labels
            print(f"{item.name:<26}{item.status:<11}{item.products.total:>9}{labels.issued:>8}"
                  f"{labels.verified:>10}{labels.scanned_more_than_once:>9}{labels.revoked:>9}")


class DummyCompaniesCli:
    def main(self, argv: list[str] | None = None) -> int:
        parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
        parser.add_argument("--admin-id", type=UUID, required=True,
                            help="platform_admin_id of a SUPER_ADMIN or OPERATIONS admin")
        args = parser.parse_args(argv)
        DummyCompanies(FairScanApplication()).run(args.admin_id)
        return 0


if __name__ == "__main__":
    raise SystemExit(DummyCompaniesCli().main())
