from typing import Annotated

from fastapi import Depends, Query, Response

from app.api.base_controller import BaseController
from app.api.deps import provider
from app.schemas.admin_auth import AdminPrincipal
from app.schemas.audit_logs import AuditLogListResponse, AuditLogQuery
from app.schemas.common import ErrorResponse
from app.services import AuditLogService


class AdminAuditLogsController(BaseController):
    """The Audit Log screen: who did what, and when, across the admin panel."""

    def __init__(self) -> None:
        self.prefix = "/admin/audit-logs"
        self.tags = ("admin audit log",)
        super().__init__()

    def register_routes(self) -> None:
        self.router.add_api_route(
            "",
            self.list_logs,
            methods=["GET"],
            response_model=AuditLogListResponse,
            responses={code: {"model": ErrorResponse} for code in (401, 403, 422, 500, 503)},
        )

    def list_logs(
        self,
        query: Annotated[AuditLogQuery, Query()],
        response: Response,
        admin: Annotated[AdminPrincipal, Depends(provider.current_admin)],
        service: Annotated[AuditLogService, Depends(provider.audit_logs)],
    ) -> AuditLogListResponse:
        """Every audit entry, newest first, 15 per page by default: the action, who did it, the company,
        the record changed, its values before and after, the IP address and the request id.

        SUPER_ADMIN only (403 ROLE_NOT_ALLOWED for every other role, and for an admin demoted or disabled
        since login). Filters combine: action, actor_type, actor_id, brand_id, entity_type, entity_id,
        from_date / to_date (days in India time, both included). A filter that matches nothing is an empty
        list. For the next page send next_cursor as `cursor`.
        """
        response.headers["Cache-Control"] = "no-store"  # emails and IP addresses of other admins
        return service.list_logs(query, admin)
