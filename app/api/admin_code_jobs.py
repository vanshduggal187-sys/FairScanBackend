from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request, Response

from app.api.base_controller import BaseController
from app.api.deps import provider
from app.schemas.admin_auth import AdminPrincipal
from app.schemas.code_jobs import CodeJobInfo, CodeJobRequest, CodeJobRevokeRequest, CodeJobRevokeResponse
from app.schemas.common import ErrorResponse
from app.services import CodeJobService


class AdminCodeJobsController(BaseController):
    prefix = "/admin/code-jobs"
    tags = ("admin labels",)

    def register_routes(self) -> None:
        self.router.add_api_route(
            "",
            self.create,
            methods=["POST"],
            status_code=201,
            response_class=Response,
            responses={
                201: {"content": {"application/zip": {}}, "description": "The print file (ZIP), sent only once."},
                **self._errors(401, 403, 404, 409, 422, 500, 503),
            },
        )
        self.router.add_api_route(
            "/{job_id}",
            self.get,
            methods=["GET"],
            response_model=CodeJobInfo,
            responses=self._errors(401, 404, 422, 500, 503),
        )
        self.router.add_api_route(
            "/{job_id}/revoke",
            self.revoke,
            methods=["POST"],
            response_model=CodeJobRevokeResponse,
            responses=self._errors(401, 403, 404, 422, 500, 503),
        )

    def create(
        self,
        body: CodeJobRequest,
        request: Request,
        admin: Annotated[AdminPrincipal, Depends(provider.current_admin)],
        service: Annotated[CodeJobService, Depends(provider.code_jobs)],
    ) -> Response:
        """Generate QR labels for a product batch and download their print file (ZIP).

        Needs a SUPER_ADMIN or OPERATIONS access token. Each QR holds only
        `<VERIFY_BASE_URL>/v/<token>`, so phone cameras, Google Lens and scanner apps open the
        verify page. The ZIP is the only copy of the tokens: it cannot be downloaded again.
        """
        pack = service.create(body, admin, self.request_context(request))
        return Response(
            content=pack.content,
            status_code=201,
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="{pack.filename}"',
                "Cache-Control": "no-store",  # holds live label tokens: no browser or proxy may keep a copy
                "X-Job-Id": pack.job_id,
                "X-Job-Reference": pack.job_reference,
            },
        )

    def get(
        self,
        job_id: UUID,
        admin: Annotated[AdminPrincipal, Depends(provider.current_admin)],
        service: Annotated[CodeJobService, Depends(provider.code_jobs)],
    ) -> CodeJobInfo:
        """A generation job: product, batch, quantity and serial range. Any admin may read it."""
        return service.get(job_id)

    def revoke(
        self,
        job_id: UUID,
        body: CodeJobRevokeRequest,
        request: Request,
        admin: Annotated[AdminPrincipal, Depends(provider.current_admin)],
        service: Annotated[CodeJobService, Depends(provider.code_jobs)],
    ) -> CodeJobRevokeResponse:
        """Revoke a job's labels when its print file was lost or leaked; then generate a new job.

        Labels never genuinely scanned become REVOKED (a scan shows "revoked" and raises an alert);
        labels already scanned keep their history. Needs SUPER_ADMIN or OPERATIONS. Safe to repeat.
        """
        return service.revoke(job_id, body, admin, self.request_context(request))

    def _errors(self, *status_codes: int) -> dict[int | str, dict[str, type[ErrorResponse]]]:
        return {code: {"model": ErrorResponse} for code in status_codes}
