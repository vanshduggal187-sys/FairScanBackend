from collections.abc import Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from app.database.base_repository import BaseRepository


class ScanActivityRepository(BaseRepository):
    """scan_events as the admin panel reads them, with the label, product, batch, brand and device."""

    def list_scans(
        self,
        *,
        result: str | None,
        channel: str | None,
        brand_id: UUID | None,
        product_id: UUID | None,
        batch_id: UUID | None,
        code_serial: str | None,
        device_id: UUID | None,
        scanned_from: datetime | None,
        scanned_before: datetime | None,
        before_scanned_at: datetime | None,
        before_scan_id: int | None,
        row_limit: int,
    ) -> list[dict[str, Any]]:
        return self._db.fetch_all(
            "scan_activity.list_scans",
            result=result,
            channel=channel,
            brand_id=brand_id,
            product_id=product_id,
            batch_id=batch_id,
            code_serial=code_serial,
            device_id=device_id,
            scanned_from=scanned_from,
            scanned_before=scanned_before,
            before_scanned_at=before_scanned_at,
            before_scan_id=before_scan_id,
            row_limit=row_limit,
        )

    def scan_detail(self, *, admin_id: UUID, allowed_roles: Sequence[str], scan_id: int) -> dict[str, Any]:
        """allowed False: the admin may not see scan details now. scan_id None: no such scan."""
        row = self._db.fetch_one(
            "scan_activity.scan_detail", admin_id=admin_id, allowed_roles=list(allowed_roles), scan_id=scan_id
        )
        if row is None:  # the statement always returns exactly one row
            raise RuntimeError("scan_activity.scan_detail returned no row")
        return row
