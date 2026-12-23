class SearchPattern:
    """Turns what an admin typed in a search box into an ILIKE pattern that finds it anywhere in a value.

    %, _ and \\ are matched as themselves, not as wildcards: the queries use \\ as the ESCAPE character.
    """

    def __init__(self) -> None:
        self._escapes = (("\\", "\\\\"), ("%", "\\%"), ("_", "\\_"))  # backslash first, so it is not escaped twice

    def contains(self, text: str | None) -> str | None:
        if text is None:
            return None
        for plain, escaped in self._escapes:
            text = text.replace(plain, escaped)
        return f"%{text}%"
