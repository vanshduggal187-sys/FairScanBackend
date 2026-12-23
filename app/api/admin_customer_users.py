from typing import Annotated
from uuid import UUID

from fastapi import Depends, Path, Query, Response

from app.api.base_controller import BaseController
from app.api.deps import provider
from app.schemas.admin_auth import AdminPrincipal
from app.schemas.common import ErrorResponse
from app.schemas.customer_users import CustomerUserListResponse, CustomerUserQuery
from app.services import CustomerUserService


class AdminCustomerUsersController(BaseController):
    """The Customer users card of a company page: who at the brand can sign in to the customer portal."""

    def __init__(self) -> None:
        self.prefix = "/admin/companies/{brand_id}/users"
        self.tags = ("admin customer users",)
        super().__init__()

    def register_routes(self) -> None:
        self.router.add_api_route(
            "",
            self.list_users,
            methods=["GET"],
            response_model=CustomerUserListResponse,
            responses={code: {"model": ErrorResponse} for code in (401, 403, 404, 422, 500, 503)},
        )

    def list_users(
        self,
        brand_id: Annotated[UUID, Path()],
        query: Annotated[CustomerUserQuery, Query()],
        response: Response,
        admin: Annotated[AdminPrincipal, Depends(provider.current_admin)],
        service: Annotated[CustomerUserService, Depends(provider.customer_users)],
    ) -> CustomerUserListResponse:
        """One brand's customer portal users, newest first, 15 per page by default.

        Personal data: SUPER_ADMIN, OPERATIONS and SUPPORT only (403 ROLE_NOT_ALLOWED for VIEWER, and for an
        admin demoted or disabled since login). Filter with `status`, `role` and `q` (part of the name or
        email); page with `cursor`. 404 BRAND_NOT_FOUND if the company does not exist; a company without
        users is an empty list.
        """
        response.headers["Cache-Control"] = "no-store"  # names and emails of a customer's staff
        return service.list_users(brand_id, query, admin)
