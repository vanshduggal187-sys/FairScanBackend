from typing import Annotated

from fastapi import Depends, Query, Response

from app.api.base_controller import BaseController
from app.api.deps import provider
from app.schemas.admin_auth import AdminPrincipal
from app.schemas.alerts import AlertListQuery, AlertListResponse
from app.schemas.common import ErrorResponse
from app.services import AlertService


class AdminAlertsController(BaseController):
    prefix = "/admin/alerts"
    tags = ("admin alerts",)

    def register_routes(self) -> None:
        self.router.add_api_route(
            "",
            self.list_alerts,
            methods=["GET"],
            response_model=AlertListResponse,
            responses={code: {"model": ErrorResponse} for code in (401, 422, 500, 503)},
        )

    def list_alerts(
        self,
        query: Annotated[AlertListQuery, Query()],
        response: Response,
        admin: Annotated[AdminPrincipal, Depends(provider.current_admin)],
        service: Annotated[AlertService, Depends(provider.alerts)],
    ) -> AlertListResponse:
        """Fraud alerts, newest first: invalid QR scans, duplicate scans, revoked codes, recalled batches.

        Needs `Authorization: Bearer <access_token>`. Filter with status, alert_type and severity;
        for the next page send the response's next_cursor as `cursor`.
        """
        response.headers["Cache-Control"] = "no-store"
        return service.list_alerts(query)
