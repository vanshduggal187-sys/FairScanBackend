from typing import Annotated
from uuid import UUID

from fastapi import Depends, Path, Query, Request, Response

from app.api.base_controller import BaseController
from app.api.deps import provider
from app.schemas.admin_auth import AdminPrincipal
from app.schemas.alerts import AlertItem, AlertListQuery, AlertListResponse, AlertStatusChange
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
        self.router.add_api_route(
            "/{alert_id}",
            self.change_status,
            methods=["PATCH"],
            response_model=AlertItem,
            responses={code: {"model": ErrorResponse} for code in (401, 403, 404, 409, 422, 500, 503)},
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

    def change_status(
        self,
        alert_id: Annotated[UUID, Path(description="alert_id from the alert list")],
        body: AlertStatusChange,
        request: Request,
        response: Response,
        admin: Annotated[AdminPrincipal, Depends(provider.current_admin)],
        service: Annotated[AlertService, Depends(provider.alerts)],
    ) -> AlertItem:
        """Set an alert's status: OPEN, ACKNOWLEDGED or RESOLVED. Any may follow any, so a resolved alert can
        be reopened. Returns the alert as the list shows it; setting the status it already has changes nothing.

        SUPER_ADMIN, OPERATIONS and SUPPORT (403 ROLE_NOT_ALLOWED for VIEWER, and for an admin demoted or
        disabled since login). 404 ALERT_NOT_FOUND for an unknown alert_id. 409 OPEN_ALERT_EXISTS when reopening
        an invalid-code alert while a newer open alert of the same device or IP address is collecting its scans.
        Every change is in the audit log.
        """
        response.headers["Cache-Control"] = "no-store"
        return service.change_status(alert_id, body, admin, self.request_context(request))
