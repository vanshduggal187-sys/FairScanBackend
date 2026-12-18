from app.database import DeviceRepository
from app.schemas.devices import DeviceRegisterRequest, DeviceRegisterResponse


class DeviceService:
    def __init__(self, devices: DeviceRepository) -> None:
        self._devices = devices

    def register(self, request: DeviceRegisterRequest) -> DeviceRegisterResponse:
        row = self._devices.upsert(
            device_fingerprint=request.device_fingerprint,
            platform=request.platform,
            device_model=request.device_model,
            app_version=request.app_version,
        )
        return DeviceRegisterResponse(device_id=row["device_id"])
