from decimal import Decimal
from ipaddress import IPv4Address, IPv6Address
from typing import Any

from app.core.security import TokenHasher
from app.database import ScanRepository
from app.schemas.scans import Location, VerifyRequest, VerifyResponse
from app.services.errors import DeviceBlockedError, RateLimitedError
from app.services.rate_limiter import ClientNetwork, RateLimiter, ScanLimits
from app.services.request_context import RequestContext
from app.services.scan_response_builder import ScanResponseBuilder


class ScanService:
    """Verify a scanned code. One database round trip per scan."""

    # fn_verify_scan looks for this metadata key to recognise a retry of the same scan.
    IDEMPOTENCY_FIELD = "idempotency_key"

    def __init__(
        self,
        scans: ScanRepository,
        hasher: TokenHasher,
        responses: ScanResponseBuilder,
        limiter: RateLimiter,
        network: ClientNetwork,
        limits: ScanLimits,
        *,
        expiry_timezone: str,
    ) -> None:
        self._scans = scans
        self._hasher = hasher
        self._responses = responses
        self._limiter = limiter
        self._network = network
        self._limits = limits
        self._timezone = expiry_timezone

    def verify(
        self, request: VerifyRequest, context: RequestContext, *, idempotency_key: str | None = None
    ) -> VerifyResponse:
        ip = context.parsed_ip
        self._check_request_rate(ip, request)  # in memory: a flood never reaches the database
        latitude, longitude, metadata = self._location(request.location, request.metadata)
        metadata.pop(self.IDEMPOTENCY_FIELD, None)  # only the checked header may set it
        if idempotency_key is not None:
            metadata[self.IDEMPOTENCY_FIELD] = idempotency_key
        row = self._scans.verify(
            token_hash=self._hasher.hash(request.token),  # the raw token never reaches the database
            consumer_id=None,  # set once consumer login exists
            device_id=request.device_id,  # unknown IDs are ignored by the query; blocked ones stop it
            scan_channel=request.scan_channel,
            ip_address=ip,
            user_agent=context.trimmed_user_agent,
            latitude=latitude,
            longitude=longitude,
            country_code=None,  # filled by the GeoIP lookup once it is added
            city=None,
            request_id=context.request_id,
            metadata=metadata,
            timezone=self._timezone,
            ip_network=self._network.cidr(ip),
            ip_invalid_limit=self._limits.invalid_per_ip,
            device_invalid_limit=self._limits.invalid_per_device,
            invalid_window_seconds=self._limits.invalid_window_seconds,
        )
        if row["device_blocked"]:
            raise DeviceBlockedError("This device has been blocked from verifying codes.")
        if row["rate_limited"]:
            minutes = max(1, round(row["retry_after"] / 60))
            raise RateLimitedError(
                f"Too many unrecognised codes were scanned from this network or device. "
                f"Please try again in about {minutes} minute{'s' if minutes > 1 else ''}.",
                retry_after=row["retry_after"],
            )
        return self._responses.build(row)

    def _check_request_rate(self, ip: IPv4Address | IPv6Address | None, request: VerifyRequest) -> None:
        limits: list[tuple[str, int]] = []
        if ip is not None:
            limits.append((f"scan-ip:{self._network.key(ip)}", self._limits.per_ip_per_minute))
        if request.device_id is not None:
            limits.append((f"scan-device:{request.device_id}", self._limits.per_device_per_minute))
        wait = self._limiter.wait_seconds_all(limits) if limits else 0
        if wait:
            raise RateLimitedError(f"Too many scans in a short time. Please wait {wait} seconds and try again.",
                                   retry_after=wait)

    def _location(
        self, location: Location | None, metadata: dict[str, Any]
    ) -> tuple[Decimal | None, Decimal | None, dict[str, Any]]:
        merged = dict(metadata)
        if location is None:
            return None, None, merged
        if location.accuracy_m is not None:
            merged["gps_accuracy_m"] = location.accuracy_m
        return self._coordinate(location.latitude), self._coordinate(location.longitude), merged

    def _coordinate(self, value: float) -> Decimal:
        return Decimal(str(round(value, 6)))  # numeric(9,6)
