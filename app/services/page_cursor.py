import base64
import binascii
import json
from collections.abc import Callable
from datetime import datetime
from typing import Any

from app.services.errors import InvalidCursorError


class PageCursor:
    """Where the next page of a list starts: the sort values of the last row shown.

    The client gets it as an opaque string and sends it back unchanged. It holds no secret: a changed
    cursor can only move the start of the page, every value is parsed before it reaches a query, and
    anything malformed is refused with 422 INVALID_CURSOR.
    """

    def __init__(self, *, max_text_length: int = 500) -> None:
        self._max_text_length = max_text_length
        self._message = "This page link is not valid. Load the list again from the start."

    def encode(self, *values: str) -> str:
        raw = json.dumps(list(values), ensure_ascii=False, separators=(",", ":"))
        return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii").rstrip("=")

    def decode(self, cursor: str, *parsers: Callable[[str], Any]) -> tuple[Any, ...]:
        """One value per parser, each turned into its type by its parser (e.g. UUID, self.text)."""
        try:
            raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode("utf-8")
            values = json.loads(raw)
            if not isinstance(values, list) or len(values) != len(parsers):
                raise ValueError("wrong shape")
            return tuple(parse(self._string(value)) for parse, value in zip(parsers, values, strict=True))
        # json and UTF-8 errors are ValueErrors too; deeply nested JSON ("[[[[...") is a RecursionError
        except (binascii.Error, ValueError, RecursionError):
            raise InvalidCursorError(self._message) from None

    def text(self, value: str) -> str:
        """A sort value that is text: storable in Postgres and of a sane length."""
        if "\x00" in value or len(value) > self._max_text_length:
            raise ValueError("not a sort value")
        value.encode("utf-8")  # a lone surrogate (JSON "\ud800") cannot reach Postgres: UnicodeEncodeError
        return value

    def moment(self, value: str) -> datetime:
        """A sort value that is a time with its zone."""
        moment = datetime.fromisoformat(value)
        if moment.tzinfo is None:
            raise ValueError("a page position needs a time zone")
        return moment

    def _string(self, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("not a string")
        return value
