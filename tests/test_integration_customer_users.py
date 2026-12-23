"""A brand's customer users on the real database; everything is rolled back.

RUN_DB_TESTS=1 pytest -m integration -s.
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

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("RUN_DB_TESTS") != "1", reason="set RUN_DB_TESTS=1 to run against DATABASE_URL"),
]

PEER = "203.0.113.93"  # documentation address (TEST-NET-3), never a real visitor
BRAND = "INSERT INTO public.brands (brand_code, brand_name) VALUES (%(code)s, 'Users Test Brand') RETURNING brand_id"
USER = """
INSERT INTO public.customer_users (brand_id, full_name, email, phone, designation, role, status, password_hash,
                                   failed_login_count, locked_until, last_login_at, created_at, deleted_at)
VALUES (%(brand)s, %(name)s, %(email)s, %(phone)s, %(designation)s, %(role)s, %(status)s, %(hash)s, %(fails)s,
        %(locked)s::timestamptz, %(login)s::timestamptz, now() - %(age)s::interval, %(deleted)s::timestamptz)
RETURNING customer_user_id
"""
ADMIN = """
INSERT INTO public.platform_admins (full_name, email, role, status, deleted_at)
VALUES ('Users Test Admin', %(email)s, %(role)s, %(status)s, %(deleted)s::timestamptz) RETURNING platform_admin_id
"""


class CustomerUserScenario:
    def __init__(self, app: Any, client: TestClient) -> None:
        self.db = app.state.db
        self.client = client
        self.issuer = AccessTokenIssuer(app.state.settings.jwt_secret_key.get_secret_value(), lifetime_seconds=60)

    def admin(self, role: str, *, status: str = "ACTIVE", deleted: str | None = None, token_role: str | None = None) -> dict[str, str]:
        """A real admin row, and a token for it (token_role: what the token claims, if it differs)."""
        [row] = self.sql(ADMIN, email=f"users-{uuid4().hex[:10]}@fairscans.com", role=role, status=status,
                         deleted=deleted)
        token = self.issuer.issue(user_id=row["platform_admin_id"], user_type="platform_admin", session_id=uuid4(),
                                  role=token_role or role)
        return {"Authorization": f"Bearer {token}"}

    def sql(self, text: str, **params: Any) -> list[dict[str, Any]]:
        with self.db.acquire() as conn:
            return conn.execute(text, params).fetchall()

    def user(self, brand: Any, name: str, **extra: Any) -> Any:
        values = {"brand": brand, "name": name, "email": f"{name.lower().replace(' ', '.')}-{uuid4().hex[:6]}@brand.in",
                  "phone": None, "designation": None, "role": "CUSTOMER_VIEWER", "status": "INVITED",
                  "hash": "$argon2id$v=19$secret-hash", "fails": 0, "locked": None, "login": None,
                  "age": "1 hour", "deleted": None} | extra
        [row] = self.sql(USER, **values)
        return row["customer_user_id"]

    def listed_as(self, headers: dict[str, str], brand: Any) -> Any:
        return self.client.get(f"/api/v1/admin/companies/{brand}/users", headers=headers)

    def listed(self, brand: Any, **params: Any) -> dict[str, Any]:
        res = self.client.get(f"/api/v1/admin/companies/{brand}/users", headers=self.support, params=params)
        assert res.status_code == 200, res.text
        assert res.headers["cache-control"] == "no-store"
        return res.json()

    def run(self) -> None:
        [brand] = self.sql(BRAND, code=f"UT{uuid4().hex[:6].upper()}")
        [other] = self.sql(BRAND, code=f"UT{uuid4().hex[:6].upper()}")
        brand_id, other_id = brand["brand_id"], other["brand_id"]
        self.support = self.admin("SUPPORT")
        assert self.listed(brand_id) == {"items": [], "next_cursor": None}

        admin = self.user(brand_id, "Asha Verma", role="CUSTOMER_ADMIN", status="ACTIVE", phone="+919876543210",
                          designation="Head of Quality", login="2026-12-22T09:30:00+05:30", age="3 days")
        locked = self.user(brand_id, "Ravi Kumar", status="ACTIVE", fails=5, locked="2999-01-01T00:00:00Z", age="2 days")
        self.user(brand_id, "Old Lock", status="ACTIVE", locked="2001-01-01T00:00:00Z", age="2 days 1 hour")
        self.user(brand_id, "Gone User", deleted="2026-12-01T00:00:00Z", age="1 day")  # removed: never listed
        self.user(brand_id, "Percent 50% User", role="CUSTOMER_MANAGER", age="5 hours")
        self.user(other_id, "Other Brand User")  # another company's user never shows here
        for i in range(17):  # a big customer team, all invited in one go
            self.user(brand_id, f"Team {i:02}", age="10 minutes")

        start = time.perf_counter()
        body = self.listed(brand_id)
        print(f"\ncustomer users: {(time.perf_counter() - start) * 1000:.0f} ms (one database round trip)")
        assert len(body["items"]) == 15 and body["next_cursor"]
        everyone, cursor = [], None
        for _ in range(5):
            page = self.listed(brand_id, **({"cursor": cursor} if cursor else {}))
            everyone += page["items"]
            cursor = page["next_cursor"]
            if cursor is None:
                break
        names = [u["full_name"] for u in everyone]
        assert len(names) == len(set(names)) == 21 and "Gone User" not in names and "Other Brand User" not in names
        assert names[-4:] == ["Percent 50% User", "Ravi Kumar", "Old Lock", "Asha Verma"]  # newest first
        text = str(everyone)
        assert "argon2" not in text and "failed_login_count" not in text

        first = next(u for u in everyone if u["customer_user_id"] == str(admin))
        assert (first["role"], first["status"], first["phone"], first["designation"]) == (
            "CUSTOMER_ADMIN", "ACTIVE", "+919876543210", "Head of Quality")
        assert first["last_login_at"] == "2026-12-22T04:00:00Z" and first["brand_id"] == str(brand_id)
        locks = {u["full_name"]: u["locked_until"] for u in everyone}
        assert locks["Ravi Kumar"] == "2999-01-01T00:00:00Z" and locks["Old Lock"] is None  # an old lock is over
        assert next(u for u in everyone if u["customer_user_id"] == str(locked))["status"] == "ACTIVE"

        # filters and search: % and _ are letters here, case does not matter, the email matches too
        assert [u["full_name"] for u in self.listed(brand_id, q="50%")["items"]] == ["Percent 50% User"]
        assert self.listed(brand_id, q="_")["items"] == []
        assert [u["full_name"] for u in self.listed(brand_id, q="ASHA.VERMA")["items"]] == ["Asha Verma"]
        assert [u["full_name"] for u in self.listed(brand_id, role="CUSTOMER_ADMIN")["items"]] == ["Asha Verma"]
        assert {u["full_name"] for u in self.listed(brand_id, status="ACTIVE")["items"]} == {
            "Asha Verma", "Ravi Kumar", "Old Lock"}
        assert self.listed(brand_id, status="DISABLED") == {"items": [], "next_cursor": None}
        assert len(self.listed(brand_id, q="", role="", status="", limit=100)["items"]) == 21
        assert self.listed(brand_id, q="😀 नमस्ते")["items"] == []

        # unknown and removed companies
        missing = self.client.get(f"/api/v1/admin/companies/{uuid4()}/users", headers=self.support)
        assert (missing.status_code, missing.json()["error"]["code"]) == (404, "BRAND_NOT_FOUND")
        self.sql("UPDATE public.brands SET deleted_at = now() WHERE brand_id = %(b)s RETURNING 1 AS x", b=other_id)
        removed = self.client.get(f"/api/v1/admin/companies/{other_id}/users", headers=self.support)
        assert (removed.status_code, removed.json()["error"]["code"]) == (404, "BRAND_NOT_FOUND")

        # who may see a customer's staff: the database decides, and a refusal tells nothing about the company
        for role in ("SUPER_ADMIN", "OPERATIONS"):
            assert len(self.listed_as(self.admin(role), brand_id).json()["items"]) == 15, role
        refusals = {
            "viewer": self.admin("VIEWER"),
            "token says SUPER_ADMIN, database says VIEWER": self.admin("VIEWER", token_role="SUPER_ADMIN"),
            "disabled since login": self.admin("SUPPORT", status="DISABLED"),
            "removed since login": self.admin("SUPER_ADMIN", deleted="2026-12-01T00:00:00Z"),
            "no such admin": {"Authorization": "Bearer " + self.issuer.issue(
                user_id=uuid4(), user_type="platform_admin", session_id=uuid4(), role="SUPPORT")},
        }
        for name, headers in refusals.items():
            for company in (brand_id, uuid4(), other_id):  # a real, an unknown and a removed company alike
                res = self.listed_as(headers, company)
                assert (res.status_code, res.json()["error"]["code"]) == (403, "ROLE_NOT_ALLOWED"), (name, res.text)
                assert "Asha" not in res.text

        # page links at the edges of a timestamp never break the query
        cursor_codec = self.client.app.state.services.customer_users._cursor  # type: ignore[attr-defined]
        for moment in ("0001-01-01T00:00:00+14:00", "9999-12-31T23:59:59-23:59"):
            edge = {"cursor": cursor_codec.encode(moment, str(uuid4()))}
            assert self.client.get(f"/api/v1/admin/companies/{brand_id}/users", headers=self.support,
                                   params=edge).status_code == 200, moment


def test_customer_users_on_the_real_database() -> None:
    app = FairScanApplication().build()
    with TestClient(app, client=(PEER, 50000)) as client:
        with RolledBack(app.state.db).run():  # type: ignore[attr-defined]
            CustomerUserScenario(app, client).run()
