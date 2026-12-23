"""HTTP routes. Each controller validates input, calls one service and returns its result.

Controllers never import app.database and never contain SQL.
"""

from fastapi import APIRouter

from app.api.admin_alerts import AdminAlertsController
from app.api.admin_auth import AdminAuthController
from app.api.admin_batches import AdminBatchesController
from app.api.admin_code_jobs import AdminCodeJobsController
from app.api.admin_companies import AdminCompaniesController
from app.api.admin_audit_logs import AdminAuditLogsController
from app.api.admin_customer_users import AdminCustomerUsersController
from app.api.admin_scans import AdminScansController
from app.api.base_controller import BaseController
from app.api.devices import DeviceController
from app.api.health import HealthController
from app.api.scans import ScanController


class ApiRouter:
    """Mounts every controller under one versioned prefix."""

    def __init__(self, prefix: str = "/api/v1") -> None:
        self.router = APIRouter(prefix=prefix)
        self.controllers: list[BaseController] = [
            HealthController(),
            DeviceController(),
            ScanController(),
            AdminAuthController(),
            AdminAlertsController(),
            AdminCodeJobsController(),
            AdminCompaniesController(),
            AdminBatchesController(),
            AdminCustomerUsersController(),
            AdminAuditLogsController(),
            AdminScansController(),
        ]
        for controller in self.controllers:
            self.router.include_router(controller.router)


__all__ = ["ApiRouter", "BaseController"]
