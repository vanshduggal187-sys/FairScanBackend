"""The print file of one generation job as a single PDF: every label, ready to view, print or save.

Like the ZIP it is made in memory, sent once and never stored: it holds live label links.
Where each label goes is decided by LabelLayoutPlanner before the labels exist; this module only draws.
"""

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.core.labels import QrLabelRenderer
from app.core.pdf import PdfDocument, PdfPage
from app.services.label_layout import LabelLayout
from app.services.label_pack import LabelPack, PrintedLabel


class SheetMarks:
    """What is printed around the labels: cut lines on plain paper and the footer naming the job."""

    def __init__(self) -> None:
        self._line_mm = 0.15
        self._gray = 0.55  # visible to cut along, light enough not to look like part of the label
        self._footer_mm = 2.2  # text height
        self._footer_margin = 10.0

    def cut_lines(self, page: PdfPage, layout: LabelLayout, count: int) -> None:
        """Lines through the middle of the gaps between the labels of this page, 2 mm clear of every QR."""
        if count <= 0:
            return
        columns = min(count, layout.columns)
        rows = -(-count // layout.columns)
        gap_x = layout.pitch_x - layout.label_width
        gap_y = layout.pitch_y - layout.label_height
        top, bottom = layout.top, layout.top + rows * layout.pitch_y - gap_y
        left, right = layout.left, layout.left + columns * layout.pitch_x - gap_x
        for column in range(1, columns):
            x = layout.left + column * layout.pitch_x - gap_x / 2
            page.line(x, top, x, bottom, line_mm=self._line_mm, gray=self._gray)
        for row in range(1, rows):
            y = layout.top + row * layout.pitch_y - gap_y / 2
            page.line(left, y, right, y, line_mm=self._line_mm, gray=self._gray)

    def footer(self, page: PdfPage, document: PdfDocument, line: str, page_number: str) -> None:
        text, size = document.text, self._footer_mm
        baseline = page.height_mm - self._footer_margin
        number_width = text.width(page_number, size_mm=size)
        room = page.width_mm - 2 * self._footer_margin - number_width - 5
        page.write(text.shortened(line, size_mm=size, width_mm=room),
                   x_mm=self._footer_margin, baseline_mm=baseline, size_mm=size)
        page.write(page_number, x_mm=page.width_mm - self._footer_margin - number_width,
                   baseline_mm=baseline, size_mm=size)

    def caption(self, page: PdfPage, document: PdfDocument, text: str, *, middle_mm: float, baseline_mm: float,
                size_mm: float, room_mm: float) -> None:
        """Centred text; text wider than room_mm is printed smaller instead of running over the label's edge."""
        width_at_1mm = document.text.width(text, size_mm=1.0)
        size = min(size_mm, room_mm / width_at_1mm) if width_at_1mm > 0 else size_mm
        page.write(text, x_mm=middle_mm - document.text.width(text, size_mm=size) / 2, baseline_mm=baseline_mm,
                   size_mm=size)


class LabelPdfBuilder:
    """Draws each QR at its print size (the requested size plus the quiet zone) with its serial underneath."""

    def __init__(self, renderer: QrLabelRenderer, marks: SheetMarks, *, timezone: str) -> None:
        self._renderer = renderer
        self._marks = marks
        self._timezone = ZoneInfo(timezone)  # same clock as the job_reference date (expiry.timezone)

    def build(self, job: dict[str, Any], labels: list[PrintedLabel], layout: LabelLayout) -> LabelPack:
        reference = job["job_reference"]
        renderer = self._renderer.sized(layout.qr_size_mm)
        document = PdfDocument(reference, job["created_at"].astimezone(self._timezone))
        pages = layout.places(len(labels))
        remaining = iter(labels)
        for number, slots in enumerate(pages, start=1):
            page = document.add_page(layout.page_width, layout.page_height)
            if layout.cut_lines:
                self._marks.cut_lines(page, layout, len(slots))
            for slot, label in zip(slots, remaining, strict=False):
                self._draw(page, document, renderer, layout, slot, label)
            if layout.footer:  # a roll page is the label itself; a sticker sheet's edge may be stickers
                self._marks.footer(page, document, self._footer_line(document, job), f"Page {number} of {len(pages)}")
        return LabelPack(
            job_id=str(job["job_id"]),
            job_reference=reference,
            filename=f"{reference}.pdf",
            content=document.save(),
            media_type="application/pdf",
        )

    def _draw(self, page: PdfPage, document: PdfDocument, renderer: QrLabelRenderer, layout: LabelLayout,
              slot: int, label: PrintedLabel) -> None:
        box_x, _ = layout.box(slot)
        _, top = layout.qr_origin(slot)
        middle = box_x + layout.label_width / 2
        page.squares(renderer.runs(label.qr), x_mm=middle - renderer.side_mm(label.qr) / 2, y_mm=top,
                     unit_mm=renderer.module_mm(label.qr))
        size = renderer.CAPTION_MM
        self._marks.caption(page, document, label.serial, middle_mm=middle,
                            baseline_mm=top + layout.printed_qr_mm + size * 0.9, size_mm=size,
                            room_mm=layout.caption_room)

    def _footer_line(self, document: PdfDocument, job: dict[str, Any]) -> str:
        """What the sheet is for, so printed pages of different batches are not mixed up. A name in a script
        the built-in font lacks is replaced by the SKU; the job reference always identifies the sheet."""
        text = document.text
        product = next((value for value in (job["product_name"], job["sku"]) if text.showable(value)), None)
        batch = f"Batch {job['batch_number']}" if text.showable(job["batch_number"]) else None
        return " | ".join(part for part in (job["job_reference"], "Print at 100%", batch, product) if part)


class TestPageBuilder:
    """One page on plain paper showing where every label of a layout will print: each sticker's outline, a crossed
    box where each QR goes, and "TEST n" where its serial goes. Nothing on it scans; no labels are made.

    Held against a sticker sheet up to the light, it shows whether the printer needs an offset.
    """

    __test__ = False  # not a pytest test class, whatever its name

    TITLE = "FairScan test page"

    def __init__(self, marks: SheetMarks, *, timezone: str) -> None:
        self._marks = marks
        self._timezone = ZoneInfo(timezone)
        self._outline_mm = 0.2

    def build(self, layout: LabelLayout) -> bytes:
        document = PdfDocument(self.TITLE, datetime.now(self._timezone))
        page = document.add_page(layout.page_width, layout.page_height)
        slots = layout.places(layout.per_page - layout.first_slot)[0]
        if layout.cut_lines:
            self._marks.cut_lines(page, layout, len(slots))
        for slot in slots:
            self._draw(page, document, layout, slot)
        if layout.footer:
            self._marks.footer(page, document, "TEST PAGE - no labels, nothing on it scans | Print at 100%", "Page 1 of 1")
        return document.save()

    def _draw(self, page: PdfPage, document: PdfDocument, layout: LabelLayout, slot: int) -> None:
        line = self._outline_mm
        box_x, box_y = layout.box(slot)
        if layout.stickers:
            page.rectangle(box_x, box_y, layout.label_width, layout.label_height, line_mm=line)
        x, y = layout.qr_origin(slot)
        side = layout.printed_qr_mm
        page.rectangle(x, y, side, side, line_mm=line, gray=0.6)  # the white border's outer edge
        inset = (side - layout.qr_size_mm) / 2
        inner_x, inner_y, inner = x + inset, y + inset, layout.qr_size_mm
        page.rectangle(inner_x, inner_y, inner, inner, line_mm=line)  # the QR itself
        page.line(inner_x, inner_y, inner_x + inner, inner_y + inner, line_mm=line)
        page.line(inner_x + inner, inner_y, inner_x, inner_y + inner, line_mm=line)
        self._marks.caption(page, document, f"TEST {slot + 1}", middle_mm=box_x + layout.label_width / 2,
                            baseline_mm=y + side + QrLabelRenderer.CAPTION_MM * 0.9,
                            size_mm=QrLabelRenderer.CAPTION_MM, room_mm=layout.caption_room)
