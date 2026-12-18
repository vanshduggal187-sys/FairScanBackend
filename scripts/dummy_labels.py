"""Dummy QR labels to try with a phone: seeds a demo brand / product / batch, then generates labels.

    .venv\\Scripts\\python scripts\\dummy_labels.py --admin-id <platform_admin_id> --quantity 10

Runs the same CodeJobService as POST /admin/code-jobs, against DATABASE_URL from .env. The admin must
be ACTIVE with role SUPER_ADMIN or OPERATIONS (the database checks it). The print file is written to
output/dummy_labels/ (git-ignored: it holds live tokens). Open print_sheet.html in it and scan the
screen with a phone camera or Google Lens.
"""

import argparse
import sys
import zipfile
from pathlib import Path
from uuid import UUID, uuid4

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from app.main import FairScanApplication  # noqa: E402  (needs the project root on sys.path)
from app.schemas.admin_auth import AdminPrincipal  # noqa: E402
from app.schemas.code_jobs import CodeJobRequest  # noqa: E402
from app.services import RequestContext, ServiceContainer  # noqa: E402


class DummyLabels:
    CATALOG_SQL = PROJECT_ROOT / "supabase" / "seed" / "dummy_data.sql"
    PRODUCT_ID = UUID("f5d3e0a0-0000-4000-8000-000000000002")
    BATCH_ID = UUID("f5d3e0a0-0000-4000-8000-000000000003")
    OUTPUT = PROJECT_ROOT / "output" / "dummy_labels"

    def __init__(self, application: FairScanApplication) -> None:
        self._application = application

    def run(self, *, admin_id: UUID, quantity: int, include_png: bool) -> Path:
        settings = self._application.settings()
        db = self._application.database(settings)
        db.connect()
        try:
            with db.transaction(), db.acquire() as conn:
                conn.execute(self.CATALOG_SQL.read_text(encoding="utf-8"))  # type: ignore[arg-type]
            service = ServiceContainer(db, settings).code_jobs
            pack = service.create(
                CodeJobRequest(product_id=self.PRODUCT_ID, batch_id=self.BATCH_ID, quantity=quantity,
                               include_png=include_png),
                # the role here only passes the quick check; fn_create_code_job checks the real one
                AdminPrincipal(platform_admin_id=admin_id, session_id=uuid4(), role="SUPER_ADMIN"),
                RequestContext(request_id=f"dummy-labels-{uuid4().hex[:8]}"),
            )
        finally:
            db.close()

        self.OUTPUT.mkdir(parents=True, exist_ok=True)
        archive = self.OUTPUT / pack.filename
        archive.write_bytes(pack.content)
        with zipfile.ZipFile(archive) as files:
            files.extractall(self.OUTPUT)
        return self.OUTPUT / pack.job_reference


class DummyLabelsCli:
    def main(self, argv: list[str] | None = None) -> int:
        parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
        parser.add_argument("--admin-id", type=UUID, required=True, help="platform_admin_id of a SUPER_ADMIN or OPERATIONS admin")
        parser.add_argument("--quantity", type=int, default=10, help="labels to generate (default 10)")
        parser.add_argument("--no-png", action="store_true", help="SVG only")
        args = parser.parse_args(argv)
        folder = DummyLabels(FairScanApplication()).run(
            admin_id=args.admin_id, quantity=args.quantity, include_png=not args.no_png)
        print(f"Labels written to {folder}")
        print(f"Open {folder / 'print_sheet.html'} and scan the screen with a phone camera or Google Lens.")
        return 0


if __name__ == "__main__":
    raise SystemExit(DummyLabelsCli().main())
