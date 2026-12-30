"""The print file of one generation job: a ZIP made in memory and sent once, never stored.

It holds the only copy of the raw tokens (HLD 6.2): keep it private and delete it after printing.
"""

import csv
import io
import json
import zipfile
from dataclasses import dataclass
from datetime import datetime
from html import escape
from typing import Any
from zoneinfo import ZoneInfo

import segno

from app.core.labels import QrLabelRenderer


@dataclass(frozen=True, slots=True)
class PrintedLabel:
    serial: str
    link: str
    qr: segno.QRCode
    png: bytes | None


@dataclass(frozen=True, slots=True)
class LabelPack:
    job_id: str
    job_reference: str
    filename: str
    content: bytes
    media_type: str


class ZipFolder:
    """Writes files under one top folder of a ZIP, all with the job's time."""

    def __init__(self, archive: zipfile.ZipFile, folder: str, stamp: tuple[int, int, int, int, int, int]) -> None:
        self._archive = archive
        self._folder = folder
        self._stamp = stamp

    def add(self, name: str, data: str | bytes, *, compress: bool = True) -> None:
        info = zipfile.ZipInfo(f"{self._folder}/{name}", date_time=self._stamp)
        info.compress_type = zipfile.ZIP_DEFLATED if compress else zipfile.ZIP_STORED
        self._archive.writestr(info, data)


class LabelPackBuilder:
    """codes.csv for the printer's variable-data software, one SVG per label at its printed size,
    optional PNGs, a print_sheet.html to print or test-scan straight from a browser, and job.json."""

    README = (
        "FairScan print file - CONFIDENTIAL\n"
        "\n"
        "Every QR here is a live, genuine label. This ZIP is the only copy of their secret links:\n"
        "FairScan keeps only a one-way hash and cannot send it again.\n"
        "Give it only to the printer, and delete every copy after printing.\n"
        "If it leaks or is lost, revoke this job's labels and generate a new job.\n"
        "\n"
        "codes.csv         code_serial and verify_url, one row per label (for variable-data printing)\n"
        "labels/*.svg      each label at its printed size: QR {size} mm plus quiet zone, serial underneath\n"
        "png/*.png         the same QR as an image (only when requested)\n"
        "print_sheet.html  every label on A4 pages: open in a browser to print or to test-scan from the screen\n"
        "job.json          what was generated\n"
        "\n"
        "Print rules: keep the white border (quiet zone) around each QR, print black on white or another\n"
        "light background, and never print the QR smaller than {size} mm.\n"
    )

    def __init__(self, renderer: QrLabelRenderer, *, timezone: str = "UTC") -> None:
        self._renderer = renderer
        self._timezone = ZoneInfo(timezone)  # same clock as the job_reference date (expiry.timezone)

    def build(self, job: dict[str, Any], labels: list[PrintedLabel], *, qr_size_mm: float) -> LabelPack:
        """qr_size_mm: the printed QR without its quiet zone, as the request chose it."""
        reference = job["job_reference"]
        stamp = self._zip_time(job["created_at"])
        renderer = self._renderer.sized(qr_size_mm)
        svgs = [renderer.svg(label.qr, label.serial) for label in labels]

        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            pack = ZipFolder(archive, reference, stamp)
            pack.add("README.txt", self.README.format(size=self._format_mm(qr_size_mm)))
            pack.add("codes.csv", self._csv(labels))
            for label, svg in zip(labels, svgs, strict=True):
                pack.add(f"labels/{label.serial}.svg", svg)
                if label.png is not None:
                    pack.add(f"png/{label.serial}.png", label.png, compress=False)  # PNG is already compressed
            pack.add("print_sheet.html", self._sheet(job, svgs))
            pack.add("job.json", json.dumps(self._summary(job, labels, qr_size_mm), indent=2, default=str))
        return LabelPack(
            job_id=str(job["job_id"]),
            job_reference=reference,
            filename=f"{reference}.zip",
            content=out.getvalue(),
            media_type="application/zip",
        )

    def _csv(self, labels: list[PrintedLabel]) -> str:
        text = io.StringIO()
        writer = csv.writer(text, lineterminator="\r\n")
        writer.writerow(["code_serial", "verify_url"])
        writer.writerows([label.serial, label.link] for label in labels)
        return text.getvalue()

    def _sheet(self, job: dict[str, Any], svgs: list[str]) -> str:
        title = escape(f"{job['job_reference']} - {job['product_name']} - batch {job['batch_number']}")
        cells = "".join(f"<div>{svg}</div>" for svg in svgs)
        return (
            "<!DOCTYPE html><html><head><meta charset=\"utf-8\">"
            f"<title>{title}</title><style>"
            "@page{size:A4;margin:10mm}"
            "body{margin:0;font-family:sans-serif;background:#fff}"
            "h1{font-size:12px;font-weight:normal;margin:0 0 4mm}"
            ".grid{display:flex;flex-wrap:wrap;gap:4mm}"
            ".grid div{break-inside:avoid}"
            "@media print{h1{display:none}}"
            f"</style></head><body><h1>{title}. Print at 100% (no fit to page).</h1>"
            f"<div class=\"grid\">{cells}</div></body></html>"
        )

    def _summary(self, job: dict[str, Any], labels: list[PrintedLabel], qr_size_mm: float) -> dict[str, Any]:
        return {
            "job_id": job["job_id"],
            "job_reference": job["job_reference"],
            "brand": {"code": job["brand_code"], "name": job["brand_name"]},
            "product": {"sku": job["sku"], "name": job["product_name"]},
            "batch": {"number": job["batch_number"], "expiry_date": job["expiry_date"]},
            "quantity": len(labels),
            "first_serial": labels[0].serial,
            "last_serial": labels[-1].serial,
            "created_at": job["created_at"],
            "qr": {
                "symbology": "QR (ISO/IEC 18004)",
                "error_correction": "M or higher",
                "size_mm": qr_size_mm,
                "quiet_zone_modules": QrLabelRenderer.QUIET_ZONE,
            },
        }

    def _zip_time(self, created_at: datetime) -> tuple[int, int, int, int, int, int]:
        moment = created_at.astimezone(self._timezone)  # ZIP stores wall-clock time without a zone
        return (moment.year, moment.month, moment.day, moment.hour, moment.minute, moment.second)

    def _format_mm(self, value: float) -> str:
        return f"{value:g}"
