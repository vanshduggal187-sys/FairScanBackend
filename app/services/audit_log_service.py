import json
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from app.database import AuditLogRepository
from app.schemas.admin_auth import AdminPrincipal
from app.schemas.audit_logs import AuditActor, AuditBrand, AuditEntity, AuditLogItem, AuditLogListResponse, AuditLogQuery
from app.services.errors import RoleNotAllowedError
from app.services.page_cursor import PageCursor


class AuditLogService:
    """The Audit Log screen: who did what, and when, newest first. One database round trip per page.

    The log holds other admins' emails, IP addresses and failed logins, so only super admins read it, and
    the database checks the admin's role and status again: a demoted or disabled admin is refused at once,
    not when their access token expires. Days in the date filter are days in India time.
    """

    def __init__(self, logs: AuditLogRepository, cursor: PageCursor, *, timezone: str) -> None:
        self._logs = logs
        self._cursor = cursor
        self._zone = ZoneInfo(timezone)
        self._reader_roles = ("SUPER_ADMIN",)
        self._largest_audit_id = 2**63 - 1  # audit_logs.audit_id is a bigint
        self._deepest_value = 20  # real values are 1-2 levels deep; the response writer stops far below Python's limit

    def list_logs(self, query: AuditLogQuery, admin: AdminPrincipal) -> AuditLogListResponse:
        self._expect_allowed(admin.role in self._reader_roles)  # fast answer from the token; the database checks again
        before_created_at, before_audit_id = (
            self._cursor.decode(query.cursor, self._cursor.moment, self.audit_id) if query.cursor else (None, None)
        )
        rows = self._logs.list_logs(
            admin_id=admin.platform_admin_id,
            allowed_roles=self._reader_roles,
            action=query.action,
            actor_type=query.actor_type,
            actor_id=query.actor_id,
            brand_id=query.brand_id,
            entity_type=query.entity_type,
            entity_id=query.entity_id,
            created_from=self._day_start(query.from_date),
            created_before=self._day_start(query.to_date + timedelta(days=1)) if query.to_date else None,
            before_created_at=before_created_at,
            before_audit_id=before_audit_id,
            row_limit=query.limit + 1,  # one extra row says whether there is a next page
        )
        if not rows:  # the statement always returns at least one row
            raise RuntimeError("audit_logs.list_logs returned no row")
        self._expect_allowed(rows[0]["allowed"])
        entries = [row for row in rows if row["audit_id"] is not None]  # nothing matched: one empty row
        page = entries[: query.limit]
        return AuditLogListResponse(
            items=[self._item(row) for row in page],
            next_cursor=self._cursor.encode(page[-1]["created_at"].isoformat(), str(page[-1]["audit_id"]))
            if len(entries) > query.limit
            else None,
        )

    def audit_id(self, value: str) -> int:
        """An entry number from a page cursor: digits only and within bigint, so it can never fail in Postgres."""
        if not value.isascii() or not value.isdigit() or len(value) > 19 or not 1 <= int(value) <= self._largest_audit_id:
            raise ValueError("not an audit entry number")
        return int(value)

    def _day_start(self, day: date | None) -> datetime | None:
        return datetime.combine(day, time.min, tzinfo=self._zone) if day else None

    def _expect_allowed(self, allowed: bool) -> None:
        if not allowed:
            raise RoleNotAllowedError(
                "Only super admins may read the audit log (emails, IP addresses, failed logins)."
            )

    def _values(self, text: str | None) -> dict[str, Any] | None:
        """A stored JSON object, or None when it cannot be sent as JSON: a number too big for a float
        (1e400 reads as infinity), a too-long integer or nesting too deep to write. Never raises."""
        if text is None:
            return None
        try:
            value = json.loads(text)
            if not isinstance(value, dict) or not self._shallow(value):
                return None
            json.dumps(value, allow_nan=False)  # the response is written the same strict way
        except (ValueError, RecursionError):
            return None
        return value

    def _shallow(self, value: dict[str, Any]) -> bool:
        """No more than _deepest_value levels of objects and lists. Walks without recursion."""
        pending: list[tuple[Any, int]] = [(value, 1)]
        while pending:
            item, depth = pending.pop()
            if not isinstance(item, (dict, list)):
                continue  # a plain value is not a level
            if depth > self._deepest_value:
                return False
            pending.extend((child, depth + 1) for child in (item.values() if isinstance(item, dict) else item))
        return True

    def _item(self, row: dict[str, Any]) -> AuditLogItem:
        return AuditLogItem(
            audit_id=row["audit_id"],
            created_at=row["created_at"],
            action=row["action"],
            actor=AuditActor(type=row["actor_type"], id=row["actor_id"], name=row["actor_name"], email=row["actor_email"]),
            brand=AuditBrand(brand_id=row["brand_id"], brand_code=row["brand_code"], name=row["brand_name"])
            if row["brand_id"] is not None else None,
            entity=AuditEntity(type=row["entity_type"], id=row["entity_id"]),
            old_values=self._values(row["old_values"]),
            new_values=self._values(row["new_values"]),
            ip_address=row["ip_address"],
            request_id=row["request_id"],
        )
