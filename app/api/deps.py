"""Hands each route its service, and the signed-in admin to the admin routes.

Services are built once at startup (ServiceContainer, stored on app.state), so
these lookups only read an attribute: nothing is constructed per request. The
api layer never imports app.database.
"""

from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.schemas.admin_auth import AdminPrincipal
from app.services import (
    AdminAuthService,
    AlertService,
    BatchService,
    CodeJobService,
    CompanyService,
    AuditLogService,
    CustomerUserService,
    DeviceService,
    HealthService,
    PrintLayoutService,
    ScanActivityService,
    ScanService,
)


class ServiceProvider:
    # Reads "Authorization: Bearer <token>" and adds the Authorize button to /docs.
    # auto_error=False: a missing header gets our own 401 body, not FastAPI's 403.
    bearer = HTTPBearer(auto_error=False, description="The access_token from login or refresh.")

    def health(self, request: Request) -> HealthService:
        return request.app.state.services.health

    def devices(self, request: Request) -> DeviceService:
        return request.app.state.services.devices

    def scans(self, request: Request) -> ScanService:
        return request.app.state.services.scans

    def admin_auth(self, request: Request) -> AdminAuthService:
        return request.app.state.services.admin_auth

    def alerts(self, request: Request) -> AlertService:
        return request.app.state.services.alerts

    def code_jobs(self, request: Request) -> CodeJobService:
        return request.app.state.services.code_jobs

    def print_layouts(self, request: Request) -> PrintLayoutService:
        return request.app.state.services.print_layouts

    def companies(self, request: Request) -> CompanyService:
        return request.app.state.services.companies

    def customer_users(self, request: Request) -> CustomerUserService:
        return request.app.state.services.customer_users

    def audit_logs(self, request: Request) -> AuditLogService:
        return request.app.state.services.audit_logs

    def batches(self, request: Request) -> BatchService:
        return request.app.state.services.batches

    def scan_activity(self, request: Request) -> ScanActivityService:
        return request.app.state.services.scan_activity

    def current_admin(
        self,
        request: Request,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> AdminPrincipal:
        """401 unless the request carries a valid admin access token."""
        return self.admin_auth(request).authenticate(credentials.credentials if credentials else None)


provider = ServiceProvider()
