from typing import Any, NoReturn
from uuid import uuid4

from app.core.security import AccessTokenIssuer, PasswordHasher, RefreshTokenCodec
from app.database import AdminAuthRepository
from app.schemas.admin_auth import (
    AdminLoginRequest,
    AdminPrincipal,
    AdminProfile,
    AdminRefreshRequest,
    AdminSignupRequest,
    AdminTokenResponse,
)
from app.services.errors import (
    AccountDisabledError,
    AccountExistsError,
    EmailDomainNotAllowedError,
    EmailTakenError,
    InvalidAccessTokenError,
    InvalidCredentialsError,
    InvalidRefreshTokenError,
    PhoneTakenError,
    RateLimitedError,
    SignupDisabledError,
)
from app.services.rate_limiter import AuthLimits, ClientNetwork, RateLimiter
from app.services.request_context import RequestContext


class AdminAuthService:
    """Signup, login, token refresh, logout and access token checks for FairScan staff (platform_admins).

    Guessing and floods: each IP network may send a few requests per minute, counted in memory before
    any password work (bcrypt is slow on purpose). MAX_FAILED_LOGINS wrong passwords lock the account,
    except for networks its owner logged in from lately: those keep an allowance of their own, so a
    stranger who keeps the account locked does not keep its owner out.
    """

    USER_TYPE = "platform_admin"
    SIGNUP_ROLE = "VIEWER"  # least privilege: anyone who signs up can only read
    MAX_FAILED_LOGINS = 5
    LOCK_SECONDS = 15 * 60
    KNOWN_NETWORK_SECONDS = 30 * 24 * 60 * 60
    SESSION_SECONDS = 12 * 60 * 60

    def __init__(
        self,
        admins: AdminAuthRepository,
        passwords: PasswordHasher,
        access_tokens: AccessTokenIssuer,
        refresh_tokens: RefreshTokenCodec,
        limiter: RateLimiter,
        network: ClientNetwork,
        limits: AuthLimits,
        *,
        email_domain: str,
        signup_enabled: bool,
    ) -> None:
        self._admins = admins
        self._passwords = passwords
        self._access_tokens = access_tokens
        self._refresh_tokens = refresh_tokens
        self._limiter = limiter
        self._network = network
        self._limits = limits
        self._email_domain = email_domain.lower()
        self._signup_enabled = signup_enabled

    def signup(self, request: AdminSignupRequest, context: RequestContext) -> AdminProfile:
        if not self._signup_enabled:
            raise SignupDisabledError("Admin signup is turned off.")
        self._check_request_rate("signup", self._limits.signup_per_minute, context)
        self._check_domain(request.email)
        row = self._admins.create_admin(
            first_name=request.first_name,
            last_name=request.last_name,
            full_name=f"{request.first_name} {request.last_name}",
            phone=request.phone_number,
            email=request.email,
            role=self.SIGNUP_ROLE,
            password_hash=self._passwords.hash(request.password.get_secret_value()),
            ip_address=context.parsed_ip,
            request_id=context.request_id,
        )
        if row["email_taken"] and row["phone_taken"]:
            raise AccountExistsError("An account with this email and phone number already exists.")
        if row["email_taken"]:
            raise EmailTakenError("An account with this email already exists.")
        if row["phone_taken"]:
            raise PhoneTakenError("An account with this phone number already exists.")
        if row["platform_admin_id"] is None:  # someone took the email or phone at the same moment
            raise AccountExistsError("An account with this email or phone number already exists.")
        return self._profile(row)

    def login(self, request: AdminLoginRequest, context: RequestContext) -> AdminTokenResponse:
        self._check_request_rate("login", self._limits.login_per_minute, context)
        self._check_domain(request.email)
        ip_network = self._network.cidr(context.parsed_ip)
        account = self._admins.find_for_login(
            email=request.email,
            ip_network=ip_network,
            max_attempts=self.MAX_FAILED_LOGINS,
            lock_seconds=self.LOCK_SECONDS,
            known_seconds=self.KNOWN_NETWORK_SECONDS,
        ) or {}
        password_hash = account.get("password_hash")
        matches = self._passwords.verify(request.password.get_secret_value(), password_hash)
        if not matches or account["is_locked"]:
            self._reject(account, context)
        if account["status"] != "ACTIVE":  # only said to someone who knows the password
            raise AccountDisabledError("This account is not active. Please contact a FairScan administrator.")

        session_id = uuid4()
        refresh_token = self._refresh_tokens.generate(session_id)
        row = self._admins.start_session(
            platform_admin_id=account["platform_admin_id"],
            password_hash=password_hash,
            lock_exempt=account["lock_exempt"],
            ip_network=ip_network,
            max_attempts=self.MAX_FAILED_LOGINS,
            lock_seconds=self.LOCK_SECONDS,
            session_id=session_id,
            refresh_token_hash=self._refresh_tokens.hash(refresh_token),
            session_seconds=self.SESSION_SECONDS,
            ip_address=context.parsed_ip,
            user_agent=context.trimmed_user_agent,
            request_id=context.request_id,
        )
        if row is None:  # locked, disabled or changed while the password was being checked
            raise self._invalid_credentials()
        return self._tokens(row, refresh_token)

    def refresh(self, request: AdminRefreshRequest, context: RequestContext) -> AdminTokenResponse:
        self._check_request_rate("refresh", self._limits.refresh_per_minute, context)
        old_token = request.refresh_token.get_secret_value()
        session_id = self._refresh_tokens.session_id(old_token)
        row = None
        if session_id is not None:
            new_token = self._refresh_tokens.generate(session_id)
            row = self._admins.rotate_session(
                session_id=session_id,
                old_token_hash=self._refresh_tokens.hash(old_token),
                new_token_hash=self._refresh_tokens.hash(new_token),
                ip_address=context.parsed_ip,
                request_id=context.request_id,
            )
        if row is None:
            raise InvalidRefreshTokenError("Your session has ended. Please log in again.")
        return self._tokens(row, new_token)

    def logout(self, request: AdminRefreshRequest, context: RequestContext) -> None:
        """End the session the token belongs to. Logging out again is not an error."""
        session_id = self._refresh_tokens.session_id(request.refresh_token.get_secret_value())
        if session_id is None:
            raise InvalidRefreshTokenError("This refresh token is not valid.")
        self._admins.end_session(
            session_id=session_id,
            ip_address=context.parsed_ip,
            request_id=context.request_id,
        )

    def authenticate(self, access_token: str | None) -> AdminPrincipal:
        """The admin an access token belongs to. Checks the signature, expiry and token type only,
        so it costs no database round trip: a logged-out token keeps working until it expires
        (at most the access token lifetime), which is why the page deletes both tokens on logout."""
        claims = self._access_tokens.read(access_token) if access_token else None
        if claims is None or claims["typ"] != self.USER_TYPE:
            raise InvalidAccessTokenError("Please log in again.")
        try:
            return AdminPrincipal(platform_admin_id=claims["sub"], session_id=claims["sid"], role=claims["role"])
        except ValueError:  # signed here but malformed claims
            raise InvalidAccessTokenError("Please log in again.") from None

    def _check_request_rate(self, action: str, per_minute: int, context: RequestContext) -> None:
        ip = context.parsed_ip
        if ip is None:  # the server reports no IP: nothing to count by
            return
        wait = self._limiter.wait_seconds(f"admin-{action}-ip:{self._network.key(ip)}", per_minute=per_minute)
        if wait:
            raise RateLimitedError(f"Too many requests. Please wait {wait} seconds and try again.", retry_after=wait)

    def _check_domain(self, email: str) -> None:
        if email.rpartition("@")[2] != self._email_domain:
            raise EmailDomainNotAllowedError(f"Use your @{self._email_domain} email address.")

    def _reject(self, account: dict[str, Any], context: RequestContext) -> NoReturn:
        """Same answer and same work for a wrong password, an unknown email and a locked account,
        so a caller cannot find out which accounts exist."""
        self._admins.record_failed_login(
            platform_admin_id=account.get("platform_admin_id"),
            lock_exempt=account.get("lock_exempt", False),
            max_attempts=self.MAX_FAILED_LOGINS,
            lock_seconds=self.LOCK_SECONDS,
            ip_address=context.parsed_ip,
            request_id=context.request_id,
        )
        raise self._invalid_credentials()

    def _invalid_credentials(self) -> InvalidCredentialsError:
        return InvalidCredentialsError(
            f"Invalid email or password. After {self.MAX_FAILED_LOGINS} wrong attempts "
            f"an account is locked for {self.LOCK_SECONDS // 60} minutes."
        )

    def _tokens(self, row: dict[str, Any], refresh_token: str) -> AdminTokenResponse:
        return AdminTokenResponse(
            access_token=self._access_tokens.issue(
                user_id=row["platform_admin_id"],
                user_type=self.USER_TYPE,
                session_id=row["session_id"],
                role=row["role"],
            ),
            expires_in=self._access_tokens.lifetime_seconds,
            refresh_token=refresh_token,
            refresh_expires_at=row["session_expires_at"],
            admin=self._profile(row),
        )

    def _profile(self, row: dict[str, Any]) -> AdminProfile:
        return AdminProfile(
            platform_admin_id=row["platform_admin_id"],
            first_name=row["first_name"],
            last_name=row["last_name"],
            email=row["email"],
            phone_number=row["phone"],
            role=row["role"],
            status=row["status"],
            created_at=row["created_at"],
        )
