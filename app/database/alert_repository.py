from collections.abc import Sequence
from datetime import datetime
from ipaddress import IPv4Address, IPv6Address
from typing import Any
from uuid import UUID

from app.database.base_repository import BaseRepository


class AlertRepository(BaseRepository):
    """fraud_alerts: what the fraud rules raised, for the admin panel."""

    def list_alerts(
        self,
        *,
        status: str | None,
        alert_type: str | None,
        severity: str | None,
        before_created_at: datetime | None,
        before_alert_id: UUID | None,
        row_limit: int,
    ) -> list[dict[str, Any]]:
        return self._db.fetch_all(
            "alerts.list_alerts",
            status=status,
            alert_type=alert_type,
            severity=severity,
            before_created_at=before_created_at,
            before_alert_id=before_alert_id,
            row_limit=row_limit,
        )

    def change_status(
        self,
        *,
        admin_id: UUID,
        allowed_roles: Sequence[str],
        alert_id: UUID,
        status: str,
        ip_address: IPv4Address | IPv6Address | None,
        request_id: str | None,
    ) -> dict[str, Any]:
        """Status + audit row in one call. result: CHANGED, UNCHANGED, NOT_ALLOWED, NOT_FOUND or
        OPEN_ALERT_EXISTS (open_alert_id: the alert collecting the same source's scans)."""
        row = self._db.fetch_one(
            "alerts.change_status",
            admin_id=admin_id,
            allowed_roles=list(allowed_roles),
            alert_id=alert_id,
            status=status,
            ip_address=ip_address,
            request_id=request_id,
        )
        if row is None:  # the statement always returns exactly one row
            raise RuntimeError("alerts.change_status returned no row")
        return row
