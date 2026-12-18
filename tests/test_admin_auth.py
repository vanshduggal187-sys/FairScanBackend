"""Admin signup, login, refresh and logout without a database."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import jwt
import pytest
from fastapi.testclient import TestClient

from app.core.security import AccessTokenIssuer, PasswordHasher, RefreshTokenCodec
from app.database import DatabaseUnavailableError
from app.main import FairScanApplication
from app.services import AdminAuthService

KEY = "unit-test-jwt-secret-key-0123456789"
PASSWORD = "correct horse battery"
SIGNUP = {"first_name": " Asha ", "last_name": "Verma", "phone_number": "+91 98765-43210",
          "email": "Asha@FairScans.com", "password": PASSWORD}
LOGIN = {"email": "asha@fairscans.com", "password": PASSWORD}


class FakeAdminRepository:
    """Keeps one account and one session in memory."""

    def __init__(self) -> None:
        self.admin: dict[str, Any] | None = None
        self.session: dict[str, Any] | None = None
        self.rotations = 0
        self.ended: list[UUID] = []
        self.failures: list[UUID | None] = []
        self.error: Exception | None = None
        self.lost_race = False

    def create_admin(self, **p: Any) -> dict[str, Any]:
        if self.error:
            raise self.error
        taken = {"email_taken": bool(self.admin and self.admin["email"] == p["email"]),
                 "phone_taken": bool(self.admin and self.admin["phone"] == p["phone"])}
        if self.lost_race or any(taken.values()):
            return {**taken, "platform_admin_id": None}
        self.admin = {**p, **taken, "platform_admin_id": uuid4(), "status": "ACTIVE", "is_locked": False,
                      "created_at": datetime.now(UTC)}
        return self.admin

    def find_for_login(self, email: str) -> dict[str, Any] | None:
        return self.admin if self.admin and self.admin["email"] == email else None

    def record_failed_login(self, **p: Any) -> None:
        self.failures.append(p["platform_admin_id"])

    def start_session(self, **p: Any) -> dict[str, Any] | None:
        self.session = {"session_id": p["session_id"], "hash": p["refresh_token_hash"],
                        "session_expires_at": datetime.now(UTC) + timedelta(seconds=p["session_seconds"])}
        return {**self.admin, **self.session}  # type: ignore[dict-item]

    def rotate_session(self, **p: Any) -> dict[str, Any] | None:
        self.rotations += 1
        if not self.session or self.session.get("revoked") or self.session["hash"] != p["old_token_hash"]:
            return None
        self.session["hash"] = p["new_token_hash"]
        return {**self.admin, **self.session}  # type: ignore[dict-item]

    def end_session(self, **p: Any) -> None:
        if self.error:
            raise self.error
        self.ended.append(p["session_id"])
        if self.session and self.session["session_id"] == p["session_id"]:
            self.session["revoked"] = True


class Harness:
    def __init__(self, *, signup_enabled: bool = True) -> None:
        self.repo = FakeAdminRepository()
        app = FairScanApplication().build()
        app.state.services = self
        self.admin_auth = AdminAuthService(
            self.repo, PasswordHasher("unit-test-password-secret-0123456789", rounds=4),  # type: ignore[arg-type]
            AccessTokenIssuer(KEY, lifetime_seconds=900), RefreshTokenCodec(KEY),
            email_domain="fairscans.com", signup_enabled=signup_enabled)
        self._client = TestClient(app, raise_server_exceptions=False)

    def post(self, action: str, body: dict[str, Any]):  # noqa: ANN201
        return self._client.post(f"/api/v1/admin/auth/{action}", json=body)


@pytest.fixture
def api() -> Harness:
    return Harness()


def error_code(res) -> str:  # noqa: ANN001
    return res.json()["error"]["code"]


def test_signup_cleans_input_and_stores_only_a_bcrypt_hash(api: Harness) -> None:
    res = api.post("signup", SIGNUP)
    assert res.status_code == 201
    body = res.json()
    assert (body["first_name"], body["last_name"]) == ("Asha", "Verma")
    assert (body["email"], body["phone_number"]) == ("asha@fairscans.com", "+919876543210")
    assert (body["role"], body["status"]) == ("VIEWER", "ACTIVE")
    assert not any("password" in key for key in body)
    stored = api.repo.admin or {}
    assert stored["full_name"] == "Asha Verma" and stored["password_hash"].startswith("$2b$")
    assert PASSWORD not in str(stored)


def test_signup_refusals(api: Harness) -> None:
    for email in ("a@gmail.com", "a@fairscans.com.evil.com", "a@evil-fairscans.com", "a@sub.fairscans.com"):
        res = api.post("signup", SIGNUP | {"email": email})
        assert res.status_code == 403 and error_code(res) == "EMAIL_DOMAIN_NOT_ALLOWED", email
    assert api.post("signup", SIGNUP).status_code == 201
    other_email, other_phone = {"email": "b@fairscans.com"}, {"phone_number": "+919000000001"}
    for change, code in (({}, "ACCOUNT_ALREADY_EXISTS"), (other_phone, "EMAIL_ALREADY_REGISTERED"),
                         (other_email, "PHONE_ALREADY_REGISTERED")):
        res = api.post("signup", SIGNUP | change)
        assert res.status_code == 409 and error_code(res) == code
    api.repo.lost_race = True
    res = api.post("signup", SIGNUP | other_email | other_phone)
    assert res.status_code == 409 and error_code(res) == "ACCOUNT_ALREADY_EXISTS"
    res = Harness(signup_enabled=False).post("signup", SIGNUP)
    assert res.status_code == 403 and error_code(res) == "SIGNUP_DISABLED"


@pytest.mark.parametrize(("change", "field"), [
    ({"first_name": "  "}, "first_name"),
    ({"last_name": "a\x00b"}, "last_name"),
    ({"phone_number": "9876543210"}, "phone_number"),
    ({"email": "not-an-email"}, "email"),
    ({"email": "a@fairscans.com\nx"}, "email"),
    ({"password": "my-short-pw"}, "password"),
    ({"password": None}, "password"),
])
def test_invalid_field_is_named_and_never_echoed(api: Harness, change: dict[str, Any], field: str) -> None:
    res = api.post("signup", SIGNUP | change)
    assert res.status_code == 422 and error_code(res) == "VALIDATION_ERROR"
    assert [f["field"] for f in res.json()["error"]["fields"]] == [field]
    assert "my-short-pw" not in res.text and PASSWORD not in res.text


def test_login_returns_signed_access_token_and_refresh_token(api: Harness) -> None:
    api.post("signup", SIGNUP)
    res = api.post("login", LOGIN)
    assert res.status_code == 200 and res.headers["cache-control"] == "no-store"
    body = res.json()
    claims = jwt.decode(body["access_token"], KEY, algorithms=["HS256"])
    assert claims["sub"] == body["admin"]["platform_admin_id"] and claims["typ"] == "platform_admin"
    assert claims["role"] == "VIEWER" and claims["exp"] - claims["iat"] == body["expires_in"] == 900
    assert claims["sid"] == str(api.repo.session["session_id"])  # type: ignore[index]
    assert body["refresh_token"] not in str(api.repo.session)  # only its hash is stored


def test_wrong_password_unknown_email_and_locked_account_look_the_same(api: Harness) -> None:
    api.post("signup", SIGNUP)
    admin = api.repo.admin or {}
    wrong = api.post("login", LOGIN | {"password": "wrong"})
    unknown = api.post("login", LOGIN | {"email": "nobody@fairscans.com"})
    admin["is_locked"] = True
    locked = api.post("login", LOGIN)  # right password, still refused
    assert wrong.status_code == unknown.status_code == locked.status_code == 401
    assert wrong.json() == unknown.json() == locked.json() and error_code(wrong) == "INVALID_CREDENTIALS"
    assert api.repo.failures == [admin["platform_admin_id"], None, admin["platform_admin_id"]]
    assert api.repo.session is None


def test_disabled_and_invited_accounts_cannot_log_in(api: Harness) -> None:
    api.post("signup", SIGNUP)
    admin = api.repo.admin or {}
    admin["status"] = "DISABLED"
    res = api.post("login", LOGIN)
    assert res.status_code == 403 and error_code(res) == "ACCOUNT_NOT_ACTIVE"
    admin.update(status="INVITED", password_hash=None)
    assert api.post("login", LOGIN).status_code == 401


def test_refresh_token_works_once(api: Harness) -> None:
    api.post("signup", SIGNUP)
    old = api.post("login", LOGIN).json()["refresh_token"]
    res = api.post("refresh", {"refresh_token": old})
    assert res.status_code == 200 and res.json()["refresh_token"] != old
    assert api.post("refresh", {"refresh_token": old}).status_code == 401


def test_logout_ends_the_session_and_can_be_repeated(api: Harness) -> None:
    api.post("signup", SIGNUP)
    token = {"refresh_token": api.post("login", LOGIN).json()["refresh_token"]}
    for _ in range(2):
        res = api.post("logout", token)
        assert res.status_code == 204 and res.content == b""
    res = api.post("refresh", token)
    assert res.status_code == 401 and error_code(res) == "INVALID_REFRESH_TOKEN"


def test_logout_refusals(api: Harness) -> None:
    api.post("signup", SIGNUP)
    real = api.post("login", LOGIN).json()["refresh_token"]
    res = api.post("logout", {"refresh_token": real[:-2]})
    assert res.status_code == 401 and error_code(res) == "INVALID_REFRESH_TOKEN"
    for body in ({}, {"refresh_token": ""}, {"refresh_token": "x" * 201}):
        assert api.post("logout", body).status_code == 422
    assert api.repo.ended == []
    api.repo.error = DatabaseUnavailableError("secret detail")
    res = api.post("logout", {"refresh_token": real})
    assert res.status_code == 503 and "secret detail" not in res.text


def test_made_up_refresh_tokens_never_reach_the_session(api: Harness) -> None:
    api.post("signup", SIGNUP)
    body = api.post("login", LOGIN).json()
    sid = jwt.decode(body["access_token"], KEY, algorithms=["HS256"])["sid"]
    real = body["refresh_token"]
    for forged in (f"{sid}.x", f"{sid}.x.y", f"{sid}..", real[:-2], real.replace(".", ".a", 1), "garbage", "é.é.é",
                   RefreshTokenCodec("another-key").generate(UUID(sid))):
        res = api.post("refresh", {"refresh_token": forged})
        assert res.status_code == 401 and error_code(res) == "INVALID_REFRESH_TOKEN", forged
    assert api.repo.rotations == 0
    assert api.post("refresh", {"refresh_token": real}).status_code == 200


@pytest.mark.parametrize(("error", "status", "code"), [
    (DatabaseUnavailableError("secret detail"), 503, "SERVICE_UNAVAILABLE"),
    (RuntimeError("secret detail"), 500, "INTERNAL_ERROR"),
])
def test_unexpected_failures_are_clean_json(api: Harness, error: Exception, status: int, code: str) -> None:
    api.repo.error = error
    res = api.post("signup", SIGNUP)
    assert res.status_code == status and error_code(res) == code and "secret detail" not in res.text


def test_unknown_path_and_wrong_method_use_the_same_error_shape(api: Harness) -> None:
    assert error_code(api.post("nope", {})) == "NOT_FOUND"
    res = api._client.get("/api/v1/admin/auth/login")  # noqa: SLF001
    assert res.status_code == 405 and error_code(res) == "METHOD_NOT_ALLOWED"


def test_password_hash_depends_on_the_secret_key_and_the_whole_password() -> None:
    hasher = PasswordHasher("a" * 32, rounds=4)
    long_password = "x" * 100
    stored = hasher.hash(long_password)
    assert hasher.verify(long_password, stored)
    assert not hasher.verify(long_password[:-1] + "y", stored)  # plain bcrypt ignores or refuses bytes after 72
    assert not PasswordHasher("b" * 32, rounds=4).verify(long_password, stored)
    assert not hasher.verify(long_password, None)
