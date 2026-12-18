"""GET /admin/companies without a database: access token, JSON shape, search, paging and errors."""

import base64
import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.security import AccessTokenIssuer, PasswordHasher, RefreshTokenCodec
from app.database import DatabaseBusyError, DatabaseUnavailableError
from app.main import FairScanApplication
from app.services import AdminAuthService, CompanyService, PageCursor

KEY = "unit-test-jwt-secret-key-0123456789"
URL = "/api/v1/admin/companies"
NOW = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)
LABELS = {"codes_total": 1000, "codes_active": 800, "codes_consumed": 150, "codes_expired": 0,
          "codes_revoked": 50, "codes_scanned": 160, "codes_rescanned": 12, "scans_total": 190,
          "last_issued_at": NOW, "last_scanned_at": NOW}


class FakeCompanyRepository:
    """Holds brands and products in name order and pages them like the SQL does."""

    def __init__(self, brands: int = 5) -> None:
        self.brands = [
            {"brand_id": uuid4(), "brand_code": f"B{i}", "brand_name": f"Brand {i}", "status": "ACTIVE",
             "support_email": f"care{i}@example.com", "support_phone": None, "created_at": NOW, "updated_at": NOW,
             "products_total": 2, "products_active": 1, "token_hash": "must never reach the JSON"} | LABELS
            for i in range(brands)
        ]
        self.products: dict[UUID, list[dict[str, Any]]] = {
            self.brands[0]["brand_id"]: [
                {"product_id": uuid4(), "sku": f"SKU-{i}", "product_name": f"Product {i}", "category": "Tea",
                 "image_url": url, "status": "ACTIVE", "created_at": NOW, "updated_at": NOW,
                 "batches_total": 2, "batches_active": 1, "batches_recalled": 1} | LABELS
                for i, url in enumerate(["https://cdn.example.com/p0.png", "javascript:alert(1)",
                                         "data:image/png;base64,AAAA", "http://[::1"])
            ]
        }
        self.calls: list[dict[str, Any]] = []

    def list_companies(self, **p: Any) -> list[dict[str, Any]]:
        self.calls.append(p)
        rows = [b for b in self.brands if p["brand_id"] in (None, b["brand_id"])]
        if p["after_name"] is not None:
            rows = [b for b in rows if (b["brand_name"], b["brand_id"]) > (p["after_name"], p["after_id"])]
        return rows[: p["row_limit"]]

    def list_products(self, **p: Any) -> list[dict[str, Any]]:
        self.calls.append(p)
        if p["brand_id"] not in {b["brand_id"] for b in self.brands}:
            return []
        rows = self.products.get(p["brand_id"], [])
        if p["after_name"] is not None:
            rows = [r for r in rows if (r["product_name"], r["product_id"]) > (p["after_name"], p["after_id"])]
        rows = [{"brand_id": p["brand_id"]} | r for r in rows[: p["row_limit"]]]
        return rows or [{"brand_id": p["brand_id"], "product_id": None}]  # the brand exists, no product here


class Harness:
    def __init__(self) -> None:
        self.tokens = AccessTokenIssuer(KEY, lifetime_seconds=900)
        self.admin_auth = AdminAuthService(
            None, PasswordHasher("unit-test-password-secret-0123456789", rounds=4),  # type: ignore[arg-type]
            self.tokens, RefreshTokenCodec(KEY), email_domain="fairscans.com", signup_enabled=True)
        self.repo = FakeCompanyRepository()
        self.companies = CompanyService(self.repo, PageCursor())  # type: ignore[arg-type]
        app = FairScanApplication().build()
        app.state.services = self
        self.client = TestClient(app, raise_server_exceptions=False)

    def get(self, path: str = "", *, signed_in: bool = True, **params: Any):  # noqa: ANN201
        token = self.tokens.issue(user_id=uuid4(), user_type="platform_admin", session_id=uuid4(), role="VIEWER")
        headers = {"Authorization": f"Bearer {token}"} if signed_in else {}
        return self.client.get(URL + path, params=params, headers=headers)


@pytest.fixture
def api() -> Harness:
    return Harness()


def test_needs_a_signed_in_admin(api: Harness) -> None:
    for path in ("", f"/{uuid4()}", f"/{uuid4()}/products"):
        res = api.get(path, signed_in=False)
        assert res.status_code == 401 and res.json()["error"]["code"] == "INVALID_ACCESS_TOKEN"
    assert api.repo.calls == []


def test_lists_companies_with_their_numbers_and_nothing_else(api: Harness) -> None:
    res = api.get()
    assert res.status_code == 200, res.text
    assert res.headers["cache-control"] == "no-store"
    first = res.json()["items"][0]
    assert set(first) == {"brand_id", "brand_code", "name", "status", "support_email", "support_phone",
                          "created_at", "updated_at", "products", "labels"}
    assert "token_hash" not in res.text
    assert first["products"] == {"total": 2, "active": 1}
    assert first["labels"] | {"last_issued_at": None, "last_scanned_at": None} == {
        "issued": 1000, "unused": 800, "verified": 150, "expired": 0, "revoked": 50, "scanned": 160,
        "scanned_more_than_once": 12, "total_scans": 190, "last_issued_at": None, "last_scanned_at": None}


def test_pages_follow_the_cursor_without_gaps_or_repeats(api: Harness) -> None:
    seen, cursor = [], None
    for _ in range(5):
        body = api.get(limit=2, **({"cursor": cursor} if cursor else {})).json()
        seen += [item["brand_code"] for item in body["items"]]
        cursor = body["next_cursor"]
        if cursor is None:
            break
    assert seen == [f"B{i}" for i in range(5)]
    assert api.repo.calls[0]["row_limit"] == 3  # one more than the page: is there a next page?


def test_search_text_is_matched_literally(api: Harness) -> None:
    api.get(q="  100%_Pure\\ ")
    assert api.repo.calls[-1]["pattern"] == "%100\\%\\_Pure\\\\%"
    for cleared in ("", "   "):  # a cleared search box means no filter
        res = api.get(q=cleared)
        assert res.status_code == 200 and api.repo.calls[-1]["pattern"] is None


@pytest.mark.parametrize("params", [
    {"limit": 0}, {"limit": 101}, {"status": "DELETED"}, {"q": "x" * 101}, {"q": "a\x00b"},
    {"sort": "name"},  # unknown parameters are refused, not ignored
])
def test_bad_filters_are_422(api: Harness, params: dict[str, Any]) -> None:
    assert api.get(**params).status_code == 422
    assert api.repo.calls == []


@pytest.mark.parametrize("cursor", [
    "not-base64!!", "aGVsbG8", PageCursor().encode("Brand 1"), PageCursor().encode("Brand 1", "not-a-uuid"),
    PageCursor().encode("a\x00b", str(uuid4())), PageCursor().encode("x" * 501, str(uuid4())),
    base64.urlsafe_b64encode(b"[" * 3072).decode().rstrip("="),  # 4096 characters of nesting: RecursionError
    # a lone surrogate, as a JSON escape: valid JSON, but Postgres cannot take it
    base64.urlsafe_b64encode(json.dumps(["\ud800", str(uuid4())]).encode()).decode().rstrip("="),
], ids=lambda cursor: f"{len(cursor)}-chars")
def test_made_up_cursor_is_422(api: Harness, cursor: str) -> None:
    res = api.get(cursor=cursor)
    assert res.status_code == 422 and res.json()["error"]["code"] == "INVALID_CURSOR"


def test_every_cursor_the_api_sends_is_accepted_back(api: Harness) -> None:
    longest = PageCursor().encode("\U0001F375" * 300, str(uuid4()))  # 300 emoji: the longest product name
    assert api.get(cursor=longest).status_code == 200


def test_one_company(api: Harness) -> None:
    brand = api.repo.brands[1]
    res = api.get(f"/{brand['brand_id']}")
    assert res.status_code == 200 and res.json()["brand_code"] == "B1"
    assert api.get(f"/{uuid4()}").json()["error"]["code"] == "BRAND_NOT_FOUND"
    assert api.get("/not-a-uuid").status_code == 422


def test_products_of_a_company(api: Harness) -> None:
    brand_id = api.repo.brands[0]["brand_id"]
    body = api.get(f"/{brand_id}/products").json()
    assert body["brand_id"] == str(brand_id) and body["next_cursor"] is None
    assert [p["image_url"] for p in body["items"]] == ["https://cdn.example.com/p0.png", None, None, None]
    assert body["items"][0]["batches"] == {"total": 2, "active": 1, "recalled": 1}
    paged = api.get(f"/{brand_id}/products", limit=3).json()
    assert len(paged["items"]) == 3 and paged["next_cursor"]
    rest = api.get(f"/{brand_id}/products", limit=3, cursor=paged["next_cursor"]).json()
    assert [p["sku"] for p in rest["items"]] == ["SKU-3"] and rest["next_cursor"] is None


def test_company_without_products_and_unknown_company(api: Harness) -> None:
    empty = api.get(f"/{api.repo.brands[1]['brand_id']}/products")
    assert empty.status_code == 200 and empty.json()["items"] == []
    missing = api.get(f"/{uuid4()}/products")
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "BRAND_NOT_FOUND"


class FailingCompanyRepository:
    """The database part fails in one way, as the real one can."""

    def __init__(self, error: Exception) -> None:
        self.error = error

    def list_companies(self, **p: Any) -> list[dict[str, Any]]:
        raise self.error

    list_products = list_companies


@pytest.mark.parametrize(("error", "status", "code"), [
    (DatabaseBusyError("pool full"), 503, "SERVICE_BUSY"),
    (DatabaseUnavailableError("no answer"), 503, "SERVICE_UNAVAILABLE"),
    (RuntimeError("secret detail: password=hunter2"), 500, "INTERNAL_ERROR"),
])
def test_database_failures_get_a_clear_status_and_leak_nothing(
    api: Harness, error: Exception, status: int, code: str
) -> None:
    api.companies = CompanyService(FailingCompanyRepository(error), PageCursor())  # type: ignore[arg-type]
    for path in ("", f"/{uuid4()}", f"/{uuid4()}/products"):
        res = api.get(path)
        assert (res.status_code, res.json()["error"]["code"]) == (status, code), res.text
        assert "hunter2" not in res.text and "pool full" not in res.text
        assert ("retry-after" in res.headers) == (status == 503)


def test_every_status_code_has_the_same_error_shape(api: Harness) -> None:
    brand_id = api.repo.brands[0]["brand_id"]
    cases = {
        401: api.get(signed_in=False),
        404: api.get(f"/{uuid4()}"),
        405: api.client.post(URL),
        422: api.get(limit=0),
    }
    for status, res in cases.items():
        assert res.status_code == status
        assert set(res.json()) == {"error"} and {"code", "message"} <= set(res.json()["error"])
    assert api.get(f"/{brand_id}/unknown").status_code == 404
