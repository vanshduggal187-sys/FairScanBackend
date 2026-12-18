import base64
import binascii
from datetime import datetime
from typing import Any
from uuid import UUID

from app.database import AlertRepository
from app.schemas.alerts import AlertItem, AlertListQuery, AlertListResponse
from app.services.errors import InvalidCursorError


class AlertService:
    """Fraud alerts for the admin panel, newest first, one page at a time."""

    def __init__(self, alerts: AlertRepository) -> None:
        self._alerts = alerts

    def list_alerts(self, query: AlertListQuery) -> AlertListResponse:
        before_created_at, before_alert_id = self._decode(query.cursor) if query.cursor else (None, None)
        rows = self._alerts.list_alerts(
            status=query.status,
            alert_type=query.alert_type,
            severity=query.severity,
            before_created_at=before_created_at,
            before_alert_id=before_alert_id,
            row_limit=query.limit + 1,  # one extra row says whether there is a next page
        )
        page = rows[: query.limit]
        more = len(rows) > query.limit
        return AlertListResponse(
            items=[self._item(row) for row in page],
            next_cursor=self._encode(page[-1]) if more else None,
        )

    def _item(self, row: dict[str, Any]) -> AlertItem:
        return AlertItem(**row)

    def _encode(self, row: dict[str, Any]) -> str:
        """Opaque to the page: the position of the last alert shown."""
        raw = f"{row['created_at'].isoformat()}|{row['alert_id']}"
        return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii").rstrip("=")

    def _decode(self, cursor: str) -> tuple[datetime, UUID]:
        try:
            raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode("utf-8")
            created_at, _, alert_id = raw.partition("|")
            position = datetime.fromisoformat(created_at), UUID(alert_id)
        except (binascii.Error, UnicodeDecodeError, ValueError):
            raise InvalidCursorError("This page link is not valid. Load the list again from the start.") from None
        if position[0].tzinfo is None:
            raise InvalidCursorError("This page link is not valid. Load the list again from the start.")
        return position
