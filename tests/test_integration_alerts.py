"""Invalid QR scans raise grouped alerts that the admin panel can list; everything is rolled back.

RUN_DB_TESTS=1 pytest -m integration. Needs every migration to be applied.
"""

import os
import secrets
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.security import AccessTokenIssuer
from app.main import FairScanApplication
from rollback import RolledBack

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("RUN_DB_TESTS") != "1", reason="set RUN_DB_TESTS=1 to run against DATABASE_URL"),
]

PEER = "203.0.113.77"  # documentation address (TEST-NET-3), never a real visitor


def test_invalid_scans_alert_without_blocking() -> None:
    app = FairScanApplication().build()
    with TestClient(app, client=(PEER, 50000)) as client:
        db = app.state.db  # type: ignore[attr-defined]
        settings = app.state.settings  # type: ignore[attr-defined]
        token = AccessTokenIssuer(settings.jwt_secret_key.get_secret_value(), lifetime_seconds=60).issue(
            user_id=uuid4(), user_type="platform_admin", session_id=uuid4(), role="VIEWER")
        admin = {"Authorization": f"Bearer {token}"}

        def scan(device_id: str | None = None) -> dict[str, Any]:
            body = {"token": secrets.token_urlsafe(16)} | ({"device_id": device_id} if device_id else {})
            res = client.post("/api/v1/scans/verify", json=body)
            assert res.status_code == 200, res.text  # never 403: a wrong QR does not block anyone
            assert res.json()["result"] == "INVALID_CODE"
            return res.json()

        def open_alert(source: str) -> list[dict[str, Any]]:
            with db.acquire() as conn:
                return conn.execute(
                    "SELECT * FROM public.fraud_alerts WHERE alert_type = 'INVALID_CODE_SCAN' "
                    "AND status = 'OPEN' AND details ->> 'source' = %s", (source,)).fetchall()

        with RolledBack(db).run():
            device_id = client.post("/api/v1/devices/register",
                                    json={"device_fingerprint": secrets.token_urlsafe(24)}).json()["device_id"]

            scan(device_id)
            [first] = open_alert(f"device:{device_id}")
            assert (first["severity"], first["title"], first["brand_id"]) == ("LOW", "Invalid QR code scanned", None)
            assert first["details"]["scan_count"] == 1 and first["details"]["ip_address"] == PEER

            for _ in range(4):
                scan(device_id)
            [grouped] = open_alert(f"device:{device_id}")  # still one alert, now counting five scans
            assert grouped["alert_id"] == first["alert_id"] and grouped["scan_id"] == first["scan_id"]
            assert grouped["details"]["scan_count"] == 5 and grouped["severity"] == "MEDIUM"
            assert grouped["title"] == "5 invalid QR codes scanned from one device"

            with db.acquire() as conn:
                blocked = conn.execute("SELECT is_blocked FROM public.consumer_devices WHERE device_id = %s",
                                       (device_id,)).fetchone()["is_blocked"]
                logged = conn.execute("SELECT count(*) AS n FROM public.scan_events WHERE device_id = %s "
                                      "AND scan_result = 'INVALID_CODE'", (device_id,)).fetchone()["n"]
            assert blocked is False and logged == 5  # every scan is still in the history

            with db.acquire() as conn:  # an admin handles it: the next invalid scan opens a new alert
                conn.execute("UPDATE public.fraud_alerts SET status = 'ACKNOWLEDGED' WHERE alert_id = %s",
                             (first["alert_id"],))
            scan(device_id)
            [fresh] = open_alert(f"device:{device_id}")
            assert fresh["alert_id"] != first["alert_id"] and fresh["details"]["scan_count"] == 1

            scan()  # no device: grouped by IP address
            [by_ip] = open_alert(f"ip:{PEER}")
            assert by_ip["title"] == "Invalid QR code scanned" and by_ip["details"]["device_id"] is None

            refused = client.get("/api/v1/admin/alerts")
            assert refused.status_code == 401
            listed = client.get("/api/v1/admin/alerts", params={"alert_type": "INVALID_CODE_SCAN", "limit": 2},
                                headers=admin)
            assert listed.status_code == 200, listed.text
            nxt = client.get("/api/v1/admin/alerts", headers=admin,
                             params={"alert_type": "INVALID_CODE_SCAN", "limit": 2,
                                     "cursor": listed.json()["next_cursor"]}).json()
            items = listed.json()["items"] + nxt["items"]
            ours = {str(a["alert_id"]) for a in (first, fresh, by_ip)}
            assert ours <= {a["alert_id"] for a in items} and len(items) == len({a["alert_id"] for a in items})
            # newest first; inside this one test transaction now() is fixed, so alert_id breaks the tie
            order = [(a["created_at"], a["alert_id"]) for a in items]
            assert order == sorted(order, reverse=True)
