"""Shared by the tests that use the real database."""

from collections.abc import Iterator
from contextlib import contextmanager

from app.database import Database


class RollbackSignal(Exception):
    pass


class RolledBack:
    """Runs a block inside one database transaction and always rolls it back."""

    def __init__(self, db: Database) -> None:
        self._db = db

    @contextmanager
    def run(self) -> Iterator[None]:
        try:
            with self._db.transaction():
                yield
                raise RollbackSignal
        except RollbackSignal:
            pass
