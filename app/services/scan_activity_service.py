from datetime import date, datetime, time, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from app.database import ScanActivityRepository
from app.schemas.admin_auth import AdminPrincipal
from app.schemas.scan_activity import (
    LabelAlert,
    ScanBatch,
    ScanBrand,
    ScanDetail,
    ScanDevice,
    ScanDeviceDetail,
    ScanGps,
    ScanItem,
    ScanLabel,
    ScanLabelDetail,
    ScanListQuery,
    ScanListResponse,
    ScanNetwork,
    ScanProduct,
)
from app.services.errors import RoleNotAllowedError, ScanNotFoundError
from app.services.page_cursor import PageCursor


class ScanActivityService:
    """The Scan Activity screen: every scan newest first, and one scan in detail. One database round trip each.

    Days in the date filter are days in India time (the time zone labels expire in), so "18 Dec" means
    what the admin sees on the clock, not a UTC day.
    """

    def __init__(self, scans: ScanActivityRepository, cursor: PageCursor, *, timezone: str) -> None:
        self._scans = scans
        self._cursor = cursor
        self._zone = ZoneInfo(timezone)
        self._detail_roles = ("SUPER_ADMIN", "OPERATIONS", "SUPPORT")  # IP and location are personal data
        self._largest_scan_id = 2**63 - 1  # scan_events.scan_id is a bigint
        self._genuine = "GENUINE_FIRST_SCAN"

    def list_scans(self, query: ScanListQuery) -> ScanListResponse:
        before_scanned_at, before_scan_id = (
            self._cursor.decode(query.cursor, self._cursor.moment, self.scan_id) if query.cursor else (None, None)
        )
        rows = self._scans.list_scans(
            result=query.result,
            channel=query.channel,
            brand_id=query.brand_id,
            product_id=query.product_id,
            batch_id=query.batch_id,
            code_serial=query.code_serial,
            device_id=query.device_id,
            scanned_from=self._day_start(query.from_date),
            scanned_before=self._day_start(query.to_date + timedelta(days=1)) if query.to_date else None,
            before_scanned_at=before_scanned_at,
            before_scan_id=before_scan_id,
            row_limit=query.limit + 1,  # one extra row says whether there is a next page
        )
        page = rows[: query.limit]
        return ScanListResponse(
            items=[self._item(row) for row in page],
            next_cursor=self._cursor.encode(page[-1]["scanned_at"].isoformat(), str(page[-1]["scan_id"]))
            if len(rows) > query.limit
            else None,
        )

    def scan(self, scan_id: int, admin: AdminPrincipal) -> ScanDetail:
        self._expect_allowed(admin.role in self._detail_roles)  # fast answer from the token; the database checks again
        row = self._scans.scan_detail(
            admin_id=admin.platform_admin_id, allowed_roles=self._detail_roles, scan_id=scan_id
        )
        self._expect_allowed(row["allowed"])
        if row["scan_id"] is None:
            raise ScanNotFoundError("There is no scan with this number.")
        return self._detail(row)

    def scan_id(self, value: str) -> int:
        """A scan number from a page link: digits only and within bigint, so it can never fail in Postgres."""
        if not value.isascii() or not value.isdigit() or len(value) > 19 or not 1 <= int(value) <= self._largest_scan_id:
            raise ValueError("not a scan number")
        return int(value)

    def _day_start(self, day: date | None) -> datetime | None:
        return datetime.combine(day, time.min, tzinfo=self._zone) if day else None

    def _expect_allowed(self, allowed: bool) -> None:
        if not allowed:
            raise RoleNotAllowedError(
                "Your account may not open scan details (IP address, location, device). Ask a super admin."
            )

    def _item(self, row: dict[str, Any]) -> ScanItem:
        return ScanItem(
            **self._common(row),
            label=ScanLabel(code_serial=row["code_serial"], status=row["code_status"])
            if row["code_serial"] is not None else None,
            device=ScanDevice(device_id=row["device_id"], platform=row["device_platform"])
            if row["device_id"] is not None else None,
        )

    def _detail(self, row: dict[str, Any]) -> ScanDetail:
        return ScanDetail(
            **self._common(row),
            label=ScanLabelDetail(
                code_serial=row["code_serial"],
                status=row["code_status"],
                total_scans=row["total_scan_count"],
                first_verified_at=row["consumed_at"],
                first_verified_scan_id=row["consumed_scan_id"],
            ) if row["code_serial"] is not None else None,
            device=ScanDeviceDetail(
                device_id=row["device_id"],
                platform=row["device_platform"],
                model=row["device_model"],
                app_version=row["app_version"],
                is_blocked=row["is_blocked"],
                first_seen_at=row["device_first_seen_at"],
                last_seen_at=row["device_last_seen_at"],
            ) if row["device_id"] is not None else None,
            network=ScanNetwork(ip_address=row["ip_address"], user_agent=row["user_agent"]),
            gps=ScanGps(latitude=row["latitude"], longitude=row["longitude"], accuracy_m=row["gps_accuracy_m"])
            if row["latitude"] is not None and row["longitude"] is not None else None,
            label_alerts=[LabelAlert(**alert) for alert in row["label_alerts"]],
        )

    def _common(self, row: dict[str, Any]) -> dict[str, Any]:
        """The fields the list and the detail share. Product, batch and brand are each left out (null)
        when the scan has none: a made-up code belongs to no label."""
        return {
            "scan_id": row["scan_id"],
            "scan_ref": row["scan_ref"],
            "scanned_at": row["scanned_at"],
            "result": row["scan_result"],
            "is_genuine": row["scan_result"] == self._genuine,
            "scan_number": row["scan_sequence_no"],
            "channel": row["scan_channel"],
            "city": row["city"],
            "country_code": row["country_code"],
            "product": ScanProduct(product_id=row["product_id"], sku=row["sku"], name=row["product_name"])
            if row["product_id"] is not None else None,
            "batch": ScanBatch(batch_id=row["batch_id"], batch_number=row["batch_number"],
                               expiry_date=row["expiry_date"], status=row["batch_status"])
            if row["batch_id"] is not None else None,
            "brand": ScanBrand(brand_id=row["brand_id"], brand_code=row["brand_code"], name=row["brand_name"])
            if row["brand_id"] is not None else None,
        }
