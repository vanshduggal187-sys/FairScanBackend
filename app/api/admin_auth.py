from typing import Annotated

from fastapi import Depends, Request, Response

from app.api.base_controller import BaseController
from app.api.deps import provider
from app.schemas.admin_auth import (
    AdminLoginRequest,
    AdminProfile,
    AdminRefreshRequest,
    AdminSignupRequest,
    AdminTokenResponse,
)
from app.schemas.common import ErrorResponse
from app.services import AdminAuthService


class AdminAuthController(BaseController):
    prefix = "/admin/auth"
    tags = ("admin auth",)

    def register_routes(self) -> None:
        self.router.add_api_route(
            "/signup",
            self.signup,
            methods=["POST"],
            status_code=201,
            response_model=AdminProfile,
            responses=self._errors(403, 409, 422, 429, 500, 503),
        )
        self.router.add_api_route(
            "/login",
            self.login,
            methods=["POST"],
            response_model=AdminTokenResponse,
            responses=self._errors(401, 403, 422, 429, 500, 503),
        )
        self.router.add_api_route(
            "/refresh",
            self.refresh,
            methods=["POST"],
            response_model=AdminTokenResponse,
            responses=self._errors(401, 422, 429, 500, 503),
        )
        self.router.add_api_route(
            "/logout",
            self.logout,
            methods=["POST"],
            status_code=204,
            responses=self._errors(401, 422, 500, 503),
        )

    def signup(
        self,
        body: AdminSignupRequest,
        request: Request,
        service: Annotated[AdminAuthService, Depends(provider.admin_auth)],
    ) -> AdminProfile:
        """Create a FairScan staff account. Only the company email domain is accepted."""
        return service.signup(body, self.request_context(request))

    def login(
        self,
        body: AdminLoginRequest,
        request: Request,
        response: Response,
        service: Annotated[AdminAuthService, Depends(provider.admin_auth)],
    ) -> AdminTokenResponse:
        """Log in with email and password; returns a JWT access token and a refresh token."""
        response.headers["Cache-Control"] = "no-store"
        return service.login(body, self.request_context(request))

    def refresh(
        self,
        body: AdminRefreshRequest,
        request: Request,
        response: Response,
        service: Annotated[AdminAuthService, Depends(provider.admin_auth)],
    ) -> AdminTokenResponse:
        """Swap the refresh token for a new access token and a new refresh token. Each refresh token works once."""
        response.headers["Cache-Control"] = "no-store"
        return service.refresh(body, self.request_context(request))

    def logout(
        self,
        body: AdminRefreshRequest,
        request: Request,
        service: Annotated[AdminAuthService, Depends(provider.admin_auth)],
    ) -> None:
        """End the session of this refresh token: it can no longer be refreshed. Safe to call twice."""
        service.logout(body, self.request_context(request))

    def _errors(self, *status_codes: int) -> dict[int | str, dict[str, type[ErrorResponse]]]:
        return {code: {"model": ErrorResponse} for code in status_codes}
