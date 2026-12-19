"""The batches API on the real database, then labels for a new batch; everything is rolled back.

RUN_DB_TESTS=1 pytest -m integration -s. Needs every migration to be applied.
"""

import os
import time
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

PEER = "203.0.113.89"  # documentation address (TEST-NET-3), never a real visitor


class BatchScenario:
    def __init__(self, app: Any, client: TestClient) -> None:
        self.db = app.state.db
        self.client = client
        self.issuer = AccessTokenIssuer(app.state.settings.jwt_secret_key.get_secret_value(), lifetime_seconds=60)

    def headers(self, admin_id: Any, role: str) -> dict[str, str]:
        token = self.issuer.issue(user_id=admin_id, user_type="platform_admin", session_id=uuid4(), role=role)
        return {"Authorization": f"Bearer {token}"}

    def sql(self, text: str, **params: Any) -> list[dict[str, Any]]:
        with self.db.acquire() as conn:
            return conn.execute(text, params).fetchall()

    def seed(self) -> dict[str, Any]:
        code = f"BT{uuid4().hex[:6].upper()}"
        [row] = self.sql(SEED, brand_code=code, ops_email=f"ops-{code}@fairscans.com",
                         viewer_email=f"viewer-{code}@fairscans.com")
        [brand] = self.sql("SELECT brand_id FROM public.products WHERE product_id = %(p)s", p=row["product_id"])
        return row | brand

    def refused(self, res: Any, status: int, code: str) -> None:
        assert (res.status_code, res.json()["error"]["code"]) == (status, code), res.text

    def run(self) -> None:
        seed, other = self.seed(), self.seed()
        ops, viewer = self.headers(seed["ops_id"], "OPERATIONS"), self.headers(seed["viewer_id"], "VIEWER")
        base = "/api/v1/admin/companies"
        url = f"{base}/{seed['brand_id']}/products/{seed['product_id']}/batches"

        # the two seeded batches were saved at the same moment: the id decides, and paging skips none
        self.sql("UPDATE public.product_batches SET created_at = now() - interval '1 day' "
                 "WHERE product_id = %(p)s RETURNING batch_id", p=seed["product_id"])
        start = time.perf_counter()
        listed = self.client.get(url, headers=viewer, params={"limit": 100})
        print(f"\nbatch list: {(time.perf_counter() - start) * 1000:.0f} ms (one database round trip)")
        assert listed.status_code == 200, listed.text
        assert {b["batch_number"] for b in listed.json()["items"]} == {"LT-LOT-1", "LT-LOT-R"}
        page = self.client.get(url, headers=viewer, params={"limit": 1}).json()
        rest = self.client.get(url, headers=viewer, params={"limit": 1, "cursor": page["next_cursor"]}).json()
        assert page["items"] + rest["items"] == listed.json()["items"] and rest["next_cursor"] is None
        recalled = self.client.get(url, headers=viewer, params={"status": "RECALLED"}).json()["items"]
        assert [(b["batch_number"], b["recall_reason"]) for b in recalled] == [("LT-LOT-R", "test")]

        # add one, with its audit row
        body = {"batch_number": "बैच-😀-1", "manufacturing_date": "2026-11-01", "expiry_date": "2028-10-31",
                "manufacturing_location": "Pampore, J&K"}
        created = self.client.post(url, headers=ops | {"X-Request-ID": "batch-test"}, json=body)
        assert created.status_code == 201, created.text
        batch = created.json()
        assert batch | body == batch and batch["status"] == "ACTIVE"
        assert self.client.get(url, headers=viewer).json()["items"][0] == batch
        [audit] = self.sql("SELECT actor_id, brand_id, action, new_values, host(ip_address) AS ip, request_id "
                           "FROM public.audit_logs WHERE entity_type = 'product_batches' AND entity_id = %(b)s",
                           b=batch["batch_id"])
        assert (audit["actor_id"], audit["brand_id"], audit["action"], audit["ip"], audit["request_id"]) == (
            seed["ops_id"], seed["brand_id"], "batch.create", PEER, "batch-test")
        assert audit["new_values"]["batch_number"] == body["batch_number"]

        # the batch works for labels straight away
        job = self.client.post("/api/v1/admin/code-jobs", headers=ops, json={
            "product_id": str(seed["product_id"]), "batch_id": batch["batch_id"], "quantity": 1})
        assert job.status_code == 201, job.text

        # the same number: once per product, free for another product, kept by a removed batch
        self.refused(self.client.post(url, headers=ops, json=body), 409, "BATCH_NUMBER_TAKEN")
        other_url = f"{base}/{other['brand_id']}/products/{other['product_id']}/batches"
        assert self.client.post(other_url, headers=ops, json=body).status_code == 201
        self.sql("UPDATE public.product_batches SET deleted_at = now() WHERE batch_id = %(b)s RETURNING 1 AS x",
                 b=batch["batch_id"])
        assert len(self.client.get(url, headers=viewer).json()["items"]) == 2
        self.refused(self.client.post(url, headers=ops, json=body), 409, "BATCH_NUMBER_TAKEN")

        # the longest values fit, with no dates at all
        longest = {"batch_number": "म" * 100, "manufacturing_location": "😀" * 300}
        assert self.client.post(url, headers=ops, json=longest).status_code == 201

        # wrong parents: unknown, and a real product under another brand
        new = {"batch_number": "NEVER-SAVED"}
        wrong = {f"{base}/{uuid4()}/products/{seed['product_id']}/batches": "BRAND_NOT_FOUND",
                 f"{base}/{seed['brand_id']}/products/{uuid4()}/batches": "PRODUCT_NOT_FOUND",
                 f"{base}/{seed['brand_id']}/products/{other['product_id']}/batches": "PRODUCT_NOT_FOUND"}
        for wrong_url, code in wrong.items():
            self.refused(self.client.get(wrong_url, headers=viewer), 404, code)
            self.refused(self.client.post(wrong_url, headers=ops, json=new), 404, code)

        # the token says SUPER_ADMIN, the database says VIEWER: the database wins
        self.refused(self.client.post(url, headers=self.headers(seed["viewer_id"], "SUPER_ADMIN"), json=new),
                     403, "ROLE_NOT_ALLOWED")

        # a removed product, then a removed brand
        self.sql("UPDATE public.products SET deleted_at = now() WHERE product_id = %(p)s RETURNING 1 AS x",
                 p=seed["product_id"])
        self.refused(self.client.get(url, headers=viewer), 404, "PRODUCT_NOT_FOUND")
        self.refused(self.client.post(url, headers=ops, json=new), 404, "PRODUCT_NOT_FOUND")
        self.sql("UPDATE public.brands SET deleted_at = now() WHERE brand_id = %(b)s RETURNING 1 AS x",
                 b=seed["brand_id"])
        self.refused(self.client.get(url, headers=viewer), 404, "BRAND_NOT_FOUND")
        assert not self.sql("SELECT 1 AS x FROM public.product_batches WHERE batch_number = 'NEVER-SAVED'")

        # cursors at the edges of what a timestamp can be never break the query
        cursor = self.client.app.state.services.batches._cursor  # type: ignore[attr-defined]
        for moment in ("0001-01-01T00:00:00+14:00", "9999-12-31T23:59:59-23:59", "2026-12-19T10:00:00+23:59"):
            edge = {"cursor": cursor.encode(moment, str(uuid4()))}
            assert self.client.get(other_url, headers=viewer, params=edge).status_code == 200, moment


def test_batches_on_the_real_database() -> None:
    app = FairScanApplication().build()
    with TestClient(app, client=(PEER, 50000)) as client:
        with RolledBack(app.state.db).run():  # type: ignore[attr-defined]
            BatchScenario(app, client).run()
