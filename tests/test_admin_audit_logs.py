"""The audit log without a database: JSON shape, 15 per page, filters, paging, unreadable values and every error."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.security import AccessTokenIssuer
from app.database import DatabaseBusyError, DatabaseUnavailableError
from app.main import FairScanApplication
from app.services import AuditLogService, PageCursor
from auth_factory import AdminAuthFactory

KEY = "unit-test-jwt-secret-key-0123456789"
NOW = datetime(2026, 12, 23, 10, 0, tzinfo=UTC)
URL = "/api/v1/admin/audit-logs"
FIELDS = {"audit_id", "created_at", "action", "actor", "brand", "entity", "old_values", "new_values",
          "ip_address", "request_id"}


class FakeAuditLogRepository:
    """20 entries in the SQL's row shape: values arrive as text, as the query sends them."""

    def __init__(self) -> None:
        self.allowed = True  # what the database says about the admin now
        self.calls: list[dict[str, Any]] = []
        self.admin_id, self.brand_id = uuid4(), uuid4()
        self.rows = [self._row(i) for i in range(20)]

    def _row(self, i: int) -> dict[str, Any]:
        job = i % 2 == 0
        return {"audit_id": 100 - i, "created_at": NOW - timedelta(hours=i),
                "action": "code_job.create" if job else "admin.login",
                "actor_type": "PLATFORM_ADMIN", "actor_id": self.admin_id,
                "actor_name": "Kushal Behl", "actor_email": "kushal@fairscans.com",
                "brand_id": self.brand_id if job else None, "brand_code": "MRTEA" if job else None,
                "brand_name": "Mr Tea" if job else None,
                "entity_type": "code_generation_jobs" if job else "user_sessions", "entity_id": str(uuid4()),
                "old_values": None,
                "new_values": json.dumps({"quantity": 100, "job_reference": f"JOB-{i}"}) if job else None,
                "ip_address": "203.0.113.7", "request_id": f"req-{i}"}

    def list_logs(self, **p: Any) -> list[dict[str, Any]]:
        self.calls.append(p)
        if not self.allowed:
            return [{"allowed": False, "audit_id": None}]
        rows = sorted(self.rows, key=lambda r: (r["created_at"], r["audit_id"]), reverse=True)  # as the SQL
        rows = [r for r in rows if p["action"] in (None, r["action"]) and p["brand_id"] in (None, r["brand_id"])]
        if p["before_created_at"] is not None:
            rows = [r for r in rows if (r["created_at"], r["audit_id"]) < (p["before_created_at"], p["before_audit_id"])]
        rows = [{"allowed": True} | r for r in rows[: p["row_limit"]]]
        return rows or [{"allowed": True, "audit_id": None}]


class FailingAuditLogRepository:
    def __init__(self, error: Exception) -> None:
        self.error = error

    def list_logs(self, **p: Any) -> list[dict[str, Any]]:
        raise self.error


class Harness:
    def __init__(self) -> None:
        self.tokens = AccessTokenIssuer(KEY, lifetime_seconds=900)
        self.admin_auth = AdminAuthFactory().build(KEY, tokens=self.tokens)
        self.repo = FakeAuditLogRepository()
        self.audit_logs = AuditLogService(self.repo, PageCursor(), timezone="Asia/Kolkata")  # type: ignore[arg-type]
        app = FairScanApplication().build()
        app.state.services = self
        self.client = TestClient(app, raise_server_exceptions=False)

    def get(self, as_role: str | None = "SUPER_ADMIN", **params: Any):  # noqa: ANN201
        headers = {}
        if as_role is not None:
            token = self.tokens.issue(user_id=uuid4(), user_type="platform_admin", session_id=uuid4(), role=as_role)
            headers = {"Authorization": f"Bearer {token}"}
        return self.client.get(URL, params=params, headers=headers)


@pytest.fixture
def api() -> Harness:
    return Harness()


def refused(res: Any, status: int, code: str) -> dict[str, Any]:
    assert (res.status_code, res.json()["error"]["code"]) == (status, code), res.text
    return res.json()["error"]


def test_lists_15_entries_newest_first(api: Harness) -> None:
    res = api.get()
    assert res.status_code == 200, res.text
    assert res.headers["cache-control"] == "no-store"
    body = res.json()
    assert set(body) == {"items", "next_cursor"} and body["next_cursor"]
    assert [e["audit_id"] for e in body["items"]] == list(range(100, 85, -1))
    assert all(set(e) == FIELDS for e in body["items"])
    assert api.repo.calls[-1]["row_limit"] == 16
    job, login = body["items"][0], body["items"][1]
    assert job["action"] == "code_job.create" and job["created_at"] == "2026-12-23T10:00:00Z"
    assert job["actor"] == {"type": "PLATFORM_ADMIN", "id": str(api.repo.admin_id), "name": "Kushal Behl",
                            "email": "kushal@fairscans.com"}
    assert job["brand"] == {"brand_id": str(api.repo.brand_id), "brand_code": "MRTEA", "name": "Mr Tea"}
    assert job["entity"]["type"] == "code_generation_jobs"
    assert job["new_values"] == {"quantity": 100, "job_reference": "JOB-0"} and job["old_values"] is None
    assert (job["ip_address"], job["request_id"]) == ("203.0.113.7", "req-0")
    assert login["brand"] is None and login["new_values"] is None  # a login belongs to no company


def test_paging_walks_every_entry_once(api: Harness) -> None:
    seen, cursor = [], None
    for _ in range(5):
        body = api.get(**({"cursor": cursor} if cursor else {})).json()
        seen += [e["audit_id"] for e in body["items"]]
        cursor = body["next_cursor"]
        if cursor is None:
            break
    assert seen == list(range(100, 80, -1))
    for row in api.repo.rows:  # written in one statement: the same moment, the number decides
        row["created_at"] = NOW
    first = api.get(limit=7).json()
    rest = api.get(limit=100, cursor=first["next_cursor"]).json()
    assert len({e["audit_id"] for e in first["items"] + rest["items"]}) == 20 and rest["next_cursor"] is None


def test_filters_reach_the_query(api: Harness) -> None:
    actor, brand = uuid4(), uuid4()
    api.get(action=" Code_Job.Create ", actor_type="PLATFORM_ADMIN", actor_id=str(actor), brand_id=str(brand),
            entity_type="Code_Generation_Jobs", entity_id=" 42 ", from_date="2026-12-01", to_date="2026-12-23")
    call = api.repo.calls[-1]
    assert (call["action"], call["actor_type"], call["actor_id"], call["brand_id"]) == (
        "code_job.create", "PLATFORM_ADMIN", actor, brand)
    assert (call["entity_type"], call["entity_id"]) == ("code_generation_jobs", "42")
    # days in India time: 1 Dec 00:00 IST to the end of 23 Dec IST
    assert call["created_from"] == datetime(2026, 11, 30, 18, 30, tzinfo=UTC)
    assert call["created_before"] == datetime(2026, 12, 23, 18, 30, tzinfo=UTC)
    api.get(action="", actor_type="", actor_id="", brand_id="", entity_type="", entity_id="", from_date="", to_date="")
    call = api.repo.calls[-1]  # "All" options sent empty
    assert all(call[k] is None for k in ("action", "actor_type", "actor_id", "brand_id", "entity_type", "entity_id",
                                         "created_from", "created_before"))


def test_a_filter_that_matches_nothing_is_an_empty_list(api: Harness) -> None:
    res = api.get(action="admin.locked")
    assert res.status_code == 200 and res.json() == {"items": [], "next_cursor": None}


@pytest.mark.parametrize("stored", [
    '{"n": 1e400}',                          # reads as infinity: not JSON any more
    '{"n": 1' + "0" * 5000 + "}",            # an integer too long for Python to read
    '{"a":' * 3000 + "1" + "}" * 3000,       # nested deeper than a parser allows
    '{"a":' * 21 + "1" + "}" * 21,           # readable, but deeper than the response may be written
    '{"a":' * 60 + "[" * 60 + "1" + "]" * 60 + "}" * 60,
    "[1, 2]", '"text"', "null", "not json", "",
])
def test_a_value_that_cannot_be_sent_is_null_not_an_error(api: Harness, stored: str) -> None:
    api.repo.rows[0]["old_values"] = stored
    api.repo.rows[0]["new_values"] = '{"ok": true, "nested": {"list": [1, 2.5, null, "x"]}}'
    res = api.get(limit=1)
    assert res.status_code == 200, res.text
    entry = res.json()["items"][0]
    assert entry["old_values"] is None
    assert entry["new_values"] == {"ok": True, "nested": {"list": [1, 2.5, None, "x"]}}


def test_20_levels_of_values_still_show(api: Harness) -> None:
    stored = '{"a":' * 19 + "[1]" + "}" * 19  # 19 objects and one list: 20 levels
    api.repo.rows[0]["new_values"] = stored
    res = api.get(limit=1)
    assert res.status_code == 200 and res.json()["items"][0]["new_values"] == json.loads(stored)


def test_a_system_action_has_no_actor_or_company(api: Harness) -> None:
    api.repo.rows[0] |= {"actor_type": "SYSTEM", "actor_id": None, "actor_name": None, "actor_email": None,
                         "brand_id": None, "brand_code": None, "brand_name": None, "entity_id": None,
                         "ip_address": None, "request_id": None,
                         "old_values": '{"role": "VIEWER"}', "new_values": '{"role": "SUPER_ADMIN"}'}
    entry = api.get(limit=1).json()["items"][0]
    assert entry["actor"] == {"type": "SYSTEM", "id": None, "name": None, "email": None}
    assert entry["brand"] is None and entry["entity"]["id"] is None
    assert (entry["old_values"], entry["new_values"]) == ({"role": "VIEWER"}, {"role": "SUPER_ADMIN"})


@pytest.mark.parametrize(("params", "field"), [
    ({"action": "code_job."}, "action"), ({"action": "code job"}, "action"), ({"action": "x;drop"}, "action"),
    ({"action": "a" * 101}, "action"), ({"action": "\x00"}, "action"),
    ({"entity_type": "code.jobs"}, "entity_type"), ({"entity_type": "a" * 51}, "entity_type"),
    ({"entity_id": "a\x00b"}, "entity_id"), ({"entity_id": "x" * 101}, "entity_id"),
    ({"actor_type": "ADMIN"}, "actor_type"), ({"actor_type": "system"}, "actor_type"),
    ({"actor_id": "1"}, "actor_id"), ({"brand_id": "not-a-uuid"}, "brand_id"),
    ({"from_date": "2026-02-30"}, "from_date"), ({"from_date": "1999-12-31"}, "from_date"),
    ({"to_date": "23-12-2026"}, "to_date"), ({"from_date": "2026-12-20", "to_date": "2026-12-19"}, "to_date"),
    ({"limit": 0}, "limit"), ({"limit": 101}, "limit"), ({"limit": "all"}, "limit"),
    ({"cursor": "c" * 4097}, "cursor"), ({"page": 2}, "page"),
])
def test_wrong_filters_name_the_field(api: Harness, params: dict[str, Any], field: str) -> None:
    error = refused(api.get(**params), 422, "VALIDATION_ERROR")
    assert [f["field"] for f in error["fields"]] == [field]
    assert not api.repo.calls


@pytest.mark.parametrize("values", [
    ["2026-12-23T10:00:00+00:00"], ["2026-12-23T10:00:00", "5"], ["tomorrow", "5"],
    ["2026-12-23T10:00:00+00:00", "0"], ["2026-12-23T10:00:00+00:00", "-1"], ["2026-12-23T10:00:00+00:00", "5.0"],
    ["2026-12-23T10:00:00+00:00", str(2**63)], ["2026-12-23T10:00:00+00:00", "1" * 20],
    ["2026-12-23T10:00:00+00:00", "\uff15"],  # a full-width 5: a digit to Python, not to Postgres
])
def test_a_changed_page_link_is_refused(api: Harness, values: list[str]) -> None:
    refused(api.get(cursor=PageCursor().encode(*values)), 422, "INVALID_CURSOR")
    refused(api.get(cursor="abc"), 422, "INVALID_CURSOR")
    assert not api.repo.calls


def test_the_largest_entry_number_still_works(api: Harness) -> None:
    assert api.get(cursor=PageCursor().encode("2026-12-23T10:00:00+00:00", str(2**63 - 1))).status_code == 200
    assert api.repo.calls[-1]["before_audit_id"] == 2**63 - 1


def test_a_super_admin_may_read_it(api: Harness) -> None:
    assert api.get(as_role="SUPER_ADMIN").status_code == 200
    call = api.repo.calls[-1]
    assert tuple(call["allowed_roles"]) == ("SUPER_ADMIN",) and call["admin_id"]


@pytest.mark.parametrize("role", ["OPERATIONS", "SUPPORT", "VIEWER", "ADMIN", "", "super_admin"])
def test_other_roles_may_not(api: Harness, role: str) -> None:
    error = refused(api.get(as_role=role), 403, "ROLE_NOT_ALLOWED")
    assert "Only super admins" in error["message"]
    assert not api.repo.calls  # answered from the token, nothing read


def test_the_database_has_the_last_word_on_the_role(api: Harness) -> None:
    api.repo.allowed = False  # demoted, disabled or removed after the token was issued
    refused(api.get(), 403, "ROLE_NOT_ALLOWED")
    refused(api.get(action="admin.login"), 403, "ROLE_NOT_ALLOWED")


def test_login_is_required(api: Harness) -> None:
    for headers in ({}, {"Authorization": "Bearer not-a-token"}):
        refused(api.client.get(URL, headers=headers), 401, "INVALID_ACCESS_TOKEN")


@pytest.mark.parametrize(("error", "code"), [(DatabaseBusyError("pool"), "SERVICE_BUSY"),
                                             (DatabaseUnavailableError("down"), "SERVICE_UNAVAILABLE")])
def test_database_trouble_is_a_503_to_retry(api: Harness, error: Exception, code: str) -> None:
    api.audit_logs._logs = FailingAuditLogRepository(error)  # type: ignore[assignment]
    res = api.get()
    refused(res, 503, code)
    assert int(res.headers["retry-after"]) > 0


def test_15_per_page_by_default() -> None:
    schema = FairScanApplication().build().openapi()["paths"][URL]["get"]["parameters"]
    [limit] = [p for p in schema if p["name"] == "limit"]
    assert (limit["schema"]["default"], limit["schema"]["maximum"]) == (15, 100)
