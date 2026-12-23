import base64
import binascii
from datetime import datetime
from typing import Any
from uuid import UUID

from app.database import AlertRepository
from app.schemas.admin_auth import AdminPrincipal
from app.schemas.alerts import AlertItem, AlertListQuery, AlertListResponse, AlertStatusChange
from app.services.errors import AlertAlreadyOpenError, AlertNotFoundError, InvalidCursorError, RoleNotAllowedError
from app.services.request_context import RequestContext
from app.services.page_cursor import PageCursor


class AlertService:
    """Fraud alerts for the admin panel: newest first, one page at a time, and their handling status.

    A status change is saved with its audit row in one call. The database checks the admin's role and status
    again, so an admin demoted or disabled since login is refused at once. Reopening an invalid-code alert is
    refused while another open alert of the same device or IP address is collecting its scans: reopened, the
    old one would take them over and split the count.
    """

    def __init__(self, alerts: AlertRepository, cursor: PageCursor) -> None:
        self._alerts = alerts
        self._cursor = cursor
        self._handler_roles = ("SUPER_ADMIN", "OPERATIONS", "SUPPORT")  # VIEWER only reads

    def change_status(
        self, alert_id: UUID, request: AlertStatusChange, admin: AdminPrincipal, context: RequestContext
    ) -> AlertItem:
        self._expect_allowed(admin.role in self._handler_roles)  # fast answer from the token; the database checks again
        row = self._alerts.change_status(
            admin_id=admin.platform_admin_id,
            allowed_roles=self._handler_roles,
            alert_id=alert_id,
            status=request.status,
            ip_address=context.parsed_ip,
            request_id=context.request_id,
        )
        result = row["result"]
        self._expect_allowed(result != "NOT_ALLOWED")
        if result == "NOT_FOUND":
            raise AlertNotFoundError("There is no alert with this id. Reload the list.")
        if result == "OPEN_ALERT_EXISTS":
            raise AlertAlreadyOpenError(
                f"This device or IP address already has an open alert ({row['open_alert_id']}) that is collecting "
                "its scans. Handle that alert instead; this one stays as it is."
            )
        if result not in ("CHANGED", "UNCHANGED"):
            raise RuntimeError(f"alerts.change_status answered {result!r}")
        return self._item(row)

    def _expect_allowed(self, allowed: bool) -> None:
        if not allowed:
            raise RoleNotAllowedError("Your account may not change alerts. Ask a super admin.")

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
            created_at, alert_id = self._cursor.decode(cursor, self._cursor.moment, UUID)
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
            return self._cursor.moment(created_at), UUID(alert_id)
        except (binascii.Error, ValueError):
            raise InvalidCursorError("This page link is not valid. Load the list again from the start.") from None

    def _item(self, row: dict[str, Any]) -> AlertItem:
        return AlertItem(
            alert_id=row["alert_id"],
            alert_type=row["alert_type"],
            severity=row["severity"],
            status=row["status"],
            title=row["title"],
            details=row["details"],
            brand_id=row["brand_id"],
            code_id=row["code_id"],
            scan_id=row["scan_id"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )
