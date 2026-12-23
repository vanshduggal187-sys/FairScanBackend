from typing import Annotated

from fastapi import Depends, Path, Query, Response

from app.api.base_controller import BaseController
from app.api.deps import provider
from app.schemas.admin_auth import AdminPrincipal
from app.schemas.common import ErrorResponse
from app.schemas.scan_activity import ScanDetail, ScanListQuery, ScanListResponse
from app.services import ScanActivityService


class AdminScansController(BaseController):
    """The Scan Activity screen: every verification scan, linked to its label, product, batch and company."""

    def __init__(self) -> None:
        self.prefix = "/admin/scans"
        self.tags = ("admin scan activity",)
        super().__init__()

    def register_routes(self) -> None:
        self.router.add_api_route(
            "",
            self.list_scans,
            methods=["GET"],
            response_model=ScanListResponse,
            responses=self._errors(401, 422, 500, 503),
        )
        self.router.add_api_route(
            "/{scan_id}",
            self.scan,
            methods=["GET"],
            response_model=ScanDetail,
            responses=self._errors(401, 403, 404, 422, 500, 503),
        )

    def list_scans(
        self,
        query: Annotated[ScanListQuery, Query()],
        response: Response,
        admin: Annotated[AdminPrincipal, Depends(provider.current_admin)],
        service: Annotated[ScanActivityService, Depends(provider.scan_activity)],
    ) -> ScanListResponse:
        """Every scan, newest first, with its label, product, batch, company and device. Any admin may read it.

        Filters combine: result, channel, brand_id, product_id, batch_id, code_serial (one label's
        history), device_id (one phone), from_date / to_date (days in India time, both included).
        A filter that matches nothing is an empty list. For the next page send next_cursor as `cursor`.
        """
        self._private(response)
        return service.list_scans(query)

    def scan(
        self,
        # bigint: a larger number is a 422, never a database error
        scan_id: Annotated[int, Path(ge=1, le=2**63 - 1, description="scan_id from the list or from an alert")],
        response: Response,
        admin: Annotated[AdminPrincipal, Depends(provider.current_admin)],
        service: Annotated[ScanActivityService, Depends(provider.scan_activity)],
    ) -> ScanDetail:
        """One scan with its IP address, browser, GPS, device, the label's history and its alerts.

        Personal data: SUPER_ADMIN, OPERATIONS and SUPPORT only (403 ROLE_NOT_ALLOWED for VIEWER).
        404 SCAN_NOT_FOUND for an unknown scan_id.
        """
        self._private(response)
        return service.scan(scan_id, admin)

    def _private(self, response: Response) -> None:
        """Scans of other companies and personal data: never kept in a browser or shared cache."""
        response.headers["Cache-Control"] = "no-store"

    def _errors(self, *status_codes: int) -> dict[int | str, dict[str, object]]:
        return {code: {"model": ErrorResponse} for code in status_codes}
