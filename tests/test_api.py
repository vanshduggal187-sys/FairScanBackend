"""HTTP layer with the services replaced by fakes (no database needed)."""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.config import HttpSettings
from app.database import DatabaseBusyError
from app.main import FairScanApplication
from app.schemas.devices import DeviceRegisterResponse
from app.schemas.scans import ScanActions, VerifyResponse
from app.services import DeviceBlockedError, HealthService, ServiceUnavailableError
from app.services.errors import RateLimitedError

TOKEN = "7Hk2pQ9xLm4TzR8bWc1nYa"


class FakeScanService:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.contexts: list = []
        self.keys: list = []

    def verify(self, request, context, *, idempotency_key=None):  # noqa: ANN001, ANN201
        self.contexts.append(context)
        self.keys.append(idempotency_key)
        if self.error:
            raise self.error
        ref = uuid4()
        return VerifyResponse(scan_ref=ref, result="INVALID_CODE", is_genuine=False, message="m",
                              actions=ScanActions(report_counterfeit_url=f"/reports/counterfeit?scan_ref={ref}"))


class FakeDeviceService:
    def register(self, request, context):  # noqa: ANN001, ANN201
        return DeviceRegisterResponse(device_id=uuid4())


class DownHealthService:
    def check(self):  # noqa: ANN201
        raise ServiceUnavailableError("The database is not reachable.")


class BusyHealthRepository:
    def ping(self) -> bool:
        raise DatabaseBusyError("no database connection free within 30 s")


class FakeServices:
    """Stands in for ServiceContainer on app.state."""

    def __init__(self, health=None, devices=None, scans=None) -> None:  # noqa: ANN001
        self.health, self.devices, self.scans = health, devices, scans


class ClientFactory:
    def make(self, *, http: HttpSettings | None = None, peer: str = "testclient", **services) -> TestClient:  # noqa: ANN003
        app = FairScanApplication(http=http or HttpSettings(_env_file=None)).build()
        app.state.services = FakeServices(**services)
        return TestClient(app, client=(peer, 50000))  # not used as a context manager, so no database is opened


@pytest.fixture
def clients() -> ClientFactory:
    return ClientFactory()


def test_verify_returns_result_in_body(clients: ClientFactory) -> None:
    fake = FakeScanService()
    res = clients.make(scans=fake).post("/api/v1/scans/verify", json={"token": TOKEN},
                                        headers={"User-Agent": "UA-1", "X-Request-ID": "req-1"})
    assert res.status_code == 200
    assert res.json()["result"] == "INVALID_CODE" and res.json()["is_genuine"] is False
    assert fake.contexts[0].user_agent == "UA-1" and fake.contexts[0].request_id == "req-1"


@pytest.mark.parametrize("body", [
    {"token": "short"},
    {"token": "has spaces in the token!!"},
    {"token": TOKEN, "location": {"latitude": 95, "longitude": 0}},
    {"token": TOKEN, "scan_channel": "SMS"},
    {"token": TOKEN, "metadata": {"x": "y" * 3000}},
    {"token": TOKEN, "metadata": {"x": ["a\x00b"]}},
    {"token": TOKEN, "metadata": {"a\x00b": 1}},
    {"token": TOKEN, "metadata": {"x": "\\\x00"}},
])
def test_verify_rejects_malformed_input(clients: ClientFactory, body: dict) -> None:
    assert clients.make(scans=FakeScanService()).post("/api/v1/scans/verify", json=body).status_code == 422


def test_blocked_device_maps_to_403(clients: ClientFactory) -> None:
    res = clients.make(scans=FakeScanService(DeviceBlockedError("blocked"))).post(
        "/api/v1/scans/verify", json={"token": TOKEN})
    assert res.status_code == 403
    assert res.json() == {"error": {"code": "DEVICE_BLOCKED", "message": "blocked"}}


def test_device_register(clients: ClientFactory) -> None:
    client = clients.make(devices=FakeDeviceService())
    assert client.post("/api/v1/devices/register", json={"device_fingerprint": "a" * 32}).status_code == 200
    assert client.post("/api/v1/devices/register", json={"device_fingerprint": "short"}).status_code == 422


def test_health_down_is_503(clients: ClientFactory) -> None:
    res = clients.make(health=DownHealthService()).get("/api/v1/health")
    assert res.status_code == 503 and res.json()["error"]["code"] == "SERVICE_UNAVAILABLE"


def test_routes_are_mounted() -> None:
    paths = set(FairScanApplication().build().openapi()["paths"])
    assert {"/api/v1/health", "/api/v1/devices/register", "/api/v1/scans/verify"} <= paths


@pytest.mark.parametrize("make_request", [
    lambda c: c.post("/api/v1/scans/verify", json={"token": TOKEN}),
    lambda c: c.get("/api/v1/health"),
], ids=["verify", "health"])
def test_busy_pool_is_503_with_retry_after(clients: ClientFactory, make_request) -> None:  # noqa: ANN001
    client = clients.make(scans=FakeScanService(DatabaseBusyError("no database connection free within 30 s")),
                          health=HealthService(BusyHealthRepository()))  # type: ignore[arg-type]
    res = make_request(client)
    assert res.status_code == 503 and res.headers["retry-after"] == "2"
    assert res.json() == {"error": {"code": "SERVICE_BUSY",
                                    "message": "The service is busy. Please try again in a moment."}}


@pytest.mark.parametrize("extra", [
    '"metadata": {"x": "\\ud800"}', '"metadata": {"x": NaN}', '"metadata": {"x": 1e999}',
    '"location": {"latitude": 1, "longitude": 1, "accuracy_m": 1e999}',
    '"location": {"latitude": NaN, "longitude": 1}',
])
def test_verify_rejects_values_postgres_cannot_store(clients: ClientFactory, extra: str) -> None:
    fake = FakeScanService()
    res = clients.make(scans=fake).post("/api/v1/scans/verify", content=f'{{"token": "{TOKEN}", {extra}}}',
                                        headers={"Content-Type": "application/json"})
    assert res.status_code == 422 and not fake.contexts


def test_verify_accepts_harmless_metadata(clients: ClientFactory) -> None:
    body = {"token": TOKEN, "metadata": {"path": "C:\\u0000", "name": "चाय ☕", "n": 1.5, "nested": {"ok": [True, None]}}}
    assert clients.make(scans=FakeScanService()).post("/api/v1/scans/verify", json=body).status_code == 200


@pytest.mark.parametrize("field", ["device_model", "app_version"])
def test_device_register_rejects_nul(clients: ClientFactory, field: str) -> None:
    client = clients.make(devices=FakeDeviceService())
    assert client.post("/api/v1/devices/register", json={"device_fingerprint": "a" * 32, field: "x\x00"}).status_code == 422
    assert client.post("/api/v1/devices/register", json={"device_fingerprint": "a" * 32, field: None}).status_code == 200


def test_idempotency_key_is_passed_on_and_checked(clients: ClientFactory) -> None:
    fake = FakeScanService()
    client = clients.make(scans=fake)
    key = str(uuid4())
    assert client.post("/api/v1/scans/verify", json={"token": TOKEN}, headers={"Idempotency-Key": key}).status_code == 200
    assert client.post("/api/v1/scans/verify", json={"token": TOKEN}).status_code == 200
    assert fake.keys == [key, None]
    res = client.post("/api/v1/scans/verify", json={"token": TOKEN}, headers={"Idempotency-Key": "short"})
    assert res.status_code == 422 and res.json()["error"]["fields"][0]["field"] == "Idempotency-Key"


def test_cors_allows_only_configured_pages(clients: ClientFactory) -> None:
    page = "https://verify.fairscans.com"
    client = clients.make(scans=FakeScanService(DeviceBlockedError("blocked")),
                          http=HttpSettings(_env_file=None, cors_allowed_origins=f"{page}, http://localhost:3000"))

    def preflight(origin: str):  # noqa: ANN202
        return client.options("/api/v1/scans/verify", headers={
            "Origin": origin, "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type,idempotency-key,authorization"})

    for origin in (page, "http://localhost:3000"):
        res = preflight(origin)
        assert res.status_code == 200 and res.headers["access-control-allow-origin"] == origin
    assert "access-control-allow-origin" not in preflight("https://evil.example").headers
    res = client.post("/api/v1/scans/verify", json={"token": TOKEN}, headers={"Origin": page})
    assert res.status_code == 403 and res.headers["access-control-allow-origin"] == page  # the page can read errors too


@pytest.mark.parametrize(("peer", "forwarded", "expected"), [
    ("10.0.0.5", "203.0.113.9", "203.0.113.9"),
    ("10.0.0.5", "1.1.1.1, 203.0.113.9, 10.0.0.7", "203.0.113.9"),  # 1.1.1.1 was typed in by the visitor
    ("198.51.100.4", "203.0.113.9", "198.51.100.4"),  # not our proxy: the header is ignored
])
def test_visitor_ip_comes_only_from_trusted_proxies(
    clients: ClientFactory, peer: str, forwarded: str, expected: str
) -> None:
    fake = FakeScanService()
    client = clients.make(scans=fake, peer=peer, http=HttpSettings(_env_file=None, trusted_proxies="10.0.0.0/8"))
    client.post("/api/v1/scans/verify", json={"token": TOKEN}, headers={"X-Forwarded-For": forwarded})
    assert str(fake.contexts[0].parsed_ip) == expected


@pytest.mark.parametrize("setting", [
    {"cors_allowed_origins": "*"}, {"cors_allowed_origins": "https://a.com/"}, {"cors_allowed_origins": "a.com"},
    {"trusted_proxies": "*"}, {"trusted_proxies": "10.0.0"},
])
def test_wrong_http_settings_stop_the_start(setting: dict[str, str]) -> None:
    with pytest.raises(ValueError):
        HttpSettings(_env_file=None, **setting)


def test_rate_limited_scan_is_429_with_retry_after(clients: ClientFactory) -> None:
    fake = FakeScanService(error=RateLimitedError("Too many scans in a short time. Please wait 12 seconds.", retry_after=12))
    res = clients.make(scans=fake).post("/api/v1/scans/verify", json={"token": TOKEN})
    assert res.status_code == 429 and res.headers["Retry-After"] == "12"
    assert res.json() == {"error": {"code": "RATE_LIMITED", "message": "Too many scans in a short time. Please wait 12 seconds."}}


@pytest.mark.parametrize("token", [TOKEN, "not-a-real-token", "Qz9"])
def test_verify_page_is_served_for_every_label_link(clients: ClientFactory, token: str) -> None:
    res = clients.make().get(f"/v/{token}")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/html")
    assert token not in res.text  # the script reads the token from the address; it is never put in the HTML
    assert "/api/v1/scans/verify" in res.text or '"/scans/verify"' in res.text
    assert res.headers["cache-control"] == "no-store" and res.headers["referrer-policy"] == "no-referrer"


def test_verify_page_policy_allows_only_its_own_script(clients: ClientFactory) -> None:
    import base64
    import hashlib
    import re

    res = clients.make().get(f"/v/{TOKEN}")
    script = re.search(r"<script>(.*?)</script>", res.text, re.DOTALL).group(1)
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    policy = res.headers["content-security-policy"]
    assert f"script-src 'sha256-{digest}'" in policy and "connect-src 'self'" in policy
    assert "unsafe-inline" not in policy


def test_verify_page_is_not_in_the_api_schema(clients: ClientFactory) -> None:
    assert not any(p.startswith("/v/") for p in clients.make().get("/openapi.json").json()["paths"])
