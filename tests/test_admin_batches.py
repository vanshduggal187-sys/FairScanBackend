"""The batches API without a database: roles, JSON shape, paging, field messages and every error status."""

from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.security import AccessTokenIssuer
from app.database import DatabaseBusyError, DatabaseUnavailableError
from app.main import FairScanApplication
from app.services import BatchService, PageCursor
from auth_factory import AdminAuthFactory

KEY = "unit-test-jwt-secret-key-0123456789"
NOW = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)
FIELDS = {"batch_id", "product_id", "batch_number", "manufacturing_date", "expiry_date",
          "manufacturing_location", "status", "recall_reason", "created_at"}
NEW_BATCH = {"batch_number": "SAF-2611-A", "manufacturing_date": "2026-11-01", "expiry_date": "2028-10-31",
             "manufacturing_location": "Pampore, J&K"}


class FakeBatchRepository:
    """One brand with a product that has batches and one that has none; answers in the SQL's shape."""

    def __init__(self) -> None:
        self.brand_id, self.product_id, self.empty_product_id = uuid4(), uuid4(), uuid4()
        self.allowed = True  # what the database says about the admin now
        self.calls: list[dict[str, Any]] = []
        self.batches = [self._row(f"LOT-{i}", i, "RECALLED" if i == 1 else "ACTIVE") for i in range(5)]

    def _row(self, number: str, age: int, status: str) -> dict[str, Any]:
        return {"batch_id": uuid4(), "product_id": self.product_id, "batch_number": number,
                "manufacturing_date": None, "expiry_date": date(2027, 12, 31), "manufacturing_location": None,
                "status": status, "recall_reason": "Wrong seal" if status == "RECALLED" else None,
                "created_at": NOW - timedelta(days=age), "deleted_at": "must never reach the JSON"}

    def list_batches(self, **p: Any) -> list[dict[str, Any]]:
        self.calls.append(p)
        if p["brand_id"] != self.brand_id:
            return []
        found = p["product_id"] if p["product_id"] in (self.product_id, self.empty_product_id) else None
        rows = [b for b in self.batches if b["product_id"] == found and p["status"] in (None, b["status"])]
        if p["before_created_at"] is not None:
            rows = [b for b in rows if (b["created_at"], b["batch_id"]) < (p["before_created_at"], p["before_batch_id"])]
        rows = [{"found_product_id": found} | b for b in rows[: p["row_limit"]]]
        return rows or [{"found_product_id": found, "batch_id": None}]

    def create_batch(self, **p: Any) -> dict[str, Any]:
        self.calls.append(p)
        brand_found = p["brand_id"] == self.brand_id
        product_found = brand_found and p["product_id"] == self.product_id
        taken = p["batch_number"] in {b["batch_number"] for b in self.batches}
        checks = {"allowed": self.allowed, "brand_found": brand_found, "product_found": product_found}
        if not (self.allowed and product_found) or taken:
            return checks | dict.fromkeys(FIELDS)
        row = self._row(p["batch_number"], 0, "ACTIVE") | {
            k: p[k] for k in ("manufacturing_date", "expiry_date", "manufacturing_location")}
        self.batches.insert(0, row)
        return checks | row


class FailingBatchRepository:
    def __init__(self, error: Exception) -> None:
        self.error = error

    def list_batches(self, **p: Any) -> list[dict[str, Any]]:
        raise self.error

    create_batch = list_batches


class Harness:
    def __init__(self) -> None:
        self.tokens = AccessTokenIssuer(KEY, lifetime_seconds=900)
        self.admin_auth = AdminAuthFactory().build(KEY, tokens=self.tokens)
        self.repo = FakeBatchRepository()
        self.now = NOW
        self.batches = BatchService(self.repo, PageCursor(), expiry_timezone="Asia/Kolkata", clock=lambda: self.now)  # type: ignore[arg-type]
        app = FairScanApplication().build()
        app.state.services = self
        self.client = TestClient(app, raise_server_exceptions=False)

    def url(self, brand_id: UUID | str | None = None, product_id: UUID | str | None = None) -> str:
        return (f"/api/v1/admin/companies/{brand_id or self.repo.brand_id}"
                f"/products/{product_id or self.repo.product_id}/batches")

    def headers(self, role: str | None) -> dict[str, str]:
        if role is None:
            return {}
        token = self.tokens.issue(user_id=uuid4(), user_type="platform_admin", session_id=uuid4(), role=role)
        return {"Authorization": f"Bearer {token}"}

    def get(self, url: str | None = None, role: str | None = "VIEWER", **params: Any):  # noqa: ANN201
        return self.client.get(url or self.url(), params=params, headers=self.headers(role))

    def post(self, body: Any, url: str | None = None, role: str | None = "OPERATIONS"):  # noqa: ANN201
        return self.client.post(url or self.url(), json=body, headers=self.headers(role))


@pytest.fixture
def api() -> Harness:
    return Harness()


def test_lists_the_batches_the_qr_screen_needs(api: Harness) -> None:
    res = api.get(limit=100)  # what the admin panel sends
    assert res.status_code == 200, res.text
    assert res.headers["cache-control"] == "no-store"
    body = res.json()
    assert set(body) == {"items", "next_cursor"} and body["next_cursor"] is None
    assert [b["batch_number"] for b in body["items"]] == [f"LOT-{i}" for i in range(5)]  # newest first
    assert all(set(b) == FIELDS for b in body["items"])
    assert body["items"][0]["expiry_date"] == "2027-12-31"
    assert (body["items"][1]["status"], body["items"][1]["recall_reason"]) == ("RECALLED", "Wrong seal")


def test_filter_and_paging(api: Harness) -> None:
    assert [b["batch_number"] for b in api.get(status="RECALLED").json()["items"]] == ["LOT-1"]
    assert api.get(status="CLOSED").json() == {"items": [], "next_cursor": None}
    seen, cursor = [], None
    for _ in range(5):
        body = api.get(limit=2, **({"cursor": cursor} if cursor else {})).json()
        seen += [b["batch_number"] for b in body["items"]]
        cursor = body["next_cursor"]
        if cursor is None:
            break
    assert seen == [f"LOT-{i}" for i in range(5)]


def test_product_without_batches_is_an_empty_list(api: Harness) -> None:
    res = api.get(api.url(product_id=api.repo.empty_product_id))
    assert res.status_code == 200 and res.json() == {"items": [], "next_cursor": None}


def test_unknown_brand_and_product(api: Harness) -> None:
    for url, code in ((api.url(brand_id=uuid4()), "BRAND_NOT_FOUND"), (api.url(product_id=uuid4()), "PRODUCT_NOT_FOUND")):
        for res in (api.get(url), api.post(NEW_BATCH, url)):
            assert (res.status_code, res.json()["error"]["code"]) == (404, code)


@pytest.mark.parametrize("params", [
    {"limit": 0}, {"limit": 101}, {"limit": "x"}, {"status": "EXPIRED"}, {"status": ""}, {"sort": "name"},
])
def test_bad_filters_are_422(api: Harness, params: dict[str, Any]) -> None:
    res = api.get(**params)
    assert res.status_code == 422 and res.json()["error"]["code"] == "VALIDATION_ERROR"
    assert api.repo.calls == []


@pytest.mark.parametrize("cursor", [
    "not-base64!!", PageCursor().encode(NOW.isoformat()), PageCursor().encode(NOW.isoformat(), "not-a-uuid"),
    PageCursor().encode("2026-12-19T10:00:00", str(uuid4())), PageCursor().encode("soon", str(uuid4())),
])
def test_made_up_cursor_is_422(api: Harness, cursor: str) -> None:
    res = api.get(cursor=cursor)
    assert res.status_code == 422 and res.json()["error"]["code"] == "INVALID_CURSOR"


def test_bad_ids_are_422(api: Harness) -> None:
    for url in (api.url(brand_id="nope"), api.url(product_id="nope")):
        assert api.get(url).status_code == 422 and api.post(NEW_BATCH, url).status_code == 422


def test_creates_a_batch_and_lists_it_first(api: Harness) -> None:
    res = api.post(NEW_BATCH)
    assert res.status_code == 201, res.text
    body = res.json()
    assert set(body) == FIELDS
    assert body | NEW_BATCH == body and (body["status"], body["recall_reason"]) == ("ACTIVE", None)
    assert api.get().json()["items"][0] == body
    assert api.repo.calls[0]["request_id"] and api.repo.calls[0]["admin_id"]  # for the audit row


def test_empty_boxes_mean_not_given_and_text_is_trimmed(api: Harness) -> None:
    res = api.post({"batch_number": "  B 1 ", "manufacturing_date": "", "expiry_date": None, "manufacturing_location": "  "})
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["batch_number"] == "B 1"
    assert body["manufacturing_date"] is body["expiry_date"] is body["manufacturing_location"] is None
    assert api.post({"batch_number": "B2"}).status_code == 201


def test_batch_number_is_used_once_per_product(api: Harness) -> None:
    assert api.post(NEW_BATCH).status_code == 201
    again = api.post(NEW_BATCH | {"batch_number": " SAF-2611-A "})
    assert (again.status_code, again.json()["error"]["code"]) == (409, "BATCH_NUMBER_TAKEN")


@pytest.mark.parametrize(("field", "value"), [
    ("batch_number", None), ("batch_number", ""), ("batch_number", "   "), ("batch_number", "x" * 101),
    ("batch_number", 7), ("batch_number", "A\nB"), ("batch_number", "A\x00"), ("batch_number", "A\u202eB"),
    ("manufacturing_date", "2026-02-30"), ("manufacturing_date", "01/11/2026"), ("manufacturing_date", 0),
    ("manufacturing_date", "2026-11-01T00:00:00"), ("manufacturing_date", "0026-11-01"),
    ("manufacturing_date", True), ("manufacturing_date", "२०२६-११-०१"),
    ("expiry_date", "2026-10-31"),  # before manufacturing_date
    ("expiry_date", "20281031"), ("expiry_date", "9999-12-31"), ("expiry_date", {}),
    ("manufacturing_location", "x" * 301), ("manufacturing_location", "a\x00b"), ("manufacturing_location", []),
    ("status", "RECALLED"),  # a new batch is ACTIVE; refused, not ignored
])
def test_each_wrong_value_is_reported_under_its_own_field(api: Harness, field: str, value: Any) -> None:
    res = api.post(NEW_BATCH | {field: value})
    assert res.status_code == 422, res.text
    assert res.json()["error"]["code"] == "VALIDATION_ERROR"
    assert [f["field"] for f in res.json()["error"]["fields"]] == [field]
    assert api.repo.calls == []


def test_same_day_expiry_is_fine_and_number_is_required(api: Harness) -> None:
    day = "2027-03-01"
    assert api.post(NEW_BATCH | {"manufacturing_date": day, "expiry_date": day}).status_code == 201
    missing = api.post({})
    assert [f["field"] for f in missing.json()["error"]["fields"]] == ["batch_number"]


def test_an_expiry_date_already_passed_is_refused_under_its_field(api: Harness) -> None:
    for wrong in ({"expiry_date": "2026-12-18"}, {"expiry_date": "2026-10-31", "manufacturing_date": None}):
        res = api.post(NEW_BATCH | wrong)
        assert (res.status_code, res.json()["error"]["code"]) == (422, "VALIDATION_ERROR"), wrong
        assert [f["field"] for f in res.json()["error"]["fields"]] == ["expiry_date"]
    assert api.repo.calls == []  # the batch number is not used up: the corrected date can be saved
    assert api.post(NEW_BATCH).status_code == 201


def test_today_is_judged_in_the_expiry_time_zone(api: Harness) -> None:
    api.now = datetime(2026, 12, 19, 18, 29, tzinfo=UTC)  # 23:59 on the 19th in India: labels still work today
    assert api.post(NEW_BATCH | {"batch_number": "A", "expiry_date": "2026-12-19"}).status_code == 201
    api.now = datetime(2026, 12, 19, 18, 30, tzinfo=UTC)  # midnight in India, still the 19th in UTC
    assert api.post(NEW_BATCH | {"batch_number": "B", "expiry_date": "2026-12-19"}).status_code == 422
    assert api.post(NEW_BATCH | {"batch_number": "B", "expiry_date": "2026-12-20"}).status_code == 201


def test_a_role_that_may_not_add_batches_hears_that_first(api: Harness) -> None:
    assert api.post(NEW_BATCH | {"expiry_date": "2020-01-01", "manufacturing_date": None}, role="VIEWER").status_code == 403


def test_who_may_read_and_add(api: Harness) -> None:
    for res in (api.get(role=None), api.post(NEW_BATCH, role=None)):
        assert res.status_code == 401 and res.json()["error"]["code"] == "INVALID_ACCESS_TOKEN"
    for role in ("SUPPORT", "VIEWER"):
        assert api.get(role=role).status_code == 200
        calls = len(api.repo.calls)
        res = api.post(NEW_BATCH, role=role)
        assert (res.status_code, res.json()["error"]["code"]) == (403, "ROLE_NOT_ALLOWED")
        assert len(api.repo.calls) == calls  # refused without a database call
    api.repo.allowed = False  # the role was taken away after the token was issued
    assert api.post(NEW_BATCH, role="SUPER_ADMIN").status_code == 403


@pytest.mark.parametrize(("error", "status", "code"), [
    (DatabaseBusyError("pool full"), 503, "SERVICE_BUSY"),
    (DatabaseUnavailableError("no answer"), 503, "SERVICE_UNAVAILABLE"),
    (RuntimeError("secret detail: password=hunter2"), 500, "INTERNAL_ERROR"),
])
def test_database_failures_get_a_clear_status_and_leak_nothing(
    api: Harness, error: Exception, status: int, code: str
) -> None:
    api.batches = BatchService(FailingBatchRepository(error), PageCursor(), expiry_timezone="UTC")  # type: ignore[arg-type]
    for res in (api.get(), api.post(NEW_BATCH)):
        assert (res.status_code, res.json()["error"]["code"]) == (status, code), res.text
        assert "hunter2" not in res.text and "pool full" not in res.text
        assert ("retry-after" in res.headers) == (status == 503)


def test_other_methods_are_405(api: Harness) -> None:
    res = api.client.delete(api.url(), headers=api.headers("SUPER_ADMIN"))
    assert (res.status_code, res.json()["error"]["code"]) == (405, "METHOD_NOT_ALLOWED")
