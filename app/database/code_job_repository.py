from collections.abc import Sequence
from datetime import datetime
from ipaddress import IPv4Address, IPv6Address
from typing import Any
from uuid import UUID

from app.database.base_repository import BaseRepository


class CodeJobRepository(BaseRepository):
    """code_generation_jobs and the auth_codes they create."""

    def create_job(
        self,
        *,
        admin_id: UUID,
        product_id: UUID,
        batch_id: UUID,
        serial_prefix: str | None,
        token_hashes: Sequence[str],
        allowed_roles: Sequence[str],
        timezone: str,
        ip_address: IPv4Address | IPv6Address | None,
        request_id: str | None,
        idempotency_key: str | None,
    ) -> dict[str, Any]:
        """Job + codes + audit row in one statement; `result` says CREATED or why nothing was written."""
        row = self._db.fetch_one(
            "code_jobs.create_job",
            admin_id=admin_id,
            product_id=product_id,
            batch_id=batch_id,
            serial_prefix=serial_prefix,
            token_hashes=list(token_hashes),
            allowed_roles=list(allowed_roles),
            timezone=timezone,
            ip_address=ip_address,
            request_id=request_id,
            idempotency_key=idempotency_key,
        )
        if row is None:  # the function always returns exactly one row
            raise RuntimeError("code_jobs.create_job returned no row")
        return row

    def revoke_job(
        self,
        *,
        job_id: UUID,
        admin_id: UUID,
        allowed_roles: Sequence[str],
        reason: str,
        ip_address: IPv4Address | IPv6Address | None,
        request_id: str | None,
    ) -> dict[str, Any]:
        """Always one row: allowed, job_found and codes_revoked (0 when nothing was left to revoke)."""
        row = self._db.fetch_one(
            "code_jobs.revoke_job",
            job_id=job_id,
            admin_id=admin_id,
            allowed_roles=list(allowed_roles),
            reason=reason,
            ip_address=ip_address,
            request_id=request_id,
        )
        if row is None:
            raise RuntimeError("code_jobs.revoke_job returned no row")
        return row

    def list_jobs(
        self,
        *,
        brand_id: UUID | None,
        product_id: UUID | None,
        batch_id: UUID | None,
        requested_by: UUID | None,
        status: str | None,
        before_created_at: datetime | None,
        before_job_id: UUID | None,
        row_limit: int,
    ) -> list[dict[str, Any]]:
        return self._db.fetch_all(
            "code_jobs.list_jobs",
            brand_id=brand_id,
            product_id=product_id,
            batch_id=batch_id,
            requested_by=requested_by,
            status=status,
            before_created_at=before_created_at,
            before_job_id=before_job_id,
            row_limit=row_limit,
        )

    def get_job(self, job_id: UUID) -> dict[str, Any] | None:
        return self._db.fetch_one("code_jobs.get_job", job_id=job_id)
