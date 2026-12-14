"""Connection pool and query runner (sync, psycopg 3).

Every method takes a query name from app/queries, never SQL text. Inside
`with db.transaction():` every call made by the same request shares one
connection and commits or rolls back together; a nested transaction() becomes
a savepoint.

FastAPI runs each `def` endpoint on a worker thread, and a request holds a
pooled connection only while a query or a transaction runs. If more requests
need the database at once than the pool has connections, the rest wait for one
to come back; after `acquire_timeout_seconds` they get DatabaseBusyError, which
the api answers with 503.

Stuck or dead connections are destroyed and replaced:
- A connection left unused for `check_idle_seconds` or more is tested before it
  is handed out; if it no longer answers (dropped by the pooler, a router or
  the network), the pool throws it away, opens a new one in the background and
  hands out another. Connections in steady use skip the test (no extra trip).
- A connection that errors (network gone, server closed it) is thrown away
  when it comes back to the pool, and the pool reopens up to `min_size`.
- TCP keepalives notice a silent network drop in about 25 seconds, even in the
  middle of a query, so a request fails instead of hanging forever.
- The server cancels a statement that runs past `statement_timeout_seconds` and
  closes a session left idle inside a transaction past
  `idle_in_transaction_timeout_seconds` (session.configure_session).
- Every connection is replaced after `max_lifetime_seconds`.

Latency: the pool keeps `min_size` connections open (no TLS handshake per
request). psycopg prepares a query on the server once it has run a few times on
a connection, so after that it is only executed, not parsed and planned again.
"""

import json
import threading
import time
import weakref
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from typing import Any

from psycopg import Connection, OperationalError
from psycopg.adapt import PyFormat
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import DictRow, dict_row, tuple_row
from psycopg.types.json import Jsonb, set_json_dumps
from psycopg_pool import ConnectionPool, PoolTimeout

from app.database.errors import DatabaseBusyError, DatabaseUnavailableError
from app.database.query_store import QueryStore


class Database:
    # How long startup waits for the first `min_size` connections. Separate from the
    # per-request acquire timeout: opening one connection alone can take seconds.
    STARTUP_TIMEOUT_SECONDS = 60.0

    def __init__(
        self,
        dsn: str,
        queries: QueryStore,
        *,
        min_size: int = 2,
        max_size: int = 10,
        max_idle_seconds: float = 300.0,
        max_lifetime_seconds: float = 1800.0,
        statement_cache_size: int = 100,
        ssl: str | None = None,
        acquire_timeout_seconds: float = 30.0,
        check_idle_seconds: float = 30.0,
        statement_timeout_seconds: float = 30.0,
        idle_in_transaction_timeout_seconds: float = 60.0,
    ) -> None:
        self._dsn = dsn
        self.queries = queries
        self._min_size = min_size
        self._max_size = max_size
        self._max_idle = max_idle_seconds
        self._max_lifetime = max_lifetime_seconds
        self._timeout = acquire_timeout_seconds
        self._check_idle = check_idle_seconds
        self._statement_cache_size = statement_cache_size
        self._session_limits = {
            "statement_timeout": self._milliseconds(statement_timeout_seconds),
            "idle_in_transaction_timeout": self._milliseconds(idle_in_transaction_timeout_seconds),
        }
        self._connect_options: dict[str, Any] = {
            "autocommit": True,  # each call commits on its own; transaction() groups calls
            "row_factory": dict_row,
            # 0 turns server-side prepared statements off (Supabase transaction pooler, port 6543).
            "prepare_threshold": None if statement_cache_size <= 0 else 5,
            # Give up on a connection attempt that hangs, and notice a dead
            # connection (silent network drop) in about 10 + 5 * 3 = 25 seconds.
            "connect_timeout": 10,
            "keepalives": 1,
            "keepalives_idle": 10,
            "keepalives_interval": 5,
            "keepalives_count": 3,
        }
        if ssl:
            self._connect_options["sslmode"] = ssl
        elif "sslmode" not in conninfo_to_dict(dsn):  # never weaken what the URL asks for
            self._connect_options["sslmode"] = "require"
        self._pool: ConnectionPool[Connection[DictRow]] | None = None
        self._current: ContextVar[Connection[DictRow] | None] = ContextVar(f"db_connection_{id(self)}", default=None)
        # When each pooled connection was last returned, to decide whether it needs a check.
        self._last_used: weakref.WeakKeyDictionary[Connection[DictRow], float] = weakref.WeakKeyDictionary()
        self._in_use = 0  # pooled connections handed out right now
        self._lock = threading.Lock()  # guards _last_used and _in_use

    def connect(self) -> None:
        """Open the pool and wait until `min_size` connections are ready."""
        if self._pool is None:
            pool: ConnectionPool[Connection[DictRow]] = ConnectionPool(
                self._dsn,
                min_size=self._min_size,
                max_size=self._max_size,
                max_idle=self._max_idle,
                max_lifetime=self._max_lifetime,
                timeout=self._timeout,
                kwargs=self._connect_options,
                configure=self._configure_connection,
                check=self._check_connection,
                open=False,
                name="fairscan",
            )
            try:
                pool.open(wait=True, timeout=self.STARTUP_TIMEOUT_SECONDS)  # fails if the database is unreachable
            except BaseException:
                pool.close()  # stop its background threads retrying the connection
                raise
            self._pool = pool

    def close(self) -> None:
        if self._pool is not None:
            self._pool.close()
            self._pool = None

    @contextmanager
    def acquire(self, *, wait_seconds: float | None = None) -> Iterator[Connection[DictRow]]:
        """The current transaction's connection, or a pooled one for a single call.

        Waits at most `wait_seconds` for a free one (default: the acquire timeout). After that:
        DatabaseBusyError when others are using connections, DatabaseUnavailableError when nobody
        is, which means the pool cannot get a working connection at all.
        """
        wait = self._timeout if wait_seconds is None else wait_seconds
        conn = self._current.get()
        if conn is not None:
            yield conn
            return
        if self._pool is None:
            raise RuntimeError("Database.connect() has not been called")
        with ExitStack() as stack:
            try:
                pooled = stack.enter_context(self._pool.connection(timeout=wait))
            except PoolTimeout as exc:  # only the wait for a connection, never the caller's own work
                with self._lock:
                    in_use = self._in_use
                if in_use:
                    raise DatabaseBusyError(f"no database connection free within {wait:g} s") from exc
                raise DatabaseUnavailableError(f"could not connect to the database within {wait:g} s") from exc
            with self._lock:
                self._in_use += 1
            try:
                yield pooled
            except OperationalError as exc:  # connection lost or statement cancelled, not a wrong query
                raise DatabaseUnavailableError("the database did not answer") from exc
            finally:
                self._mark_used(pooled)
                with self._lock:
                    self._in_use -= 1

    @contextmanager
    def waiting_at_most(self, wait_seconds: float) -> Iterator[None]:
        """Calls inside the block share one connection, and the wait for it is limited. Not a transaction."""
        with self.acquire(wait_seconds=wait_seconds) as conn:
            token = self._current.set(conn)
            try:
                yield
            finally:
                self._current.reset(token)

    @contextmanager
    def transaction(self) -> Iterator[None]:
        conn = self._current.get()
        if conn is not None:
            with conn.transaction():  # savepoint inside the outer transaction
                yield
            return
        with self.acquire() as conn, conn.transaction():
            token = self._current.set(conn)
            try:
                yield
            finally:
                self._current.reset(token)

    def fetch_one(self, query_name: str, /, **params: Any) -> dict[str, Any] | None:
        query = self.queries.get(query_name)
        with self.acquire() as conn, conn.cursor() as cur:
            cur.execute(query.sql, query.bind(params))
            return cur.fetchone()

    def fetch_all(self, query_name: str, /, **params: Any) -> list[dict[str, Any]]:
        query = self.queries.get(query_name)
        with self.acquire() as conn, conn.cursor() as cur:
            cur.execute(query.sql, query.bind(params))
            return cur.fetchall()

    def fetch_value(self, query_name: str, /, **params: Any) -> Any:
        """First column of the first row, or None when there is no row."""
        query = self.queries.get(query_name)
        with self.acquire() as conn, conn.cursor(row_factory=tuple_row) as cur:
            cur.execute(query.sql, query.bind(params))
            row = cur.fetchone()
        return row[0] if row is not None else None

    def execute(self, query_name: str, /, **params: Any) -> str:
        """Run a statement that returns no rows; gives the command status, e.g. 'UPDATE 3'."""
        query = self.queries.get(query_name)
        with self.acquire() as conn, conn.cursor() as cur:
            cur.execute(query.sql, query.bind(params))
            return cur.statusmessage or ""

    def _configure_connection(self, conn: Connection[DictRow]) -> None:
        """Runs once for every new connection, before the pool hands it out."""
        # json / jsonb columns already come back as Python objects; also send dicts as jsonb.
        set_json_dumps(self._encode_json, conn)
        conn.adapters.register_dumper(dict, conn.adapters.get_dumper(Jsonb, PyFormat.TEXT))
        if self._statement_cache_size > 0:
            conn.prepared_max = self._statement_cache_size
        self._execute_on("session.configure_session", conn, **self._session_limits)
        self._mark_used(conn)

    def _check_connection(self, conn: Connection[DictRow]) -> None:
        """Runs when the pool hands a connection out. Raising makes the pool destroy it and try another."""
        with self._lock:
            last_used = self._last_used.get(conn, 0.0)
        if time.monotonic() - last_used >= self._check_idle:
            ConnectionPool.check_connection(conn)  # one empty round trip; raises if the connection is dead

    def _execute_on(self, query_name: str, conn: Connection[DictRow], /, **params: Any) -> None:
        query = self.queries.get(query_name)
        with conn.cursor() as cur:
            cur.execute(query.sql, query.bind(params))

    def _mark_used(self, conn: Connection[DictRow]) -> None:
        with self._lock:
            self._last_used[conn] = time.monotonic()

    def _milliseconds(self, seconds: float) -> str:
        return str(max(0, round(seconds * 1000)))

    def _encode_json(self, value: Any) -> str:
        return json.dumps(value, default=str, separators=(",", ":"))
