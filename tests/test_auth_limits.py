"""Request limits on admin signup, login and refresh, and the health check that cannot use up the database."""

import threading
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.security import PasswordHasher
from app.database import DatabaseBusyError
from app.main import FairScanApplication
from app.services import HealthService, ServiceUnavailableError
from app.services.rate_limiter import AuthLimits
from auth_factory import AdminAuthFactory
from test_admin_auth import KEY, LOGIN, SIGNUP, FakeAdminRepository
from test_rate_limits import FakeClock

LIMITS = AuthLimits(signup_per_minute=2, login_per_minute=3, refresh_per_minute=4)
HOME, OFFICE = "203.0.113.5", "198.51.100.7"


class CountingHasher(PasswordHasher):
    """Counts the slow bcrypt steps."""

    def __init__(self) -> None:
        self.work = 0
        super().__init__("unit-test-password-secret-0123456789", rounds=4)
        self.work = 0

    def hash(self, password: str) -> str:
        self.work += 1
        return super().hash(password)

    def verify(self, password: str, password_hash: str | None) -> bool:
        self.work += 1
        return super().verify(password, password_hash)


class Harness:
    def __init__(self) -> None:
        self.repo, self.hasher, self.clock = FakeAdminRepository(), CountingHasher(), FakeClock()
        self.admin_auth = AdminAuthFactory().build(
            KEY, repo=self.repo, passwords=self.hasher, limits=LIMITS, clock=self.clock)
        self._app = FairScanApplication().build()
        self._app.state.services = self

    def post(self, action: str, body: dict[str, Any], ip: str = HOME):  # noqa: ANN201
        client = TestClient(self._app, raise_server_exceptions=False, client=(ip, 50000))
        return client.post(f"/api/v1/admin/auth/{action}", json=body)


@pytest.fixture
def api() -> Harness:
    return Harness()


def assert_limited(res: Any, wait: int) -> None:
    assert (res.status_code, res.json()["error"]["code"]) == (429, "RATE_LIMITED"), res.text
    assert res.headers["Retry-After"] == str(wait)


def test_a_login_flood_is_refused_before_any_password_work(api: Harness) -> None:
    for n in range(3):  # random emails, as a flood sends them
        assert api.post("login", LOGIN | {"email": f"x{n}@fairscans.com"}).status_code == 401
    work, failures = api.hasher.work, len(api.repo.failures)
    assert work == 3
    for _ in range(20):
        assert_limited(api.post("login", LOGIN), 20)
    assert api.hasher.work == work and len(api.repo.failures) == failures  # no bcrypt, no database
    assert api.post("login", LOGIN, ip=OFFICE).status_code == 401  # other networks are not affected
    api.clock.now += 20
    assert api.post("login", LOGIN).status_code == 401  # one more each 60 / 3 seconds
    assert_limited(api.post("login", LOGIN), 20)


def test_signup_flood_is_refused_before_hashing(api: Harness) -> None:
    assert api.post("signup", SIGNUP).status_code == 201
    assert api.post("signup", SIGNUP).status_code == 409
    work = api.hasher.work
    assert_limited(api.post("signup", SIGNUP), 30)
    assert api.hasher.work == work


def test_the_three_endpoints_have_their_own_allowance(api: Harness) -> None:
    for _ in range(2):
        api.post("signup", SIGNUP)
    assert api.post("signup", SIGNUP).status_code == 429
    token = api.post("login", LOGIN)
    assert token.status_code == 200  # signups used up: the same person can still log in
    refresh = {"refresh_token": token.json()["refresh_token"]}
    assert api.post("refresh", refresh).status_code == 200
    for _ in range(3):
        assert api.post("refresh", {"refresh_token": "made.up.token"}).status_code == 401
    assert_limited(api.post("refresh", refresh), 15)
    assert api.post("logout", refresh).status_code == 204  # logging out is never refused


def test_ipv6_and_mapped_addresses_cannot_dodge_the_limit(api: Harness) -> None:
    for n in range(3):  # one home or phone owns a whole /64
        assert api.post("login", LOGIN, ip=f"2001:db8:1:1::{n + 1}").status_code == 401
    assert api.post("login", LOGIN, ip="2001:db8:1:1:ffff::9").status_code == 429
    assert api.post("login", LOGIN, ip="2001:db8:1:2::1").status_code == 401
    for _ in range(3):
        api.post("login", LOGIN)
    assert api.post("login", LOGIN, ip=f"::ffff:{HOME}").status_code == 429  # the same IPv4 address


def test_without_a_known_ip_nobody_shares_one_limit(api: Harness) -> None:
    assert [api.post("login", LOGIN, ip="testclient").status_code for _ in range(10)] == [401] * 10


def test_invalid_bodies_cost_nothing_and_signup_switched_off_says_so(api: Harness) -> None:
    for _ in range(10):
        assert api.post("login", {"email": "x"}).status_code == 422
    assert api.post("login", LOGIN).status_code == 401  # the allowance is still there
    closed = Harness()
    closed.admin_auth = AdminAuthFactory().build(KEY, repo=closed.repo, limits=LIMITS, signup_enabled=False)
    assert [closed.post("signup", SIGNUP).status_code for _ in range(5)] == [403] * 5


def test_parallel_logins_cannot_get_past_the_limit_together(api: Harness) -> None:
    results: list[int] = []
    threads = [threading.Thread(target=lambda: results.append(api.post("login", LOGIN).status_code)) for _ in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(results) == [401] * 3 + [429] * 9 and api.hasher.work == 3


def test_the_service_hands_the_database_what_the_lock_rule_needs(api: Harness) -> None:
    asked: list[dict[str, Any]] = []
    find, start = api.repo.find_for_login, api.repo.start_session
    api.repo.find_for_login = lambda **p: asked.append(p) or find(**p)  # type: ignore[method-assign, func-returns-value]
    api.repo.start_session = lambda **p: asked.append(p) or start(**p)  # type: ignore[method-assign, func-returns-value]
    api.post("signup", SIGNUP)
    (api.repo.admin or {})["lock_exempt"] = True  # locked for strangers, not for this network
    assert api.post("login", LOGIN, ip="2001:db8:1:1::1").status_code == 200
    assert (asked[0]["ip_network"], asked[0]["max_attempts"], asked[0]["lock_seconds"]) == ("2001:db8:1:1::/64", 5, 900)
    assert asked[1]["lock_exempt"] is True
    assert (asked[1]["ip_network"], asked[1]["max_attempts"], asked[1]["lock_seconds"]) == ("2001:db8:1:1::/64", 5, 900)


# ---- GET /health ---------------------------------------------------------------------------------

class FakeHealthRepository:
    def __init__(self) -> None:
        self.pings = 0
        self.answer: bool | Exception = True
        self.gate: threading.Event | None = None  # when set, a ping waits for it
        self.started = threading.Event()

    def ping(self) -> bool:
        self.pings += 1
        self.started.set()
        if self.gate:
            assert self.gate.wait(10)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


class HealthScene:
    def __init__(self) -> None:
        self.repo, self.clock = FakeHealthRepository(), FakeClock()
        self.service = HealthService(self.repo, reuse_seconds=3.0, clock=self.clock)  # type: ignore[arg-type]

    def state(self) -> str:
        try:
            return self.service.check().status
        except DatabaseBusyError:
            return "busy"
        except ServiceUnavailableError:
            return "down"


def test_a_health_flood_asks_the_database_once() -> None:
    scene = HealthScene()
    assert {scene.state() for _ in range(500)} == {"ok"} and scene.repo.pings == 1
    scene.clock.now += 2.9
    scene.state()
    assert scene.repo.pings == 1
    scene.clock.now += 0.2
    assert scene.state() == "ok" and scene.repo.pings == 2


@pytest.mark.parametrize(("answer", "state"), [
    (DatabaseBusyError("pool full"), "busy"), (OSError("gone"), "down"), (False, "down"),
])
def test_failures_are_reported_remembered_shortly_and_recover(answer: Any, state: str) -> None:
    scene = HealthScene()
    scene.repo.answer = answer
    assert [scene.state() for _ in range(5)] == [state] * 5 and scene.repo.pings == 1
    scene.repo.answer = True
    scene.clock.now += 3
    assert scene.state() == "ok"
    scene.repo.answer = answer
    scene.clock.now += 3
    assert scene.state() == state


def test_while_the_database_hangs_others_do_not_wait() -> None:
    scene = HealthScene()
    assert scene.state() == "ok"
    scene.clock.now += 5
    scene.repo.gate, scene.repo.answer = threading.Event(), False
    scene.repo.started.clear()
    slow: list[str] = []
    asking = threading.Thread(target=lambda: slow.append(scene.state()))
    asking.start()
    assert scene.repo.started.wait(10)
    assert [scene.state() for _ in range(50)] == ["ok"] * 50  # the last known state, at once
    assert scene.repo.pings == 2
    scene.repo.gate.set()
    asking.join(10)
    assert slow == ["down"] and scene.state() == "down"


def test_a_check_that_never_returns_is_reported_as_down() -> None:
    """The network to the database drops silently: the check hangs until TCP gives up after about 25 s."""
    scene = HealthScene()
    assert scene.state() == "ok"
    scene.clock.now += 3600  # a quiet hour: the old answer's age says nothing about the database
    scene.repo.gate, scene.repo.answer = threading.Event(), OSError("gone")
    scene.repo.started.clear()
    slow: list[str] = []
    asking = threading.Thread(target=lambda: slow.append(scene.state()))
    asking.start()
    assert scene.repo.started.wait(10)
    scene.clock.now += 4.9
    assert scene.state() == "ok"
    scene.clock.now += 0.2
    assert {scene.state() for _ in range(50)} == {"down"} and scene.repo.pings == 2
    scene.repo.gate.set()
    asking.join(10)
    assert slow == ["down"] and scene.state() == "down"
    scene.repo.answer = True
    scene.clock.now += 3
    assert scene.state() == "ok"  # back as soon as a check succeeds


def test_the_first_callers_share_one_ping() -> None:
    scene = HealthScene()
    scene.repo.gate = threading.Event()
    states: list[str] = []
    threads = [threading.Thread(target=lambda: states.append(scene.state())) for _ in range(8)]
    for thread in threads:
        thread.start()
    assert scene.repo.started.wait(10)
    scene.repo.gate.set()
    for thread in threads:
        thread.join(10)
    assert states == ["ok"] * 8 and scene.repo.pings == 1
