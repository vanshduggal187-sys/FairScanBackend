import base64
import binascii
from datetime import datetime
from typing import Any
from uuid import UUID

from app.database import AlertRepository
from app.schemas.alerts import AlertItem, AlertListQuery, AlertListResponse
from app.services.errors import InvalidCursorError
from app.services.page_cursor import PageCursor


class AlertService:
    """Fraud alerts for the admin panel, newest first, one page at a time."""

    def __init__(self, alerts: AlertRepository, cursor: PageCursor) -> None:
        self._alerts = alerts
        self._cursor = cursor

    def list_alerts(self, query: AlertListQuery) -> AlertListResponse:
        before_created_at, before_alert_id = self._position(query.cursor) if query.cursor else (None, None)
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
            next_cursor=self._cursor.encode(page[-1]["created_at"].isoformat(), str(page[-1]["alert_id"]))
            if more else None,
        )

    def _position(self, cursor: str) -> tuple[datetime, UUID]:
        try:
            created_at, alert_id = self._cursor.decode(cursor, self._aware_time, UUID)
        except InvalidCursorError:
            return self._legacy_position(cursor)
        return created_at, alert_id

    def _legacy_position(self, cursor: str) -> tuple[datetime, UUID]:
        """Page links sent before December 2026 were base64 of "created_at|alert_id". Accepted for a
        while so an admin paging alerts across the deploy is not interrupted; remove after 2027-01-31."""
        try:
            raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode("utf-8")
            created_at, separator, alert_id = raw.partition("|")
            if not separator:
                raise ValueError("not a page position")
            return self._aware_time(created_at), UUID(alert_id)
        except (binascii.Error, ValueError):
            raise InvalidCursorError("This page link is not valid. Load the list again from the start.") from None

    def _item(self, row: dict[str, Any]) -> AlertItem:
        return AlertItem(**row)

    def _aware_time(self, value: str) -> datetime:
        moment = datetime.fromisoformat(value)
        if moment.tzinfo is None:
            raise ValueError("a page position needs a time zone")
        return moment
