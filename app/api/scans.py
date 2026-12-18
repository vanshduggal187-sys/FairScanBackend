from typing import Annotated

from fastapi import Depends, Header, Request

from app.api.base_controller import BaseController
from app.api.deps import provider
from app.schemas.common import ErrorResponse
from app.schemas.scans import VerifyRequest, VerifyResponse
from app.services import ScanService


class ScanController(BaseController):
    prefix = "/scans"
    tags = ("public",)

    def register_routes(self) -> None:
        self.router.add_api_route(
            "/verify",
            self.verify,
            methods=["POST"],
            response_model=VerifyResponse,
            responses={403: {"model": ErrorResponse}, 429: {"model": ErrorResponse}, 503: {"model": ErrorResponse}},
        )

    def verify(
        self,
        body: VerifyRequest,
        request: Request,
        service: Annotated[ScanService, Depends(provider.scans)],
        idempotency_key: Annotated[
            str | None, Header(alias="Idempotency-Key", min_length=16, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
        ] = None,
    ) -> VerifyResponse:
        """Check a scanned code. The result is in the body; a fake code still returns HTTP 200.

        Send an Idempotency-Key: a random value (for example a UUID) made once per scan and sent
        again on every retry of that scan. A retry then gets the original result instead of
        "already scanned".
        """
        return service.verify(body, self.request_context(request), idempotency_key=idempotency_key)
