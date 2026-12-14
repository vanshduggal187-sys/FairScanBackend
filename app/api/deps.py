"""Hands each route its service.

Services are built once at startup (ServiceContainer, stored on app.state), so
these lookups only read an attribute: nothing is constructed per request. The
api layer never imports app.database.
"""

from fastapi import Request

from app.services import AdminAuthService, DeviceService, HealthService, ScanService


class ServiceProvider:
    def health(self, request: Request) -> HealthService:
        return request.app.state.services.health

    def devices(self, request: Request) -> DeviceService:
        return request.app.state.services.devices

    def scans(self, request: Request) -> ScanService:
        return request.app.state.services.scans

    def admin_auth(self, request: Request) -> AdminAuthService:
        return request.app.state.services.admin_auth


provider = ServiceProvider()
