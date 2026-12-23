"""The audit log on the real database; everything is rolled back.

RUN_DB_TESTS=1 pytest -m integration -s.
"""

import json
import os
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

PEER = "203.0.113.94"  # documentation address (TEST-NET-3), never a real visitor
URL = "/api/v1/admin/audit-logs"
BRAND = "INSERT INTO public.brands (brand_code, brand_name) VALUES (%(code)s, 'Audit Test Brand') RETURNING brand_id"
ADMIN = """
INSERT INTO public.platform_admins (full_name, email, role, status, deleted_at)
VALUES (%(name)s, %(email)s, %(role)s, %(status)s, %(deleted)s::timestamptz) RETURNING platform_admin_id
"""
USER = """
INSERT INTO public.customer_users (brand_id, full_name, email, role, status)
VALUES (%(brand)s, 'Asha Verma', %(email)s, 'CUSTOMER_ADMIN', 'ACTIVE') RETURNING customer_user_id
"""
ENTRY = """
INSERT INTO public.audit_logs (actor_type, actor_id, brand_id, action, entity_type, entity_id, old_values, new_values,
                               ip_address, request_id, created_at)
VALUES (%(actor_type)s, %(actor)s, %(brand)s, %(action)s, %(entity_type)s, %(entity_id)s, %(old)s::jsonb, %(new)s::jsonb,
        %(ip)s::inet, %(request)s, %(at)s::timestamptz)
RETURNING audit_id
"""


class AuditLogScenario:
    def __init__(self, app: Any, client: TestClient) -> None:
        self.db = app.state.db
        self.client = client
        self.issuer = AccessTokenIssuer(app.state.settings.jwt_secret_key.get_secret_value(), lifetime_seconds=60)

    def sql(self, text: str, **params: Any) -> list[dict[str, Any]]:
        with self.db.acquire() as conn:
            return conn.execute(text, params).fetchall()

    def admin(self, role: str, *, name: str = "Audit Test Admin", status: str = "ACTIVE",
              deleted: str | None = None, token_role: str | None = None) -> tuple[Any, dict[str, str]]:
        """A real admin row and a token for it (token_role: what the token claims, if it differs)."""
        [row] = self.sql(ADMIN, name=name, email=f"audit-{uuid4().hex[:10]}@fairscans.com", role=role, status=status,
                         deleted=deleted)
        token = self.issuer.issue(user_id=row["platform_admin_id"], user_type="platform_admin", session_id=uuid4(),
                                  role=token_role or role)
        return row["platform_admin_id"], {"Authorization": f"Bearer {token}"}

    def entry(self, at: str, **extra: Any) -> int:
        values = {"actor_type": "PLATFORM_ADMIN", "actor": self.actor, "brand": self.brand, "action": "code_job.create",
                  "entity_type": "code_generation_jobs", "entity_id": str(uuid4()), "old": None,
                  "new": json.dumps({"quantity": 100}), "ip": "203.0.113.7", "request": "req-audit", "at": at} | extra
        [row] = self.sql(ENTRY, **values)
        return row["audit_id"]

    def listed(self, headers: dict[str, str] | None = None, **params: Any) -> dict[str, Any]:
        res = self.client.get(URL, headers=headers or self.super_admin, params=params)
        assert res.status_code == 200, res.text
        assert res.headers["cache-control"] == "no-store"
        return res.json()

    def run(self) -> None:
        [brand] = self.sql(BRAND, code=f"AT{uuid4().hex[:6].upper()}")
        self.brand = brand["brand_id"]
        self.actor, self.super_admin = self.admin("SUPER_ADMIN", name="Kushal Test")
        assert self.listed(brand_id=self.brand) == {"items": [], "next_cursor": None}

        # 17 label jobs on 20 Dec (India time), three of them in the same instant
        ids = [self.entry(f"2026-12-20T12:{59 - i:02}:00+05:30", new=json.dumps({"quantity": i})) for i in range(14)]
        ids += [self.entry("2026-12-20T09:00:00+05:30") for _ in range(3)]
        early = self.entry("2026-12-19T23:59:59+05:30", action="batch.create", entity_type="product_batches")
        late = self.entry("2026-12-21T00:00:00+05:30", action="batch.create", entity_type="product_batches")
        system = self.entry("2026-12-20T15:00:00+05:30", actor_type="SYSTEM", actor=None, action="admin.role_change",
                            entity_type="platform_admins", entity_id=str(self.actor), old='{"role": "VIEWER"}',
                            new='{"role": "SUPER_ADMIN", "note": "first admin"}', ip=None, request=None)
        [user] = self.sql(USER, brand=self.brand, email=f"asha-{uuid4().hex[:6]}@brand.in")
        portal = self.entry("2026-12-20T15:01:00+05:30", actor_type="CUSTOMER_USER", actor=user["customer_user_id"],
                            action="customer.login", entity_type="customer_users", ip="2001:db8::1")
        gone, _ = self.admin("OPERATIONS", name="Left Company", deleted="2026-12-22T00:00:00Z")
        by_gone = self.entry("2026-12-20T15:02:00+05:30", actor=gone, action="code_job.revoke",
                             new=json.dumps({"reason": "print file lost", "codes_revoked": 100}))
        junk = {  # values only a bug could write: each shows as null, never as an error
            "too many digits": self.entry("2026-12-20T16:00:00+05:30", action="junk.value", new='{"n": 1e5000}'),
            "array": self.entry("2026-12-20T16:01:00+05:30", action="junk.value", new="[1, 2]", old='"text"'),
            "huge": self.entry("2026-12-20T16:02:00+05:30", action="junk.value",
                               new=json.dumps({"blob": "x" * 20_000})),
            "deep": self.entry("2026-12-20T16:03:00+05:30", action="junk.value",
                               new='{"a":' * 2000 + "1" + "}" * 2000),
        }

        start = time.perf_counter()
        body = self.listed(brand_id=self.brand)
        print(f"\naudit log: {(time.perf_counter() - start) * 1000:.0f} ms (one database round trip)")
        assert len(body["items"]) == 15 and body["next_cursor"]
        everything, cursor = [], None
        for _ in range(5):
            page = self.listed(brand_id=self.brand, **({"cursor": cursor} if cursor else {}))
            everything += page["items"]
            cursor = page["next_cursor"]
            if cursor is None:
                break
        order = [e["audit_id"] for e in everything]
        assert len(order) == len(set(order)) == 26
        assert order[0] == late and order[-1] == early and order[-4:-1] == sorted(ids[14:], reverse=True)
        moments = [e["created_at"] for e in everything]
        assert moments == sorted(moments, reverse=True)  # newest first, the number breaks ties

        found = {e["audit_id"]: e for e in everything}
        job = found[ids[0]]
        assert job["actor"] == {"type": "PLATFORM_ADMIN", "id": str(self.actor), "name": "Kushal Test",
                                "email": job["actor"]["email"]}
        assert job["actor"]["email"].startswith("audit-")
        assert job["brand"]["brand_id"] == str(self.brand) and job["brand"]["name"] == "Audit Test Brand"
        assert (job["new_values"], job["old_values"], job["ip_address"], job["request_id"]) == (
            {"quantity": 0}, None, "203.0.113.7", "req-audit")
        assert job["created_at"] == "2026-12-20T07:29:00Z"
        assert found[system]["actor"] == {"type": "SYSTEM", "id": None, "name": None, "email": None}
        assert (found[system]["old_values"], found[system]["new_values"]) == (
            {"role": "VIEWER"}, {"role": "SUPER_ADMIN", "note": "first admin"})
        assert found[portal]["actor"]["name"] == "Asha Verma" and found[portal]["ip_address"] == "2001:db8::1"
        assert found[by_gone]["actor"]["name"] == "Left Company"  # removed admins stay in history
        for name, audit_id in junk.items():
            assert (found[audit_id]["new_values"], found[audit_id]["old_values"]) == (None, None), name

        # filters
        assert {e["audit_id"] for e in self.listed(brand_id=self.brand, action="Junk.Value ")["items"]} == set(junk.values())
        assert [e["audit_id"] for e in self.listed(actor_id=str(gone))["items"]] == [by_gone]
        assert [e["audit_id"] for e in self.listed(brand_id=self.brand, actor_type="SYSTEM")["items"]] == [system]
        assert [e["audit_id"] for e in self.listed(entity_type="customer_users",
                                                   entity_id=found[portal]["entity"]["id"])["items"]] == [portal]
        day = self.listed(brand_id=self.brand, from_date="2026-12-20", to_date="2026-12-20", limit=100)["items"]
        assert {e["audit_id"] for e in day} == set(order) - {early, late}  # India-time day bounds, both included
        assert self.listed(brand_id=self.brand, from_date="2026-12-22")["items"] == []
        assert len(self.listed(brand_id=self.brand, action="", actor_type="", from_date="", limit=100)["items"]) == 26
        assert self.listed(action="no.such_action") == {"items": [], "next_cursor": None}
        assert self.listed(entity_id="😀 नमस्ते")["items"] == []
        big = self.entry("2026-12-20T16:04:00+05:30", action="big.number", new='{"n": 1e400}')
        assert self.listed(action="big.number")["items"][0]["new_values"] == {"n": 10**400}  # Postgres keeps it exact
        everyone = self.listed(limit=100)  # the whole live log, unfiltered, still answers
        assert 26 <= len(everyone["items"]) <= 100

        # only a super admin, and the database decides
        refusals = {
            "operations": self.admin("OPERATIONS")[1],
            "support": self.admin("SUPPORT")[1],
            "viewer": self.admin("VIEWER")[1],
            "token says SUPER_ADMIN, database says VIEWER": self.admin("VIEWER", token_role="SUPER_ADMIN")[1],
            "disabled since login": self.admin("SUPER_ADMIN", status="DISABLED")[1],
            "removed since login": self.admin("SUPER_ADMIN", deleted="2026-12-01T00:00:00Z")[1],
            "no such admin": {"Authorization": "Bearer " + self.issuer.issue(
                user_id=uuid4(), user_type="platform_admin", session_id=uuid4(), role="SUPER_ADMIN")},
        }
        for name, headers in refusals.items():
            res = self.client.get(URL, headers=headers, params={"brand_id": str(self.brand)})
            assert (res.status_code, res.json()["error"]["code"]) == (403, "ROLE_NOT_ALLOWED"), (name, res.text)
            assert "Kushal" not in res.text and "203.0.113.7" not in res.text

        # page links at the edges of a timestamp and of bigint never break the query
        cursor_codec = self.client.app.state.services.audit_logs._cursor  # type: ignore[attr-defined]
        for moment in ("0001-01-01T00:00:00+14:00", "9999-12-31T23:59:59-23:59"):
            for audit_id in ("1", str(2**63 - 1)):
                edge = {"cursor": cursor_codec.encode(moment, audit_id)}
                assert self.client.get(URL, headers=self.super_admin, params=edge).status_code == 200, moment


def test_audit_log_on_the_real_database() -> None:
    app = FairScanApplication().build()
    with TestClient(app, client=(PEER, 50000)) as client:
        with RolledBack(app.state.db).run():  # type: ignore[attr-defined]
            AuditLogScenario(app, client).run()
