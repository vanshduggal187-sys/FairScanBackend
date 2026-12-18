"""The wrong-code limit on the real database (layer 2); everything is rolled back.

RUN_DB_TESTS=1 pytest -m integration. Needs every migration to be applied.
"""

import os
import secrets
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.security import TokenHasher
from app.main import FairScanApplication
from rollback import RolledBack
from test_integration_db import SEED_CODE

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("RUN_DB_TESTS") != "1", reason="set RUN_DB_TESTS=1 to run against DATABASE_URL"),
]

ATTACKER = "203.0.113.66"  # documentation addresses (TEST-NET-3 / TEST-NET-2), never real visitors
SHOPPER = "198.51.100.66"


def test_too_many_wrong_codes_lock_the_network_and_the_device() -> None:
    settings = Settings(invalid_scan_limit_per_ip=3, invalid_scan_limit_per_device=2,  # type: ignore[call-arg]
                        invalid_scan_window_seconds=600, scan_limit_per_ip_per_minute=1000,
                        scan_limit_per_device_per_minute=1000)
    app = FairScanApplication(settings=settings).build()
    with TestClient(app, client=(ATTACKER, 50000)) as attacker:
        shopper = TestClient(app, client=(SHOPPER, 50000))  # shares the app started by `attacker`
        db = app.state.db  # type: ignore[attr-defined]
        token = secrets.token_urlsafe(16)

        def scan(client: TestClient, **body: Any):  # noqa: ANN202
            return client.post("/api/v1/scans/verify", json={"token": secrets.token_urlsafe(16)} | body)

        with RolledBack(db).run():
            with db.acquire() as conn:
                conn.execute(SEED_CODE, {"brand_code": f"RL{uuid4().hex[:8].upper()}",
                                         "token_hash": TokenHasher(settings.token_pepper.get_secret_value()).hash(token)})

            for _ in range(3):
                assert scan(attacker).json()["result"] == "INVALID_CODE"
            limited = scan(attacker, token=token)  # even a genuine label is refused, and stays unscanned
            assert limited.status_code == 429 and limited.json()["error"]["code"] == "RATE_LIMITED"
            assert limited.headers["Retry-After"] == "600"  # one test transaction: now() does not move

            genuine = scan(shopper, token=token).json()  # another network is not affected
            assert genuine["result"] == "GENUINE_FIRST_SCAN"

            # a device is limited wherever it scans from
            device_id = shopper.post("/api/v1/devices/register",
                                     json={"device_fingerprint": secrets.token_urlsafe(24)}).json()["device_id"]
            for _ in range(2):
                assert scan(shopper, device_id=device_id).json()["result"] == "INVALID_CODE"
            assert scan(shopper, device_id=device_id).status_code == 429
            assert scan(shopper).status_code == 200  # the shopper's network itself is still below its limit

            with db.acquire() as conn:
                logged = conn.execute(
                    "SELECT scan_result, code_id, submitted_token_hash IS NOT NULL AS has_hash, host(ip_address) AS ip "
                    "FROM public.scan_events WHERE scan_result = 'RATE_LIMITED' AND ip_address IN (%s, %s) "
                    "ORDER BY scan_id", (ATTACKER, SHOPPER)).fetchall()
            assert [(r["ip"], r["code_id"], r["has_hash"]) for r in logged] == [(ATTACKER, None, True),
                                                                                (SHOPPER, None, True)]
