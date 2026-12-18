"""Rate limits on the public endpoints: the in-memory limiter, the wrong-code limit's answer and the HTTP 429."""

import ipaddress
import threading
from typing import Any
from uuid import uuid4

import pytest

from app.schemas.devices import DeviceRegisterRequest
from app.schemas.scans import VerifyRequest
from app.services import RequestContext
from app.services.device_service import DeviceService
from app.services.errors import RateLimitedError
from app.services.rate_limiter import ClientNetwork, RateLimiter, ScanLimits
from test_scan_service import TOKEN, ScanServiceHarness, scan_row


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


# ---- the in-memory limiter -------------------------------------------------------------------

def test_allows_the_per_minute_number_at_once_then_one_per_interval() -> None:
    clock = FakeClock()
    limiter = RateLimiter(max_keys=100, clock=clock)
    assert [limiter.wait_seconds("k", per_minute=6) for _ in range(6)] == [0] * 6
    assert limiter.wait_seconds("k", per_minute=6) == 10  # one comes back every 60 / 6 seconds
    clock.now += 9.5
    assert limiter.wait_seconds("k", per_minute=6) == 1
    clock.now += 0.5
    assert limiter.wait_seconds("k", per_minute=6) == 0
    assert limiter.wait_seconds("other", per_minute=6) == 0  # keys are independent


def test_a_refused_request_is_not_counted() -> None:
    clock = FakeClock()
    limiter = RateLimiter(max_keys=100, clock=clock)
    for _ in range(2):
        limiter.wait_seconds("k", per_minute=2)
    for _ in range(50):  # hammering while refused does not push the wait further out
        assert limiter.wait_seconds("k", per_minute=2) == 30
    clock.now += 30
    assert limiter.wait_seconds("k", per_minute=2) == 0


def test_memory_stays_bounded_with_many_fake_keys() -> None:
    limiter = RateLimiter(max_keys=1000, clock=FakeClock())
    for _ in range(5000):
        limiter.wait_seconds(f"scan-device:{uuid4()}", per_minute=20)
    assert len(limiter) == 1000


def test_counts_are_exact_across_threads() -> None:
    limiter = RateLimiter(max_keys=100, clock=FakeClock())  # time stands still: exactly 100 may pass
    allowed: list[int] = []
    lock = threading.Lock()

    def worker() -> None:
        passed = sum(limiter.wait_seconds("k", per_minute=100) == 0 for _ in range(50))
        with lock:
            allowed.append(passed)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(allowed) == 100


def test_ipv6_clients_are_grouped_by_their_64_network() -> None:
    network = ClientNetwork()
    a, b = ipaddress.ip_address("2001:db8:1:2::1"), ipaddress.ip_address("2001:db8:1:2:ffff::9")
    assert network.key(a) == network.key(b) == "2001:db8:1:2::/64"
    assert network.key(ipaddress.ip_address("2001:db8:1:3::1")) != network.key(a)
    assert network.key(ipaddress.ip_address("203.0.113.5")) == "203.0.113.5"
    assert network.cidr(a) == network.cidr(b) == "2001:db8:1:2::/64"
    assert network.cidr(ipaddress.ip_address("203.0.113.5")) == "203.0.113.5/32"
    assert network.cidr(None) is None


def test_ipv4_visitors_seen_through_a_dual_stack_socket_are_not_grouped_together() -> None:
    mapped = RequestContext(ip_address="::ffff:203.0.113.5").parsed_ip
    assert mapped == ipaddress.ip_address("203.0.113.5")  # not ::ffff:..., whose /64 holds every IPv4 visitor
    other = RequestContext(ip_address="::ffff:198.51.100.7").parsed_ip
    assert mapped is not None and other is not None
    assert ClientNetwork().key(mapped) != ClientNetwork().key(other)


def test_a_request_refused_by_one_key_uses_up_no_other_key() -> None:
    limiter = RateLimiter(max_keys=100, clock=FakeClock())
    for _ in range(2):
        assert limiter.wait_seconds_all([("ip", 10), ("device", 2)]) == 0
    for _ in range(20):  # the device is out: refused, and the IP keeps its 8 remaining
        assert limiter.wait_seconds_all([("ip", 10), ("device", 2)]) == 30
    assert [limiter.wait_seconds("ip", per_minute=10) for _ in range(9)] == [0] * 8 + [6]


def test_the_longest_wait_of_the_keys_is_returned() -> None:
    limiter = RateLimiter(max_keys=100, clock=FakeClock())
    assert limiter.wait_seconds_all([("a", 1), ("b", 2)]) == 0
    assert limiter.wait_seconds_all([("a", 1), ("b", 2)]) == 60


def test_a_bucket_of_any_size_lets_its_whole_burst_through() -> None:
    clock = FakeClock()
    clock.now = 9_876_543.21  # a large monotonic value, where float rounding shows
    for per_minute in (7, 45, 90, 100, 1000):
        limiter = RateLimiter(max_keys=100, clock=clock)
        allowed = 0
        while limiter.wait_seconds("k", per_minute=per_minute) == 0:
            allowed += 1
        assert allowed == per_minute


# ---- POST /scans/verify ------------------------------------------------------------------------

LIMITS = ScanLimits(per_ip_per_minute=5, per_device_per_minute=3, invalid_per_ip=30, invalid_per_device=10,
                    invalid_window_seconds=600)


def test_fake_devices_from_one_ip_are_stopped_by_the_ip_limit() -> None:
    h = ScanServiceHarness(scan_row("INVALID_CODE", matched=False), LIMITS, FakeClock())
    context = RequestContext(ip_address="203.0.113.9")
    for _ in range(5):  # a new made-up device id every time does not help
        h.verify(VerifyRequest(token=TOKEN, device_id=uuid4()), context)
    with pytest.raises(RateLimitedError) as refused:
        h.verify(VerifyRequest(token=TOKEN, device_id=uuid4()), context)
    assert refused.value.retry_after == 12 and refused.value.status_code == 429
    assert len(h.repo.calls) == 5  # the refused scan never reached the database
    h.verify(VerifyRequest(token=TOKEN), RequestContext(ip_address="198.51.100.1"))  # other people are not affected


def test_a_scan_refused_for_its_device_leaves_the_ip_allowance_to_others() -> None:
    h = ScanServiceHarness(scan_row("INVALID_CODE", matched=False), LIMITS, FakeClock())
    context, device = RequestContext(ip_address="203.0.113.9"), uuid4()
    for _ in range(3):
        h.verify(VerifyRequest(token=TOKEN, device_id=device), context)
    for _ in range(10):  # one phone hammering does not use up the shared Wi-Fi's allowance
        with pytest.raises(RateLimitedError):
            h.verify(VerifyRequest(token=TOKEN, device_id=device), context)
    for _ in range(2):  # 5 per IP: 3 used, 2 left for the other phones behind it
        h.verify(VerifyRequest(token=TOKEN, device_id=uuid4()), context)


def test_one_device_is_limited_even_from_many_ips() -> None:
    h = ScanServiceHarness(scan_row("INVALID_CODE", matched=False), LIMITS, FakeClock())
    device = uuid4()
    for n in range(3):
        h.verify(VerifyRequest(token=TOKEN, device_id=device), RequestContext(ip_address=f"198.51.100.{n}"))
    with pytest.raises(RateLimitedError):
        h.verify(VerifyRequest(token=TOKEN, device_id=device), RequestContext(ip_address="198.51.100.200"))


def test_ipv6_addresses_of_one_network_share_a_limit() -> None:
    h = ScanServiceHarness(scan_row("INVALID_CODE", matched=False), LIMITS, FakeClock())
    for n in range(5):
        h.verify(VerifyRequest(token=TOKEN), RequestContext(ip_address=f"2001:db8:7:7::{n + 1}"))
    with pytest.raises(RateLimitedError):
        h.verify(VerifyRequest(token=TOKEN), RequestContext(ip_address="2001:db8:7:7:abcd::1"))


def test_the_query_gets_the_client_network_and_the_wrong_code_limits() -> None:
    h = ScanServiceHarness(scan_row("GENUINE_FIRST_SCAN"), LIMITS, FakeClock())
    h.verify(VerifyRequest(token=TOKEN), RequestContext(ip_address="2001:db8:5:5::42"))
    call = h.repo.calls[0]
    assert call["ip_network"] == "2001:db8:5:5::/64"
    assert (call["ip_invalid_limit"], call["device_invalid_limit"], call["invalid_window_seconds"]) == (30, 10, 600)
    h.verify(VerifyRequest(token=TOKEN), RequestContext())  # no IP known: no IP limit, the device limit still applies
    assert h.repo.calls[1]["ip_network"] is None


@pytest.mark.parametrize(("retry_after", "wording"), [(45, "about 1 minute."), (540, "about 9 minutes.")])
def test_wrong_code_limit_from_the_database_is_a_429(retry_after: int, wording: str) -> None:
    h = ScanServiceHarness(scan_row(None, matched=False, rate_limited=True, retry_after=retry_after), LIMITS)
    with pytest.raises(RateLimitedError) as refused:
        h.verify(VerifyRequest(token=TOKEN), RequestContext(ip_address="203.0.113.9"))
    assert refused.value.retry_after == retry_after and refused.value.message.endswith(wording)


# ---- POST /devices/register -------------------------------------------------------------------

class FakeDeviceRepository:
    def __init__(self) -> None:
        self.calls = 0

    def upsert(self, **p: Any) -> dict[str, Any]:
        self.calls += 1
        return {"device_id": uuid4()}


def test_making_fake_devices_is_limited_per_ip() -> None:
    repo = FakeDeviceRepository()
    service = DeviceService(repo, RateLimiter(max_keys=100, clock=FakeClock()), ClientNetwork(),  # type: ignore[arg-type]
                            per_ip_per_minute=3)
    context = RequestContext(ip_address="203.0.113.9")
    for _ in range(3):
        service.register(DeviceRegisterRequest(device_fingerprint=uuid4().hex), context)
    with pytest.raises(RateLimitedError) as refused:
        service.register(DeviceRegisterRequest(device_fingerprint=uuid4().hex), context)
    assert refused.value.retry_after == 20 and repo.calls == 3
