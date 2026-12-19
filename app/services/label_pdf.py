"""The print file of one generation job as a single PDF: every label, ready to view, print or save.

Like the ZIP it is made in memory, sent once and never stored: it holds live label links.
"""

from dataclasses import dataclass
from typing import Any
from zoneinfo import ZoneInfo

from app.core.labels import QrLabelRenderer
from app.core.pdf import PdfDocument, PdfPage
from app.services.label_pack import LabelPack, PrintedLabel


@dataclass(frozen=True, slots=True)
class LabelSheet:
    """How labels are placed on the paper. All measures in mm."""

    page_width: float
    page_height: float
    cell_width: float
    cell_height: float
    columns: int
    rows: int
    gap: float
    left: float
    top: float

    @property
    def per_page(self) -> int:
        return self.columns * self.rows

    def position(self, slot: int) -> tuple[float, float]:
        """Top left corner of the slot's cell, filling rows from left to right."""
        row, column = divmod(slot, self.columns)
        return self.left + column * (self.cell_width + self.gap), self.top + row * (self.cell_height + self.gap)


class SheetPlanner:
    """Chooses the paper: as many labels as fit on A4, or one label per page for roll printers."""

    def __init__(self) -> None:
        self._a4 = (210.0, 297.0)
        self._margin = 10.0  # most office printers cannot print closer to the edge
        self._footer = 5.0
        self._gap = 4.0  # room to cut between labels
        self._roll_border = 1.0

    def plan(self, layout: str, cell_width: float, cell_height: float) -> LabelSheet:
        return self._roll(cell_width, cell_height) if layout == "ROLL" else self._sheet(cell_width, cell_height)

    def _roll(self, cell_width: float, cell_height: float) -> LabelSheet:
        border = self._roll_border
        return LabelSheet(
            page_width=cell_width + 2 * border, page_height=cell_height + 2 * border,
            cell_width=cell_width, cell_height=cell_height,
            columns=1, rows=1, gap=0.0, left=border, top=border,
        )

    def _sheet(self, cell_width: float, cell_height: float) -> LabelSheet:
        width, height = self._a4
        usable_width, usable_height = width - 2 * self._margin, height - 2 * self._margin - self._footer
        columns = max(1, int((usable_width + self._gap) / (cell_width + self._gap)))
        rows = max(1, int((usable_height + self._gap) / (cell_height + self._gap)))
        used = columns * cell_width + (columns - 1) * self._gap
        return LabelSheet(
            page_width=width, page_height=height, cell_width=cell_width, cell_height=cell_height,
            columns=columns, rows=rows, gap=self._gap, left=(width - used) / 2, top=self._margin,
        )


class LabelPdfBuilder:
    """Draws each QR at its print size (LABEL_QR_SIZE_MM plus the quiet zone) with its serial underneath."""

    def __init__(self, renderer: QrLabelRenderer, planner: SheetPlanner, *, timezone: str) -> None:
        self._renderer = renderer
        self._planner = planner
        self._timezone = ZoneInfo(timezone)  # same clock as the job_reference date (expiry.timezone)
        self._footer_mm = 2.2  # text height
        self._footer_margin = 10.0

    def build(self, job: dict[str, Any], labels: list[PrintedLabel], *, layout: str) -> LabelPack:
        reference = job["job_reference"]
        document = PdfDocument(reference, job["created_at"].astimezone(self._timezone))
        caption = self._renderer.CAPTION_MM
        # serials of one job are equally long and its QRs equally big, but nothing here depends on it
        cell_width = max(max(self._renderer.side_mm(label.qr), document.text.width(label.serial, size_mm=caption))
                         for label in labels)
        qr_height = max(self._renderer.side_mm(label.qr) for label in labels)
        sheet = self._planner.plan(layout, cell_width, qr_height + caption * 1.4)

        pages = [labels[start: start + sheet.per_page] for start in range(0, len(labels), sheet.per_page)]
        for number, on_page in enumerate(pages, start=1):
            page = document.add_page(sheet.page_width, sheet.page_height)
            for slot, label in enumerate(on_page):
                self._draw(page, document, label, sheet, slot, qr_height)
            if layout != "ROLL":  # a roll page is the label itself
                self._footer(page, document, job, f"Page {number} of {len(pages)}")
        return LabelPack(
            job_id=str(job["job_id"]),
            job_reference=reference,
            filename=f"{reference}.pdf",
            content=document.save(),
            media_type="application/pdf",
        )

    def _draw(
        self, page: PdfPage, document: PdfDocument, label: PrintedLabel, sheet: LabelSheet, slot: int, qr_height: float
    ) -> None:
        left, top = sheet.position(slot)
        middle = left + sheet.cell_width / 2
        page.squares(
            self._renderer.runs(label.qr),
            x_mm=middle - self._renderer.side_mm(label.qr) / 2,
            y_mm=top,
            unit_mm=self._renderer.module_mm(label.qr),
        )
        size = self._renderer.CAPTION_MM
        page.write(
            label.serial,
            x_mm=middle - document.text.width(label.serial, size_mm=size) / 2,
            baseline_mm=top + qr_height + size * 0.9,
            size_mm=size,
        )

    def _footer(self, page: PdfPage, document: PdfDocument, job: dict[str, Any], page_number: str) -> None:
        """What the sheet is for, so printed pages of different batches are not mixed up. A name in a script
        the built-in font lacks is replaced by the SKU; the job reference always identifies the sheet."""
        text, size = document.text, self._footer_mm
        product = next((value for value in (job["product_name"], job["sku"]) if text.showable(value)), None)
        batch = f"Batch {job['batch_number']}" if text.showable(job["batch_number"]) else None
        line = " | ".join(part for part in (job["job_reference"], "Print at 100%", batch, product) if part)
        baseline = page.height_mm - self._footer_margin
        number_width = text.width(page_number, size_mm=size)
        room = page.width_mm - 2 * self._footer_margin - number_width - 5
        page.write(text.shortened(line, size_mm=size, width_mm=room),
                   x_mm=self._footer_margin, baseline_mm=baseline, size_mm=size)
        page.write(page_number, x_mm=page.width_mm - self._footer_margin - number_width,
                   baseline_mm=baseline, size_mm=size)
