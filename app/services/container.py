"""Builds every repository and service once, at startup.

They hold no per-request state, so one shared instance of each serves every
request: no objects are built while a request is being served. The api layer
reads services from here, so it never has to import app.database.
"""

from app.core.config import Settings
from app.core.security import AccessTokenIssuer, PasswordHasher, RefreshTokenCodec, TokenHasher
from app.database import (
    AdminAuthRepository,
    AlertRepository,
    Database,
    DeviceRepository,
    HealthRepository,
    ScanRepository,
)
from app.services.admin_auth_service import AdminAuthService
from app.services.alert_service import AlertService
from app.services.device_service import DeviceService
from app.services.health_service import HealthService
from app.services.scan_response_builder import ScanResponseBuilder
from app.services.scan_service import ScanService


class ServiceContainer:
    def __init__(self, db: Database, settings: Settings) -> None:
        self.health = HealthService(HealthRepository(db))
        self.devices = DeviceService(DeviceRepository(db))
        self.scans = ScanService(
            ScanRepository(db),
            TokenHasher(settings.token_pepper.get_secret_value()),
            ScanResponseBuilder(settings.expiry_timezone),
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
            email_domain=settings.admin_email_domain,
            signup_enabled=settings.admin_signup_enabled,
        )
        self.alerts = AlertService(AlertRepository(db))
