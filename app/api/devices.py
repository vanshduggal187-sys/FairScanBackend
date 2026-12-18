from typing import Annotated

from fastapi import Depends, Request

from app.api.base_controller import BaseController
from app.api.deps import provider
from app.schemas.common import ErrorResponse
from app.schemas.devices import DeviceRegisterRequest, DeviceRegisterResponse
from app.services import DeviceService


class DeviceController(BaseController):
    prefix = "/devices"
    tags = ("public",)

    def register_routes(self) -> None:
        self.router.add_api_route(
            "/register",
            self.register,
            methods=["POST"],
            response_model=DeviceRegisterResponse,
            responses={429: {"model": ErrorResponse}, 503: {"model": ErrorResponse}},
        )

    def register(
        self,
        body: DeviceRegisterRequest,
        request: Request,
        service: Annotated[DeviceService, Depends(provider.devices)],
    ) -> DeviceRegisterResponse:
        """Register the verify page's random device ID (or refresh it) and return its device_id."""
        return service.register(body, self.request_context(request))
