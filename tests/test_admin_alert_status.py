"""PATCH /admin/alerts/{alert_id} without a database: the status change, who may do it and every error."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.security import AccessTokenIssuer
from app.database import DatabaseBusyError, DatabaseUnavailableError
from app.main import FairScanApplication
from app.services import AlertService, PageCursor
from auth_factory import AdminAuthFactory

KEY = "unit-test-jwt-secret-key-0123456789"
CREATED = datetime(2026, 12, 18, 10, 0, tzinfo=UTC)
FIELDS = {"alert_id", "alert_type", "severity", "status", "title", "details", "brand_id", "code_id", "scan_id",
          "created_at", "updated_at"}


class FakeAlertRepository:
    """One alert; changes it like fn_change_alert_status does (nothing written when the status is the same)."""

    def __init__(self) -> None:
        self.allowed = True  # what the database says about the admin now
        self.collecting: UUID | None = None  # another open alert of the same source, collecting its scans
        self.calls: list[dict[str, Any]] = []
        self.audit: list[tuple[str, str]] = []
        self.alert = {"alert_id": uuid4(), "alert_type": "DUPLICATE_SCAN", "severity": "HIGH", "status": "OPEN",
                      "title": "Code MRTEA-0000000042 scanned again (scan #4)", "details": {"scan_count": 3},
                      "brand_id": uuid4(), "code_id": uuid4(), "scan_id": 1298, "created_at": CREATED,
                      "updated_at": CREATED}

    def change_status(self, **p: Any) -> dict[str, Any]:
        self.calls.append(p)
        if not self.allowed:
            return {"result": "NOT_ALLOWED", "alert_id": None}
        if p["alert_id"] != self.alert["alert_id"]:
            return {"result": "NOT_FOUND", "alert_id": None}
        if self.alert["status"] == p["status"]:
            return {"result": "UNCHANGED", "open_alert_id": None} | self.alert
        if p["status"] == "OPEN" and self.collecting:
            return {"result": "OPEN_ALERT_EXISTS", "open_alert_id": self.collecting} | self.alert
        self.audit.append((self.alert["status"], p["status"]))
        self.alert |= {"status": p["status"], "updated_at": datetime(2026, 12, 23, 18, 0, tzinfo=UTC)}
        return {"result": "CHANGED", "open_alert_id": None, "internal": "never sent"} | self.alert


class FailingAlertRepository:
    def __init__(self, error: Exception) -> None:
        self.error = error

    def change_status(self, **p: Any) -> dict[str, Any]:
        raise self.error


class Harness:
    def __init__(self) -> None:
        self.tokens = AccessTokenIssuer(KEY, lifetime_seconds=900)
        self.admin_auth = AdminAuthFactory().build(KEY, tokens=self.tokens)
        self.repo = FakeAlertRepository()
        self.alerts = AlertService(self.repo, PageCursor())  # type: ignore[arg-type]
        app = FairScanApplication().build()
        app.state.services = self
        self.client = TestClient(app, raise_server_exceptions=False)

    def patch(self, body: Any, alert_id: Any = None, as_role: str | None = "SUPPORT", **kw: Any):  # noqa: ANN201
        headers = kw.pop("headers", {})
        if as_role is not None:
            token = self.tokens.issue(user_id=uuid4(), user_type="platform_admin", session_id=uuid4(), role=as_role)
            headers |= {"Authorization": f"Bearer {token}"}
        url = f"/api/v1/admin/alerts/{alert_id or self.repo.alert['alert_id']}"
        if isinstance(body, (bytes, str)):
            return self.client.patch(url, content=body, headers=headers | {"Content-Type": "application/json"})
        return self.client.patch(url, json=body, headers=headers)


@pytest.fixture
def api() -> Harness:
    return Harness()


def refused(res: Any, status: int, code: str) -> dict[str, Any]:
    assert (res.status_code, res.json()["error"]["code"]) == (status, code), res.text
    return res.json()["error"]


def test_acknowledges_an_alert(api: Harness) -> None:
    res = api.patch({"status": "ACKNOWLEDGED"}, headers={"X-Request-ID": "req-42"})
    assert res.status_code == 200, res.text
    assert res.headers["cache-control"] == "no-store"
    body = res.json()
    assert set(body) == FIELDS  # the same shape as one item of the list
    assert (body["alert_id"], body["status"]) == (str(api.repo.alert["alert_id"]), "ACKNOWLEDGED")
    assert body["updated_at"] == "2026-12-23T18:00:00Z" and body["details"] == {"scan_count": 3}
    call = api.repo.calls[-1]
    assert (call["status"], call["request_id"], tuple(call["allowed_roles"])) == (
        "ACKNOWLEDGED", "req-42", ("SUPER_ADMIN", "OPERATIONS", "SUPPORT"))
    assert isinstance(call["alert_id"], UUID) and call["admin_id"]  # the IP is checked on the real database
    assert api.repo.audit == [("OPEN", "ACKNOWLEDGED")]


def test_any_status_may_follow_any_other(api: Harness) -> None:
    steps = ["RESOLVED", "OPEN", "ACKNOWLEDGED", "OPEN", "RESOLVED", "ACKNOWLEDGED", "RESOLVED"]
    for status in steps:
        assert api.patch({"status": status}).json()["status"] == status
    assert [new for _, new in api.repo.audit] == steps  # every change is audited, a reopen included


def test_the_same_status_again_changes_nothing(api: Harness) -> None:
    api.patch({"status": "RESOLVED"})
    res = api.patch({"status": "RESOLVED"})  # a double click, or two admins at once
    assert res.status_code == 200 and res.json()["status"] == "RESOLVED"
    assert api.repo.audit == [("OPEN", "RESOLVED")]


def test_reopening_while_another_alert_collects_the_scans_is_a_409(api: Harness) -> None:
    api.repo.alert["status"] = "RESOLVED"
    api.repo.collecting = uuid4()
    error = refused(api.patch({"status": "OPEN"}), 409, "OPEN_ALERT_EXISTS")
    assert str(api.repo.collecting) in error["message"] and "Handle that alert instead" in error["message"]
    assert api.repo.alert["status"] == "RESOLVED" and api.repo.audit == []
    assert api.patch({"status": "ACKNOWLEDGED"}).status_code == 200  # only reopening is refused


def test_an_answer_the_api_does_not_know_is_a_500_not_a_wrong_200(api: Harness) -> None:
    api.repo.change_status = lambda **p: {"result": "SOMETHING_NEW", "alert_id": None}  # type: ignore[method-assign]
    res = api.patch({"status": "RESOLVED"})
    assert res.status_code == 500 and res.json()["error"]["code"] == "INTERNAL_ERROR"


def test_an_older_dismissed_alert_can_be_handled(api: Harness) -> None:
    api.repo.alert["status"] = "DISMISSED"
    assert api.patch({"status": "OPEN"}).json()["status"] == "OPEN"


@pytest.mark.parametrize("body", [
    {"status": "DISMISSED"}, {"status": "CLOSED"}, {"status": "resolved"}, {"status": ""}, {"status": None},
    {"status": 1}, {"status": ["OPEN"]}, {}, {"status": "OPEN", "note": "x"}, {"Status": "OPEN"},
])
def test_a_wrong_status_names_the_field(api: Harness, body: dict[str, Any]) -> None:
    error = refused(api.patch(body), 422, "VALIDATION_ERROR")
    assert error["fields"] and not api.repo.calls


@pytest.mark.parametrize("raw", [b"", b"{", b"null", b"[]", b'"OPEN"', b"\xff\xfe"],
                         ids=["empty", "cut", "null", "list", "string", "not-utf8"])
def test_a_broken_body_is_a_422(api: Harness, raw: bytes) -> None:
    refused(api.patch(raw), 422, "VALIDATION_ERROR")
    assert not api.repo.calls


def test_a_body_too_deep_to_read_is_a_400(api: Harness) -> None:
    refused(api.patch(b"[" * 100_000), 400, "BAD_REQUEST")  # the same answer as on every endpoint
    assert not api.repo.calls


@pytest.mark.parametrize("alert_id", ["not-a-uuid", "123", "%00", "x" * 5000])
def test_an_alert_id_that_cannot_exist(api: Harness, alert_id: str) -> None:
    error = refused(api.patch({"status": "RESOLVED"}, alert_id=alert_id), 422, "VALIDATION_ERROR")
    assert [f["field"] for f in error["fields"]] == ["alert_id"]


def test_unknown_alert(api: Harness) -> None:
    error = refused(api.patch({"status": "RESOLVED"}, alert_id=uuid4()), 404, "ALERT_NOT_FOUND")
    assert error["message"] == "There is no alert with this id. Reload the list."


@pytest.mark.parametrize("role", ["SUPER_ADMIN", "OPERATIONS", "SUPPORT"])
def test_roles_that_handle_alerts(api: Harness, role: str) -> None:
    assert api.patch({"status": "RESOLVED"}, as_role=role).status_code == 200


@pytest.mark.parametrize("role", ["VIEWER", "ADMIN", "", "support"])
def test_a_viewer_may_not_change_alerts(api: Harness, role: str) -> None:
    error = refused(api.patch({"status": "RESOLVED"}, as_role=role), 403, "ROLE_NOT_ALLOWED")
    assert error["message"] == "Your account may not change alerts. Ask a super admin."
    assert not api.repo.calls  # answered from the token, nothing read
    refused(api.patch({"status": "RESOLVED"}, alert_id=uuid4(), as_role=role), 403, "ROLE_NOT_ALLOWED")


def test_the_database_has_the_last_word_on_the_role(api: Harness) -> None:
    api.repo.allowed = False  # demoted, disabled or removed after the token was issued
    refused(api.patch({"status": "RESOLVED"}, as_role="SUPER_ADMIN"), 403, "ROLE_NOT_ALLOWED")
    refused(api.patch({"status": "RESOLVED"}, alert_id=uuid4(), as_role="SUPER_ADMIN"), 403, "ROLE_NOT_ALLOWED")
    assert api.repo.alert["status"] == "OPEN"


def test_login_is_required(api: Harness) -> None:
    for headers in ({}, {"Authorization": "Bearer not-a-token"}):
        res = api.patch({"status": "RESOLVED"}, as_role=None, headers=headers)
        refused(res, 401, "INVALID_ACCESS_TOKEN")
    assert not api.repo.calls


@pytest.mark.parametrize(("error", "code"), [(DatabaseBusyError("pool"), "SERVICE_BUSY"),
                                             (DatabaseUnavailableError("down"), "SERVICE_UNAVAILABLE")])
def test_database_trouble_is_a_503_to_retry(api: Harness, error: Exception, code: str) -> None:
    api.alerts._alerts = FailingAlertRepository(error)  # type: ignore[assignment]
    res = api.patch({"status": "RESOLVED"})
    refused(res, 503, code)
    assert int(res.headers["retry-after"]) > 0


def test_other_methods_are_not_allowed(api: Harness) -> None:
    url = f"/api/v1/admin/alerts/{api.repo.alert['alert_id']}"
    assert api.client.delete(url).status_code == 405
    assert api.client.put(url, json={"status": "OPEN"}).status_code == 405
