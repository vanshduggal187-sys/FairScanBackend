"""Builds the AdminAuthService the HTTP tests sign in with (fast hashing, limits nobody reaches by accident)."""

from typing import Any

from app.core.security import AccessTokenIssuer, PasswordHasher, RefreshTokenCodec
from app.services import AdminAuthService
from app.services.rate_limiter import AuthLimits, ClientNetwork, RateLimiter


class AdminAuthFactory:
    def build(
        self,
        key: str,
        *,
        repo: Any = None,
        tokens: AccessTokenIssuer | None = None,
        passwords: Any = None,
        limits: AuthLimits | None = None,
        clock: Any = None,
        signup_enabled: bool = True,
    ) -> AdminAuthService:
        return AdminAuthService(
            repo,
            passwords or PasswordHasher("unit-test-password-secret-0123456789", rounds=4),
            tokens or AccessTokenIssuer(key, lifetime_seconds=900),
            RefreshTokenCodec(key),
            RateLimiter(max_keys=1000, **({"clock": clock} if clock else {})),
            ClientNetwork(),
            limits or AuthLimits(signup_per_minute=1000, login_per_minute=1000, refresh_per_minute=1000),
            email_domain="fairscans.com",
            signup_enabled=signup_enabled,
        )
