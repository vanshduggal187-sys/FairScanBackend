import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from app.database import DatabaseBusyError, HealthRepository
from app.schemas.common import HealthResponse
from app.services.errors import ServiceUnavailableError

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class HealthReading:
    """What the database answered, and when."""

    outcome: str  # OK, BUSY or DOWN
    taken_at: float


class HealthService:
    """Says whether the API and its database answer.

    The address is public, so the database is asked at most once every `reuse_seconds` and by one
    request at a time; every other request gets the last answer from memory. A flood of health
    checks therefore holds one connection at most, never the ones consumer scans need. A connection that
    died silently can keep that one request waiting for half a minute: once it has waited longer than
    `answer_within_seconds`, the others are told the database is down instead of the last answer.
    """

    def __init__(
        self,
        health: HealthRepository,
        *,
        reuse_seconds: float = 3.0,
        answer_within_seconds: float = 5.0,  # more than the repository waits for a free connection (3 s)
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._health = health
        self._reuse_seconds = reuse_seconds
        self._answer_within = answer_within_seconds
        self._clock = clock
        self._last: HealthReading | None = None  # replaced as a whole, so it can be read without the lock
        self._asking = threading.Lock()
        self._asked_at: float | None = None  # when the running check began

    def check(self) -> HealthResponse:
        outcome = self._reading().outcome
        if outcome == "BUSY":  # reachable but every connection is in use: 503 SERVICE_BUSY, not "not reachable"
            raise DatabaseBusyError("no database connection was free for the health check")
        if outcome != "OK":
            raise ServiceUnavailableError("The database is not reachable.")
        return HealthResponse(status="ok", database="ok")

    def _reading(self) -> HealthReading:
        last = self._last
        if last is None:  # the very first reading: everyone waits for it
            with self._asking:
                return self._last or self._ask()
        if self._clock() - last.taken_at < self._reuse_seconds:
            return last
        # While another request is asking, answer with the last known state instead of waiting for it:
        # waiting requests would fill the worker threads.
        if not self._asking.acquire(blocking=False):
            asked_at, now = self._asked_at, self._clock()
            if asked_at is not None and now - asked_at > self._answer_within:
                return HealthReading(outcome="DOWN", taken_at=now)
            return self._last or last
        try:
            return self._ask()
        finally:
            self._asking.release()

    def _ask(self) -> HealthReading:
        self._asked_at = self._clock()
        try:
            outcome = "OK" if self._health.ping() else "DOWN"
        except DatabaseBusyError:
            outcome = "BUSY"
        except Exception:  # any driver or network error means "not reachable"
            log.exception("database health check failed")
            outcome = "DOWN"
        finally:
            self._asked_at = None
        self._last = reading = HealthReading(outcome=outcome, taken_at=self._clock())
        return reading
