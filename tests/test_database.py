"""Database behaviour that needs no real database."""

from contextlib import contextmanager

import pytest
from psycopg import OperationalError
from psycopg_pool import PoolTimeout

from app.database import Database, DatabaseBusyError, DatabaseUnavailableError, QueryStore


class LimitedPool:
    """Stands in for a ConnectionPool that can hand out only `size` connections at a time."""

    def __init__(self, size: int) -> None:
        self.free = size
        self.waits: list[float] = []

    @contextmanager
    def connection(self, timeout):  # noqa: ANN001, ANN201
        self.waits.append(timeout)
        if not self.free:
            raise PoolTimeout("couldn't get a connection")
        self.free -= 1
        try:
            yield FakeConnection()
        finally:
            self.free += 1


def test_busy_when_others_use_the_connections_unavailable_when_nobody_does() -> None:
    db = Database("postgresql://unused", QueryStore({}), acquire_timeout_seconds=30)
    db._pool = LimitedPool(1)  # type: ignore[assignment]  # noqa: SLF001
    with db.acquire(), pytest.raises(DatabaseBusyError, match="free within 30 s"), db.acquire():
        pass
    db._pool = pool = LimitedPool(0)  # type: ignore[assignment]  # noqa: SLF001
    with pytest.raises(DatabaseUnavailableError, match="could not connect"), db.waiting_at_most(3):
        pass
    assert pool.waits == [3]


def test_failed_calls_are_not_counted_as_in_use() -> None:
    db = Database("postgresql://unused", QueryStore({}))
    db._pool = LimitedPool(1)  # type: ignore[assignment]  # noqa: SLF001
    with pytest.raises(KeyError), db.acquire():
        raise KeyError
    assert db._in_use == 0  # noqa: SLF001


@pytest.mark.parametrize(("dsn", "ssl", "expected"), [
    ("postgresql://h/db", "", "require"),
    ("postgresql://h/db?sslmode=verify-full", "", None),  # None: the URL's own value is used
    ("postgresql://localhost/db?sslmode=disable", None, None),
    ("postgresql://h/db?sslmode=disable", "verify-full", "verify-full"),
])
def test_sslmode_in_the_url_is_kept(dsn: str, ssl: str | None, expected: str | None) -> None:
    assert Database(dsn, QueryStore({}), ssl=ssl)._connect_options.get("sslmode") == expected  # noqa: SLF001


class FakeConnection:
    pass


class WorkingPool:
    @contextmanager
    def connection(self, timeout):  # noqa: ANN001, ANN201
        yield FakeConnection()


def test_lost_connection_raises_unavailable() -> None:
    db = Database("postgresql://unused", QueryStore({}))
    db._pool = WorkingPool()  # type: ignore[assignment]  # noqa: SLF001
    with pytest.raises(DatabaseUnavailableError):
        with db.acquire():
            raise OperationalError("server closed the connection unexpectedly")
