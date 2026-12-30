"""Where every label goes on the paper, decided before any labels exist: a setting that cannot print is
refused (422 naming the field) without creating codes that would have to be revoked.

All measures are in mm from the top left corner of the page. Each label is a block: the QR with its white
border (quiet zone), and the serial underneath. On a sticker the block is centred, then the printer offset
moves everything.

The serial keeps its readable size (CAPTION_MM) wherever there is room: on plain A4 and on a roll page that is
the label itself, a serial wider than the QR widens the label, as the label count per page then shows. Only on a
real sticker, whose size is fixed, is a serial too wide for it printed smaller.
"""

import math
from dataclasses import dataclass

from app.core.labels import QrLabelRenderer
from app.core.pdf import PdfText
from app.core.security import LabelTokenGenerator
from app.schemas.code_jobs import CustomSheet, PrintSettings, RollLabel
from app.services.errors import FieldNotValidError


@dataclass(frozen=True, slots=True)
class SheetPreset:
    """A pre-cut sticker sheet. The pitch runs from one sticker's edge to the next one's same edge."""

    id: str | None  # None for a custom sheet
    name: str
    page: str
    columns: int
    rows: int
    label_width: float
    label_height: float
    left: float
    top: float
    pitch_x: float
    pitch_y: float


@dataclass(frozen=True, slots=True)
class LabelLayout:
    """The planned print file. A box is the room of one label: a sticker, or on plain paper the label itself."""

    layout: str
    sheet: str | None
    page_width: float
    page_height: float
    columns: int
    rows: int
    per_page: int
    first_slot: int  # 0-based: a part-used sticker sheet starts further on
    qr_size_mm: float
    max_qr_size_mm: float
    printed_qr_mm: float  # the QR with its quiet zone
    caption_mm: float  # height of the serial's line under the QR
    label_width: float
    label_height: float
    left: float  # the first box, offset included
    top: float
    pitch_x: float
    pitch_y: float
    caption_room: float  # the widest a serial may print; a longer one is printed smaller
    stickers: bool  # the boxes are real stickers (outlined on the test page)
    footer: bool
    cut_lines: bool

    @property
    def max_per_page(self) -> int:
        return self.columns * self.rows

    def pages(self, quantity: int) -> int:
        return math.ceil((self.first_slot + quantity) / self.per_page)

    def places(self, quantity: int) -> list[range]:
        """The slots used on each page, in printing order: rows from the top, each from left to right."""
        pages, slot, left = [], self.first_slot, quantity
        while left > 0:
            taken = min(self.per_page - slot, left)
            pages.append(range(slot, slot + taken))
            left -= taken
            slot = 0
        return pages

    def box(self, slot: int) -> tuple[float, float]:
        row, column = divmod(slot, self.columns)
        return self.left + column * self.pitch_x, self.top + row * self.pitch_y

    def qr_origin(self, slot: int) -> tuple[float, float]:
        """Top left corner of the printed QR (with its quiet zone) of this slot."""
        x, y = self.box(slot)
        block_height = self.printed_qr_mm + self.caption_mm
        return x + (self.label_width - self.printed_qr_mm) / 2, y + (self.label_height - block_height) / 2


class LabelLayoutPlanner:
    """Turns the print settings into a LabelLayout, or refuses them with the field to change."""

    MIN_QR_MM = 20.0  # smaller codes start failing on cheap phone cameras and worn packaging
    MAX_QR_MM = 60.0
    STEP_MM = 0.5
    EPSILON = 1e-6  # measures are compared with this much play, so 22.5 fits where exactly 22.5 is the limit
    STICKER_PADDING_MM = 1.5  # free inside each sticker edge, room for normal printer drift
    ROLL_PADDING_MM = 1.0  # label printers place the print more precisely

    def __init__(self, renderer: QrLabelRenderer, tokens: LabelTokenGenerator, *, verify_base_url: str) -> None:
        self._renderer = renderer
        # measured from a real label link, so the plan always matches the printed QR
        sample = renderer.encode(f"{verify_base_url.rstrip('/')}/v/{tokens.new_token()}")
        modules = sample.symbol_size(border=0)[0]
        self._border_ratio = (modules + 2 * renderer.QUIET_ZONE) / modules
        self._caption = renderer.CAPTION_MM * 1.4
        self._caption_size = renderer.CAPTION_MM
        self._text = PdfText()  # the PDF's own font measures, so a planned serial width is the printed one
        self._pages = {"A4": (210.0, 297.0), "LETTER": (215.9, 279.4)}
        self._margin = 10.0  # plain A4: most office printers cannot print closer to the edge
        self._footer = 5.0
        self._gap = 4.0  # room to cut between labels
        self._roll_border = 1.0
        self._presets = {
            preset.id: preset for preset in (
                SheetPreset("A4_24_63x34", "A4, 24 stickers, 63.5 x 33.9 mm", "A4", 3, 8, 63.5, 33.9, 7.25, 12.9, 66.0, 33.9),
                SheetPreset("A4_24_70x37", "A4, 24 stickers, 70 x 37 mm", "A4", 3, 8, 70.0, 37.0, 0.0, 0.5, 70.0, 37.0),
                SheetPreset("A4_21_63x38", "A4, 21 stickers, 63.5 x 38.1 mm", "A4", 3, 7, 63.5, 38.1, 7.25, 15.15, 66.0, 38.1),
            )
        }
        # the fields that apply to one layout only
        self._only = {"sheet": "SHEET", "custom_sheet": "SHEET", "start_position": "SHEET",
                      "per_page": "A4", "cut_lines": "A4", "roll_label": "ROLL"}

    @property
    def default_qr_size_mm(self) -> float:
        return self._renderer.qr_size_mm

    def presets(self) -> list[SheetPreset]:
        return list(self._presets.values())

    def printed_mm(self, qr_size_mm: float) -> float:
        """The QR with its quiet zone."""
        return qr_size_mm * self._border_ratio

    def largest_qr(self, width: float, height: float, padding: float) -> float:
        """The largest QR, in 0.5 mm steps, whose label fits a sticker of this size (at most MAX_QR_MM)."""
        room = min(width - 2 * padding, height - 2 * padding - self._caption) / self._border_ratio
        return min(self.MAX_QR_MM, math.floor(room / self.STEP_MM + self.EPSILON) * self.STEP_MM)

    def depends_on_serial(self, settings: PrintSettings) -> bool:
        """True when the label's width follows its serial: plain A4, and a roll without roll_label."""
        layout = settings.layout or "A4"
        return layout == "A4" or (layout == "ROLL" and settings.roll_label is None)

    def plan(self, settings: PrintSettings, *, serial_length: int | None = None) -> LabelLayout:
        """serial_length: characters of the serials to print; None plans for serials no wider than the QR."""
        layout = settings.layout or "A4"
        for field, only in self._only.items():
            if getattr(settings, field) is not None and layout != only:
                raise FieldNotValidError(field, f"{field} is only for layout {only}. Leave it out for layout {layout}.")
        serial_width = self._text.width("0" * (serial_length or 0), size_mm=self._caption_size)
        if layout == "SHEET":
            return self._sheet(settings)
        if layout == "ROLL":
            return self._roll(settings, serial_width)
        return self._plain(settings, serial_length, serial_width)

    # ---- the three kinds of paper ----------------------------------------------------------------

    def _sheet(self, settings: PrintSettings) -> LabelLayout:
        if settings.sheet is not None and settings.custom_sheet is not None:
            raise FieldNotValidError("custom_sheet", "Send sheet or custom_sheet, not both.")
        if settings.custom_sheet is not None:
            preset, field = self._custom(settings.custom_sheet), "custom_sheet"
        elif settings.sheet is not None:
            preset, field = self._presets[settings.sheet], "sheet"
        else:
            raise FieldNotValidError(
                "sheet", "Choose the sticker sheet: send sheet (a preset from GET /admin/code-jobs/sheets) or custom_sheet."
            )
        largest = self.largest_qr(preset.label_width, preset.label_height, self.STICKER_PADDING_MM)
        self._expect_room(largest, self.STICKER_PADDING_MM, field)
        qr = self._qr_size(settings, largest)
        count = preset.columns * preset.rows
        start = settings.start_position or 1
        if start > count:
            raise FieldNotValidError("start_position", f"This sheet has {count} stickers: start between 1 and {count}.")
        page_width, page_height = self._pages[preset.page]
        layout = LabelLayout(
            layout="SHEET", sheet=preset.id, page_width=page_width, page_height=page_height,
            columns=preset.columns, rows=preset.rows, per_page=count, first_slot=start - 1,
            qr_size_mm=qr, max_qr_size_mm=largest, printed_qr_mm=self.printed_mm(qr), caption_mm=self._caption,
            label_width=preset.label_width, label_height=preset.label_height,
            left=preset.left + (settings.offset_x_mm or 0.0), top=preset.top + (settings.offset_y_mm or 0.0),
            pitch_x=preset.pitch_x, pitch_y=preset.pitch_y,
            caption_room=preset.label_width - 2 * self.STICKER_PADDING_MM,
            stickers=True, footer=False, cut_lines=False,
        )
        self._expect_on_page(layout)
        return layout

    def _plain(self, settings: PrintSettings, serial_length: int | None, serial_width: float) -> LabelLayout:
        """Plain A4 cut by hand: the labels in a centred grid with 4 mm gaps, and a footer naming the job. Each label
        is as wide as its QR, or as its serial at full size when that is wider."""
        qr = self._qr_size(settings, self.MAX_QR_MM)
        side = self.printed_mm(qr)
        cell_width = max(side, serial_width)
        width, height = self._pages["A4"]
        cell_height = side + self._caption
        usable_width, usable_height = width - 2 * self._margin, height - 2 * self._margin - self._footer
        columns = max(1, int((usable_width + self._gap) / (cell_width + self._gap) + self.EPSILON))
        rows = max(1, int((usable_height + self._gap) / (cell_height + self._gap) + self.EPSILON))
        fits = columns * rows
        if settings.per_page is not None and settings.per_page > fits:
            serials = f" with serials of {serial_length} characters" if cell_width > side + self.EPSILON else ""
            raise FieldNotValidError("per_page", f"At {self._mm(qr)} mm{serials}, an A4 page holds at most {fits} labels.")
        used = columns * cell_width + (columns - 1) * self._gap
        return LabelLayout(
            layout="A4", sheet=None, page_width=width, page_height=height, columns=columns, rows=rows,
            per_page=settings.per_page or fits, first_slot=0,
            qr_size_mm=qr, max_qr_size_mm=self.MAX_QR_MM, printed_qr_mm=side, caption_mm=self._caption,
            label_width=cell_width, label_height=cell_height,
            left=(width - used) / 2 + (settings.offset_x_mm or 0.0), top=self._margin + (settings.offset_y_mm or 0.0),
            pitch_x=cell_width + self._gap, pitch_y=cell_height + self._gap, caption_room=cell_width,
            stickers=False, footer=True, cut_lines=bool(settings.cut_lines),
        )

    def _roll(self, settings: PrintSettings, serial_width: float) -> LabelLayout:
        """One label per page: the roll's sticker, or without roll_label a page the size of the label itself."""
        roll = settings.roll_label
        if roll is None:
            for field in ("offset_x_mm", "offset_y_mm"):
                if getattr(settings, field):
                    raise FieldNotValidError(field, "Without roll_label the page is the label itself, so there is "
                                                    "nothing to move. Send roll_label to use an offset.")
            qr = self._qr_size(settings, self.MAX_QR_MM)
            side, border = self.printed_mm(qr), self._roll_border
            cell_width = max(side, serial_width)  # the page is the label: a long serial widens it
            return LabelLayout(
                layout="ROLL", sheet=None, page_width=cell_width + 2 * border,
                page_height=side + self._caption + 2 * border, columns=1, rows=1, per_page=1, first_slot=0,
                qr_size_mm=qr, max_qr_size_mm=self.MAX_QR_MM, printed_qr_mm=side, caption_mm=self._caption,
                label_width=cell_width, label_height=side + self._caption, left=border, top=border,
                pitch_x=cell_width, pitch_y=side + self._caption, caption_room=cell_width,
                stickers=False, footer=False, cut_lines=False,
            )
        largest = self.largest_qr(roll.width_mm, roll.height_mm, self.ROLL_PADDING_MM)
        self._expect_room(largest, self.ROLL_PADDING_MM, "roll_label")
        qr = self._qr_size(settings, largest)
        layout = LabelLayout(
            layout="ROLL", sheet=None, page_width=roll.width_mm, page_height=roll.height_mm,
            columns=1, rows=1, per_page=1, first_slot=0,
            qr_size_mm=qr, max_qr_size_mm=largest, printed_qr_mm=self.printed_mm(qr), caption_mm=self._caption,
            label_width=roll.width_mm, label_height=roll.height_mm,
            left=settings.offset_x_mm or 0.0, top=settings.offset_y_mm or 0.0,
            pitch_x=roll.width_mm, pitch_y=roll.height_mm, caption_room=roll.width_mm - 2 * self.ROLL_PADDING_MM,
            stickers=True, footer=False, cut_lines=False,
        )
        self._expect_on_page(layout)
        return layout

    # ---- the checks ----------------------------------------------------------------------------

    def _custom(self, sheet: CustomSheet) -> SheetPreset:
        """The measured sheet, refused when its stickers overlap or run off the page."""
        pitch_x = sheet.label_width_mm if sheet.pitch_x_mm is None else sheet.pitch_x_mm
        pitch_y = sheet.label_height_mm if sheet.pitch_y_mm is None else sheet.pitch_y_mm
        if pitch_x + self.EPSILON < sheet.label_width_mm:
            raise FieldNotValidError("custom_sheet.pitch_x_mm", f"The horizontal pitch must be at least the sticker "
                                     f"width ({self._mm(sheet.label_width_mm)} mm), or the stickers overlap.")
        if pitch_y + self.EPSILON < sheet.label_height_mm:
            raise FieldNotValidError("custom_sheet.pitch_y_mm", f"The vertical pitch must be at least the sticker "
                                     f"height ({self._mm(sheet.label_height_mm)} mm), or the stickers overlap.")
        page_width, page_height = self._pages[sheet.page]
        right = sheet.left_mm + (sheet.columns - 1) * pitch_x + sheet.label_width_mm
        bottom = sheet.top_mm + (sheet.rows - 1) * pitch_y + sheet.label_height_mm
        if right > page_width + 0.01:
            raise FieldNotValidError("custom_sheet", f"The stickers run past the right edge of the page: they end at "
                                     f"{self._mm(right)} mm of the page's {self._mm(page_width)} mm.")
        if bottom > page_height + 0.01:
            raise FieldNotValidError("custom_sheet", f"The stickers run past the bottom of the page: they end at "
                                     f"{self._mm(bottom)} mm of the page's {self._mm(page_height)} mm.")
        return SheetPreset(None, "Custom sheet", sheet.page, sheet.columns, sheet.rows, sheet.label_width_mm,
                           sheet.label_height_mm, sheet.left_mm, sheet.top_mm, pitch_x, pitch_y)

    def _expect_room(self, largest: float, padding: float, field: str) -> None:
        if largest + self.EPSILON < self.MIN_QR_MM:
            side = self.printed_mm(self.MIN_QR_MM)
            raise FieldNotValidError(field, f"These stickers are too small for a {self._mm(self.MIN_QR_MM)} mm QR: "
                                     f"it needs stickers of at least {self._mm(side + 2 * padding, up=True)} x "
                                     f"{self._mm(side + self._caption + 2 * padding, up=True)} mm.")

    def _qr_size(self, settings: PrintSettings, largest: float) -> float:
        if settings.qr_size_mm is None:
            default = self.default_qr_size_mm
            if default > largest + self.EPSILON:  # the server default may not fit this sticker
                raise FieldNotValidError("qr_size_mm", f"On this paper the QR can be at most {self._mm(largest)} mm "
                                         f"(the default is {self._mm(default)} mm): send qr_size_mm.")
            return default
        if settings.qr_size_mm > largest + self.EPSILON:
            raise FieldNotValidError("qr_size_mm", f"On this paper the QR can be at most {self._mm(largest)} mm.")
        return settings.qr_size_mm

    def _expect_on_page(self, layout: LabelLayout) -> None:
        """With the offset, the outer labels' QRs must still print on the page."""
        last = layout.max_per_page - 1
        left, top = layout.qr_origin(0)
        right, bottom = layout.qr_origin(last)
        right += layout.printed_qr_mm
        bottom += layout.printed_qr_mm + layout.caption_mm
        if left < -self.EPSILON or right > layout.page_width + self.EPSILON:
            raise FieldNotValidError("offset_x_mm", "With this offset the outer labels would print off the page.")
        if top < -self.EPSILON or bottom > layout.page_height + self.EPSILON:
            raise FieldNotValidError("offset_y_mm", "With this offset the outer labels would print off the page.")

    def _mm(self, value: float, *, up: bool = False) -> str:
        """A measure as people write it: 22.5, 20, 63.5 (to 0.01 mm; up: never less than the value)."""
        rounded = math.ceil(value * 100 - self.EPSILON) / 100 if up else round(value, 2)
        return f"{rounded:g}"
