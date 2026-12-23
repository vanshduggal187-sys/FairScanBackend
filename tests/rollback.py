"""Shared by the tests that use the real database."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from app.database import Database


class RollbackSignal(Exception):
    pass


class PendingMigrations:
    """Runs the newest migrations inside the test's transaction while they are not live yet, so they are
    checked before they are applied (and rolled back with the test). Does nothing once they are live."""

    def __init__(self, db: Database) -> None:
        self._db = db
        self._folder = Path(__file__).resolve().parents[1] / "supabase/migrations"
        self._is_live = {
            "20261219150000_group_label_alerts.sql":
                "SELECT bool_or(strpos(prosrc, 'last_scan_result') > 0) AS live FROM pg_proc WHERE proname = 'fn_verify_scan'",
            "20261219151000_code_job_key_reuse.sql":
                "SELECT bool_or(strpos(prosrc, 'KEY_REUSED') > 0) AS live FROM pg_proc WHERE proname = 'fn_create_code_job'",
            "20261223090000_scan_activity_index.sql":
                "SELECT count(*) > 0 AS live FROM pg_indexes WHERE schemaname = 'public' AND indexname = 'idx_scans_time_id'",
            "20261223120000_audit_log_index.sql":
                "SELECT count(*) > 0 AS live FROM pg_indexes WHERE schemaname = 'public' AND indexname = 'idx_audit_time_id'",
            "20261224090000_alert_status_change.sql":
                "SELECT count(*) > 0 AS live FROM pg_proc WHERE proname = 'fn_change_alert_status'",
        }

    def apply(self) -> list[str]:
        applied = []
        with self._db.acquire() as conn:
            for name, check in self._is_live.items():
                row = conn.execute(check).fetchone()
                if row and not row["live"]:
                    conn.execute("SET LOCAL lock_timeout = '10s'")
                    conn.execute((self._folder / name).read_text(encoding="utf-8"))
                    applied.append(name)
        return applied


class RolledBack:
    """Runs a block inside one database transaction and always rolls it back."""

    def __init__(self, db: Database) -> None:
        self._db = db

    @contextmanager
    def run(self) -> Iterator[None]:
        try:
            with self._db.transaction():
                PendingMigrations(self._db).apply()
                yield
                raise RollbackSignal
        except RollbackSignal:
            pass
