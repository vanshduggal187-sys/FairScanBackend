from decimal import Decimal
from ipaddress import IPv4Address, IPv6Address
from typing import Any
from uuid import UUID

from app.database.base_repository import BaseRepository


class ScanRepository(BaseRepository):
    """Scanning. One call = one database round trip (see scans.verify_scan)."""

    def verify(
        self,
        *,
        token_hash: str,
        consumer_id: UUID | None,
        device_id: UUID | None,
        scan_channel: str,
        ip_address: IPv4Address | IPv6Address | None,
        user_agent: str | None,
        latitude: Decimal | None,
        longitude: Decimal | None,
        country_code: str | None,
        city: str | None,
        request_id: str | None,
        metadata: dict[str, Any],
        timezone: str,
    ) -> dict[str, Any]:
        """Device check + fn_verify_scan + verify-page details in a single statement.

        If the device is blocked, `device_blocked` is true and nothing was logged.
        """
        row = self._db.fetch_one(
            "scans.verify_scan",
            token_hash=token_hash,
            consumer_id=consumer_id,
            device_id=device_id,
            scan_channel=scan_channel,
            ip_address=ip_address,
            user_agent=user_agent,
            latitude=latitude,
            longitude=longitude,
            country_code=country_code,
            city=city,
            request_id=request_id,
            metadata=metadata,
            timezone=timezone,
        )
        if row is None:  # the query always returns exactly one row
            raise RuntimeError("scans.verify_scan returned no row")
        return row
