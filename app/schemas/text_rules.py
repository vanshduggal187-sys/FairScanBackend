import json
import re
from typing import Any


class StorableText:
    """Refuses NUL characters: Postgres cannot store them, so they would fail there as a server error."""

    def __call__(self, value: str) -> str:
        if "\x00" in value:
            raise ValueError("Must not contain NUL characters.")
        return value


class BlankAsMissing:
    """An optional filter sent empty (?q= from a cleared search box) means no filter, not an error."""

    def __call__(self, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value


class StorableJson:
    """Accepts only JSON that Postgres can store as jsonb and that is at most max_bytes long."""

    _ESCAPED_NUL = re.compile(r"(?<!\\)(?:\\\\)*\\u0000")  # not the harmless text "\\u0000"

    def __init__(self, max_bytes: int) -> None:
        self.max_bytes = max_bytes

    def __call__(self, value: dict[str, Any]) -> dict[str, Any]:
        try:
            text = json.dumps(value, default=str, ensure_ascii=False, allow_nan=False)
            size = len(text.encode("utf-8"))
        except UnicodeEncodeError:
            raise ValueError("Must contain only valid Unicode text.") from None
        except ValueError:
            raise ValueError("Must not contain NaN or infinite numbers.") from None
        if size > self.max_bytes:
            raise ValueError(f"Must be at most {self.max_bytes} bytes as JSON.")
        if self._ESCAPED_NUL.search(text):
            raise ValueError("Must not contain NUL characters.")
        return value
