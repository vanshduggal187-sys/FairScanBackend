"""Business logic. Services use repositories from app.database and never hold SQL.

Services receive their collaborators in __init__ (easy to test with fakes).
ServiceContainer builds them all once at startup and the api reads them from it.
"""

from app.services.admin_auth_service import AdminAuthService
from app.services.alert_service import AlertService
from app.services.batch_service import BatchService
from app.services.code_job_service import CodeJobService
from app.services.company_service import CompanyService
from app.services.container import ServiceContainer
from app.services.audit_log_service import AuditLogService
from app.services.customer_user_service import CustomerUserService
from app.services.device_service import DeviceService
from app.services.errors import DeviceBlockedError, ServiceError, ServiceUnavailableError
from app.services.health_service import HealthService
from app.services.page_cursor import PageCursor
from app.services.print_layout_service import PrintLayoutService
from app.services.request_context import RequestContext
from app.services.scan_activity_service import ScanActivityService
from app.services.scan_response_builder import ScanResponseBuilder
from app.services.scan_service import ScanService

__all__ = [
    "AdminAuthService",
    "AlertService",
    "BatchService",
    "CodeJobService",
    "CompanyService",
    "AuditLogService",
    "CustomerUserService",
    "DeviceBlockedError",
    "DeviceService",
    "HealthService",
    "PageCursor",
    "PrintLayoutService",
    "RequestContext",
    "ScanActivityService",
    "ScanResponseBuilder",
    "ScanService",
    "ServiceContainer",
    "ServiceError",
    "ServiceUnavailableError",
]
