import ipaddress
import math
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ScanLimits:
    """The limits on POST /scans/verify (see Settings for what each one means)."""

    per_ip_per_minute: int
    per_device_per_minute: int
    invalid_per_ip: int
    invalid_per_device: int
    invalid_window_seconds: int


@dataclass(frozen=True, slots=True)
class AuthLimits:
    """Requests per minute from one IP network to the admin signup, login and refresh endpoints."""

    signup_per_minute: int
    login_per_minute: int
    refresh_per_minute: int


class RateLimiter:
    """Requests per minute per key (an IP network or a device), kept in this process's memory.

    GCRA, a token bucket stored as one number per key: each key may send `per_minute` requests at
    once and then one every 60 / per_minute seconds. A check costs microseconds and no database
    round trip, so a flood is refused before it can take database connections.

    Each uvicorn worker keeps its own counts: with N workers one key can get up to N times the
    limit. Memory is bounded: past `max_keys` the key used longest ago is forgotten (which only
    gives that key a fresh allowance), so many fake device ids cannot exhaust memory.
    """

    _EPSILON = 1e-6  # seconds

    def __init__(self, *, max_keys: int, clock: Callable[[], float] = time.monotonic) -> None:
        self._max_keys = max_keys
        self._clock = clock
        self._ready_at: OrderedDict[str, float] = OrderedDict()  # key -> when its bucket is full again
        self._lock = threading.Lock()  # sync endpoints run on many threads

    def wait_seconds(self, key: str, *, per_minute: int) -> int:
        """0 and the request is counted, or the whole seconds to wait (the request is not counted)."""
        return self.wait_seconds_all([(key, per_minute)])

    def wait_seconds_all(self, limits: Sequence[tuple[str, int]]) -> int:
        """One request against several keys (e.g. its IP network and its device), each with its own
        per-minute number. Counted on every key only when all allow it, so a request refused by one
        key never uses up another key's allowance. Returns 0, or the longest wait in whole seconds."""
        with self._lock:
            now = self._clock()
            planned: list[tuple[str, float]] = []
            wait = 0.0
            for key, per_minute in limits:
                ready_at = max(self._ready_at.get(key, now), now) + 60.0 / per_minute
                # the bucket holds per_minute requests: past 60 s ahead it is empty. The small margin
                # absorbs float rounding (60 / 7 added 7 times can be a hair over 60).
                over = ready_at - now - 60.0 - self._EPSILON
                if over > 0:
                    wait = max(wait, over)
                planned.append((key, ready_at))
            if wait > 0:
                return max(1, math.ceil(wait))
            for key, ready_at in planned:
                self._ready_at[key] = ready_at
                self._ready_at.move_to_end(key)
            while len(self._ready_at) > self._max_keys:
                self._ready_at.popitem(last=False)
            return 0

    def __len__(self) -> int:
        return len(self._ready_at)


class ClientNetwork:
    """The part of a client IP one person controls: the address itself for IPv4, its /64 for IPv6
    (one home or phone gets a whole /64, so limiting single IPv6 addresses would be useless)."""

    IPV6_PREFIX = 64

    def key(self, ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> str:
        if ip.version == 4:
            return str(ip)
        return str(ipaddress.ip_network(f"{ip}/{self.IPV6_PREFIX}", strict=False))

    def cidr(self, ip: ipaddress.IPv4Address | ipaddress.IPv6Address | None) -> str | None:
        """The same network in Postgres cidr form, matched exactly by idx_scans_invalid_net_time:
        203.0.113.5/32 or 2001:db8:1:2::/64."""
        if ip is None:
            return None
        return str(ipaddress.ip_network(f"{ip}/{32 if ip.version == 4 else self.IPV6_PREFIX}", strict=False))
