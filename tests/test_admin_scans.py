"""The Scan Activity API without a database: JSON shape, filters, India-time days, paging, roles and every error."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.security import AccessTokenIssuer
from app.database import DatabaseBusyError, DatabaseUnavailableError
from app.main import FairScanApplication
from app.services import PageCursor, ScanActivityService
from auth_factory import AdminAuthFactory

KEY = "unit-test-jwt-secret-key-0123456789"
NOW = datetime(2026, 12, 23, 10, 0, tzinfo=UTC)
ITEM_FIELDS = {"scan_id", "scan_ref", "scanned_at", "result", "is_genuine", "scan_number", "channel", "city",
               "country_code", "label", "product", "batch", "brand", "device"}
DETAIL_FIELDS = ITEM_FIELDS | {"network", "gps", "label_alerts"}


class FakeScanActivityRepository:
    """Six scans of one brand's label plus a made-up code; answers in the SQL's row shape."""

    def __init__(self) -> None:
        self.brand_id, self.product_id, self.batch_id, self.device_id = uuid4(), uuid4(), uuid4(), uuid4()
        self.allowed = True  # what the database says about the admin now
        self.calls: list[dict[str, Any]] = []
        results = ["GENUINE_FIRST_SCAN", "ALREADY_SCANNED", "ALREADY_SCANNED", "INVALID_CODE", "EXPIRED", "REVOKED"]
        self.rows = [self._row(100 - i, result, NOW - timedelta(hours=i)) for i, result in enumerate(results)]

    def _row(self, scan_id: int, result: str, at: datetime) -> dict[str, Any]:
        fake = result == "INVALID_CODE"
        label = None if fake else {
            "code_serial": "MRTEA-0000000042", "code_status": "CONSUMED", "product_id": self.product_id,
            "sku": "MR-250", "product_name": "Assam Gold Tea 250 g", "batch_id": self.batch_id,
            "batch_number": "MR-2612-B", "expiry_date": date(2028, 12, 1), "batch_status": "ACTIVE",
            "brand_id": self.brand_id, "brand_code": "MRTEA", "brand_name": "MR Tea"}
        empty = dict.fromkeys(("code_serial", "code_status", "product_id", "sku", "product_name", "batch_id",
                               "batch_number", "expiry_date", "batch_status", "brand_id", "brand_code", "brand_name"))
        return {"scan_id": scan_id, "scan_ref": uuid4(), "scanned_at": at, "scan_result": result,
                "scan_sequence_no": None if fake else 100 - scan_id + 1, "scan_channel": "WEB", "city": None,
                "country_code": None, "device_id": self.device_id, "device_platform": "ANDROID",
                "submitted_token_hash": "must never reach the JSON"} | (label or empty)

    def list_scans(self, **p: Any) -> list[dict[str, Any]]:
        self.calls.append(p)
        rows = [r for r in self.rows if p["result"] in (None, r["scan_result"])]
        if p["before_scanned_at"] is not None:
            rows = [r for r in rows if (r["scanned_at"], r["scan_id"]) < (p["before_scanned_at"], p["before_scan_id"])]
        return rows[: p["row_limit"]]

    def scan_detail(self, **p: Any) -> dict[str, Any]:
        self.calls.append(p)
        found = next((r for r in self.rows if r["scan_id"] == p["scan_id"]), None)
        if not self.allowed or found is None:
            return {"allowed": self.allowed, "scan_id": None}
        fake = found["code_serial"] is None
        return {"allowed": True} | found | {
            "device_model": "Redmi Note 12", "app_version": None, "is_blocked": False,
            "device_first_seen_at": NOW - timedelta(days=3), "device_last_seen_at": NOW,
            "total_scan_count": None if fake else 3, "consumed_at": None if fake else NOW - timedelta(hours=5),
            "consumed_scan_id": None if fake else 100,
            "ip_address": "198.51.100.45", "user_agent": "Mozilla/5.0 (Linux; Android 13; Redmi Note 12)",
            "latitude": Decimal("26.750000"), "longitude": Decimal("94.200000"), "gps_accuracy_m": Decimal("12.5"),
            "label_alerts": [] if fake else [{
                "alert_id": str(uuid4()), "alert_type": "DUPLICATE_SCAN", "severity": "MEDIUM", "status": "OPEN",
                "title": "Label scanned again", "created_at": "2026-12-23T06:00:00+00:00",
                "updated_at": "2026-12-23T08:00:00+00:00"}]}


class FailingScanActivityRepository:
    def __init__(self, error: Exception) -> None:
        self.error = error

    def list_scans(self, **p: Any) -> list[dict[str, Any]]:
        raise self.error

    scan_detail = list_scans


class Harness:
    def __init__(self) -> None:
        self.tokens = AccessTokenIssuer(KEY, lifetime_seconds=900)
        self.admin_auth = AdminAuthFactory().build(KEY, tokens=self.tokens)
        self.repo = FakeScanActivityRepository()
        self.scan_activity = ScanActivityService(self.repo, PageCursor(), timezone="Asia/Kolkata")  # type: ignore[arg-type]
        app = FairScanApplication().build()
        app.state.services = self
        self.client = TestClient(app, raise_server_exceptions=False)

    def headers(self, role: str | None) -> dict[str, str]:
        if role is None:
            return {}
        token = self.tokens.issue(user_id=uuid4(), user_type="platform_admin", session_id=uuid4(), role=role)
        return {"Authorization": f"Bearer {token}"}

    def get(self, role: str | None = "VIEWER", **params: Any):  # noqa: ANN201
        return self.client.get("/api/v1/admin/scans", params=params, headers=self.headers(role))

    def detail(self, scan_id: Any, role: str | None = "SUPPORT"):  # noqa: ANN201
        return self.client.get(f"/api/v1/admin/scans/{scan_id}", headers=self.headers(role))


@pytest.fixture
def api() -> Harness:
    return Harness()


def refused(res: Any, status: int, code: str) -> dict[str, Any]:
    assert (res.status_code, res.json()["error"]["code"]) == (status, code), res.text
    return res.json()["error"]


def test_lists_scans_newest_first_linked_to_label_product_batch_and_company(api: Harness) -> None:
    res = api.get()
    assert res.status_code == 200, res.text
    assert res.headers["cache-control"] == "no-store"
    body = res.json()
    assert set(body) == {"items", "next_cursor"} and body["next_cursor"] is None
    assert [s["scan_id"] for s in body["items"]] == [100, 99, 98, 97, 96, 95]
    assert all(set(s) == ITEM_FIELDS for s in body["items"])
    first = body["items"][0]
    assert (first["result"], first["is_genuine"], first["scan_number"]) == ("GENUINE_FIRST_SCAN", True, 1)
    assert first["label"] == {"code_serial": "MRTEA-0000000042", "status": "CONSUMED"}
    assert first["product"] == {"product_id": str(api.repo.product_id), "sku": "MR-250", "name": "Assam Gold Tea 250 g"}
    assert first["batch"] == {"batch_id": str(api.repo.batch_id), "batch_number": "MR-2612-B",
                              "expiry_date": "2028-12-01", "status": "ACTIVE"}
    assert first["brand"] == {"brand_id": str(api.repo.brand_id), "brand_code": "MRTEA", "name": "MR Tea"}
    assert first["device"] == {"device_id": str(api.repo.device_id), "platform": "ANDROID"}
    assert first["scanned_at"] == "2026-12-23T10:00:00Z"
    assert [s["is_genuine"] for s in body["items"]] == [True, False, False, False, False, False]


def test_a_made_up_code_has_no_label_product_batch_or_company(api: Harness) -> None:
    [fake] = api.get(result="INVALID_CODE").json()["items"]
    assert fake["label"] is fake["product"] is fake["batch"] is fake["brand"] is fake["scan_number"] is None
    assert fake["device"] is not None and fake["is_genuine"] is False


def test_no_personal_data_in_the_list(api: Harness) -> None:
    text = api.get().text
    for secret in ("198.51.100.45", "Mozilla", "26.75", "must never reach"):
        assert secret not in text


def test_filters_reach_the_query_cleaned(api: Harness) -> None:
    ids = {"brand_id": api.repo.brand_id, "product_id": api.repo.product_id, "batch_id": api.repo.batch_id,
           "device_id": api.repo.device_id}
    res = api.get(result="ALREADY_SCANNED", channel="WEB", code_serial="  mrtea-0000000042 ", limit=10,
                  from_date="2026-12-18", to_date="2026-12-23", **{k: str(v) for k, v in ids.items()})
    assert res.status_code == 200, res.text
    call = api.repo.calls[-1]
    assert {k: call[k] for k in ids} == ids
    assert (call["result"], call["channel"], call["code_serial"], call["row_limit"]) == (
        "ALREADY_SCANNED", "WEB", "mrtea-0000000042", 11)
    # whole days on the Indian clock: 18 Dec 00:00 IST up to (not including) 24 Dec 00:00 IST
    assert call["scanned_from"] == datetime(2026, 12, 17, 18, 30, tzinfo=UTC)
    assert call["scanned_before"] == datetime(2026, 12, 23, 18, 30, tzinfo=UTC)
    assert (call["before_scanned_at"], call["before_scan_id"]) == (None, None)


def test_one_day_and_open_ended_ranges(api: Harness) -> None:
    api.get(from_date="2026-12-18", to_date="2026-12-18")
    call = api.repo.calls[-1]
    assert call["scanned_before"] - call["scanned_from"] == timedelta(days=1)
    api.get(to_date="2026-12-31")
    assert api.repo.calls[-1]["scanned_from"] is None and api.repo.calls[-1]["scanned_before"]
    api.get(from_date="2199-12-31", to_date="2199-12-31")  # the last day allowed still has a next day
    assert api.repo.calls[-1]["scanned_before"] == datetime(2200, 1, 1, tzinfo=api.scan_activity._zone)


def test_empty_filters_from_cleared_boxes_mean_no_filter(api: Harness) -> None:
    blank = dict.fromkeys(("result", "channel", "brand_id", "product_id", "batch_id", "code_serial", "device_id",
                           "from_date", "to_date"), "")
    res = api.get(**blank)
    assert res.status_code == 200, res.text
    assert all(api.repo.calls[-1][k] is None for k in ("result", "channel", "brand_id", "code_serial", "scanned_from"))
    assert api.get(code_serial="   ").status_code == 200 and api.repo.calls[-1]["code_serial"] is None


@pytest.mark.parametrize(("params", "field"), [
    ({"result": "FAKE"}, "result"),
    ({"result": "genuine_first_scan"}, "result"),
    ({"channel": "SMS"}, "channel"),
    ({"brand_id": "not-a-uuid"}, "brand_id"),
    ({"product_id": "123"}, "product_id"),
    ({"batch_id": "%00"}, "batch_id"),
    ({"device_id": str(uuid4()) + "x"}, "device_id"),
    ({"code_serial": "M" * 65}, "code_serial"),
    ({"code_serial": "MRTEA\n0001"}, "code_serial"),
    ({"code_serial": "MR\x00TEA"}, "code_serial"),
    ({"from_date": "18-12-2026"}, "from_date"),
    ({"from_date": "2026-02-30"}, "from_date"),
    ({"from_date": "0026-12-18"}, "from_date"),
    ({"to_date": "2026-12-18T10:00:00"}, "to_date"),
    ({"to_date": "20261218"}, "to_date"),
    ({"from_date": "2026-12-20", "to_date": "2026-12-19"}, "to_date"),
    ({"limit": 0}, "limit"),
    ({"limit": 101}, "limit"),
    ({"limit": "ten"}, "limit"),
    ({"cursor": "c" * 4097}, "cursor"),
    ({"page": 2}, "page"),
])
def test_wrong_filters_name_the_field(api: Harness, params: dict[str, Any], field: str) -> None:
    error = refused(api.get(**params), 422, "VALIDATION_ERROR")
    assert [f["field"] for f in error["fields"]] == [field]
    assert not api.repo.calls  # refused before the database


def test_end_before_start_says_so(api: Harness) -> None:
    error = refused(api.get(from_date="2026-12-20", to_date="2026-12-19"), 422, "VALIDATION_ERROR")
    assert error["fields"][0]["message"] == "The end date can't be before the start date."


def test_paging_walks_every_scan_once(api: Harness) -> None:
    seen, cursor = [], None
    for _ in range(10):
        body = api.get(limit=4, **({"cursor": cursor} if cursor else {})).json()
        seen += [s["scan_id"] for s in body["items"]]
        cursor = body["next_cursor"]
        if cursor is None:
            break
    assert seen == [100, 99, 98, 97, 96, 95]
    # the same moment for two scans: the scan number decides, so none is skipped or repeated
    for row in api.repo.rows:
        row["scanned_at"] = NOW
    page = api.get(limit=3).json()
    rest = api.get(limit=3, cursor=page["next_cursor"]).json()
    assert [s["scan_id"] for s in page["items"] + rest["items"]] == [100, 99, 98, 97, 96, 95]


def test_a_filter_that_matches_nothing_is_an_empty_list(api: Harness) -> None:
    assert api.get(result="RATE_LIMITED").json() == {"items": [], "next_cursor": None}


@pytest.mark.parametrize("values", [
    ["2026-12-23T10:00:00+00:00", "-1"], ["2026-12-23T10:00:00+00:00", "0"],
    ["2026-12-23T10:00:00+00:00", "9223372036854775808"], ["2026-12-23T10:00:00+00:00", "1" * 40],
    ["2026-12-23T10:00:00+00:00", "1e3"], ["2026-12-23T10:00:00+00:00", " 7"], ["2026-12-23T10:00:00+00:00", "٣"],
    ["2026-12-23T10:00:00+00:00", "²"], ["2026-12-23T10:00:00", "5"], ["yesterday", "5"],
    ["2026-12-23T10:00:00+00:00"], ["2026-12-23T10:00:00+00:00", "5", "6"],
])
def test_a_changed_page_link_is_refused(api: Harness, values: list[str]) -> None:
    cursor = PageCursor().encode(*values)
    error = refused(api.get(cursor=cursor), 422, "INVALID_CURSOR")
    assert error["message"] == "This page link is not valid. Load the list again from the start."
    for junk in ("not-base64!", "W10", "e30", "%00"):
        refused(api.get(cursor=junk), 422, "INVALID_CURSOR")


def test_the_largest_scan_number_is_a_valid_page_position(api: Harness) -> None:
    cursor = PageCursor().encode("2026-12-23T10:00:00+05:30", str(2**63 - 1))
    assert api.get(cursor=cursor).status_code == 200
    assert api.repo.calls[-1]["before_scan_id"] == 2**63 - 1


def test_scan_detail_for_support(api: Harness) -> None:
    res = api.detail(100)
    assert res.status_code == 200, res.text
    assert res.headers["cache-control"] == "no-store"
    body = res.json()
    assert set(body) == DETAIL_FIELDS
    assert body["network"] == {"ip_address": "198.51.100.45",
                               "user_agent": "Mozilla/5.0 (Linux; Android 13; Redmi Note 12)"}
    assert body["gps"] == {"latitude": 26.75, "longitude": 94.2, "accuracy_m": 12.5}
    assert body["label"] == {"code_serial": "MRTEA-0000000042", "status": "CONSUMED", "total_scans": 3,
                             "first_verified_at": "2026-12-23T05:00:00Z", "first_verified_scan_id": 100}
    assert body["device"]["model"] == "Redmi Note 12" and body["device"]["is_blocked"] is False
    [alert] = body["label_alerts"]
    assert (alert["alert_type"], alert["status"], alert["created_at"]) == ("DUPLICATE_SCAN", "OPEN", "2026-12-23T06:00:00Z")
    call = api.repo.calls[-1]
    assert call["scan_id"] == 100
    assert tuple(call["allowed_roles"]) == ("SUPER_ADMIN", "OPERATIONS", "SUPPORT")


def test_detail_of_a_made_up_code(api: Harness) -> None:
    body = api.detail(97).json()
    assert body["label"] is body["product"] is body["brand"] is None and body["label_alerts"] == []


def test_detail_without_location_or_device(api: Harness) -> None:
    row = api.repo.rows[0]
    original = api.repo.scan_detail

    def bare(**p: Any) -> dict[str, Any]:
        return original(**p) | {"latitude": None, "longitude": None, "gps_accuracy_m": None, "device_id": None,
                                "ip_address": None, "user_agent": None}
    api.repo.scan_detail = bare  # type: ignore[method-assign]
    body = api.detail(row["scan_id"]).json()
    assert body["gps"] is None and body["device"] is None
    assert body["network"] == {"ip_address": None, "user_agent": None}


@pytest.mark.parametrize("role", ["SUPER_ADMIN", "OPERATIONS", "SUPPORT"])
def test_roles_that_may_open_a_scan(api: Harness, role: str) -> None:
    assert api.detail(100, role).status_code == 200


def test_a_viewer_may_list_but_not_open_a_scan(api: Harness) -> None:
    assert api.get(role="VIEWER").status_code == 200
    error = refused(api.detail(100, "VIEWER"), 403, "ROLE_NOT_ALLOWED")
    assert "scan details" in error["message"]
    assert not [c for c in api.repo.calls if "scan_id" in c]  # answered from the token, no detail lookup
    for role in ("ADMIN", "", "super_admin"):
        refused(api.detail(100, role), 403, "ROLE_NOT_ALLOWED")


def test_the_database_has_the_last_word_on_the_role(api: Harness) -> None:
    api.repo.allowed = False  # demoted or disabled after the token was issued
    refused(api.detail(100, "SUPER_ADMIN"), 403, "ROLE_NOT_ALLOWED")


def test_unknown_scan(api: Harness) -> None:
    error = refused(api.detail(12345), 404, "SCAN_NOT_FOUND")
    assert error["message"] == "There is no scan with this number."
    assert refused(api.detail(2**63 - 1), 404, "SCAN_NOT_FOUND")


@pytest.mark.parametrize("scan_id", ["0", "-1", "abc", "1.5", str(2**63), "1" * 40, "%00", "١٢"])
def test_a_scan_number_that_cannot_exist_is_refused(api: Harness, scan_id: str) -> None:
    error = refused(api.detail(scan_id), 422, "VALIDATION_ERROR")
    assert [f["field"] for f in error["fields"]] == ["scan_id"]


@pytest.mark.parametrize("request_kind", ["list", "detail"])
def test_login_is_required(api: Harness, request_kind: str) -> None:
    for headers in ({}, {"Authorization": "Bearer not-a-token"}, {"Authorization": "Basic abc"}):
        url = "/api/v1/admin/scans" + ("/100" if request_kind == "detail" else "")
        error = refused(api.client.get(url, headers=headers), 401, "INVALID_ACCESS_TOKEN")
        assert error["message"] == "Please log in again."
    refresh = api.tokens.issue(user_id=uuid4(), user_type="consumer", session_id=uuid4(), role="SUPER_ADMIN")
    refused(api.client.get("/api/v1/admin/scans", headers={"Authorization": f"Bearer {refresh}"}),
            401, "INVALID_ACCESS_TOKEN")


@pytest.mark.parametrize(("error", "code"), [(DatabaseBusyError("pool"), "SERVICE_BUSY"),
                                             (DatabaseUnavailableError("down"), "SERVICE_UNAVAILABLE")])
def test_database_trouble_is_a_503_to_retry(api: Harness, error: Exception, code: str) -> None:
    api.scan_activity._scans = FailingScanActivityRepository(error)  # type: ignore[assignment]
    for res in (api.get(), api.detail(100)):
        refused(res, 503, code)
        assert int(res.headers["retry-after"]) > 0


def test_unknown_routes_and_methods(api: Harness) -> None:
    assert api.client.post("/api/v1/admin/scans", headers=api.headers("SUPER_ADMIN")).status_code == 405
    assert api.client.delete("/api/v1/admin/scans/100", headers=api.headers("SUPER_ADMIN")).status_code == 405
    assert api.client.get("/api/v1/admin/scans/100/extra", headers=api.headers("SUPER_ADMIN")).status_code == 404


def test_scan_numbers_in_page_links_are_parsed_strictly() -> None:
    service = ScanActivityService(FakeScanActivityRepository(), PageCursor(), timezone="Asia/Kolkata")  # type: ignore[arg-type]
    assert service.scan_id("0001") == 1 and service.scan_id(str(2**63 - 1)) == 2**63 - 1
    for bad in ("", "0", "+1", "-1", "1_000", " 1", "ⅷ", "１２", "٣", str(2**63)):
        with pytest.raises(ValueError):
            service.scan_id(bad)
