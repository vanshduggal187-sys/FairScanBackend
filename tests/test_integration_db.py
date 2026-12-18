"""End to end against the real database:  RUN_DB_TESTS=1 pytest -m integration -s

Everything runs inside one transaction that is rolled back at the end, so no
rows are left behind (identity sequences such as scan_id still move forward).
TestClient hands the test's context to each request, so the endpoints run on
that same transaction's connection. Test-only seed SQL lives here; app code
keeps all SQL in app/queries.
"""

import os
import secrets
import time
from collections.abc import Iterator
from contextlib import contextmanager
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.security import TokenHasher
from app.database import Database
from app.main import FairScanApplication
from rollback import RolledBack

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("RUN_DB_TESTS") != "1", reason="set RUN_DB_TESTS=1 to run against DATABASE_URL"),
]

SEED_CODE = """
WITH b AS (
    INSERT INTO public.brands (brand_code, brand_name, support_phone)
    VALUES (%(brand_code)s, 'Integration Test Brand', '+911800000000') RETURNING brand_id
), p AS (
    INSERT INTO public.products (brand_id, sku, product_name)
    SELECT brand_id, 'IT-SKU-1', 'Integration Test Product' FROM b RETURNING product_id, brand_id
), bt AS (
    INSERT INTO public.product_batches (product_id, batch_number, manufacturing_date, expiry_date)
    SELECT product_id, 'IT-LOT-1', current_date - 10, current_date + 365 FROM p RETURNING batch_id, product_id
)
INSERT INTO public.auth_codes (code_serial, token_hash, brand_id, product_id, batch_id)
SELECT %(brand_code)s || '-0000000001', %(token_hash)s, p.brand_id, p.product_id, bt.batch_id FROM p JOIN bt USING (product_id)
RETURNING code_id
"""

SEED_BLOCKED_DEVICE = """
INSERT INTO public.consumer_devices (device_fingerprint, is_blocked) VALUES (%(fingerprint)s, true) RETURNING device_id
"""

SCANS_OF_CODE = """
SELECT scan_result, scan_sequence_no, latitude, longitude, submitted_token_hash, metadata, device_id
FROM public.scan_events WHERE code_id = %(code_id)s ORDER BY scan_id
"""

SCANS_OF_DEVICE = "SELECT count(*) AS n FROM public.scan_events WHERE device_id = %(device_id)s"


class Timer:
    def __init__(self) -> None:
        self.samples: dict[str, float] = {}

    @contextmanager
    def measure(self, label: str) -> Iterator[None]:
        start = time.perf_counter()
        yield
        self.samples[label] = (time.perf_counter() - start) * 1000

    def report(self) -> str:
        return ", ".join(f"{k} {v:.0f} ms" for k, v in self.samples.items())


def test_scan_flow_against_database() -> None:
    with TestClient(FairScanApplication().build()) as client:  # runs lifespan: opens the pool
        app = client.app
        db: Database = app.state.db  # type: ignore[attr-defined]
        hasher = TokenHasher(app.state.settings.token_pepper.get_secret_value())  # type: ignore[attr-defined]
        token = secrets.token_urlsafe(16)
        brand_code = f"IT{uuid4().hex[:8].upper()}"
        timer = Timer()

        with RolledBack(db).run():
            with db.acquire() as conn:
                code_id = conn.execute(SEED_CODE, {"brand_code": brand_code, "token_hash": hasher.hash(token)}).fetchone()["code_id"]
                blocked_id = conn.execute(SEED_BLOCKED_DEVICE, {"fingerprint": secrets.token_urlsafe(24)}).fetchone()["device_id"]

            with timer.measure("health"):
                health = client.get("/api/v1/health")
            assert health.json() == {"status": "ok", "database": "ok"}

            fingerprint = secrets.token_urlsafe(24)
            with timer.measure("register"):
                first = client.post("/api/v1/devices/register",
                                    json={"device_fingerprint": fingerprint, "device_model": "Pixel 8"})
            again = client.post("/api/v1/devices/register",
                                json={"device_fingerprint": fingerprint, "app_version": "1.0.0"})
            assert first.status_code == again.status_code == 200
            device_id = first.json()["device_id"]
            assert again.json()["device_id"] == device_id  # same random ID -> same device row

            with timer.measure("verify genuine"):
                scan = {"token": token, "device_id": device_id,
                        "location": {"latitude": 19.0760912, "longitude": 72.877426, "accuracy_m": 18}}
                key = {"Idempotency-Key": str(uuid4())}
                genuine = client.post("/api/v1/scans/verify", json=scan, headers=key).json()
            assert genuine["result"] == "GENUINE_FIRST_SCAN" and genuine["is_genuine"] is True
            assert genuine["product"]["name"] == "Integration Test Product"
            assert genuine["batch"]["status"] == "ACTIVE" and genuine["brand"]["name"] == "Integration Test Brand"
            assert genuine["code"] == {"code_serial": f"{brand_code}-0000000001", "scan_sequence_no": 1}

            retry = client.post("/api/v1/scans/verify", json=scan, headers=key).json()
            assert retry == genuine  # the response was lost and the page asks again

            with timer.measure("verify repeat"):
                repeat = client.post("/api/v1/scans/verify", json={"token": token}).json()
            assert repeat["result"] == "ALREADY_SCANNED" and repeat["is_genuine"] is False
            assert repeat["code"]["scan_sequence_no"] == 2
            assert repeat["first_scan"]["scanned_at"] and "already verified on" in repeat["message"]

            unknown = client.post("/api/v1/scans/verify",
                                  json={"token": secrets.token_urlsafe(16), "device_id": str(uuid4())}).json()
            assert unknown["result"] == "INVALID_CODE" and unknown["product"] is None  # unknown device ignored

            blocked = client.post("/api/v1/scans/verify", json={"token": token, "device_id": str(blocked_id)})
            assert blocked.status_code == 403 and blocked.json()["error"]["code"] == "DEVICE_BLOCKED"

            later = client.post("/api/v1/scans/verify", json=scan, headers=key).json()
            assert later == genuine  # still this scan's own result, although the code was scanned again since

            with db.acquire() as conn:
                alerts = conn.execute("SELECT alert_type FROM public.fraud_alerts WHERE code_id = %s", (code_id,)).fetchall()
                assert [a["alert_type"] for a in alerts] == ["DUPLICATE_SCAN"]  # from the other scan, not the retries
                rows = conn.execute(SCANS_OF_CODE, {"code_id": code_id}).fetchall()
                blocked_scans = conn.execute(SCANS_OF_DEVICE, {"device_id": blocked_id}).fetchone()["n"]
            assert [r["scan_result"] for r in rows] == ["GENUINE_FIRST_SCAN", "ALREADY_SCANNED"]  # blocked scan not logged
            assert blocked_scans == 0
            assert str(rows[0]["latitude"]) == "19.076091" and rows[0]["metadata"]["gps_accuracy_m"] == 18
            assert str(rows[0]["device_id"]) == device_id
            assert all(r["submitted_token_hash"] is None for r in rows)  # stored only for unmatched tokens

        print(f"\nround trips to the database from this machine: {timer.report()}")
