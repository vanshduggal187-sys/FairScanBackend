"""A small PDF writer for label sheets: vector shapes and Courier text, standard library only.

Measured in mm from the top left corner of the page. Vector output stays sharp at any printer
resolution, which is what a QR of 20 mm needs.
"""

import zlib
from collections.abc import Iterable
from datetime import datetime


class PdfText:
    """Text a PDF can show without carrying a font: the Windows-1252 (Western European) characters."""

    def __init__(self) -> None:
        self._encoding = "cp1252"
        self.char_width = 0.6  # every Courier character, as a share of the font size

    def showable(self, text: str | None) -> bool:
        """False for empty text and for scripts the built-in font lacks (Hindi, Tamil, emoji...)."""
        if not text or not text.isprintable():
            return False
        try:
            text.encode(self._encoding)
        except UnicodeEncodeError:
            return False
        return True

    def shortened(self, text: str, *, size_mm: float, width_mm: float) -> str:
        """The text, cut with "..." when it is wider than width_mm."""
        fits = max(0, int(width_mm / (self.char_width * size_mm) + 1e-6))
        return text if len(text) <= fits else text[: max(0, fits - 3)].rstrip() + "..."[:fits]

    def width(self, text: str, *, size_mm: float) -> float:
        return self.char_width * size_mm * len(text)

    def literal(self, text: str) -> bytes:
        """A PDF string; a character the font lacks becomes "?" instead of an error."""
        raw = text.encode(self._encoding, errors="replace")
        return b"(" + raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)") + b")"


class PdfPage:
    """One page being drawn."""

    def __init__(self, width_mm: float, height_mm: float, text: PdfText) -> None:
        self.width_mm = width_mm
        self.height_mm = height_mm
        self._text = text
        self._points_per_mm = 72 / 25.4
        k = self._points_per_mm
        # from here on 1 unit is 1 mm and y runs down from the top edge
        self._parts = [f"{k:.6f} 0 0 {-k:.6f} 0 {height_mm * k:.4f} cm\n".encode("ascii")]

    def squares(self, runs: Iterable[tuple[int, int, int]], *, x_mm: float, y_mm: float, unit_mm: float) -> None:
        """Black squares of unit_mm on a grid that starts at (x, y): runs of (column, row, length).

        All of them are one path, filled once: separate fills would leave hairlines between rows.
        """
        path = "".join(f"{column} {row} {length} 1 re\n" for column, row, length in runs)
        self._parts.append(f"q {unit_mm:.6f} 0 0 {unit_mm:.6f} {x_mm:.4f} {y_mm:.4f} cm\n{path}f Q\n".encode("ascii"))

    def rectangle(self, x_mm: float, y_mm: float, width_mm: float, height_mm: float, *,
                  line_mm: float, gray: float = 0.0) -> None:
        """The outline of a rectangle; gray 0 is black, 1 is white."""
        self._parts.append(f"q {gray:.3f} G {line_mm:.4f} w {x_mm:.4f} {y_mm:.4f} {width_mm:.4f} {height_mm:.4f} re S Q\n"
                           .encode("ascii"))

    def line(self, x1_mm: float, y1_mm: float, x2_mm: float, y2_mm: float, *, line_mm: float, gray: float = 0.0) -> None:
        self._parts.append(f"q {gray:.3f} G {line_mm:.4f} w {x1_mm:.4f} {y1_mm:.4f} m {x2_mm:.4f} {y2_mm:.4f} l S Q\n"
                           .encode("ascii"))

    def write(self, text: str, *, x_mm: float, baseline_mm: float, size_mm: float) -> None:
        start = f"BT /F1 {size_mm:.4f} Tf 1 0 0 -1 {x_mm:.4f} {baseline_mm:.4f} Tm ".encode("ascii")
        self._parts.append(start + self._text.literal(text) + b" Tj ET\n")

    def media_box(self) -> str:
        return f"[0 0 {self.width_mm * self._points_per_mm:.4f} {self.height_mm * self._points_per_mm:.4f}]"

    def stream(self) -> bytes:
        return zlib.compress(b"".join(self._parts), 6)


class PdfDocument:
    """Pages plus the title a viewer shows. Asks print dialogs for 100% instead of "fit to page"."""

    def __init__(self, title: str, created_at: datetime) -> None:
        self.text = PdfText()
        self._title = title
        self._created_at = created_at
        self._pages: list[PdfPage] = []

    def add_page(self, width_mm: float, height_mm: float) -> PdfPage:
        page = PdfPage(width_mm, height_mm, self.text)
        self._pages.append(page)
        return page

    def save(self) -> bytes:
        first_page = 5  # objects 1 to 4 are the catalog, the page list, the font and the title
        kids = " ".join(f"{first_page + 2 * index} 0 R" for index in range(len(self._pages)))
        objects = [
            b"<< /Type /Catalog /Pages 2 0 R /ViewerPreferences << /DisplayDocTitle true /PrintScaling /None >> >>",
            f"<< /Type /Pages /Count {len(self._pages)} /Kids [{kids}] >>".encode("ascii"),
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>",
            b"<< /Title " + self.text.literal(self._title) + b" /Producer (FairScan) /CreationDate "
            + self.text.literal(self._date()) + b" >>",
        ]
        for index, page in enumerate(self._pages):
            content = page.stream()
            objects.append(
                f"<< /Type /Page /Parent 2 0 R /MediaBox {page.media_box()} /Resources << /Font << /F1 3 0 R >> >> "
                f"/Contents {first_page + 2 * index + 1} 0 R >>".encode("ascii")
            )
            objects.append(
                f"<< /Length {len(content)} /Filter /FlateDecode >>\nstream\n".encode("ascii") + content + b"\nendstream"
            )
        return self._file(objects)

    def _file(self, objects: list[bytes]) -> bytes:
        out = bytearray(b"%PDF-1.6\n%\xe2\xe3\xcf\xd3\n")
        offsets = []
        for number, body in enumerate(objects, start=1):
            offsets.append(len(out))
            out += f"{number} 0 obj\n".encode("ascii") + body + b"\nendobj\n"
        table_at = len(out)
        out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii")
        out += "".join(f"{offset:010d} 00000 n \n" for offset in offsets).encode("ascii")
        out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R /Info 4 0 R >>\nstartxref\n{table_at}\n%%EOF\n".encode("ascii")
        return bytes(out)

    def _date(self) -> str:
        zone = self._created_at.strftime("%z") or "+0000"
        return f"D:{self._created_at:%Y%m%d%H%M%S}{zone[:3]}'{zone[3:5]}'"
