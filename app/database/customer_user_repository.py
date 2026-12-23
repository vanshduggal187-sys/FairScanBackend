from collections.abc import Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from app.database.base_repository import BaseRepository


class CustomerUserRepository(BaseRepository):
    """customer_users, always read through their brand and only for an admin who may see them."""

    def list_users(
        self,
        *,
        admin_id: UUID,
        allowed_roles: Sequence[str],
        brand_id: UUID,
        status: str | None,
        role: str | None,
        pattern: str | None,
        before_created_at: datetime | None,
        before_user_id: UUID | None,
        row_limit: int,
    ) -> list[dict[str, Any]]:
        """Always at least one row. allowed False: the admin may not see users now. found_brand_id None: no
        such brand. customer_user_id None: the brand has no user on this page."""
        return self._db.fetch_all(
            "customer_users.list_users",
            admin_id=admin_id,
            allowed_roles=list(allowed_roles),
            brand_id=brand_id,
            status=status,
            role=role,
            pattern=pattern,
            before_created_at=before_created_at,
            before_user_id=before_user_id,
            row_limit=row_limit,
        )
