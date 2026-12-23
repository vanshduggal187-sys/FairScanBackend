"""The Scan Activity screen: every verification scan, with the label, product, batch and company it was for.

The list carries no personal data beyond city and country. IP address, browser, GPS and the device's
details are only in one scan's detail, which fewer roles may open.
"""

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints, ValidationInfo

from app.schemas.batches import CalendarDate
from app.schemas.companies import Cursor
from app.schemas.text_rules import BlankAsMissing

ScanResult = Literal[
    "GENUINE_FIRST_SCAN", "ALREADY_SCANNED", "INVALID_CODE", "EXPIRED", "REVOKED", "RATE_LIMITED", "ERROR"
]
ScanChannel = Literal["WEB", "MOBILE_APP", "WHATSAPP"]


class ScanFilterRules:
    """Cleans and checks the list filters; the messages are shown next to the filter boxes."""

    def serial(self, value: str) -> str:
        """A serial is printed in small text under the QR code and typed back by support staff."""
        if not value.isprintable():
            raise ValueError("Use letters, digits and dashes only, as printed under the QR code.")
        return value

    def period_end(self, value: date | None, info: ValidationInfo) -> date | None:
        """Not before the first day. If that one is itself wrong, only its own error is shown."""
        start = info.data.get("from_date")
        if value is not None and start is not None and value < start:
            raise ValueError("The end date can't be before the start date.")
        return value


rules = ScanFilterRules()
blank = BlankAsMissing()  # "All companies" / "All results" in a filter box may be sent as an empty value

OptionalId = Annotated[UUID | None, BeforeValidator(blank)]
Serial = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64), AfterValidator(rules.serial)]


class ScanListQuery(BaseModel):
    """Filters for the scan list. Leave a filter out, or send it empty, to get every value."""

    model_config = ConfigDict(extra="forbid")

    result: Annotated[ScanResult | None, BeforeValidator(blank)] = None
    channel: Annotated[ScanChannel | None, BeforeValidator(blank)] = None
    brand_id: OptionalId = Field(default=None, description="One company's scans")
    product_id: OptionalId = Field(default=None, description="One product's scans")
    batch_id: OptionalId = Field(default=None, description="One batch's scans")
    code_serial: Annotated[Serial | None, BeforeValidator(blank)] = Field(
        default=None, examples=["MRTEA-0000000042"], description="One label's scans: the serial printed under its QR code"
    )
    device_id: OptionalId = Field(default=None, description="Every scan from one phone or browser")
    from_date: CalendarDate = Field(default=None, examples=["2026-12-01"], description="First day, India time")
    # checked after from_date, which must stay above it
    to_date: Annotated[CalendarDate, AfterValidator(rules.period_end)] = Field(
        default=None, examples=["2026-12-23"], description="Last day (included), India time"
    )
    limit: int = Field(default=15, ge=1, le=100)
    cursor: Cursor | None = None


class ScanLabel(BaseModel):
    code_serial: str
    status: str  # ACTIVE, CONSUMED (verified), EXPIRED or REVOKED


class ScanProduct(BaseModel):
    product_id: UUID
    sku: str
    name: str


class ScanBatch(BaseModel):
    batch_id: UUID
    batch_number: str
    expiry_date: date | None
    status: str


class ScanBrand(BaseModel):
    brand_id: UUID
    brand_code: str
    name: str


class ScanDevice(BaseModel):
    device_id: UUID
    platform: str  # ANDROID, IOS, WEB or OTHER


class ScanItem(BaseModel):
    scan_id: int
    scan_ref: UUID
    scanned_at: datetime
    result: str
    is_genuine: bool = Field(description="True only for the first genuine scan of a label")
    scan_number: int | None = Field(description="1 = the label's first scan; null for a made-up code")
    channel: str
    city: str | None
    country_code: str | None
    label: ScanLabel | None  # null for a made-up code (INVALID_CODE), and so are product, batch and brand
    product: ScanProduct | None
    batch: ScanBatch | None
    brand: ScanBrand | None
    device: ScanDevice | None  # null when the scan came without a registered device


class ScanListResponse(BaseModel):
    items: list[ScanItem]
    next_cursor: str | None  # pass it as `cursor` to get the next page; None on the last page


class ScanLabelDetail(ScanLabel):
    total_scans: int
    first_verified_at: datetime | None = Field(description="When the label was first verified genuine")
    first_verified_scan_id: int | None


class ScanDeviceDetail(ScanDevice):
    model: str | None
    app_version: str | None
    is_blocked: bool
    first_seen_at: datetime
    last_seen_at: datetime | None


class ScanNetwork(BaseModel):
    ip_address: str | None
    user_agent: str | None


class ScanGps(BaseModel):
    latitude: float
    longitude: float
    accuracy_m: float | None


class LabelAlert(BaseModel):
    alert_id: UUID
    alert_type: str
    severity: str
    status: str
    title: str
    created_at: datetime
    updated_at: datetime


class ScanDetail(ScanItem):
    label: ScanLabelDetail | None
    device: ScanDeviceDetail | None
    network: ScanNetwork
    gps: ScanGps | None  # null when the phone did not share its location
    label_alerts: list[LabelAlert] = Field(description="The label's newest 10 fraud alerts; empty for a made-up code")
