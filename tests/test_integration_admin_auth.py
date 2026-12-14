"""Admin signup, login, lockout, refresh and logout on the real database; everything is rolled back.

RUN_DB_TESTS=1 pytest -m integration. Needs every migration to be applied.
"""

import os
import time
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.main import FairScanApplication
from rollback import RolledBack

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("RUN_DB_TESTS") != "1", reason="set RUN_DB_TESTS=1 to run against DATABASE_URL"),
]


def test_admin_auth_flow_against_database() -> None:
    with TestClient(FairScanApplication().build()) as client:
        db = client.app.state.db  # type: ignore[attr-defined]
        email = f"it-{uuid4().hex[:10]}@fairscans.com"
        phone = f"+999{uuid4().int % 10**11:011d}"  # +999 is not a real country code
        password = "integration test password"
        timings: dict[str, float] = {}

        def post(action: str, body: dict[str, Any]):  # noqa: ANN202
            start = time.perf_counter()
            res = client.post(f"/api/v1/admin/auth/{action}", json=body, headers={"User-Agent": "IT"})
            timings.setdefault(action, (time.perf_counter() - start) * 1000)
            return res

        def rows(sql: str, value: Any) -> list[dict[str, Any]]:
            with db.acquire() as conn:
                return conn.execute(sql, (value,)).fetchall()

        signup = {"first_name": "Asha", "last_name": "Verma", "phone_number": phone,
                  "email": email, "password": password}
        with RolledBack(db).run():
            created = post("signup", signup)
            assert created.status_code == 201, created.text
            admin_id = created.json()["platform_admin_id"]
            for change, code in (
                ({"email": email.upper()}, "ACCOUNT_ALREADY_EXISTS"),
                ({"phone_number": "+99900000000001"}, "EMAIL_ALREADY_REGISTERED"),
                ({"email": f"other-{email}"}, "PHONE_ALREADY_REGISTERED"),
            ):
                duplicate = post("signup", signup | change)
                assert duplicate.status_code == 409 and duplicate.json()["error"]["code"] == code

            stored = rows("SELECT * FROM public.platform_admins WHERE platform_admin_id = %s", admin_id)[0]
            assert (stored["first_name"], stored["last_name"], stored["full_name"]) == ("Asha", "Verma", "Asha Verma")
            assert stored["phone"] == phone and stored["password_hash"].startswith("$2b$12$")

            login = post("login", {"email": email, "password": password})
            assert login.status_code == 200, login.text
            first = login.json()["refresh_token"]
            refreshed = post("refresh", {"refresh_token": first})
            assert refreshed.status_code == 200, refreshed.text
            second = refreshed.json()["refresh_token"]
            assert refreshed.json()["refresh_expires_at"] == login.json()["refresh_expires_at"]

            assert post("refresh", {"refresh_token": first}).status_code == 401  # reuse of an old token...
            assert post("refresh", {"refresh_token": second}).status_code == 401  # ...ends the whole session
            session = rows("SELECT * FROM public.user_sessions WHERE platform_admin_id = %s", admin_id)[0]
            assert session["revoked_at"] and session["user_agent"] == "IT"
            assert second not in str(session) and len(session["refresh_token_hash"]) == 64

            for _ in range(5):
                assert post("login", {"email": email, "password": "wrong"}).status_code == 401
            assert post("login", {"email": email, "password": password}).status_code == 401  # locked
            assert post("login", {"email": f"no-{email}", "password": password}).status_code == 401

            with db.acquire() as conn:  # the lock has ended: one more failure starts a new count
                conn.execute("UPDATE public.platform_admins SET locked_until = now() - interval '1 second' "
                             "WHERE platform_admin_id = %s", (admin_id,))
            assert post("login", {"email": email, "password": "wrong"}).status_code == 401
            stored = rows("SELECT * FROM public.platform_admins WHERE platform_admin_id = %s", admin_id)[0]
            assert stored["failed_login_count"] == 1 and stored["locked_until"] is None
            last_login = post("login", {"email": email, "password": password})
            assert last_login.status_code == 200
            stored = rows("SELECT * FROM public.platform_admins WHERE platform_admin_id = %s", admin_id)[0]
            assert stored["failed_login_count"] == 0 and stored["last_login_at"]

            before = last_login.json()["refresh_token"]
            current = post("refresh", {"refresh_token": before}).json()["refresh_token"]
            for token in (before, current, current):  # a token from before the refresh ends the session too
                assert post("logout", {"refresh_token": token}).status_code == 204
            assert post("refresh", {"refresh_token": current}).status_code == 401
            live = rows("SELECT 1 FROM public.user_sessions WHERE platform_admin_id = %s AND revoked_at IS NULL",
                        admin_id)
            assert live == []

            actions = [r["action"] for r in rows(
                "SELECT action FROM public.audit_logs WHERE actor_id = %s ORDER BY audit_id", admin_id)]
            assert actions == ["admin.signup", "admin.login", "admin.refresh_token_reused",
                               *["admin.login_failed"] * 4, "admin.locked", "admin.login_failed", "admin.login",
                               "admin.logout"]
        print("\n" + ", ".join(f"{k} {v:.0f} ms" for k, v in timings.items()))
