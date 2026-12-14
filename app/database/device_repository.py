from typing import Any

from app.database.base_repository import BaseRepository


class DeviceRepository(BaseRepository):
    """consumer_devices: the random device IDs kept by the verify page."""

    def upsert(
        self,
        *,
        device_fingerprint: str,
        platform: str,
        device_model: str | None,
        app_version: str | None,
    ) -> dict[str, Any]:
        row = self._db.fetch_one(
            "devices.upsert_device",
            device_fingerprint=device_fingerprint,
            platform=platform,
            device_model=device_model,
            app_version=app_version,
        )
        if row is None:  # INSERT ... RETURNING always gives a row
            raise RuntimeError("devices.upsert_device returned no row")
        return row
