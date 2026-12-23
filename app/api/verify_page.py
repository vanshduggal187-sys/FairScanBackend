import base64
import hashlib
import re
from pathlib import Path
from typing import Annotated

from fastapi import Path as PathParam
from fastapi import Response
from fastapi.responses import HTMLResponse

from app.api.base_controller import BaseController


class VerifyPageController(BaseController):
    """GET /v/{token}: the page a phone opens when it scans a label (`<VERIFY_BASE_URL>/v/<token>`).

    Mounted at the site root, not under /api/v1, because the link is printed on every label. The page is
    the same for every token: its script reads the token from the address and calls POST /api/v1/scans/verify
    on the same origin, so the token never goes into the HTML. Set VERIFY_BASE_URL to this server's https
    address for labels to open it.
    """

    tags = ("public",)
    PAGE = Path(__file__).resolve().parents[1] / "web" / "verify.html"

    def __init__(self) -> None:
        html = self.PAGE.read_text(encoding="utf-8")
        self._body = html.encode("utf-8")
        self._headers = {
            "Content-Security-Policy": self._policy(html),
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",  # the token is in the address: never send it to another site
            "X-Content-Type-Options": "nosniff",
            "X-Robots-Tag": "noindex",
        }
        super().__init__()

    def register_routes(self) -> None:
        self.router.add_api_route(
            "/v/{token}", self.page, methods=["GET"], response_class=HTMLResponse, include_in_schema=False
        )

    def page(self, token: Annotated[str, PathParam(max_length=200)]) -> Response:
        """The page checks the token itself, so a malformed one shows "Not a FairScan code", not JSON."""
        return Response(self._body, media_type="text/html; charset=utf-8", headers=self._headers)

    def _policy(self, html: str) -> str:
        """Allows only this page's own inline script and style (by hash) and calls to this server."""
        scripts = " ".join(self._hash(s) for s in re.findall(r"<script>(.*?)</script>", html, re.DOTALL))
        styles = " ".join(self._hash(s) for s in re.findall(r"<style>(.*?)</style>", html, re.DOTALL))
        return (
            f"default-src 'none'; script-src {scripts}; style-src {styles}; connect-src 'self'; "
            "img-src https: data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
        )

    def _hash(self, source: str) -> str:
        digest = base64.b64encode(hashlib.sha256(source.encode("utf-8")).digest()).decode("ascii")
        return f"'sha256-{digest}'"
