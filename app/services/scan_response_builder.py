from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.schemas.scans import (
    BatchInfo,
    BrandInfo,
    CodeInfo,
    FirstScan,
    ProductInfo,
    ScanActions,
    VerifyResponse,
)
from app.services.web_link import WebLinkFilter


class ScanResponseBuilder:
    """Turns the row from scans.verify_scan into the public verify response.

    Never exposes who scanned first: only the date and city.
    """

    GENUINE = "GENUINE_FIRST_SCAN"

    def __init__(self, display_timezone: str) -> None:
        self._zone = ZoneInfo(display_timezone)  # resolved once, not per request
        self._links = WebLinkFilter()

    def build(self, row: dict[str, Any]) -> VerifyResponse:
        result: str = row["scan_result"]
        matched = row["code_id"] is not None
        first_at: datetime | None = row["first_scanned_at"]
        first_city: str | None = row["first_scan_city"]
        return VerifyResponse(
            scan_ref=row["scan_ref"],
            result=result,
            is_genuine=result == self.GENUINE,
            message=self._recall_warning(row) + self.message(result, first_at, first_city),
            code=CodeInfo(code_serial=row["code_serial"], scan_sequence_no=row["scan_sequence_no"]) if matched else None,
            first_scan=FirstScan(scanned_at=first_at, city=first_city) if first_at else None,
            product=self._product(row) if matched else None,
            batch=self._batch(row) if matched else None,
            brand=BrandInfo(name=row["brand_name"], support_phone=row["support_phone"]) if matched else None,
            actions=ScanActions(report_counterfeit_url=f"/reports/counterfeit?scan_ref={row['scan_ref']}"),
        )

    def message(self, result: str, first_at: datetime | None, first_city: str | None) -> str:
        if result == self.GENUINE:
            return "This product is genuine. You are the first to verify this code."
        if result == "ALREADY_SCANNED":
            return f"This code was already verified{self._when(first_at)}{self._where(first_city)}. The product may be a copy."
        if result == "EXPIRED":
            return "This code has expired because the product is past its expiry date."
        if result == "REVOKED":
            return "This code has been cancelled by the brand. Do not use this product and contact the brand."
        if result == "INVALID_CODE":
            return "This code is not recognised. The product may be a copy."
        return "We could not verify this code. Please try again."

    def _recall_warning(self, row: dict[str, Any]) -> str:
        """Comes first, whatever the result: a client may show only the message."""
        if row["batch_status"] != "RECALLED":
            return ""
        reason = (row["recall_reason"] or "").strip().rstrip(".")
        return f"Product recalled: {reason}. Do not use. " if reason else "Product recalled. Do not use. "

    def _product(self, row: dict[str, Any]) -> ProductInfo:
        return ProductInfo(name=row["product_name"], sku=row["sku"], image_url=self._links.clean(row["image_url"]))

    def _batch(self, row: dict[str, Any]) -> BatchInfo:
        return BatchInfo(
            batch_number=row["batch_number"],
            status=row["batch_status"],
            recall_reason=row["recall_reason"],
            manufacturing_date=row["manufacturing_date"],
            expiry_date=row["expiry_date"],
        )

    def _when(self, first_at: datetime | None) -> str:
        if first_at is None:
            return ""
        local = first_at.astimezone(self._zone)
        return f" on {local.day} {local:%b %Y}"

    def _where(self, city: str | None) -> str:
        return f" in {city}" if city else ""
