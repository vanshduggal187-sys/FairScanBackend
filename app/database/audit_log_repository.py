from collections.abc import Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from app.database.base_repository import BaseRepository


class AuditLogRepository(BaseRepository):
    """audit_logs as the admin panel reads them, with the actor's name and the company."""

    def list_logs(
        self,
        *,
        admin_id: UUID,
        allowed_roles: Sequence[str],
        action: str | None,
        actor_type: str | None,
        actor_id: UUID | None,
        brand_id: UUID | None,
        entity_type: str | None,
        entity_id: str | None,
        created_from: datetime | None,
        created_before: datetime | None,
        before_created_at: datetime | None,
        before_audit_id: int | None,
        row_limit: int,
    ) -> list[dict[str, Any]]:
        """Always at least one row: allowed False means the admin may not read the log now."""
        return self._db.fetch_all(
            "audit_logs.list_logs",
            admin_id=admin_id,
            allowed_roles=list(allowed_roles),
            action=action,
            actor_type=actor_type,
            actor_id=actor_id,
            brand_id=brand_id,
            entity_type=entity_type,
            entity_id=entity_id,
            created_from=created_from,
            created_before=created_before,
            before_created_at=before_created_at,
            before_audit_id=before_audit_id,
            row_limit=row_limit,
        )
