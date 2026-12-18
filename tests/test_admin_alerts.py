"""GET /admin/alerts without a database: the access token check, filters and paging."""

import base64
import time
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import jwt
import pytest
from fastapi.testclient import TestClient

from app.core.security import AccessTokenIssuer, PasswordHasher, RefreshTokenCodec
from app.main import FairScanApplication
from app.services import AdminAuthService, AlertService, PageCursor

KEY = "unit-test-jwt-secret-key-0123456789"
URL = "/api/v1/admin/alerts"


class FakeAlertRepository:
    """Holds alerts newest first and pages them like the SQL does."""

    def __init__(self, count: int) -> None:
        start = datetime(2026, 12, 18, 10, 0, tzinfo=UTC)
        self.rows = [
            {"alert_id": uuid4(), "alert_type": "INVALID_CODE_SCAN" if i % 2 else "DUPLICATE_SCAN",
             "severity": "LOW", "status": "OPEN", "title": f"alert {i}", "details": {"scan_count": i},
             "brand_id": None, "code_id": None, "scan_id": i, "created_at": start - timedelta(minutes=i),
             "updated_at": start}
            for i in range(count)
        ]
        self.calls: list[dict[str, Any]] = []

    def list_alerts(self, **p: Any) -> list[dict[str, Any]]:
        self.calls.append(p)
        rows = [r for r in self.rows if p["alert_type"] in (None, r["alert_type"])]
        if p["before_created_at"] is not None:
            rows = [r for r in rows if (r["created_at"], r["alert_id"]) < (p["before_created_at"], p["before_alert_id"])]
        return rows[: p["row_limit"]]


class Harness:
    def __init__(self, alert_count: int = 5) -> None:
        self.tokens = AccessTokenIssuer(KEY, lifetime_seconds=900)
        self.admin_auth = AdminAuthService(
            None, PasswordHasher("unit-test-password-secret-0123456789", rounds=4),  # type: ignore[arg-type]
            self.tokens, RefreshTokenCodec(KEY), email_domain="fairscans.com", signup_enabled=True)
        self.repo = FakeAlertRepository(alert_count)
        self.alerts = AlertService(self.repo, PageCursor())  # type: ignore[arg-type]
        app = FairScanApplication().build()
        app.state.services = self
        self.client = TestClient(app, raise_server_exceptions=False)

    def token(self, **change: Any) -> str:
        return self.tokens.issue(user_id=uuid4(), user_type=change.get("typ", "platform_admin"),
                                 session_id=uuid4(), role="VIEWER")

    def get(self, token: str | None, **params: Any):  # noqa: ANN201
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        return self.client.get(URL, params=params, headers=headers)


@pytest.fixture
def api() -> Harness:
    return Harness()


def test_lists_alerts_newest_first_for_a_signed_in_admin(api: Harness) -> None:
    res = api.get(api.token())
    assert res.status_code == 200, res.text
    body = res.json()
    assert [a["title"] for a in body["items"]] == [f"alert {i}" for i in range(5)]
    assert body["next_cursor"] is None
    assert body["items"][1]["alert_type"] == "INVALID_CODE_SCAN" and body["items"][1]["brand_id"] is None
    assert res.headers["Cache-Control"] == "no-store"


def test_pages_follow_the_cursor_without_gaps_or_repeats() -> None:
    api = Harness(alert_count=7)
    token = api.token()
    seen, cursor = [], None
    for _ in range(4):
        body = api.get(token, limit=3, **({"cursor": cursor} if cursor else {})).json()
        seen += [a["title"] for a in body["items"]]
        cursor = body["next_cursor"]
        if cursor is None:
            break
    assert seen == [f"alert {i}" for i in range(7)]
    assert [c["row_limit"] for c in api.repo.calls] == [4, 4, 4]


def test_filters_reach_the_query(api: Harness) -> None:
    body = api.get(api.token(), alert_type="INVALID_CODE_SCAN", status="OPEN", severity="LOW").json()
    assert {a["alert_type"] for a in body["items"]} == {"INVALID_CODE_SCAN"}
    assert api.repo.calls[0] == {
        "status": "OPEN", "alert_type": "INVALID_CODE_SCAN", "severity": "LOW",
        "before_created_at": None, "before_alert_id": None, "row_limit": 51}


@pytest.mark.parametrize("params", [{"status": "CLOSED"}, {"alert_type": "MADE_UP"}, {"limit": 0}, {"limit": 101}])
def test_wrong_filters_are_422(api: Harness, params: dict[str, Any]) -> None:
    res = api.get(api.token(), **params)
    assert res.status_code == 422 and res.json()["error"]["code"] == "VALIDATION_ERROR"


DEEP_CURSOR = base64.urlsafe_b64encode(b"[" * 3072).decode().rstrip("=")  # 4096 characters of nesting


@pytest.mark.parametrize("cursor", [
    "not-base64!!", "aGVsbG8", "MjAyNi0xMi0xOFQxMDowMDowMHxub3QtYS11dWlk",
    base64.urlsafe_b64encode(b"[" * 150).decode(),  # nested JSON that fits the 200-character limit
    base64.urlsafe_b64encode(f"2026-12-18T10:00:00|{uuid4()}".encode()).decode(),  # old format without a time zone
], ids=lambda cursor: f"{len(cursor)}-chars")
def test_made_up_cursor_is_422(api: Harness, cursor: str) -> None:
    res = api.get(api.token(), cursor=cursor)
    assert res.status_code == 422 and res.json()["error"]["code"] == "INVALID_CURSOR"
    assert api.repo.calls == []


def test_an_overlong_cursor_is_422(api: Harness) -> None:
    assert api.get(api.token(), cursor=DEEP_CURSOR).status_code == 422


def test_page_links_from_before_the_deploy_still_work(api: Harness) -> None:
    newest_first = sorted(api.repo.rows, key=lambda r: (r["created_at"], r["alert_id"]), reverse=True)
    last = newest_first[1]
    old = base64.urlsafe_b64encode(f"{last['created_at'].isoformat()}|{last['alert_id']}".encode()).decode().rstrip("=")
    body = api.get(api.token(), cursor=old).json()
    assert [item["alert_id"] for item in body["items"]] == [str(r["alert_id"]) for r in newest_first[2:]]


def test_refuses_requests_without_a_valid_admin_token(api: Harness) -> None:
    now = int(time.time())
    expired = jwt.encode({"sub": str(uuid4()), "typ": "platform_admin", "sid": str(uuid4()), "role": "VIEWER",
                          "iat": now - 1000, "exp": now - 100}, KEY, algorithm="HS256")
    other_key = AccessTokenIssuer("another-secret-key-0123456789abcdef", lifetime_seconds=900).issue(
        user_id=uuid4(), user_type="platform_admin", session_id=uuid4(), role="VIEWER")
    unsigned = jwt.encode({"sub": str(uuid4()), "typ": "platform_admin", "sid": str(uuid4()), "role": "VIEWER",
                           "iat": now, "exp": now + 900}, None, algorithm="none")
    bad_sub = jwt.encode({"sub": "not-a-uuid", "typ": "platform_admin", "sid": str(uuid4()), "role": "VIEWER",
                          "iat": now, "exp": now + 900}, KEY, algorithm="HS256")
    for token in (None, "garbage", expired, other_key, unsigned, bad_sub, api.token(typ="customer_user")):
        res = api.get(token)
        assert res.status_code == 401, token
        assert res.json()["error"]["code"] == "INVALID_ACCESS_TOKEN"
    basic = api.client.get(URL, headers={"Authorization": "Basic dXNlcjpwYXNz"})
    assert basic.status_code == 401
    assert api.repo.calls == []  # nothing is read for a refused request


def test_refresh_token_is_not_an_access_token(api: Harness) -> None:
    refresh = RefreshTokenCodec(KEY).generate(uuid4())
    assert api.get(refresh).status_code == 401
