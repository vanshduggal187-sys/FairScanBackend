from typing import Annotated
from uuid import UUID

from fastapi import Depends, Header, Query, Request, Response

from app.api.base_controller import BaseController
from app.api.deps import provider
from app.schemas.admin_auth import AdminPrincipal
from app.schemas.code_jobs import (
    CodeJobInfo,
    CodeJobListQuery,
    CodeJobListResponse,
    CodeJobRequest,
    CodeJobRevokeRequest,
    CodeJobRevokeResponse,
    LabelPdfRequest,
    LayoutPreview,
    LayoutPreviewRequest,
    PrintSettings,
    SheetPresetList,
)
from app.schemas.common import ErrorResponse
from app.services import CodeJobService, PrintLayoutService
from app.services.label_pack import LabelPack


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
                201: {"content": {"application/zip": {}, "application/pdf": {}},
                      "description": "The print file (ZIP, or PDF when the Accept header names it), sent only once."},
                **self._errors(401, 403, 404, 409, 422, 500, 503),
            },
        )
        for path, endpoint in (("/view", self.view_pdf), ("/download", self.download_pdf)):
            self.router.add_api_route(
                path,
                endpoint,
                methods=["POST"],
                status_code=201,
                response_class=Response,
                responses={
                    201: {"content": {"application/pdf": {}}, "description": "Every label in one PDF, sent only once."},
                    **self._errors(401, 403, 404, 409, 422, 500, 503),
                },
            )
        # the print settings panel; registered before /{job_id}, which would take "sheets" for a job id
        self.router.add_api_route(
            "/sheets",
            self.sheets,
            methods=["GET"],
            response_model=SheetPresetList,
            responses=self._errors(401, 403, 500),
        )
        self.router.add_api_route(
            "/layout",
            self.layout,
            methods=["POST"],
            response_model=LayoutPreview,
            responses=self._errors(401, 403, 422, 500),
        )
        self.router.add_api_route(
            "/test-page",
            self.test_page,
            methods=["POST"],
            response_class=Response,
            responses={
                200: {"content": {"application/pdf": {}}, "description": "One page showing where each label prints."},
                **self._errors(401, 403, 422, 500),
            },
        )
        self.router.add_api_route(
            "",
            self.list_jobs,
            methods=["GET"],
            response_model=CodeJobListResponse,
            responses=self._errors(401, 422, 500, 503),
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
        idempotency_key: Annotated[
            str | None, Header(alias="Idempotency-Key", min_length=16, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
        ] = None,
    ) -> Response:
        """Generate QR labels for a product batch and download their print file: a ZIP for print shops, or
        one PDF when the Accept header names application/pdf.

        Needs a SUPER_ADMIN or OPERATIONS access token. Each QR holds only
        `<VERIFY_BASE_URL>/v/<token>`, so phone cameras, Google Lens and scanner apps open the
        verify page. The file is the only copy of the tokens: it cannot be downloaded again.

        Send an Idempotency-Key (a random value such as a UUID, made once per print request and sent
        again on a retry): if the first answer was lost, the retry gets 409 CODE_JOB_ALREADY_CREATED
        naming the job instead of making the labels twice. A key used for other labels gets 409
        IDEMPOTENCY_KEY_REUSED, and the key of a job revoked since gets 409 CODE_JOB_CANCELLED.
        """
        context = self.request_context(request)
        if "application/pdf" in request.headers.get("accept", "").lower():  # include_png means nothing to a PDF
            return self._file(service.create_pdf(body, admin, context, idempotency_key=idempotency_key), "attachment")
        return self._file(service.create(body, admin, context, idempotency_key=idempotency_key), "attachment")

    def view_pdf(
        self,
        body: LabelPdfRequest,
        request: Request,
        admin: Annotated[AdminPrincipal, Depends(provider.current_admin)],
        service: Annotated[CodeJobService, Depends(provider.code_jobs)],
        idempotency_key: Annotated[
            str | None, Header(alias="Idempotency-Key", min_length=16, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
        ] = None,
    ) -> Response:
        """Generate QR labels and open them: one PDF a browser shows in its viewer, ready to print.

        Needs SUPER_ADMIN or OPERATIONS. Every call makes a NEW set of labels, and the PDF is their only
        copy: to save what is on the screen, save this same PDF instead of calling /download.
        Send an Idempotency-Key made once per click, so a retry cannot make the labels twice.
        """
        return self._file(
            service.create_pdf(body, admin, self.request_context(request), idempotency_key=idempotency_key), "inline"
        )

    def download_pdf(
        self,
        body: LabelPdfRequest,
        request: Request,
        admin: Annotated[AdminPrincipal, Depends(provider.current_admin)],
        service: Annotated[CodeJobService, Depends(provider.code_jobs)],
        idempotency_key: Annotated[
            str | None, Header(alias="Idempotency-Key", min_length=16, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
        ] = None,
    ) -> Response:
        """Generate QR labels and save them: the same PDF as /view, sent as a file named after the job.

        Needs SUPER_ADMIN or OPERATIONS. Every call makes a NEW set of labels.
        Send an Idempotency-Key made once per click, so a retry cannot make the labels twice.
        """
        return self._file(
            service.create_pdf(body, admin, self.request_context(request), idempotency_key=idempotency_key), "attachment"
        )

    def sheets(
        self,
        response: Response,
        admin: Annotated[AdminPrincipal, Depends(provider.current_admin)],
        service: Annotated[PrintLayoutService, Depends(provider.print_layouts)],
    ) -> SheetPresetList:
        """The sticker sheet presets for the print settings panel, with the largest QR each sticker takes.

        Needs SUPER_ADMIN or OPERATIONS. For another sheet, send its measurements as `custom_sheet`.
        """
        response.headers["Cache-Control"] = "private, max-age=3600"  # the presets change only with a deploy
        return service.sheets(admin)

    def layout(
        self,
        body: LayoutPreviewRequest,
        admin: Annotated[AdminPrincipal, Depends(provider.current_admin)],
        service: Annotated[PrintLayoutService, Depends(provider.print_layouts)],
    ) -> LayoutPreview:
        """Preview the print file of these settings: labels per page, pages, and the QR sizes the paper allows.

        Makes no labels and needs no database. Needs SUPER_ADMIN or OPERATIONS. A setting that cannot print is
        422 naming the field, with the same message /view and /download would give.
        """
        return service.preview(body, admin)

    def test_page(
        self,
        body: PrintSettings,
        admin: Annotated[AdminPrincipal, Depends(provider.current_admin)],
        service: Annotated[PrintLayoutService, Depends(provider.print_layouts)],
    ) -> Response:
        """A one-page PDF on plain paper showing where each label of these settings will print: sticker outlines,
        a crossed box for each QR and "TEST n" for each serial. Nothing on it scans and no labels are made.

        Hold it against a sticker sheet up to the light; if the marks are off, change offset_x_mm/offset_y_mm.
        """
        return Response(
            content=service.test_page(body, admin),
            media_type="application/pdf",
            headers={
                "Content-Disposition": 'inline; filename="fairscan-test-page.pdf"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    def _file(self, pack: LabelPack, disposition: str) -> Response:
        return Response(
            content=pack.content,
            status_code=201,
            media_type=pack.media_type,
            headers={
                "Content-Disposition": f'{disposition}; filename="{pack.filename}"',
                "Cache-Control": "no-store",  # holds live label tokens: no browser or proxy may keep a copy
                "X-Content-Type-Options": "nosniff",
                "X-Job-Id": pack.job_id,
                "X-Job-Reference": pack.job_reference,
            },
        )

    def list_jobs(
        self,
        query: Annotated[CodeJobListQuery, Query()],
        response: Response,
        admin: Annotated[AdminPrincipal, Depends(provider.current_admin)],
        service: Annotated[CodeJobService, Depends(provider.code_jobs)],
    ) -> CodeJobListResponse:
        """Generation jobs, newest first. Any admin may read them; they never hold tokens.

        Filter with `brand_id`, `product_id`, `batch_id`, `requested_by` and `status`, page with `cursor`.
        """
        response.headers["Cache-Control"] = "no-store"
        return service.list_jobs(query)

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
