from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from app.database import BatchRepository
from app.schemas.admin_auth import AdminPrincipal
from app.schemas.batches import BatchCreateRequest, BatchItem, BatchListQuery, BatchListResponse
from app.services.errors import (
    BatchNumberTakenError,
    BrandNotFoundError,
    FieldNotValidError,
    ProductNotFoundError,
    RoleNotAllowedError,
)
from app.services.page_cursor import PageCursor
from app.services.request_context import RequestContext


class BatchService:
    """A product's manufacturing batches. Every call is one database round trip.

    The brand in the address is checked too: a product is only found under its own brand.
    """

    def __init__(
        self,
        batches: BatchRepository,
        cursor: PageCursor,
        *,
        expiry_timezone: str,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._batches = batches
        self._cursor = cursor
        self._zone = ZoneInfo(expiry_timezone)
        self._clock = clock or (lambda: datetime.now(UTC))
        self._writer_roles = ("SUPER_ADMIN", "OPERATIONS")  # SUPPORT and VIEWER may only read

    def list_batches(self, brand_id: UUID, product_id: UUID, query: BatchListQuery) -> BatchListResponse:
        before_created_at, before_batch_id = (
            self._cursor.decode(query.cursor, self._cursor.moment, UUID) if query.cursor else (None, None)
        )
        rows = self._batches.list_batches(
            brand_id=brand_id,
            product_id=product_id,
            status=query.status,
            before_created_at=before_created_at,
            before_batch_id=before_batch_id,
            row_limit=query.limit + 1,  # one extra row says whether there is a next page
        )
        self._expect_parents(brand_found=bool(rows), product_found=any(row["found_product_id"] for row in rows))
        batches = [row for row in rows if row["batch_id"] is not None]  # a product with none: one empty row
        page = batches[: query.limit]
        return BatchListResponse(
            items=[self._item(row) for row in page],
            next_cursor=self._cursor.encode(page[-1]["created_at"].isoformat(), str(page[-1]["batch_id"]))
            if len(batches) > query.limit
            else None,
        )

    def create(
        self,
        brand_id: UUID,
        product_id: UUID,
        request: BatchCreateRequest,
        admin: AdminPrincipal,
        context: RequestContext,
    ) -> BatchItem:
        self._expect_allowed(admin.role in self._writer_roles)  # fast answer from the token; the database checks again
        self._expect_not_expired(request)
        row = self._batches.create_batch(
            admin_id=admin.platform_admin_id,
            allowed_roles=self._writer_roles,
            brand_id=brand_id,
            product_id=product_id,
            batch_number=request.batch_number,
            manufacturing_date=request.manufacturing_date,
            expiry_date=request.expiry_date,
            manufacturing_location=request.manufacturing_location,
            ip_address=context.parsed_ip,
            request_id=context.request_id,
        )
        self._expect_allowed(row["allowed"])
        self._expect_parents(brand_found=row["brand_found"], product_found=row["product_found"])
        if row["batch_id"] is None:
            raise BatchNumberTakenError("This product already has a batch with this number. Use another batch number.")
        return self._item(row)

    def _expect_allowed(self, allowed: bool) -> None:
        if not allowed:
            raise RoleNotAllowedError("Your account may not add batches. Ask a super admin.")

    def _expect_not_expired(self, request: BatchCreateRequest) -> None:
        """Labels are refused for a batch past its expiry date (same rule and time zone as
        fn_create_code_job), and a batch cannot be edited: a mistyped year would waste its number."""
        if request.expiry_date is not None and request.expiry_date < self._clock().astimezone(self._zone).date():
            raise FieldNotValidError(
                "expiry_date", "This date has already passed, so the batch could not get labels. Check the year."
            )

    def _expect_parents(self, *, brand_found: bool, product_found: bool) -> None:
        if not brand_found:
            raise BrandNotFoundError("This company does not exist or was removed.")
        if not product_found:
            raise ProductNotFoundError("This company has no such product, or it was removed.")

    def _item(self, row: dict[str, Any]) -> BatchItem:
        return BatchItem(
            batch_id=row["batch_id"],
            product_id=row["product_id"],
            batch_number=row["batch_number"],
            manufacturing_date=row["manufacturing_date"],
            expiry_date=row["expiry_date"],
            manufacturing_location=row["manufacturing_location"],
            status=row["status"],
            recall_reason=row["recall_reason"],
            created_at=row["created_at"],
        )
