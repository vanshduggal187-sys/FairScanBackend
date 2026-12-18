from datetime import datetime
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
