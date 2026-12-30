"""Builds every repository and service once, at startup.

They hold no per-request state, so one shared instance of each serves every
request: no objects are built while a request is being served. The api layer
reads services from here, so it never has to import app.database.
"""

from app.core.config import Settings
from app.core.labels import QrLabelRenderer
from app.core.security import (
    AccessTokenIssuer,
    LabelTokenGenerator,
    PasswordHasher,
    RefreshTokenCodec,
    TokenHasher,
)
from app.database import (
    AdminAuthRepository,
    AlertRepository,
    BatchRepository,
    CodeJobRepository,
    CompanyRepository,
    AuditLogRepository,
    CustomerUserRepository,
    Database,
    DeviceRepository,
    HealthRepository,
    ScanActivityRepository,
    ScanRepository,
)
from app.services.admin_auth_service import AdminAuthService
from app.services.alert_service import AlertService
from app.services.batch_service import BatchService
from app.services.code_job_service import CodeJobService
from app.services.company_service import CompanyService
from app.services.audit_log_service import AuditLogService
from app.services.customer_user_service import CustomerUserService
from app.services.device_service import DeviceService
from app.services.health_service import HealthService
from app.services.label_pack import LabelPackBuilder
from app.services.label_layout import LabelLayoutPlanner
from app.services.label_pdf import LabelPdfBuilder, SheetMarks, TestPageBuilder
from app.services.page_cursor import PageCursor
from app.services.print_layout_service import PrintLayoutService
from app.services.rate_limiter import AuthLimits, ClientNetwork, RateLimiter, ScanLimits
from app.services.scan_activity_service import ScanActivityService
from app.services.scan_response_builder import ScanResponseBuilder
from app.services.scan_service import ScanService


class ServiceContainer:
    def __init__(self, db: Database, settings: Settings) -> None:
        self.health = HealthService(HealthRepository(db))
        limiter = RateLimiter(max_keys=settings.rate_limit_max_keys)  # one per worker process, shared by its threads
        network = ClientNetwork()
        self.devices = DeviceService(
            DeviceRepository(db), limiter, network, per_ip_per_minute=settings.device_register_limit_per_ip_per_minute
        )
        token_hasher = TokenHasher(settings.token_pepper.get_secret_value())  # labels and scans share it
        self.scans = ScanService(
            ScanRepository(db),
            token_hasher,
            ScanResponseBuilder(settings.expiry_timezone),
            limiter,
            network,
            ScanLimits(
                per_ip_per_minute=settings.scan_limit_per_ip_per_minute,
                per_device_per_minute=settings.scan_limit_per_device_per_minute,
                invalid_per_ip=settings.invalid_scan_limit_per_ip,
                invalid_per_device=settings.invalid_scan_limit_per_device,
                invalid_window_seconds=settings.invalid_scan_window_seconds,
            ),
            expiry_timezone=settings.expiry_timezone,
        )
        self.admin_auth = AdminAuthService(
            AdminAuthRepository(db),
            PasswordHasher(settings.password_secret_key.get_secret_value(), rounds=settings.bcrypt_rounds),
            AccessTokenIssuer(
                settings.jwt_secret_key.get_secret_value(),
                lifetime_seconds=settings.access_token_minutes * 60,
            ),
            RefreshTokenCodec(settings.jwt_secret_key.get_secret_value()),
            limiter,
            network,
            AuthLimits(
                signup_per_minute=settings.admin_signup_limit_per_ip_per_minute,
                login_per_minute=settings.admin_login_limit_per_ip_per_minute,
                refresh_per_minute=settings.admin_refresh_limit_per_ip_per_minute,
            ),
            email_domain=settings.admin_email_domain,
            signup_enabled=settings.admin_signup_enabled,
        )
        cursor = PageCursor()  # list pages of the admin panel
        self.alerts = AlertService(AlertRepository(db), cursor)
        self.companies = CompanyService(CompanyRepository(db), cursor)
        self.customer_users = CustomerUserService(CustomerUserRepository(db), cursor)
        self.audit_logs = AuditLogService(AuditLogRepository(db), cursor, timezone=settings.expiry_timezone)
        self.batches = BatchService(BatchRepository(db), cursor, expiry_timezone=settings.expiry_timezone)
        self.scan_activity = ScanActivityService(
            ScanActivityRepository(db), cursor, timezone=settings.expiry_timezone
        )
        renderer = QrLabelRenderer(qr_size_mm=settings.label_qr_size_mm)  # the default size; a request may choose
        label_tokens = LabelTokenGenerator()
        planner = LabelLayoutPlanner(renderer, label_tokens, verify_base_url=settings.verify_base_url)
        marks = SheetMarks()
        self.code_jobs = CodeJobService(
            CodeJobRepository(db),
            cursor,
            label_tokens,
            token_hasher,
            renderer,
            LabelPackBuilder(renderer, timezone=settings.expiry_timezone),
            LabelPdfBuilder(renderer, marks, timezone=settings.expiry_timezone),
            planner,
            verify_base_url=settings.verify_base_url,
            max_quantity=settings.code_job_max_quantity,
            timezone=settings.expiry_timezone,
        )
        self.print_layouts = PrintLayoutService(
            planner, TestPageBuilder(marks, timezone=settings.expiry_timezone),
            max_quantity=settings.code_job_max_quantity,
        )
