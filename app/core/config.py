"""Application settings, read from environment variables or the project's .env file."""

import ipaddress
import re
from pathlib import Path
from typing import Annotated

from pydantic import AfterValidator, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class CommaList:
    """Reads and checks settings that hold several values separated by commas."""

    _ORIGIN = re.compile(r"https?://[A-Za-z0-9.-]+(:[0-9]+)?")

    def split(self, value: str) -> list[str]:
        return [item.strip() for item in value.split(",") if item.strip()]

    def check_origins(self, value: str) -> str:
        for origin in self.split(value):
            if not self._ORIGIN.fullmatch(origin):
                raise ValueError(f"{origin!r} must look like https://admin.example.com, without a path or final slash")
        return value

    def check_networks(self, value: str) -> str:
        for network in self.split(value):
            ipaddress.ip_network(network)  # raises a ValueError that names the wrong entry
        return value


comma_list = CommaList()


class HttpSettings(BaseSettings):
    """Who may call the API. Needed before startup (middleware is fixed when the app is built),
    so it is separate from Settings and every value has a default."""

    model_config = SettingsConfigDict(env_file=PROJECT_ROOT / ".env", env_file_encoding="utf-8", extra="ignore")

    # Web pages on another domain or port that may call this API from a browser, e.g.
    # https://verify.fairscans.com,https://admin.fairscans.com
    cors_allowed_origins: Annotated[str, AfterValidator(comma_list.check_origins)] = ""
    # IPs or networks of our own CDN / load balancer, e.g. 10.0.0.0/8. Only these may say
    # who the real visitor is (X-Forwarded-For). List exactly the proxies in front of the
    # API: anyone in this list can fake a visitor's IP.
    trusted_proxies: Annotated[str, AfterValidator(comma_list.check_networks)] = ""

    @property
    def origins(self) -> list[str]:
        return comma_list.split(self.cors_allowed_origins)

    @property
    def proxies(self) -> list[str]:
        return comma_list.split(self.trusted_proxies)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,  # a secret that is too short must not be printed at startup
    )

    app_name: str = "FairScan API"

    # Postgres connection string (Supabase: Project Settings > Database).
    database_url: SecretStr
    # Connections kept open and warm, so requests do not pay for a new TLS
    # connection to the database.
    db_pool_min_size: int = 2
    db_pool_max_size: int = 10
    # Connections above db_pool_min_size are closed after this many idle seconds.
    db_pool_max_idle_seconds: float = Field(default=300.0, gt=0)
    # Prepared statements kept per connection: a query that keeps running is
    # parsed and planned once per connection, not on every call. Use 0 when
    # DATABASE_URL points at Supabase's transaction pooler (port 6543).
    db_statement_cache_size: int = 100
    # libpq sslmode: disable, allow, prefer, require, verify-ca, verify-full.
    # Empty = the sslmode in DATABASE_URL, or require when the URL has none.
    db_ssl: str = ""
    # Seconds a request waits for a free pooled connection before it gets
    # 503 SERVICE_BUSY.
    db_acquire_timeout_seconds: float = Field(default=30.0, gt=0)
    # Every pooled connection is closed and replaced after this many seconds.
    db_pool_max_lifetime_seconds: float = Field(default=1800.0, gt=0)
    # A pooled connection unused for this many seconds is tested before it is
    # handed out; a dead one is destroyed and replaced. 0 = test every time
    # (one extra round trip per request).
    db_check_idle_seconds: float = Field(default=30.0, ge=0)
    # The server cancels a statement running longer than this (0 = no limit).
    db_statement_timeout_seconds: float = Field(default=30.0, ge=0)
    # The server closes a session left idle inside a transaction longer than
    # this (0 = no limit); the pool then replaces that connection.
    db_idle_in_transaction_timeout_seconds: float = Field(default=60.0, ge=0)

    # Secret used for token_hash = HMAC-SHA256(TOKEN_PEPPER, token). Must never
    # change once labels are printed, or every printed code stops matching.
    token_pepper: SecretStr = Field(min_length=32)

    # Secret mixed into every password before bcrypt. Must never change once admins
    # have signed up, or every password stops working.
    password_secret_key: SecretStr = Field(min_length=32)
    # bcrypt cost: each step up doubles the time of a login (12 = about 0.2 s).
    bcrypt_rounds: int = Field(default=12, ge=10, le=15)

    # Secret that signs access and refresh tokens. Changing it logs every admin out.
    jwt_secret_key: SecretStr = Field(min_length=32)
    access_token_minutes: int = Field(default=15, ge=1, le=60)

    # Admin signup and login accept only emails of this domain.
    admin_email_domain: str = "fairscans.com"
    admin_signup_enabled: bool = True

    # Day boundary for batch expiry (system setting expiry.timezone).
    expiry_timezone: str = "Asia/Kolkata"
