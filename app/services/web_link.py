from urllib.parse import urlsplit


class WebLinkFilter:
    """Lets only http(s) links out of the API: a javascript: or data: URL saved in the catalog would
    otherwise run in the browser of whoever opens it, admin or consumer."""

    def __init__(self) -> None:
        self._schemes = frozenset({"https", "http"})

    def clean(self, url: str | None) -> str | None:
        """The link without spaces around it, or None when it is empty, broken or not a web link."""
        if not url:
            return None
        link = url.strip()
        try:
            parts = urlsplit(link)
        except ValueError:  # e.g. a broken IPv6 host
            return None
        return link if parts.scheme.lower() in self._schemes and parts.netloc else None
