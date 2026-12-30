from app.schemas.admin_auth import AdminPrincipal
from app.schemas.code_jobs import LayoutPreview, LayoutPreviewRequest, PrintSettings, SheetPresetInfo, SheetPresetList
from app.services.code_job_service import CodeJobService
from app.services.errors import QuantityTooLargeError, RoleNotAllowedError
from app.services.label_layout import LabelLayoutPlanner
from app.services.label_pdf import TestPageBuilder


class PrintLayoutService:
    """The print settings panel: the sticker sheet presets, a preview of the layout, and a test page.

    Nothing here touches the database or makes labels, so it answers in milliseconds and never with 503.
    Only the roles that may print labels may use it, checked from the access token.
    """

    ALLOWED_ROLES = ("SUPER_ADMIN", "OPERATIONS")  # the roles that may generate labels (CodeJobService)
    NOT_ALLOWED = "Your account may not print labels. Ask a super admin."

    def __init__(self, planner: LabelLayoutPlanner, test_pages: TestPageBuilder, *, max_quantity: int) -> None:
        self._planner = planner
        self._test_pages = test_pages
        self._max_quantity = max_quantity

    def sheets(self, admin: AdminPrincipal) -> SheetPresetList:
        self._allow(admin)
        planner = self._planner
        return SheetPresetList(items=[
            SheetPresetInfo(
                id=preset.id, name=preset.name, page=preset.page, columns=preset.columns, rows=preset.rows,
                label_width_mm=preset.label_width, label_height_mm=preset.label_height,
                left_mm=preset.left, top_mm=preset.top, pitch_x_mm=preset.pitch_x, pitch_y_mm=preset.pitch_y,
                max_qr_size_mm=planner.largest_qr(preset.label_width, preset.label_height, planner.STICKER_PADDING_MM),
            )
            for preset in planner.presets()
        ])

    def preview(self, request: LayoutPreviewRequest, admin: AdminPrincipal) -> LayoutPreview:
        """What the print file will look like: per page, pages, and the QR sizes this paper allows."""
        self._allow(admin)
        if request.quantity > self._max_quantity:  # the same limit as printing, so the preview never promises more
            raise QuantityTooLargeError(
                f"At most {self._max_quantity} labels per request. Split larger print runs into several jobs."
            )
        prefix = request.serial_prefix
        layout = self._planner.plan(
            request, serial_length=len(prefix) + CodeJobService.SERIAL_DIGITS if prefix else None
        )
        return LayoutPreview(
            layout=layout.layout, sheet=layout.sheet,
            page_width_mm=round(layout.page_width, 2), page_height_mm=round(layout.page_height, 2),
            columns=layout.columns, rows=layout.rows, per_page=layout.per_page, max_per_page=layout.max_per_page,
            start_position=layout.first_slot + 1, quantity=request.quantity, pages=layout.pages(request.quantity),
            qr_size_mm=layout.qr_size_mm, min_qr_size_mm=self._planner.MIN_QR_MM,
            max_qr_size_mm=layout.max_qr_size_mm, printed_qr_mm=round(layout.printed_qr_mm, 2),
            label_width_mm=round(layout.label_width, 2), label_height_mm=round(layout.label_height, 2),
        )

    def test_page(self, request: PrintSettings, admin: AdminPrincipal) -> bytes:
        """One PDF page showing where each label of these settings will print. Nothing on it scans."""
        self._allow(admin)
        return self._test_pages.build(self._planner.plan(request))

    def _allow(self, admin: AdminPrincipal) -> None:
        if admin.role not in self.ALLOWED_ROLES:
            raise RoleNotAllowedError(self.NOT_ALLOWED)
