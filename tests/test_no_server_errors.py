"""No input may crash the API: every route, fed broken and hostile input, answers 4xx or 503, never 500.

The real services run; only the database is replaced. Like psycopg, the fake encodes every value it
gets to UTF-8 (so text Postgres cannot take fails here as it would there), then reports the database as
unavailable: a request that reaches it answers 503, anything that breaks before it shows up as a 500.
"""

import json
import re
from collections.abc import Iterator
from typing import Any
from uuid import uuid4

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.security import AccessTokenIssuer, RefreshTokenCodec
from app.database import DatabaseUnavailableError
from app.main import FairScanApplication
from app.services import ServiceContainer


class UnavailableDatabase:
    """Accepts any call like Database does, checks the values like psycopg, then fails like a lost database."""

    def __getattr__(self, name: str) -> Any:
        def call(*args: Any, **params: Any) -> Any:
            for value in [*args, *params.values()]:
                self._encode(value)
            raise DatabaseUnavailableError(f"test database: {name}")
        return call

    def _encode(self, value: Any) -> None:
        if isinstance(value, str):
            if "\x00" in value:
                raise ValueError("PostgreSQL text fields cannot contain NUL (0x00) bytes")  # what psycopg raises
            value.encode("utf-8")
        elif isinstance(value, (dict, list, tuple)):
            json.dumps(value, ensure_ascii=False, default=str).encode("utf-8")  # how a jsonb value is sent


LONE_SURROGATE = "ok\ud800"  # valid in JSON ("\\ud800"), not in UTF-8: Postgres cannot store it
BAD_TEXT = [LONE_SURROGATE, "a\x00b", "x" * 100_000, "", " ", "😀" * 50, "' OR 1=1 --", "<script>", "%_\\"]
BAD_VALUES = [None, 0, -1, 10**40, 1.5, True, [], {}, [1, [2]], {"a": {"b": None}}]

# a valid body for each route; each field is then replaced by every bad value in turn
VALID_BODIES: dict[str, dict[str, Any]] = {
    "/api/v1/scans/verify": {"token": "A" * 22, "device_id": str(uuid4()), "scan_channel": "WEB",
                             "location": {"latitude": 12.9, "longitude": 77.6, "accuracy_m": 10},
                             "metadata": {"app": "web"}},
    "/api/v1/devices/register": {"device_fingerprint": "f" * 32, "platform": "ANDROID",
                                 "device_model": "Pixel", "app_version": "1.0"},
    "/api/v1/admin/auth/signup": {"first_name": "Asha", "last_name": "Verma", "phone_number": "+919876543210",
                                  "email": "asha@fairscans.com", "password": "choose-a-long-password"},
    "/api/v1/admin/auth/login": {"email": "asha@fairscans.com", "password": "choose-a-long-password"},
    "/api/v1/admin/auth/refresh": {"refresh_token": "a.b.c"},
    "/api/v1/admin/auth/logout": {"refresh_token": "a.b.c"},
    "/api/v1/admin/code-jobs": {"product_id": str(uuid4()), "batch_id": str(uuid4()), "quantity": 2,
                                "serial_prefix": "ABC-", "include_png": False},
    "/api/v1/admin/companies/{brand_id}/products/{product_id}/batches": {
        "batch_number": "SAF-2611-A", "manufacturing_date": "2026-11-01", "expiry_date": "2028-10-31",
        "manufacturing_location": "Pampore"},
    "/api/v1/admin/code-jobs/view": {"product_id": str(uuid4()), "batch_id": str(uuid4()), "quantity": 2,
                                     "serial_prefix": "ABC-", "layout": "ROLL", "qr_size_mm": 20.5,
                                     "roll_label": {"width_mm": 50, "height_mm": 30}, "offset_x_mm": 0.5},
    "/api/v1/admin/code-jobs/download": {"product_id": str(uuid4()), "batch_id": str(uuid4()), "quantity": 2,
                                         "layout": "SHEET", "start_position": 3, "offset_y_mm": -1,
                                         "custom_sheet": {"columns": 3, "rows": 8, "label_width_mm": 63.5,
                                                          "label_height_mm": 33.9, "left_mm": 7.25, "top_mm": 12.9,
                                                          "pitch_x_mm": 66.0, "pitch_y_mm": 33.9, "page": "A4"}},
    "/api/v1/admin/code-jobs/layout": {"layout": "A4", "qr_size_mm": 25, "per_page": 10, "cut_lines": True,
                                       "offset_x_mm": 1, "offset_y_mm": -1, "quantity": 100, "serial_prefix": "ABC-"},
    "/api/v1/admin/code-jobs/test-page": {"layout": "SHEET", "sheet": "A4_24_63x34", "qr_size_mm": 22.5,
                                          "start_position": 24, "offset_x_mm": -5, "offset_y_mm": 5},
    "/api/v1/admin/code-jobs/{job_id}/revoke": {"reason": "print file lost"},
    "/api/v1/admin/alerts/{alert_id}": {"status": "RESOLVED"},
}
RAW_BODIES = [b"", b"{", b"null", b"[]", b'"x"', b"\xff\xfe", b'{"a":' * 3000 + b"1" + b"}" * 3000,
              b"[" * 100_000, json.dumps({"metadata": LONE_SURROGATE}).encode()]
QUERIES = [{"limit": "-1"}, {"limit": "1e9"}, {"limit": "99999999999999999999999"}, {"cursor": "%00"},
           {"cursor": "[" * 5000}, {"q": "%_\\"}, {"q": "\x00"}, {"status": "x" * 10_000}, {"unknown": "1"},
           {"code_serial": "\x00"}, {"code_serial": "%_\\"}, {"code_serial": "😀" * 64}, {"brand_id": "%00"},
           {"from_date": "9999-12-31"}, {"from_date": "2026-02-30"}, {"to_date": "0001-01-01"},
           {"from_date": "2026-12-20", "to_date": "2026-12-19"}, {"result": ""}, {"device_id": ""},
           {"action": "\x00"}, {"action": "Code_Job." * 20}, {"entity_type": "%_\\"}, {"entity_id": "\x00"},
           {"entity_id": "😀" * 100}, {"actor_type": "robot"}, {"actor_id": "1"}]


class RouteFuzzer:
    def __init__(self) -> None:
        settings = Settings().model_copy(update={"bcrypt_rounds": 4})  # type: ignore[call-arg]  # fast hashing
        app = FairScanApplication().build()
        app.state.services = ServiceContainer(UnavailableDatabase(), settings)  # type: ignore[arg-type]
        self.client = TestClient(app, raise_server_exceptions=False)
        token = AccessTokenIssuer(settings.jwt_secret_key.get_secret_value(), lifetime_seconds=900).issue(
            user_id=uuid4(), user_type="platform_admin", session_id=uuid4(), role="SUPER_ADMIN")
        self.admin = {"Authorization": f"Bearer {token}"}
        self.routes = [r for r in app.routes if isinstance(r, APIRoute) and r.path.startswith("/api/")]

    def requests(self, route: APIRoute) -> Iterator[tuple[str, str, dict[str, Any]]]:
        """(method, url, request options) for every bad input of this route."""
        for method in sorted(route.methods):
            path_values = (str(uuid4()), "not-a-uuid", "%00", "x" * 5000, "1", str(2**63 - 1), str(2**63)) \
                if "{" in route.path else ("",)
            for path_value in path_values:
                url = re.sub(r"\{\w+\}", lambda _: path_value, route.path)
                for headers in ({}, self.admin, {"Authorization": "Bearer " + "x" * 10_000},
                                {"Idempotency-Key": "k" * 5000, "X-Request-ID": "r" * 5000}):
                    yield method, url, {"headers": headers}
                yield from ((method, url, {"headers": self.admin, "params": q}) for q in QUERIES)
                yield from ((method, url, {"headers": self.admin | {"Content-Type": "application/json"},
                                           "content": raw}) for raw in RAW_BODIES)
                valid = VALID_BODIES.get(route.path)
                if valid is None:
                    continue
                for body in [valid, *self._mutations(valid)]:
                    yield method, url, self._json(body)

    def _json(self, body: dict[str, Any]) -> dict[str, Any]:
        """As a client sends it: ASCII JSON, so a lone surrogate travels as the escape \\ud800."""
        return {"headers": self.admin | {"Content-Type": "application/json"}, "content": json.dumps(body).encode()}

    def _mutations(self, body: dict[str, Any]) -> Iterator[dict[str, Any]]:
        for field, value in body.items():
            replacements = BAD_TEXT + BAD_VALUES
            if isinstance(value, dict):  # one level down too: location, metadata
                replacements = [*replacements, *({**value, key: bad} for key in value for bad in BAD_TEXT + BAD_VALUES)]
            for bad in replacements:
                yield {**body, field: bad}
            yield {k: v for k, v in body.items() if k != field}  # the field left out


FUZZER = RouteFuzzer()


@pytest.mark.parametrize("route", FUZZER.routes, ids=lambda r: f"{sorted(r.methods)[0]} {r.path}")
def test_route_never_answers_500(route: APIRoute) -> None:
    crashes = []
    for method, url, options in FUZZER.requests(route):
        res = FUZZER.client.request(method, url, **options)
        if res.status_code >= 500 and res.status_code != 503:
            crashes.append((method, url[:80], {k: str(v)[:120] for k, v in options.items()}, res.status_code))
    assert not crashes, f"{len(crashes)} inputs crashed the API, e.g. {crashes[:5]}"


def test_the_fake_database_really_rejects_what_postgres_rejects() -> None:
    db = UnavailableDatabase()
    with pytest.raises(UnicodeEncodeError):
        db.fetch_one("q", name=LONE_SURROGATE)
    with pytest.raises(ValueError, match="NUL"):
        db.fetch_one("q", name="a\x00b")
    with pytest.raises(DatabaseUnavailableError):
        db.fetch_one("q", name="fine")


def test_refresh_tokens_that_are_not_ours_are_simply_unknown() -> None:
    codec = RefreshTokenCodec("unit-test-refresh-key-0123456789abcdef")
    for token in (LONE_SURROGATE, "é.é.é", "....", "", "a" * 10_000, f"{uuid4()}.x.y"):
        assert codec.session_id(token) is None
        assert len(codec.hash(token)) == 64
    issued = codec.generate(session_id := uuid4())
    assert codec.session_id(issued) == session_id
