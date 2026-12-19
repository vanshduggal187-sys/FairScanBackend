from collections.abc import Sequence
from datetime import date, datetime
from ipaddress import IPv4Address, IPv6Address
from typing import Any
from uuid import UUID

from app.database.base_repository import BaseRepository


class BatchRepository(BaseRepository):
    """product_batches, always read and written through their brand and product."""

    def list_batches(
        self,
        *,
        brand_id: UUID,
        product_id: UUID,
        status: str | None,
        before_created_at: datetime | None,
        before_batch_id: UUID | None,
        row_limit: int,
    ) -> list[dict[str, Any]]:
        """No row: no such brand. found_product_id None: no such product. batch_id None: no batch here."""
        return self._db.fetch_all(
            "batches.list_batches",
            brand_id=brand_id,
            product_id=product_id,
            status=status,
            before_created_at=before_created_at,
            before_batch_id=before_batch_id,
            row_limit=row_limit,
        )

    def create_batch(
        self,
        *,
        admin_id: UUID,
        allowed_roles: Sequence[str],
        brand_id: UUID,
        product_id: UUID,
        batch_number: str,
        manufacturing_date: date | None,
        expiry_date: date | None,
        manufacturing_location: str | None,
        ip_address: IPv4Address | IPv6Address | None,
        request_id: str | None,
    ) -> dict[str, Any]:
        """Batch + audit row in one statement. allowed, brand_found and product_found say why nothing was
        written; all true with batch_id None means the batch number is already used."""
        row = self._db.fetch_one(
            "batches.create_batch",
            admin_id=admin_id,
            allowed_roles=list(allowed_roles),
            brand_id=brand_id,
            product_id=product_id,
            batch_number=batch_number,
            manufacturing_date=manufacturing_date,
            expiry_date=expiry_date,
            manufacturing_location=manufacturing_location,
            ip_address=ip_address,
            request_id=request_id,
        )
        if row is None:  # the statement always returns exactly one row
            raise RuntimeError("batches.create_batch returned no row")
        return row
