from datetime import date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, Field

from app.schemas.text_rules import StorableJson

MAX_METADATA_BYTES = 2048


class Location(BaseModel):
    latitude: float = Field(ge=-90, le=90, allow_inf_nan=False)
    longitude: float = Field(ge=-180, le=180, allow_inf_nan=False)
    accuracy_m: float | None = Field(default=None, ge=0, allow_inf_nan=False)


class VerifyRequest(BaseModel):
    # Only the token from https://<domain>/v/<token>, never the whole URL.
    token: str = Field(min_length=16, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    device_id: UUID | None = None
    scan_channel: Literal["WEB", "MOBILE_APP", "WHATSAPP"] = "WEB"
    location: Location | None = None
    metadata: Annotated[dict[str, Any], AfterValidator(StorableJson(MAX_METADATA_BYTES))] = Field(default_factory=dict)


class CodeInfo(BaseModel):
    code_serial: str
    scan_sequence_no: int | None


class FirstScan(BaseModel):
    scanned_at: datetime
    city: str | None


class ProductInfo(BaseModel):
    name: str
    sku: str
    image_url: str | None


class BatchInfo(BaseModel):
    batch_number: str
    status: str
    recall_reason: str | None
    manufacturing_date: date | None
    expiry_date: date | None


class BrandInfo(BaseModel):
    name: str
    support_phone: str | None


class ScanActions(BaseModel):
    report_counterfeit_url: str


class VerifyResponse(BaseModel):
    scan_ref: UUID
    result: str
    is_genuine: bool
    message: str
    code: CodeInfo | None = None
    first_scan: FirstScan | None = None
    product: ProductInfo | None = None
    batch: BatchInfo | None = None
    brand: BrandInfo | None = None
    actions: ScanActions
