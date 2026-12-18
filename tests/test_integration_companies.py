"""The admin Companies API on the real database: label counters follow generation, scans and revokes.

RUN_DB_TESTS=1 pytest -m integration. Everything runs in one transaction that is rolled back. While a
counter migration (20261218120000_product_code_stats.sql, 20261218130000_product_code_stats_slots.sql)
is not applied yet, the test applies it inside that transaction (rolled back with the rest), so the
migration is checked before it goes live; the tables it changes are locked while the test runs then.
"""

import csv
import io
import os
import time
import zipfile
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.security import AccessTokenIssuer
from app.main import FairScanApplication
from rollback import RolledBack
from test_integration_code_jobs import SEED

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("RUN_DB_TESTS") != "1", reason="set RUN_DB_TESTS=1 to run against DATABASE_URL"),
]

MIGRATIONS = Path(__file__).resolve().parents[1] / "supabase/migrations"
URL = "/api/v1/admin/companies"
PEER = "203.0.113.88"  # documentation address (TEST-NET-3), never a real visitor

SECOND_PRODUCT = """
INSERT INTO public.products (brand_id, sku, product_name, image_url)
SELECT brand_id, 'CO-SKU-2', 'Company Test 100%%_Pure', 'javascript:alert(1)'
FROM public.products WHERE product_id = %(product_id)s
RETURNING product_id
"""

# the counters must always equal a full recount of the labels
RECOUNT = """
SELECT count(*) AS codes_total,
       count(*) FILTER (WHERE status = 'ACTIVE') AS codes_active,
       count(*) FILTER (WHERE status = 'CONSUMED') AS codes_consumed,
       count(*) FILTER (WHERE status = 'REVOKED') AS codes_revoked,
       count(*) FILTER (WHERE total_scan_count > 0) AS codes_scanned,
       count(*) FILTER (WHERE total_scan_count > 1) AS codes_rescanned,
       coalesce(sum(total_scan_count), 0) AS scans_total
FROM public.auth_codes WHERE product_id = %(product_id)s
"""
# a product's counters are spread over up to 16 slot rows
STATS = """
SELECT sum(codes_total) AS codes_total, sum(codes_active) AS codes_active, sum(codes_consumed) AS codes_consumed,
       sum(codes_revoked) AS codes_revoked, sum(codes_scanned) AS codes_scanned,
       sum(codes_rescanned) AS codes_rescanned, sum(scans_total) AS scans_total
FROM public.product_code_stats WHERE product_id = %(product_id)s
"""


class CompanyScenario:
    def __init__(self, app: Any, client: TestClient) -> None:
        self.db = app.state.db
        self.client = client
        self.issuer = AccessTokenIssuer(app.state.settings.jwt_secret_key.get_secret_value(), lifetime_seconds=60)
        self.brand_code = f"CO{uuid4().hex[:6].upper()}"

    def headers(self, admin_id: Any, role: str) -> dict[str, str]:
        token = self.issuer.issue(user_id=admin_id, user_type="platform_admin", session_id=uuid4(), role=role)
        return {"Authorization": f"Bearer {token}"}

    def sql(self, text: str, **params: Any) -> list[dict[str, Any]]:
        with self.db.acquire() as conn:
            return conn.execute(text, params).fetchall()

    def migrate_if_needed(self) -> None:
        """Applies the counter migrations that are not live yet, inside the rolled-back transaction."""
        pending = []
        if not self.sql("SELECT 1 FROM pg_class WHERE relname = 'product_code_stats'"):
            pending.append("20261218120000_product_code_stats.sql")
        if not self.sql("SELECT 1 FROM information_schema.columns "
                        "WHERE table_name = 'product_code_stats' AND column_name = 'slot'"):
            pending.append("20261218130000_product_code_stats_slots.sql")
        for name in pending:
            with self.db.acquire() as conn:
                conn.execute((MIGRATIONS / name).read_text(encoding="utf-8"))

    def run(self) -> None:
        self.migrate_if_needed()
        [seed] = self.sql(SEED, brand_code=self.brand_code, ops_email=f"ops-{self.brand_code}@fairscans.com",
                          viewer_email=f"viewer-{self.brand_code}@fairscans.com")
        [second] = self.sql(SECOND_PRODUCT, product_id=seed["product_id"])
        ops, viewer = self.headers(seed["ops_id"], "OPERATIONS"), self.headers(seed["viewer_id"], "VIEWER")
        [brand] = self.sql("SELECT brand_id FROM public.products WHERE product_id = %(p)s", p=seed["product_id"])
        brand_id = str(brand["brand_id"])

        company = self.client.get(f"{URL}/{brand_id}", headers=viewer)
        assert company.status_code == 200, company.text
        assert company.headers["cache-control"] == "no-store"
        body = company.json()
        assert (body["brand_code"], body["products"]) == (self.brand_code, {"total": 2, "active": 2})
        assert body["labels"]["issued"] == 0 and body["labels"]["last_issued_at"] is None

        # 3 labels, then: label 1 scanned twice (a copy?), label 2 once, label 3 never
        job = self.client.post("/api/v1/admin/code-jobs", headers=ops, json={
            "product_id": str(seed["product_id"]), "batch_id": str(seed["batch_id"]), "quantity": 3})
        assert job.status_code == 201, job.text
        with zipfile.ZipFile(io.BytesIO(job.content)) as archive:
            reference = job.headers["x-job-reference"]
            rows = list(csv.DictReader(io.StringIO(archive.read(f"{reference}/codes.csv").decode())))
        tokens = [row["verify_url"].rsplit("/", 1)[1] for row in rows]
        for token in (tokens[0], tokens[0], tokens[1]):
            scan = self.client.post("/api/v1/scans/verify", json={"token": token})
            assert scan.status_code == 200, scan.text

        labels = self.client.get(f"{URL}/{brand_id}", headers=viewer).json()["labels"]
        assert {k: labels[k] for k in ("issued", "unused", "verified", "revoked", "scanned",
                                       "scanned_more_than_once", "total_scans")} == {
            "issued": 3, "unused": 1, "verified": 2, "revoked": 0, "scanned": 2,
            "scanned_more_than_once": 1, "total_scans": 3}
        assert labels["last_issued_at"] and labels["last_scanned_at"]

        # the lost print file: only the unscanned label is revoked
        revoke = self.client.post(f"/api/v1/admin/code-jobs/{job.headers['x-job-id']}/revoke", headers=ops,
                                  json={"reason": "print file lost"})
        assert revoke.json()["codes_revoked"] == 1
        [stats] = self.sql(STATS, product_id=seed["product_id"])
        [recount] = self.sql(RECOUNT, product_id=seed["product_id"])
        assert stats == recount, (stats, recount)

        # products: name order, paging, search with % and _ taken literally, unsafe image links dropped
        first = self.client.get(f"{URL}/{brand_id}/products", headers=viewer, params={"limit": 1}).json()
        assert [p["sku"] for p in first["items"]] == ["CO-SKU-2"] and first["next_cursor"]
        assert first["items"][0]["image_url"] is None and first["items"][0]["labels"]["issued"] == 0
        second_page = self.client.get(f"{URL}/{brand_id}/products", headers=viewer,
                                      params={"limit": 1, "cursor": first["next_cursor"]}).json()
        [product] = second_page["items"]
        assert product["sku"] == "LT-SKU-1" and second_page["next_cursor"] is None
        assert product["batches"] == {"total": 2, "active": 1, "recalled": 1}
        assert (product["labels"]["issued"], product["labels"]["revoked"]) == (3, 1)
        found = self.client.get(f"{URL}/{brand_id}/products", headers=viewer, params={"q": "100%_P"}).json()
        assert [p["product_id"] for p in found["items"]] == [str(second["product_id"])]
        assert self.client.get(f"{URL}/{brand_id}/products", headers=viewer, params={"q": "1000"}).json()["items"] == []

        # the list finds the company by its code, with the same numbers as the detail
        start = time.perf_counter()
        listed = self.client.get(URL, headers=viewer, params={"q": self.brand_code.lower()})
        elapsed_ms = (time.perf_counter() - start) * 1000
        assert listed.status_code == 200, listed.text
        [item] = listed.json()["items"]
        assert item == self.client.get(f"{URL}/{brand_id}", headers=viewer).json()
        print(f"\ncompany list: {elapsed_ms:.0f} ms (one database round trip)")

        missing = self.client.get(f"{URL}/{uuid4()}/products", headers=viewer)
        assert missing.status_code == 404 and missing.json()["error"]["code"] == "BRAND_NOT_FOUND"


def test_company_numbers_follow_labels_and_scans() -> None:
    app = FairScanApplication().build()
    with TestClient(app, client=(PEER, 50000)) as client:
        with RolledBack(app.state.db).run():  # type: ignore[attr-defined]
            CompanyScenario(app, client).run()
