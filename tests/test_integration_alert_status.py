"""Changing an alert's status on the real database; everything is rolled back.

RUN_DB_TESTS=1 pytest -m integration -s.
"""

import os
import secrets
import time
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

PEER = "203.0.113.95"  # documentation address (TEST-NET-3), never a real visitor
ADMIN = """
INSERT INTO public.platform_admins (full_name, email, role, status, deleted_at)
VALUES ('Alert Test Admin', %(email)s, %(role)s, %(status)s, %(deleted)s::timestamptz) RETURNING platform_admin_id
"""
BRAND = "INSERT INTO public.brands (brand_code, brand_name) VALUES (%(code)s, 'Alert Test Brand') RETURNING brand_id"
ALERT = """
INSERT INTO public.fraud_alerts (brand_id, alert_type, severity, title, details, status, created_at, updated_at)
VALUES (%(brand)s, 'DUPLICATE_SCAN', 'HIGH', 'Code ATEST-0000000001 scanned again (scan #2)', '{"scan_count": 1}',
        %(status)s, '2026-12-20T10:00:00Z', '2026-12-20T10:00:00Z')
RETURNING alert_id
"""


class AlertStatusScenario:
    def __init__(self, app: Any, client: TestClient) -> None:
        self.db = app.state.db
        self.client = client
        self.issuer = AccessTokenIssuer(app.state.settings.jwt_secret_key.get_secret_value(), lifetime_seconds=60)

    def sql(self, text: str, **params: Any) -> list[dict[str, Any]]:
        with self.db.acquire() as conn:
            return conn.execute(text, params).fetchall()

    def admin(self, role: str, *, status: str = "ACTIVE", deleted: str | None = None,
              token_role: str | None = None) -> tuple[Any, dict[str, str]]:
        [row] = self.sql(ADMIN, email=f"alerts-{uuid4().hex[:10]}@fairscans.com", role=role, status=status,
                         deleted=deleted)
        token = self.issuer.issue(user_id=row["platform_admin_id"], user_type="platform_admin", session_id=uuid4(),
                                  role=token_role or role)
        return row["platform_admin_id"], {"Authorization": f"Bearer {token}"}

    def change(self, alert_id: Any, status: str, headers: dict[str, str] | None = None) -> Any:
        return self.client.patch(f"/api/v1/admin/alerts/{alert_id}", json={"status": status},
                                 headers=(headers or self.support) | {"X-Request-ID": "req-alert-test"})

    def audit(self, alert_id: Any) -> list[dict[str, Any]]:
        return self.sql("SELECT actor_type, actor_id, brand_id, action, entity_type, old_values, new_values, "
                        "host(ip_address) AS ip, request_id FROM public.audit_logs "
                        "WHERE entity_type = 'fraud_alerts' AND entity_id = %(id)s ORDER BY audit_id",
                        id=str(alert_id))

    def status_of(self, alert_id: Any) -> str:
        return self.sql("SELECT status FROM public.fraud_alerts WHERE alert_id = %(id)s", id=alert_id)[0]["status"]

    def run(self) -> None:
        [brand] = self.sql(BRAND, code=f"AL{uuid4().hex[:6].upper()}")
        brand_id = brand["brand_id"]
        self.support_id, self.support = self.admin("SUPPORT")
        [alert] = self.sql(ALERT, brand=brand_id, status="OPEN")
        alert_id = alert["alert_id"]

        start = time.perf_counter()
        res = self.change(alert_id, "ACKNOWLEDGED")
        print(f"\nalert status change: {(time.perf_counter() - start) * 1000:.0f} ms (one database round trip)")
        assert res.status_code == 200, res.text
        body = res.json()
        assert (body["alert_id"], body["status"], body["brand_id"]) == (str(alert_id), "ACKNOWLEDGED", str(brand_id))
        assert body["created_at"] == "2026-12-20T10:00:00Z" and body["updated_at"] > body["created_at"]
        assert (body["severity"], body["details"]) == ("HIGH", {"scan_count": 1})  # only the status moves
        assert self.status_of(alert_id) == "ACKNOWLEDGED"
        [entry] = self.audit(alert_id)
        assert entry == {"actor_type": "PLATFORM_ADMIN", "actor_id": self.support_id, "brand_id": brand_id,
                         "action": "alert.status_change", "entity_type": "fraud_alerts",
                         "old_values": {"status": "OPEN"}, "new_values": {"status": "ACKNOWLEDGED"},
                         "ip": PEER, "request_id": "req-alert-test"}

        # the same status again: 200, nothing written
        again = self.change(alert_id, "ACKNOWLEDGED")
        assert again.status_code == 200 and again.json()["status"] == "ACKNOWLEDGED"
        assert len(self.audit(alert_id)) == 1

        # any status may follow any other, a resolved alert can be reopened
        for status in ("RESOLVED", "OPEN", "RESOLVED"):
            assert self.change(alert_id, status).json()["status"] == status
        assert [(e["old_values"]["status"], e["new_values"]["status"]) for e in self.audit(alert_id)] == [
            ("OPEN", "ACKNOWLEDGED"), ("ACKNOWLEDGED", "RESOLVED"), ("RESOLVED", "OPEN"), ("OPEN", "RESOLVED")]

        # an older DISMISSED alert can be handled, but DISMISSED is not set any more
        [dismissed] = self.sql(ALERT, brand=None, status="DISMISSED")
        reopened = self.change(dismissed["alert_id"], "OPEN")
        assert reopened.status_code == 200 and reopened.json()["brand_id"] is None
        assert self.audit(dismissed["alert_id"])[0]["brand_id"] is None
        assert self.change(dismissed["alert_id"], "DISMISSED").status_code == 422

        # who may change it: the database decides; a refusal changes and tells nothing
        for role in ("SUPER_ADMIN", "OPERATIONS"):
            assert self.change(alert_id, "ACKNOWLEDGED" if role == "SUPER_ADMIN" else "RESOLVED",
                               self.admin(role)[1]).status_code == 200, role
        before = len(self.audit(alert_id))
        refusals = {
            "viewer": self.admin("VIEWER")[1],
            "token says SUPPORT, database says VIEWER": self.admin("VIEWER", token_role="SUPPORT")[1],
            "disabled since login": self.admin("SUPPORT", status="DISABLED")[1],
            "removed since login": self.admin("SUPER_ADMIN", deleted="2026-12-01T00:00:00Z")[1],
            "no such admin": {"Authorization": "Bearer " + self.issuer.issue(
                user_id=uuid4(), user_type="platform_admin", session_id=uuid4(), role="SUPER_ADMIN")},
        }
        for name, headers in refusals.items():
            for target in (alert_id, uuid4()):  # a real and an unknown alert alike
                res = self.change(target, "OPEN", headers)
                assert (res.status_code, res.json()["error"]["code"]) == (403, "ROLE_NOT_ALLOWED"), (name, res.text)
        assert self.status_of(alert_id) == "RESOLVED" and len(self.audit(alert_id)) == before

        missing = self.change(uuid4(), "RESOLVED")
        assert (missing.status_code, missing.json()["error"]["code"]) == (404, "ALERT_NOT_FOUND")

        # the change shows in the Audit Log API
        _, super_admin = self.admin("SUPER_ADMIN")
        logged = self.client.get("/api/v1/admin/audit-logs", headers=super_admin,
                                 params={"entity_type": "fraud_alerts", "entity_id": str(alert_id), "limit": 100})
        assert logged.status_code == 200 and len(logged.json()["items"]) == len(self.audit(alert_id))
        newest = logged.json()["items"][0]
        assert newest["action"] == "alert.status_change" and newest["brand"]["brand_id"] == str(brand_id)

        # scans add only to an OPEN alert: after a change away from OPEN the next invalid scan opens a new one
        device_id = self.client.post("/api/v1/devices/register",
                                     json={"device_fingerprint": secrets.token_urlsafe(24)}).json()["device_id"]
        first = self.invalid_scan_alert(device_id)
        assert self.change(first, "ACKNOWLEDGED").status_code == 200
        fresh = self.invalid_scan_alert(device_id)
        assert fresh != first and self.status_of(first) == "ACKNOWLEDGED"

        # reopening the old one while the new one collects the scans would split the count: refused, nothing changes
        before = len(self.audit(first))
        refused = self.change(first, "OPEN")
        assert (refused.status_code, refused.json()["error"]["code"]) == (409, "OPEN_ALERT_EXISTS"), refused.text
        assert str(fresh) in refused.json()["error"]["message"]
        assert self.status_of(first) == "ACKNOWLEDGED" and len(self.audit(first)) == before
        assert self.invalid_scan_alert(device_id) == fresh and self.scan_count(fresh) == 2  # still the collector
        assert self.change(first, "RESOLVED").status_code == 200  # only reopening is refused

        # an alert of another device is no reason to refuse
        other_device = self.client.post("/api/v1/devices/register",
                                        json={"device_fingerprint": secrets.token_urlsafe(24)}).json()["device_id"]
        other = self.invalid_scan_alert(other_device)
        assert self.change(other, "RESOLVED").status_code == 200
        assert self.change(other, "OPEN").status_code == 200  # device 1's open alert does not count

        # once nothing collects the device's scans, the old alert may be reopened and collects them again
        assert self.change(fresh, "RESOLVED").status_code == 200
        assert self.change(first, "OPEN").json()["status"] == "OPEN"
        assert self.invalid_scan_alert(device_id) == first
        [count] = self.sql("SELECT count(*) AS n FROM public.fraud_alerts WHERE alert_type = 'INVALID_CODE_SCAN' "
                           "AND details ->> 'source' = %(source)s", source=f"device:{device_id}")
        assert count["n"] == 2  # no third alert, no split

        # a label alert is grouped by when it was created, which a status change never moves: reopening is fine
        [older] = self.sql(ALERT, brand=brand_id, status="RESOLVED")
        self.sql(ALERT, brand=brand_id, status="OPEN")  # a newer open alert of the same kind
        assert self.change(older["alert_id"], "OPEN").status_code == 200

    def scan_count(self, alert_id: Any) -> int:
        return int(self.sql("SELECT details ->> 'scan_count' AS n FROM public.fraud_alerts WHERE alert_id = %(id)s",
                            id=alert_id)[0]["n"])

    def invalid_scan_alert(self, device_id: str) -> Any:
        """Scans a made-up code from this device; the open alert it was counted in."""
        res = self.client.post("/api/v1/scans/verify", json={"token": secrets.token_urlsafe(16), "device_id": device_id})
        assert res.status_code == 200 and res.json()["result"] == "INVALID_CODE", res.text
        rows = self.sql("SELECT alert_id FROM public.fraud_alerts WHERE alert_type = 'INVALID_CODE_SCAN' "
                        "AND status = 'OPEN' AND details ->> 'source' = %(source)s ORDER BY updated_at DESC LIMIT 1",
                        source=f"device:{device_id}")
        return rows[0]["alert_id"]


def test_alert_status_on_the_real_database() -> None:
    app = FairScanApplication().build()
    with TestClient(app, client=(PEER, 50000)) as client:
        with RolledBack(app.state.db).run():  # type: ignore[attr-defined]
            AlertStatusScenario(app, client).run()
