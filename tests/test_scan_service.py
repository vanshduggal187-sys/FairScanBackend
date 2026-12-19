from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest

from app.core.security import TokenHasher
from app.schemas.scans import Location, VerifyRequest
from app.services import DeviceBlockedError, RequestContext, ScanResponseBuilder, ScanService
from app.services.errors import RateLimitedError
from app.services.rate_limiter import ClientNetwork, RateLimiter, ScanLimits

PEPPER = "p" * 32
TOKEN = "7Hk2pQ9xLm4TzR8bWc1nYa"
LIMITS = ScanLimits(per_ip_per_minute=60, per_device_per_minute=20, invalid_per_ip=30, invalid_per_device=10,
                    invalid_window_seconds=600)


def scan_row(result: str | None, *, matched: bool = True, seq: int | None = 1, batch_status: str = "ACTIVE",
             recall_reason: str | None = None, first_at: datetime | None = None, first_city: str | None = None,
             device_blocked: bool = False, rate_limited: bool = False, retry_after: int = 1) -> dict[str, Any]:
    """A row shaped like scans.verify_scan's output."""
    refused = device_blocked or rate_limited
    details = matched and not refused
    return {
        "device_blocked": device_blocked, "rate_limited": rate_limited, "retry_after": retry_after,
        "scan_id": None if refused else 7, "scan_ref": None if refused else uuid4(),
        "scan_result": result, "code_id": uuid4() if details else None,
        "code_serial": "ACME-2612-0000000001" if details else None,
        "scan_sequence_no": seq if details else None, "first_scanned_at": first_at,
        "batch_status": batch_status if details else None, "recall_reason": recall_reason,
        "product_name": "Dark Chocolate 100 g" if details else None, "sku": "ACME-CHOCO-100G" if details else None,
        "image_url": None, "batch_number": "LOT-2026-12-A" if details else None,
        "manufacturing_date": date(2026, 12, 1) if details else None, "expiry_date": date(2027, 12, 1) if details else None,
        "brand_name": "Acme Foods" if details else None, "support_phone": "+911800123456" if details else None,
        "first_scan_city": first_city,
    }


class FakeScanRepository:
    def __init__(self, row: dict[str, Any]) -> None:
        self.row = row
        self.calls: list[dict[str, Any]] = []

    def verify(self, **params: Any) -> dict[str, Any]:
        self.calls.append(params)
        return self.row


class ScanServiceHarness:
    """Builds a ScanService around a fake repository."""

    def __init__(self, row: dict[str, Any], limits: ScanLimits = LIMITS, clock: Any = None) -> None:
        self.repo = FakeScanRepository(row)
        self.limiter = RateLimiter(max_keys=1000, **({"clock": clock} if clock else {}))
        self.service = ScanService(self.repo, TokenHasher(PEPPER), ScanResponseBuilder("Asia/Kolkata"),  # type: ignore[arg-type]
                                   self.limiter, ClientNetwork(), limits, expiry_timezone="Asia/Kolkata")

    def verify(self, request: VerifyRequest, context: RequestContext | None = None):  # noqa: ANN201
        return self.service.verify(request, context or RequestContext())


def test_token_hasher_matches_hmac_sha256() -> None:
    import hashlib
    import hmac
    expected = hmac.new(PEPPER.encode(), TOKEN.encode(), hashlib.sha256).hexdigest()
    assert TokenHasher(PEPPER).hash(TOKEN) == expected and len(expected) == 64


def test_genuine_first_scan_sends_hash_location_and_device() -> None:
    h = ScanServiceHarness(scan_row("GENUINE_FIRST_SCAN"))
    device_id = uuid4()
    req = VerifyRequest(token=TOKEN, device_id=device_id, metadata={"app_version": "1.4.2"},
                        location=Location(latitude=19.0760912, longitude=72.877426, accuracy_m=18))
    res = h.verify(req, RequestContext(ip_address="203.0.113.9", user_agent="UA", request_id="r1"))

    call = h.repo.calls[0]
    assert call["token_hash"] == TokenHasher(PEPPER).hash(TOKEN)
    assert TOKEN not in str(call)  # the raw token never reaches the database
    assert call["device_id"] == device_id
    assert call["latitude"] == Decimal("19.076091") and call["longitude"] == Decimal("72.877426")
    assert call["metadata"] == {"app_version": "1.4.2", "gps_accuracy_m": 18}
    assert str(call["ip_address"]) == "203.0.113.9" and call["timezone"] == "Asia/Kolkata"
    assert res.is_genuine and res.result == "GENUINE_FIRST_SCAN"
    assert res.product and res.product.name == "Dark Chocolate 100 g"
    assert res.brand and res.brand.support_phone == "+911800123456"
    assert res.actions.report_counterfeit_url.endswith(str(res.scan_ref))


def test_already_scanned_message_uses_local_date_and_city() -> None:
    row = scan_row("ALREADY_SCANNED", seq=3, first_at=datetime(2027, 1, 5, 14, 22, 10, tzinfo=UTC), first_city="Mumbai")
    res = ScanServiceHarness(row).verify(VerifyRequest(token=TOKEN))
    assert not res.is_genuine
    assert res.message == "This code was already verified on 5 Jan 2027 in Mumbai. The product may be a copy."
    assert res.code and res.code.scan_sequence_no == 3
    assert res.first_scan and res.first_scan.city == "Mumbai"


def test_invalid_code_has_no_product_details() -> None:
    res = ScanServiceHarness(scan_row("INVALID_CODE", matched=False)).verify(VerifyRequest(token=TOKEN))
    assert res.result == "INVALID_CODE" and not res.is_genuine
    assert res.code is None and res.product is None and res.batch is None and res.brand is None


def test_recalled_batch_is_reported() -> None:
    row = scan_row("GENUINE_FIRST_SCAN", batch_status="RECALLED", recall_reason="Packaging defect")
    res = ScanServiceHarness(row).verify(VerifyRequest(token=TOKEN))
    assert res.batch and res.batch.status == "RECALLED" and res.batch.recall_reason == "Packaging defect"


def test_blocked_device_is_refused() -> None:
    with pytest.raises(DeviceBlockedError):
        ScanServiceHarness(scan_row(None, device_blocked=True)).verify(VerifyRequest(token=TOKEN, device_id=uuid4()))


def test_bad_ip_and_long_user_agent_are_cleaned() -> None:
    h = ScanServiceHarness(scan_row("INVALID_CODE", matched=False))
    h.verify(VerifyRequest(token=TOKEN), RequestContext(ip_address="testclient", user_agent="x" * 2000))
    assert h.repo.calls[0]["ip_address"] is None
    assert len(h.repo.calls[0]["user_agent"]) == RequestContext.MAX_USER_AGENT_LENGTH


@pytest.mark.parametrize("result", ["GENUINE_FIRST_SCAN", "ALREADY_SCANNED", "EXPIRED", "REVOKED"])
def test_recall_warning_comes_first_in_every_message(result: str) -> None:
    row = scan_row(result, batch_status="RECALLED", recall_reason="Packaging defect.")
    message = ScanServiceHarness(row).verify(VerifyRequest(token=TOKEN)).message
    assert message.startswith("Product recalled: Packaging defect. Do not use. This ")
    row = scan_row(result, batch_status="RECALLED")
    assert ScanServiceHarness(row).verify(VerifyRequest(token=TOKEN)).message.startswith("Product recalled. Do not use. ")


def test_only_the_header_sets_the_idempotency_key() -> None:
    h = ScanServiceHarness(scan_row("GENUINE_FIRST_SCAN"))
    request = VerifyRequest(token=TOKEN, metadata={"idempotency_key": "from the body", "a": 1})
    h.service.verify(request, RequestContext(), idempotency_key="k" * 16)
    h.service.verify(request, RequestContext())
    assert [c["metadata"] for c in h.repo.calls] == [{"idempotency_key": "k" * 16, "a": 1}, {"a": 1}]


@pytest.mark.parametrize(("stored", "shown"), [
    ("https://cdn.example.com/tea.png", "https://cdn.example.com/tea.png"),
    ("  HTTP://cdn.example.com/a.png ", "HTTP://cdn.example.com/a.png"),
    ("javascript:alert(1)", None), (" JaVaScRiPt:alert(1)", None), ("java\tscript:alert(1)", None),
    ("data:image/png;base64,AAAA", None), ("//evil.example/a.png", None), ("https:///a.png", None),
    ("http://[::1", None), ("", None), ("   ", None), (None, None),
])
def test_consumers_only_get_web_links_for_the_image(stored: str | None, shown: str | None) -> None:
    row = scan_row("GENUINE_FIRST_SCAN") | {"image_url": stored}
    product = ScanServiceHarness(row).verify(VerifyRequest(token=TOKEN)).product
    assert product is not None and product.image_url == shown
