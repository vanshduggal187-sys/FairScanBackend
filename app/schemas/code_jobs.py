from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from app.schemas.companies import Cursor
from app.schemas.text_rules import StorableText

CodeJobStatus = Literal["QUEUED", "PROCESSING", "COMPLETED", "FAILED", "CANCELLED"]
SheetLayout = Literal["A4", "SHEET", "ROLL"]
SheetPresetId = Literal["A4_24_63x34", "A4_24_70x37", "A4_21_63x38"]  # LabelLayoutPlanner holds their measures
PaperSize = Literal["A4", "LETTER"]


class CustomSheet(BaseModel):
    """A sticker sheet that is not a preset, measured from the sheet itself (all in mm)."""

    model_config = ConfigDict(extra="forbid")

    page: PaperSize = "A4"
    columns: int = Field(ge=1, le=10, examples=[3])
    rows: int = Field(ge=1, le=30, examples=[8])
    label_width_mm: float = Field(ge=10, le=216, allow_inf_nan=False, examples=[63.5])
    label_height_mm: float = Field(ge=10, le=280, allow_inf_nan=False, examples=[33.9])
    left_mm: float = Field(ge=0, le=100, allow_inf_nan=False, description="Page edge to the first sticker's left edge.")
    top_mm: float = Field(ge=0, le=100, allow_inf_nan=False, description="Page edge to the first sticker's top edge.")
    pitch_x_mm: float | None = Field(default=None, ge=10, le=216, allow_inf_nan=False,
                                     description="Left edge to the next sticker's left edge. Default: the width.")
    pitch_y_mm: float | None = Field(default=None, ge=10, le=280, allow_inf_nan=False,
                                     description="Top edge to the next sticker's top edge. Default: the height.")


class RollLabel(BaseModel):
    """The sticker of a label-printer roll: each PDF page is one sticker."""

    model_config = ConfigDict(extra="forbid")

    width_mm: float = Field(ge=15, le=200, allow_inf_nan=False, examples=[50])
    height_mm: float = Field(ge=15, le=300, allow_inf_nan=False, examples=[30])


class PrintSettings(BaseModel):
    """How the labels are put on paper. A field is refused (422) with a layout it does not apply to, so a mistake
    is caught before any labels exist."""

    model_config = ConfigDict(extra="forbid")

    layout: SheetLayout = Field(
        default="A4", description="A4: plain paper, as many labels as fit, cut by hand. SHEET: one label per sticker "
                                  "of a pre-cut sticker sheet. ROLL: one label per page, for label printers."
    )
    qr_size_mm: float | None = Field(default=None, ge=20, le=60, multiple_of=0.5, allow_inf_nan=False,
                                     description="The QR without its white border. Default LABEL_QR_SIZE_MM (20).")
    sheet: SheetPresetId | None = Field(default=None, description="SHEET only: a preset from GET /sheets.")
    custom_sheet: CustomSheet | None = Field(default=None, description="SHEET only, instead of sheet.")
    start_position: int | None = Field(default=None, ge=1, le=300,
                                       description="SHEET only: the first sticker to use (1 = top left). Default 1.")
    per_page: int | None = Field(default=None, ge=1, le=500, description="A4 only. Default: as many as fit.")
    cut_lines: bool | None = Field(default=None, description="A4 only: lines to cut along. Default false.")
    roll_label: RollLabel | None = Field(default=None, description="ROLL only. Default: the page is the label.")
    offset_x_mm: float | None = Field(default=None, ge=-5, le=5, allow_inf_nan=False,
                                      description="Moves everything right (negative: left) for this printer.")
    offset_y_mm: float | None = Field(default=None, ge=-5, le=5, allow_inf_nan=False,
                                      description="Moves everything down (negative: up) for this printer.")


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


class CodeJobRequest(LabelRequest, PrintSettings):
    """The ZIP takes qr_size_mm only; every other print setting needs Accept: application/pdf."""

    include_png: bool = Field(default=False, description="Also add a PNG per label to the ZIP (slower; SVG is best "
                                                         "for print). A PDF never holds PNGs.")
    layout: SheetLayout | None = Field(default=None, description="Only with Accept: application/pdf. Default A4.")


class LabelPdfRequest(LabelRequest, PrintSettings):
    """The labels plus how to put them on paper."""


class LayoutPreviewRequest(PrintSettings):
    quantity: int = Field(ge=1, le=2000, examples=[1000], description="How many labels will be printed.")
    # On plain A4 and a bare roll a serial wider than the QR widens each label. Send the prefix the print request
    # will send; left out, the preview plans for serials no wider than the QR (the brand's default prefix, unless
    # its brand code is long).
    serial_prefix: str | None = Field(default=None, min_length=1, max_length=30, pattern=r"^[A-Z0-9][A-Z0-9-]*$",
                                      examples=["ACME-2612-"])


class SheetPresetInfo(BaseModel):
    id: SheetPresetId
    name: str
    page: PaperSize
    columns: int
    rows: int
    label_width_mm: float
    label_height_mm: float
    left_mm: float
    top_mm: float
    pitch_x_mm: float
    pitch_y_mm: float
    max_qr_size_mm: float


class SheetPresetList(BaseModel):
    items: list[SheetPresetInfo]


class LayoutPreview(BaseModel):
    """What the print file will look like. label_width_mm/label_height_mm: the sticker, or on A4 and a bare roll the
    room each label takes. printed_qr_mm: the QR with its white border."""

    layout: SheetLayout
    sheet: SheetPresetId | None
    page_width_mm: float
    page_height_mm: float
    columns: int
    rows: int
    per_page: int
    max_per_page: int
    start_position: int
    quantity: int
    pages: int
    qr_size_mm: float
    min_qr_size_mm: float
    max_qr_size_mm: float
    printed_qr_mm: float
    label_width_mm: float
    label_height_mm: float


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
