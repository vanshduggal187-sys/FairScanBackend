from datetime import date, datetime
from typing import Annotated
from uuid import UUID

from pydantic import AfterValidator, BaseModel, Field

from app.schemas.text_rules import StorableText


class CodeJobRequest(BaseModel):
    product_id: UUID
    batch_id: UUID  # required: the batch's expiry_date is the labels' expiry
    quantity: int = Field(ge=1, le=2000, examples=[100], description="At most CODE_JOB_MAX_QUANTITY (default 1000).")
    # Leave out for <brand_code>-<YYMM>-. Upper-case letters, digits and dashes; it is printed under every QR.
    serial_prefix: str | None = Field(default=None, min_length=1, max_length=30, pattern=r"^[A-Z0-9][A-Z0-9-]*$",
                                      examples=["ACME-2612-"])
    include_png: bool = Field(default=False, description="Also add a PNG per label (slower; SVG is best for print).")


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
