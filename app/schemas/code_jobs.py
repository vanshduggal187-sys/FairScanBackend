from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from app.schemas.companies import Cursor
from app.schemas.text_rules import StorableText

CodeJobStatus = Literal["QUEUED", "PROCESSING", "COMPLETED", "FAILED", "CANCELLED"]
SheetLayout = Literal["A4", "ROLL"]


class LabelRequest(BaseModel):
    """Which labels to make, whatever the print file looks like. Unknown fields are refused: the print file is
    sent only once, so a misspelt option must not be noticed after the labels exist."""

    model_config = ConfigDict(extra="forbid")

    product_id: UUID
    batch_id: UUID  # required: the batch's expiry_date is the labels' expiry
    quantity: int = Field(ge=1, le=2000, examples=[100], description="At most CODE_JOB_MAX_QUANTITY (default 1000).")
    # Leave out for <brand_code>-<YYMM>-. Upper-case letters, digits and dashes; it is printed under every QR.
    serial_prefix: str | None = Field(default=None, min_length=1, max_length=30, pattern=r"^[A-Z0-9][A-Z0-9-]*$",
                                      examples=["ACME-2612-"])


class CodeJobRequest(LabelRequest):
    include_png: bool = Field(default=False, description="Also add a PNG per label to the ZIP (slower; SVG is best "
                                                         "for print). A PDF never holds PNGs.")
    layout: SheetLayout | None = Field(default=None, description="Only with Accept: application/pdf. Default A4.")


class LabelPdfRequest(LabelRequest):
    layout: SheetLayout = Field(
        default="A4", description="A4: as many labels as fit on each sheet. ROLL: one label per page, for label printers."
    )


class CodeJobRevokeRequest(BaseModel):
    reason: Annotated[str, Field(min_length=3, max_length=500, examples=["Print file lost before printing"]),
                      AfterValidator(StorableText())]


class CodeJobRevokeResponse(BaseModel):
    job_id: UUID
    status: str
    codes_revoked: int  # 0 when the job was already cancelled


class CodeJobInfo(BaseModel):
    """A generation job as the admin panel shows it. Never holds tokens."""

    job_id: UUID
    job_reference: str
    status: str
    quantity: int
    codes_generated: int
    first_serial: str
    last_serial: str
    brand_code: str
    brand_name: str
    sku: str
    product_name: str
    batch_number: str
    expiry_date: date | None
    requested_by: UUID
    created_at: datetime
    completed_at: datetime | None


class CodeJobListQuery(BaseModel):
    """Filters for the job list. Leave a filter out to get every value; an id nobody has finds nothing."""

    model_config = ConfigDict(extra="forbid")

    brand_id: UUID | None = None
    product_id: UUID | None = None
    batch_id: UUID | None = None
    requested_by: UUID | None = Field(default=None, description="platform_admin_id of the admin who made the job")
    status: CodeJobStatus | None = None
    limit: int = Field(default=15, ge=1, le=100)
    cursor: Cursor | None = None


class CodeJobListResponse(BaseModel):
    items: list[CodeJobInfo]
    next_cursor: str | None  # pass it as `cursor` to get the next page; None on the last page
