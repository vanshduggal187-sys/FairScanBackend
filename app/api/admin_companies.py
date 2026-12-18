from typing import Annotated
from uuid import UUID

from fastapi import Depends, Path, Query, Response

from app.api.base_controller import BaseController
from app.api.deps import provider
from app.schemas.admin_auth import AdminPrincipal
from app.schemas.common import ErrorResponse
from app.schemas.companies import (
    CompanyItem,
    CompanyListQuery,
    CompanyListResponse,
    CompanyProductListResponse,
    CompanyProductQuery,
)
from app.services import CompanyService


class AdminCompaniesController(BaseController):
    """The admin panel's Companies screen: brands, their products and their QR label numbers.

    Read-only, so every signed-in admin role may use it, VIEWER included.
    """

    def __init__(self) -> None:
        self.prefix = "/admin/companies"
        self.tags = ("admin companies",)
        self._errors = (401, 422, 500, 503)
        super().__init__()

    def register_routes(self) -> None:
        self.router.add_api_route(
            "",
            self.list_companies,
            methods=["GET"],
            response_model=CompanyListResponse,
            responses=self._error_responses(),
        )
        self.router.add_api_route(
            "/{brand_id}",
            self.get_company,
            methods=["GET"],
            response_model=CompanyItem,
            responses=self._error_responses(404),
        )
        self.router.add_api_route(
            "/{brand_id}/products",
            self.list_products,
            methods=["GET"],
            response_model=CompanyProductListResponse,
            responses=self._error_responses(404),
        )

    def list_companies(
        self,
        query: Annotated[CompanyListQuery, Query()],
        response: Response,
        admin: Annotated[AdminPrincipal, Depends(provider.current_admin)],
        service: Annotated[CompanyService, Depends(provider.companies)],
    ) -> CompanyListResponse:
        """Companies in name order, each with its product count and QR label numbers.

        Needs `Authorization: Bearer <access_token>`. Search with `q` (name or brand code), filter
        with `status`; for the next page send the response's next_cursor as `cursor`.
        """
        self._private(response)
        return service.list_companies(query)

    def get_company(
        self,
        brand_id: Annotated[UUID, Path()],
        response: Response,
        admin: Annotated[AdminPrincipal, Depends(provider.current_admin)],
        service: Annotated[CompanyService, Depends(provider.companies)],
    ) -> CompanyItem:
        """One company with its product count and QR label numbers. 404 BRAND_NOT_FOUND if it does not exist."""
        self._private(response)
        return service.get_company(brand_id)

    def list_products(
        self,
        brand_id: Annotated[UUID, Path()],
        query: Annotated[CompanyProductQuery, Query()],
        response: Response,
        admin: Annotated[AdminPrincipal, Depends(provider.current_admin)],
        service: Annotated[CompanyService, Depends(provider.companies)],
    ) -> CompanyProductListResponse:
        """One company's products in name order, each with its batch counts and QR label numbers.

        Search with `q` (name or SKU), filter with `status`, page with `cursor`.
        404 BRAND_NOT_FOUND if the company does not exist.
        """
        self._private(response)
        return service.list_products(brand_id, query)

    def _private(self, response: Response) -> None:
        """Business data of other companies: never kept in a browser or shared cache."""
        response.headers["Cache-Control"] = "no-store"

    def _error_responses(self, *extra: int) -> dict[int | str, dict[str, object]]:
        return {code: {"model": ErrorResponse} for code in sorted({*self._errors, *extra})}
