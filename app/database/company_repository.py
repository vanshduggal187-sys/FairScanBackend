from typing import Any
from uuid import UUID

from app.database.base_repository import BaseRepository


class CompanyRepository(BaseRepository):
    """brands, products and their label counters (product_code_stats), for the admin panel."""

    def list_companies(
        self,
        *,
        brand_id: UUID | None,
        status: str | None,
        pattern: str | None,
        after_name: str | None,
        after_id: UUID | None,
        row_limit: int,
    ) -> list[dict[str, Any]]:
        return self._db.fetch_all(
            "companies.list_companies",
            brand_id=brand_id,
            status=status,
            pattern=pattern,
            after_name=after_name,
            after_id=after_id,
            row_limit=row_limit,
        )

    def list_products(
        self,
        *,
        brand_id: UUID,
        status: str | None,
        pattern: str | None,
        after_name: str | None,
        after_id: UUID | None,
        row_limit: int,
    ) -> list[dict[str, Any]]:
        return self._db.fetch_all(
            "companies.list_products",
            brand_id=brand_id,
            status=status,
            pattern=pattern,
            after_name=after_name,
            after_id=after_id,
            row_limit=row_limit,
        )
