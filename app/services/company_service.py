from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from app.database import CompanyRepository
from app.schemas.companies import (
    BatchCounts,
    CompanyItem,
    CompanyListQuery,
    CompanyListResponse,
    CompanyProductItem,
    CompanyProductListResponse,
    CompanyProductQuery,
    LabelSummary,
    ProductCounts,
)
from app.services.errors import BrandNotFoundError
from app.services.page_cursor import PageCursor


class CompanyService:
    """Companies (brands) on FairScans, their products and what happened to their QR labels.

    Every call is one database round trip. The label numbers are counters kept by the database
    (product_code_stats), so a page costs the same with a hundred labels or a hundred million.
    """

    def __init__(self, companies: CompanyRepository, cursor: PageCursor) -> None:
        self._companies = companies
        self._cursor = cursor
        self._safe_schemes = frozenset({"https", "http"})

    def list_companies(self, query: CompanyListQuery) -> CompanyListResponse:
        after_name, after_id = self._position(query.cursor)
        rows = self._companies.list_companies(
            brand_id=None,
            status=query.status,
            pattern=self._pattern(query.q),
            after_name=after_name,
            after_id=after_id,
            row_limit=query.limit + 1,  # one extra row says whether there is a next page
        )
        page = rows[: query.limit]
        return CompanyListResponse(
            items=[self._company(row) for row in page],
            next_cursor=self._next(page[-1], "brand_name", "brand_id") if len(rows) > query.limit else None,
        )

    def get_company(self, brand_id: UUID) -> CompanyItem:
        rows = self._companies.list_companies(
            brand_id=brand_id, status=None, pattern=None, after_name=None, after_id=None, row_limit=1
        )
        if not rows:
            raise BrandNotFoundError("This company does not exist or was removed.")
        return self._company(rows[0])

    def list_products(self, brand_id: UUID, query: CompanyProductQuery) -> CompanyProductListResponse:
        after_name, after_id = self._position(query.cursor)
        rows = self._companies.list_products(
            brand_id=brand_id,
            status=query.status,
            pattern=self._pattern(query.q),
            after_name=after_name,
            after_id=after_id,
            row_limit=query.limit + 1,
        )
        if not rows:
            raise BrandNotFoundError("This company does not exist or was removed.")
        products = [row for row in rows if row["product_id"] is not None]  # a brand with none: one empty row
        page = products[: query.limit]
        return CompanyProductListResponse(
            brand_id=brand_id,
            items=[self._product(row) for row in page],
            next_cursor=self._next(page[-1], "product_name", "product_id") if len(products) > query.limit else None,
        )

    def _company(self, row: dict[str, Any]) -> CompanyItem:
        return CompanyItem(
            brand_id=row["brand_id"],
            brand_code=row["brand_code"],
            name=row["brand_name"],
            status=row["status"],
            support_email=row["support_email"],
            support_phone=row["support_phone"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            products=ProductCounts(total=row["products_total"], active=row["products_active"]),
            labels=self._labels(row),
        )

    def _product(self, row: dict[str, Any]) -> CompanyProductItem:
        return CompanyProductItem(
            product_id=row["product_id"],
            sku=row["sku"],
            name=row["product_name"],
            category=row["category"],
            image_url=self._safe_url(row["image_url"]),
            status=row["status"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            batches=BatchCounts(
                total=row["batches_total"], active=row["batches_active"], recalled=row["batches_recalled"]
            ),
            labels=self._labels(row),
        )

    def _labels(self, row: dict[str, Any]) -> LabelSummary:
        return LabelSummary(
            issued=row["codes_total"],
            unused=row["codes_active"],
            verified=row["codes_consumed"],
            expired=row["codes_expired"],
            revoked=row["codes_revoked"],
            scanned=row["codes_scanned"],
            scanned_more_than_once=row["codes_rescanned"],
            total_scans=row["scans_total"],
            last_issued_at=row["last_issued_at"],
            last_scanned_at=row["last_scanned_at"],
        )

    def _pattern(self, text: str | None) -> str | None:
        """A search for the text anywhere in the value. %, _ and \\ the admin types are matched as
        themselves, not as wildcards (the queries use \\ as the ESCAPE character)."""
        if text is None:
            return None
        escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        return f"%{escaped}%"

    def _position(self, cursor: str | None) -> tuple[str | None, UUID | None]:
        if cursor is None:
            return None, None
        name, row_id = self._cursor.decode(cursor, self._cursor.text, UUID)
        return name, row_id

    def _next(self, row: dict[str, Any], name_key: str, id_key: str) -> str:
        return self._cursor.encode(row[name_key], str(row[id_key]))

    def _safe_url(self, url: str | None) -> str | None:
        """Only web links reach the admin panel: a javascript: or data: URL saved in the catalog
        would otherwise run in the admin's browser when shown as an image or link."""
        if not url:
            return None
        try:
            parts = urlsplit(url.strip())
        except ValueError:  # e.g. a broken IPv6 host
            return None
        return url.strip() if parts.scheme.lower() in self._safe_schemes and parts.netloc else None
