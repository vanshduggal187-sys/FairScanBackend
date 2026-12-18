"""Companies (brands) and their products, as the admin panel shows them.

Responses name every field they send: nothing internal (token hashes, job files, admin ids) can
leak through, and a new database column does not reach the JSON until it is added here.
"""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints

from app.schemas.text_rules import BlankAsMissing, StorableText

BrandStatus = Literal["ACTIVE", "INACTIVE", "SUSPENDED"]
ProductStatus = Literal["ACTIVE", "INACTIVE"]
SearchText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100), AfterValidator(StorableText())
]
OptionalSearch = Annotated[SearchText | None, BeforeValidator(BlankAsMissing())]
# Room for any cursor this API sends: a 300-character product name of 4-byte characters (emoji) is
# already ~1700 base64 characters, and JSON escapes (\u00XX) can make one character 6 bytes.
Cursor = Annotated[str, Field(max_length=4096, description="next_cursor of the previous page")]


class CompanyListQuery(BaseModel):
    """Filters for the company list. Leave a filter out to get every value."""

    model_config = ConfigDict(extra="forbid")

    q: OptionalSearch = Field(default=None, description="Part of the company name or brand code")
    status: BrandStatus | None = None
    limit: int = Field(default=20, ge=1, le=100)
    cursor: Cursor | None = None


class CompanyProductQuery(BaseModel):
    """Filters for one company's product list."""

    model_config = ConfigDict(extra="forbid")

    q: OptionalSearch = Field(default=None, description="Part of the product name or SKU")
    status: ProductStatus | None = None
    limit: int = Field(default=20, ge=1, le=100)
    cursor: Cursor | None = None


class LabelSummary(BaseModel):
    """What happened to the QR labels issued so far."""

    issued: int = Field(description="Labels generated")
    unused: int = Field(description="Not verified yet: in stock, in the supply chain or unsold")
    verified: int = Field(description="Verified genuine by a customer")
    expired: int = Field(description="Scanned after the batch expired")
    revoked: int = Field(description="Revoked, e.g. a lost print file")
    scanned: int = Field(description="Labels scanned at least once, any result")
    scanned_more_than_once: int = Field(description="Labels scanned again after their first scan: possible copies")
    total_scans: int = Field(description="Every scan of these labels")
    last_issued_at: datetime | None
    last_scanned_at: datetime | None


class ProductCounts(BaseModel):
    total: int
    active: int


class BatchCounts(BaseModel):
    total: int
    active: int
    recalled: int


class CompanyItem(BaseModel):
    brand_id: UUID
    brand_code: str
    name: str
    status: str
    support_email: str | None
    support_phone: str | None
    created_at: datetime
    updated_at: datetime
    products: ProductCounts
    labels: LabelSummary


class CompanyListResponse(BaseModel):
    items: list[CompanyItem]
    next_cursor: str | None  # pass it as `cursor` to get the next page; None on the last page


class CompanyProductItem(BaseModel):
    product_id: UUID
    sku: str
    name: str
    category: str | None
    image_url: str | None  # only http(s) links; anything else is sent as null
    status: str
    created_at: datetime
    updated_at: datetime
    batches: BatchCounts
    labels: LabelSummary


class CompanyProductListResponse(BaseModel):
    brand_id: UUID
    items: list[CompanyProductItem]
    next_cursor: str | None
