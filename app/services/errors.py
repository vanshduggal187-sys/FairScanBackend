class ServiceError(Exception):
    """An expected failure the api turns into an HTTP error with a stable code."""

    status_code = 400
    code = "BAD_REQUEST"
    retry_after: int | None = None  # seconds; sent as the Retry-After header when set
    fields: tuple[tuple[str, str], ...] = ()  # (field, message) of each wrong field

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class FieldNotValidError(ServiceError):
    """A field only the service can judge (e.g. against today's date), reported like any other 422."""

    status_code = 422
    code = "VALIDATION_ERROR"

    def __init__(self, field: str, message: str) -> None:
        super().__init__("Some fields are missing or not valid.")
        self.fields = ((field, message),)


class RateLimitedError(ServiceError):
    status_code = 429
    code = "RATE_LIMITED"

    def __init__(self, message: str, *, retry_after: int) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class DeviceBlockedError(ServiceError):
    status_code = 403
    code = "DEVICE_BLOCKED"


class ServiceUnavailableError(ServiceError):
    status_code = 503
    code = "SERVICE_UNAVAILABLE"


class EmailDomainNotAllowedError(ServiceError):
    status_code = 403
    code = "EMAIL_DOMAIN_NOT_ALLOWED"


class SignupDisabledError(ServiceError):
    status_code = 403
    code = "SIGNUP_DISABLED"


class EmailTakenError(ServiceError):
    status_code = 409
    code = "EMAIL_ALREADY_REGISTERED"


class PhoneTakenError(ServiceError):
    status_code = 409
    code = "PHONE_ALREADY_REGISTERED"


class AccountExistsError(ServiceError):
    status_code = 409
    code = "ACCOUNT_ALREADY_EXISTS"


class InvalidCredentialsError(ServiceError):
    status_code = 401
    code = "INVALID_CREDENTIALS"


class AccountDisabledError(ServiceError):
    status_code = 403
    code = "ACCOUNT_NOT_ACTIVE"


class InvalidRefreshTokenError(ServiceError):
    status_code = 401
    code = "INVALID_REFRESH_TOKEN"


class InvalidAccessTokenError(ServiceError):
    status_code = 401
    code = "INVALID_ACCESS_TOKEN"


class InvalidCursorError(ServiceError):
    status_code = 422
    code = "INVALID_CURSOR"


class RoleNotAllowedError(ServiceError):
    status_code = 403
    code = "ROLE_NOT_ALLOWED"


class QuantityTooLargeError(ServiceError):
    status_code = 422
    code = "QUANTITY_TOO_LARGE"


class ProductNotFoundError(ServiceError):
    status_code = 404
    code = "PRODUCT_NOT_FOUND"


class BatchNotFoundError(ServiceError):
    status_code = 404
    code = "BATCH_NOT_FOUND"


class BatchNumberTakenError(ServiceError):
    status_code = 409
    code = "BATCH_NUMBER_TAKEN"


class LabelsNotAllowedError(ServiceError):
    """The product, batch or brand may not receive new labels (inactive, recalled or closed)."""

    status_code = 409
    code = "LABEL_GENERATION_BLOCKED"


class SerialRangeUnavailableError(ServiceError):
    status_code = 409
    code = "SERIAL_RANGE_UNAVAILABLE"


class PrintFileFailedError(ServiceError):
    """The labels exist, but their print file could not be made: the job must be revoked. Never expected."""

    status_code = 500
    code = "PRINT_FILE_FAILED"


class CodeJobRepeatedError(ServiceError):
    """This Idempotency-Key already made a job; its print file cannot be sent a second time."""

    status_code = 409
    code = "CODE_JOB_ALREADY_CREATED"


class CodeJobCancelledError(ServiceError):
    """This Idempotency-Key made a job that was revoked since."""

    status_code = 409
    code = "CODE_JOB_CANCELLED"


class IdempotencyKeyReusedError(ServiceError):
    """This Idempotency-Key already made a job for other labels than the ones asked for now."""

    status_code = 409
    code = "IDEMPOTENCY_KEY_REUSED"


class CodeJobNotFoundError(ServiceError):
    status_code = 404
    code = "CODE_JOB_NOT_FOUND"


class BrandNotFoundError(ServiceError):
    status_code = 404
    code = "BRAND_NOT_FOUND"


class ScanNotFoundError(ServiceError):
    status_code = 404
    code = "SCAN_NOT_FOUND"


class AlertNotFoundError(ServiceError):
    status_code = 404
    code = "ALERT_NOT_FOUND"


class AlertAlreadyOpenError(ServiceError):
    status_code = 409
    code = "OPEN_ALERT_EXISTS"
