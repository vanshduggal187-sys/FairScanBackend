"""A brand's customer users without a database: JSON shape, 15 per page, filters, search, paging and every error."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.security import AccessTokenIssuer
from app.database import DatabaseBusyError, DatabaseUnavailableError
from app.main import FairScanApplication
from app.services import CustomerUserService, PageCursor
from app.services.search_pattern import SearchPattern
from auth_factory import AdminAuthFactory

KEY = "unit-test-jwt-secret-key-0123456789"
NOW = datetime(2026, 12, 23, 10, 0, tzinfo=UTC)
FIELDS = {"customer_user_id", "brand_id", "full_name", "email", "phone", "designation", "role", "status",
          "last_login_at", "created_at", "locked_until"}


class FakeCustomerUserRepository:
    """One brand with 20 users, one brand with none; answers in the SQL's row shape."""

    def __init__(self) -> None:
        self.brand_id, self.empty_brand_id = uuid4(), uuid4()
        self.allowed = True  # what the database says about the admin now
        self.calls: list[dict[str, Any]] = []
        roles = ["CUSTOMER_ADMIN", "CUSTOMER_MANAGER", "CUSTOMER_VIEWER"]
        statuses = ["ACTIVE", "INVITED", "DISABLED"]
        self.users = [self._row(i, roles[i % 3], statuses[i % 3]) for i in range(20)]

    def _row(self, i: int, role: str, status: str) -> dict[str, Any]:
        return {"customer_user_id": uuid4(), "brand_id": self.brand_id, "full_name": f"User {i}",
                "email": f"user{i}@brand.in", "phone": "+919876543210" if i % 2 else None,
                "designation": "QA Manager" if i == 0 else None, "role": role, "status": status,
                "last_login_at": NOW - timedelta(hours=i) if status == "ACTIVE" else None,
                "created_at": NOW - timedelta(days=i), "locked_until": None,
                "password_hash": "must never reach the JSON", "failed_login_count": 3}

    def list_users(self, **p: Any) -> list[dict[str, Any]]:
        self.calls.append(p)
        if not self.allowed:
            return [{"allowed": False, "found_brand_id": None, "customer_user_id": None}]
        if p["brand_id"] not in (self.brand_id, self.empty_brand_id):
            return [{"allowed": True, "found_brand_id": None, "customer_user_id": None}]
        ordered = sorted(self.users, key=lambda u: (u["created_at"], u["customer_user_id"]), reverse=True)  # as the SQL
        rows = [u for u in ordered if u["brand_id"] == p["brand_id"]
                and p["status"] in (None, u["status"]) and p["role"] in (None, u["role"])]
        if p["before_created_at"] is not None:
            rows = [u for u in rows if (u["created_at"], u["customer_user_id"]) < (p["before_created_at"], p["before_user_id"])]
        rows = [{"allowed": True, "found_brand_id": p["brand_id"]} | u for u in rows[: p["row_limit"]]]
        return rows or [{"allowed": True, "found_brand_id": p["brand_id"], "customer_user_id": None}]


class FailingCustomerUserRepository:
    def __init__(self, error: Exception) -> None:
        self.error = error

    def list_users(self, **p: Any) -> list[dict[str, Any]]:
        raise self.error


class Harness:
    def __init__(self) -> None:
        self.tokens = AccessTokenIssuer(KEY, lifetime_seconds=900)
        self.admin_auth = AdminAuthFactory().build(KEY, tokens=self.tokens)
        self.repo = FakeCustomerUserRepository()
        self.customer_users = CustomerUserService(self.repo, PageCursor())  # type: ignore[arg-type]
        app = FairScanApplication().build()
        app.state.services = self
        self.client = TestClient(app, raise_server_exceptions=False)

    def url(self, brand_id: Any = None) -> str:
        return f"/api/v1/admin/companies/{brand_id or self.repo.brand_id}/users"

    def get(self, url: str | None = None, as_role: str | None = "SUPPORT", **params: Any):  # noqa: ANN201
        """as_role: the signed-in admin's role (role= is the filter)."""
        headers = {}
        if as_role is not None:
            token = self.tokens.issue(user_id=uuid4(), user_type="platform_admin", session_id=uuid4(), role=as_role)
            headers = {"Authorization": f"Bearer {token}"}
        return self.client.get(url or self.url(), params=params, headers=headers)


@pytest.fixture
def api() -> Harness:
    return Harness()


def refused(res: Any, status: int, code: str) -> dict[str, Any]:
    assert (res.status_code, res.json()["error"]["code"]) == (status, code), res.text
    return res.json()["error"]


def test_lists_15_users_newest_first(api: Harness) -> None:
    res = api.get()
    assert res.status_code == 200, res.text
    assert res.headers["cache-control"] == "no-store"
    body = res.json()
    assert set(body) == {"items", "next_cursor"} and body["next_cursor"]
    assert [u["full_name"] for u in body["items"]] == [f"User {i}" for i in range(15)]
    assert all(set(u) == FIELDS for u in body["items"])
    assert api.repo.calls[-1]["row_limit"] == 16
    first = body["items"][0]
    assert (first["role"], first["status"], first["designation"]) == ("CUSTOMER_ADMIN", "ACTIVE", "QA Manager")
    assert first["last_login_at"] == "2026-12-23T10:00:00Z" and first["locked_until"] is None
    assert "must never reach" not in res.text and "failed_login_count" not in res.text


def test_paging_walks_every_user_once(api: Harness) -> None:
    seen, cursor = [], None
    for _ in range(5):
        body = api.get(**({"cursor": cursor} if cursor else {})).json()
        seen += [u["full_name"] for u in body["items"]]
        cursor = body["next_cursor"]
        if cursor is None:
            break
    assert seen == [f"User {i}" for i in range(20)]
    for user in api.repo.users:  # invited in one go: the same moment, the id decides
        user["created_at"] = NOW
    first = api.get(limit=7).json()
    rest = api.get(limit=100, cursor=first["next_cursor"]).json()
    assert len({u["customer_user_id"] for u in first["items"] + rest["items"]}) == 20


def test_filters_and_search_reach_the_query(api: Harness) -> None:
    body = api.get(status="INVITED", role="CUSTOMER_MANAGER").json()
    assert body["items"] and all((u["status"], u["role"]) == ("INVITED", "CUSTOMER_MANAGER") for u in body["items"])
    api.get(q="  50%_off\\ ")
    assert api.repo.calls[-1]["pattern"] == "%50\\%\\_off\\\\%"  # typed characters, not wildcards
    api.get(q="", status="", role="")  # "All" options sent empty
    assert (api.repo.calls[-1]["pattern"], api.repo.calls[-1]["status"], api.repo.calls[-1]["role"]) == (None, None, None)


def test_brand_without_users_is_an_empty_list(api: Harness) -> None:
    res = api.get(api.url(api.repo.empty_brand_id))
    assert res.status_code == 200 and res.json() == {"items": [], "next_cursor": None}


def test_unknown_company(api: Harness) -> None:
    error = refused(api.get(api.url(uuid4())), 404, "BRAND_NOT_FOUND")
    assert error["message"] == "This company does not exist or was removed."


@pytest.mark.parametrize(("params", "field"), [
    ({"status": "LOCKED"}, "status"), ({"role": "ADMIN"}, "role"), ({"role": "customer_admin"}, "role"),
    ({"q": "x" * 101}, "q"), ({"q": "a\x00b"}, "q"), ({"limit": 0}, "limit"), ({"limit": 101}, "limit"),
    ({"limit": "all"}, "limit"), ({"cursor": "c" * 4097}, "cursor"), ({"page": 2}, "page"),
])
def test_wrong_filters_name_the_field(api: Harness, params: dict[str, Any], field: str) -> None:
    error = refused(api.get(**params), 422, "VALIDATION_ERROR")
    assert [f["field"] for f in error["fields"]] == [field]
    assert not api.repo.calls


@pytest.mark.parametrize("brand_id", ["not-a-uuid", "123", "%00", "x" * 5000])
def test_a_company_id_that_cannot_exist(api: Harness, brand_id: str) -> None:
    error = refused(api.get(api.url(brand_id)), 422, "VALIDATION_ERROR")
    assert [f["field"] for f in error["fields"]] == ["brand_id"]


@pytest.mark.parametrize("values", [["2026-12-23T10:00:00+00:00"], ["2026-12-23T10:00:00", str(uuid4())],
                                    ["tomorrow", str(uuid4())], ["2026-12-23T10:00:00+00:00", "not-a-uuid"]])
def test_a_changed_page_link_is_refused(api: Harness, values: list[str]) -> None:
    refused(api.get(cursor=PageCursor().encode(*values)), 422, "INVALID_CURSOR")
    refused(api.get(cursor="abc"), 422, "INVALID_CURSOR")


@pytest.mark.parametrize("role", ["SUPER_ADMIN", "OPERATIONS", "SUPPORT"])
def test_roles_that_support_customers_may_read_it(api: Harness, role: str) -> None:
    assert api.get(as_role=role).status_code == 200
    call = api.repo.calls[-1]
    assert tuple(call["allowed_roles"]) == ("SUPER_ADMIN", "OPERATIONS", "SUPPORT") and call["admin_id"]


@pytest.mark.parametrize("role", ["VIEWER", "ADMIN", "", "support"])
def test_a_viewer_may_not_see_contact_details(api: Harness, role: str) -> None:
    error = refused(api.get(as_role=role), 403, "ROLE_NOT_ALLOWED")
    assert "names, emails, phones" in error["message"]
    assert not api.repo.calls  # answered from the token, nothing read
    refused(api.get(api.url(uuid4()), as_role=role), 403, "ROLE_NOT_ALLOWED")  # not 404: no hint a company exists


def test_the_database_has_the_last_word_on_the_role(api: Harness) -> None:
    api.repo.allowed = False  # demoted, disabled or removed after the token was issued
    refused(api.get(as_role="SUPER_ADMIN"), 403, "ROLE_NOT_ALLOWED")
    refused(api.get(api.url(uuid4()), as_role="SUPER_ADMIN"), 403, "ROLE_NOT_ALLOWED")


def test_login_is_required(api: Harness) -> None:
    for headers in ({}, {"Authorization": "Bearer not-a-token"}):
        refused(api.client.get(api.url(), headers=headers), 401, "INVALID_ACCESS_TOKEN")


@pytest.mark.parametrize(("error", "code"), [(DatabaseBusyError("pool"), "SERVICE_BUSY"),
                                             (DatabaseUnavailableError("down"), "SERVICE_UNAVAILABLE")])
def test_database_trouble_is_a_503_to_retry(api: Harness, error: Exception, code: str) -> None:
    api.customer_users._users = FailingCustomerUserRepository(error)  # type: ignore[assignment]
    res = api.get()
    refused(res, 503, code)
    assert int(res.headers["retry-after"]) > 0


def test_search_pattern_escapes_wildcards() -> None:
    search = SearchPattern()
    assert search.contains(None) is None
    assert search.contains("tea") == "%tea%"
    assert search.contains("a\\%_b") == "%a\\\\\\%\\_b%"


@pytest.mark.parametrize("path", ["/api/v1/admin/alerts", "/api/v1/admin/scans", "/api/v1/admin/companies",
                                  "/api/v1/admin/code-jobs"])
def test_every_list_has_15_per_page_by_default(path: str) -> None:
    schema = FairScanApplication().build().openapi()["paths"][path]["get"]["parameters"]
    [limit] = [p for p in schema if p["name"] == "limit"]
    assert (limit["schema"]["default"], limit["schema"]["maximum"]) == (15, 100)
