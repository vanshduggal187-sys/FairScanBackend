from typing import Annotated
from uuid import UUID

from fastapi import Depends, Path, Query, Request, Response

from app.api.base_controller import BaseController
from app.api.deps import provider
from app.schemas.admin_auth import AdminPrincipal
from app.schemas.batches import BatchCreateRequest, BatchItem, BatchListQuery, BatchListResponse
from app.schemas.common import ErrorResponse
from app.services import BatchService


class AdminBatchesController(BaseController):
    """A product's batches: the batch picker of the QR Codes screen and the Add batch form."""

    def __init__(self) -> None:
        self.prefix = "/admin/companies/{brand_id}/products/{product_id}/batches"
        self.tags = ("admin batches",)
        super().__init__()

    def register_routes(self) -> None:
        self.router.add_api_route(
            "",
            self.list_batches,
            methods=["GET"],
            response_model=BatchListResponse,
            responses=self._errors(401, 404, 422, 500, 503),
        )
        self.router.add_api_route(
            "",
            self.create,
            methods=["POST"],
            status_code=201,
            response_model=BatchItem,
            responses=self._errors(401, 403, 404, 409, 422, 500, 503),
        )

    def list_batches(
        self,
        brand_id: Annotated[UUID, Path()],
        product_id: Annotated[UUID, Path()],
        query: Annotated[BatchListQuery, Query()],
        response: Response,
        admin: Annotated[AdminPrincipal, Depends(provider.current_admin)],
        service: Annotated[BatchService, Depends(provider.batches)],
    ) -> BatchListResponse:
        """One product's batches, newest first. Any admin may read them.

        Filter with `status`, page with `cursor`. 404 BRAND_NOT_FOUND / PRODUCT_NOT_FOUND if the
        company does not exist or has no such product; a product without batches is an empty list.
        """
        self._private(response)
        return service.list_batches(brand_id, product_id, query)

    def create(
        self,
        brand_id: Annotated[UUID, Path()],
        product_id: Annotated[UUID, Path()],
        body: BatchCreateRequest,
        request: Request,
        response: Response,
        admin: Annotated[AdminPrincipal, Depends(provider.current_admin)],
        service: Annotated[BatchService, Depends(provider.batches)],
    ) -> BatchItem:
        """Add a batch (status ACTIVE) to a product. Needs SUPER_ADMIN or OPERATIONS.

        409 BATCH_NUMBER_TAKEN if the product already used this batch number.
        """
        self._private(response)
        return service.create(brand_id, product_id, body, admin, self.request_context(request))

    def _private(self, response: Response) -> None:
        """Business data of other companies: never kept in a browser or shared cache."""
        response.headers["Cache-Control"] = "no-store"

    def _errors(self, *status_codes: int) -> dict[int | str, dict[str, object]]:
        return {code: {"model": ErrorResponse} for code in status_codes}
