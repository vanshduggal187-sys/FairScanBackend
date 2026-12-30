"""QR label images that every phone camera, Google Lens and 2D barcode scanner can read (HLD 6.3).

The QR holds only the https verify link, so any scanner offers to open it as a web page.
Print rules: error correction level M or higher, a quiet zone of 4 modules, and at least
20 x 20 mm for the QR itself.
"""

import io
from collections.abc import Iterator
from xml.sax.saxutils import escape

import segno


class QrLabelRenderer:
    """Encodes a link once, then draws it as a print-size SVG label or a PNG (the PDF uses runs())."""

    ERROR_LEVEL = "m"   # at least M; segno raises it for free when the same QR size has room
    QUIET_ZONE = 4      # light modules around the code: scanners need them to find it
    PNG_SCALE = 10      # pixels per module
    CAPTION_MM = 1.8    # serial text height: about 5 pt, the smallest a label printer prints legibly
    CHAR_WIDTH = 0.62   # width of a monospace character, as a share of the font size
    MM_PER_INCH = 25.4

    def __init__(self, *, qr_size_mm: float) -> None:
        self._qr_size_mm = qr_size_mm

    @property
    def qr_size_mm(self) -> float:
        """Printed width of the QR without its quiet zone."""
        return self._qr_size_mm

    def sized(self, qr_size_mm: float) -> "QrLabelRenderer":
        """The same renderer drawing at another size (encoding does not depend on the size)."""
        return self if qr_size_mm == self._qr_size_mm else QrLabelRenderer(qr_size_mm=qr_size_mm)

    def encode(self, link: str) -> segno.QRCode:
        """The slow step (about 5 ms: it tries all 8 masks and keeps the easiest to read)."""
        return segno.make_qr(link, error=self.ERROR_LEVEL)  # always a full QR, never a Micro QR

    def module_mm(self, qr: segno.QRCode) -> float:
        """Printed width of one module."""
        return self._qr_size_mm / qr.symbol_size(border=0)[0]

    def side_mm(self, qr: segno.QRCode) -> float:
        """Printed width of the QR with its quiet zone."""
        return qr.symbol_size(border=self.QUIET_ZONE)[0] * self.module_mm(qr)

    def svg(self, qr: segno.QRCode, caption: str) -> str:
        """Vector label at its printed size: the QR with its quiet zone and the caption underneath.

        Units inside the drawing are modules; width and height are in mm, so it prints at the
        right size from any program. The caption keeps a fixed, readable size: a long serial makes
        the label wider (the QR stays centred) instead of making the text too small to read.
        """
        modules = qr.symbol_size(border=0)[0]
        module_mm = self._qr_size_mm / modules
        side = modules + 2 * self.QUIET_ZONE
        font = self.CAPTION_MM / module_mm
        width = max(side, self.CHAR_WIDTH * font * len(caption) + 2)
        height = side + font * 1.4
        shift = (width - side) / 2
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width * module_mm:.2f}mm" '
            f'height="{height * module_mm:.2f}mm" viewBox="0 0 {width:.2f} {height:.2f}" shape-rendering="crispEdges">'
            f'<rect width="{width:.2f}" height="{height:.2f}" fill="#fff"/>'
            f'<path fill="#000" transform="translate({shift:.2f} 0)" d="{self._path(qr)}"/>'
            f'<text x="{width / 2:.2f}" y="{side + font * 0.9:.2f}" font-family="DejaVu Sans Mono,Consolas,monospace" '
            f'font-size="{font:.2f}" text-anchor="middle" fill="#000">{escape(caption)}</text>'
            "</svg>"
        )

    def png(self, qr: segno.QRCode) -> bytes:
        """Raster copy for screens and quick tests. Its DPI makes it print at the same size as the SVG."""
        modules = qr.symbol_size(border=0)[0]
        dpi = round(self.PNG_SCALE * modules * self.MM_PER_INCH / self._qr_size_mm)
        out = io.BytesIO()
        qr.save(out, kind="png", scale=self.PNG_SCALE, border=self.QUIET_ZONE, dpi=dpi)
        return out.getvalue()

    def _path(self, qr: segno.QRCode) -> str:
        """One path for all dark modules: each horizontal run becomes one rectangle."""
        return "".join(f"M{x} {y}h{run}v1h-{run}z" for x, y, run in self.runs(qr))

    def runs(self, qr: segno.QRCode) -> Iterator[tuple[int, int, int]]:
        """Each horizontal run of dark modules as (column, row, length), counted with the quiet zone."""
        offset = self.QUIET_ZONE
        for y, row in enumerate(qr.matrix):
            x, width = 0, len(row)
            while x < width:
                if not row[x]:
                    x += 1
                    continue
                start = x
                while x < width and row[x]:
                    x += 1
                yield start + offset, y + offset, x - start
