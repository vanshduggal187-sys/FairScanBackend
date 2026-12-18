from app.database import DeviceRepository
from app.schemas.devices import DeviceRegisterRequest, DeviceRegisterResponse
from app.services.errors import RateLimitedError
from app.services.rate_limiter import ClientNetwork, RateLimiter
from app.services.request_context import RequestContext


class DeviceService:
    def __init__(
        self, devices: DeviceRepository, limiter: RateLimiter, network: ClientNetwork, *, per_ip_per_minute: int
    ) -> None:
        self._devices = devices
        self._limiter = limiter
        self._network = network
        self._per_ip_per_minute = per_ip_per_minute

    def register(self, request: DeviceRegisterRequest, context: RequestContext) -> DeviceRegisterResponse:
        ip = context.parsed_ip
        if ip is not None:  # a script making fake devices is stopped in memory, before the database
            wait = self._limiter.wait_seconds(f"register-ip:{self._network.key(ip)}", per_minute=self._per_ip_per_minute)
            if wait:
                raise RateLimitedError(f"Too many requests. Please wait {wait} seconds and try again.", retry_after=wait)
        row = self._devices.upsert(
            device_fingerprint=request.device_fingerprint,
            platform=request.platform,
            device_model=request.device_model,
            app_version=request.app_version,
        )
        return DeviceRegisterResponse(device_id=row["device_id"])
