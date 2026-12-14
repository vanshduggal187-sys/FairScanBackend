from typing import Annotated

from fastapi import Depends

from app.api.base_controller import BaseController
from app.api.deps import provider
from app.schemas.common import ErrorResponse, HealthResponse
from app.services import HealthService


class HealthController(BaseController):
    tags = ("health",)

    def register_routes(self) -> None:
        self.router.add_api_route(
            "/health",
            self.health,
            methods=["GET"],
            response_model=HealthResponse,
            responses={503: {"model": ErrorResponse}},
        )

    def health(self, service: Annotated[HealthService, Depends(provider.health)]) -> HealthResponse:
        """API is up and the database answers."""
        return service.check()
