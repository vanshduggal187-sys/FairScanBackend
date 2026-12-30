import logging
import re
from collections.abc import Callable
from typing import Any, NoReturn
from uuid import UUID

from app.core.labels import QrLabelRenderer
from app.core.security import LabelTokenGenerator, TokenHasher
from app.database import CodeJobRepository
from app.schemas.admin_auth import AdminPrincipal
from app.schemas.code_jobs import (
    CodeJobInfo,
    CodeJobListQuery,
    CodeJobListResponse,
    CodeJobRequest,
    CodeJobRevokeRequest,
    CodeJobRevokeResponse,
    LabelPdfRequest,
    LabelRequest,
)
from app.services.errors import (
    BatchNotFoundError,
    CodeJobCancelledError,
    CodeJobNotFoundError,
    CodeJobRepeatedError,
    FieldNotValidError,
    IdempotencyKeyReusedError,
    LabelsNotAllowedError,
    PrintFileFailedError,
    ProductNotFoundError,
    QuantityTooLargeError,
    RoleNotAllowedError,
    SerialRangeUnavailableError,
    ServiceError,
)
from app.services.label_layout import LabelLayoutPlanner
from app.services.label_pack import LabelPack, LabelPackBuilder, PrintedLabel
from app.services.label_pdf import LabelPdfBuilder
from app.services.page_cursor import PageCursor
from app.services.request_context import RequestContext


class CodeJobService:
    """Generates printable QR labels synchronously: tokens, QR images, one database round trip,
    and one print file (PDF or ZIP).

    Latency: the slow part (QR encoding, about 5 ms per label) runs before the database call, so
    no connection is held while it works, and a refused request (role, quantity) costs no
    database round trip at all. The raw tokens live only in memory and in the returned file.
    """

    ALLOWED_ROLES = ("SUPER_ADMIN", "OPERATIONS")  # VIEWER and SUPPORT may only read jobs
    SERIAL_DIGITS = 10
    # From this many labels the QR work (about 5 ms each) costs more than one round trip (about 0.3 s),
    # so the product, batch and role are checked first: a wrong id is refused before seconds of work.
    CHECK_FIRST_FROM = 100
    # print settings only a PDF can honour; the ZIP takes qr_size_mm alone
    PDF_ONLY_FIELDS = ("layout", "sheet", "custom_sheet", "start_position", "per_page", "cut_lines", "roll_label",
                       "offset_x_mm", "offset_y_mm")

    _REFUSALS: dict[str, tuple[type[ServiceError], str]] = {
        "NOT_ALLOWED": (RoleNotAllowedError, "Your account may not generate labels. Ask a super admin."),
        "PRODUCT_NOT_FOUND": (ProductNotFoundError, "This product does not exist."),
        "PRODUCT_NOT_ACTIVE": (LabelsNotAllowedError, "This product is inactive, so it cannot get new labels."),
        "BATCH_NOT_FOUND": (BatchNotFoundError, "This batch does not exist for this product."),
        "BATCH_NOT_ACTIVE": (LabelsNotAllowedError, "This batch is recalled or closed, so it cannot get new labels."),
        "BATCH_EXPIRED": (LabelsNotAllowedError, "This batch is past its expiry date, so it cannot get new labels."),
        "BRAND_NOT_ACTIVE": (LabelsNotAllowedError, "This brand is not active, so it cannot get new labels."),
        "SERIAL_TAKEN": (SerialRangeUnavailableError,
                         "Some serial numbers in this range are already used. Choose another serial prefix."),
        "SERIAL_RANGE_FULL": (SerialRangeUnavailableError,
                              "This serial prefix has no numbers left. Choose another serial prefix."),
    }

    def __init__(
        self,
        jobs: CodeJobRepository,
        cursor: PageCursor,
        tokens: LabelTokenGenerator,
        hasher: TokenHasher,
        renderer: QrLabelRenderer,
        packs: LabelPackBuilder,
        pdfs: LabelPdfBuilder,
        planner: LabelLayoutPlanner,
        *,
        verify_base_url: str,
        max_quantity: int,
        timezone: str,
    ) -> None:
        self._jobs = jobs
        self._cursor = cursor
        self._tokens = tokens
        self._hasher = hasher
        self._renderer = renderer
        self._packs = packs
        self._pdfs = pdfs
        self._planner = planner
        self._log = logging.getLogger(__name__)
        # fn_create_code_job's default prefix keeps these characters of brand_code (at most 20), then "-YYMM-"
        self._not_in_prefix = re.compile(r"[^A-Za-z0-9-]")
        self._link_prefix = f"{verify_base_url.rstrip('/')}/v/"
        self._max_quantity = max_quantity
        self._timezone = timezone

    def create(
        self,
        request: CodeJobRequest,
        admin: AdminPrincipal,
        context: RequestContext,
        *,
        idempotency_key: str | None = None,
    ) -> LabelPack:
        """The labels as a ZIP: codes.csv and one image per label, for print shops."""
        for field in self.PDF_ONLY_FIELDS:  # refused before labels exist that would have to be revoked
            if getattr(request, field) is not None:
                raise FieldNotValidError(field, "Only a PDF takes this print setting. Send Accept: application/pdf, "
                                                "or leave it out (a ZIP takes qr_size_mm only).")
        size = request.qr_size_mm or self._planner.default_qr_size_mm
        job, labels = self._make(request, admin, context, idempotency_key,
                                 png=self._renderer.sized(size) if request.include_png else None)
        return self._print_file(job, lambda: self._packs.build(job, labels, qr_size_mm=size))

    def create_pdf(
        self,
        request: LabelPdfRequest | CodeJobRequest,
        admin: AdminPrincipal,
        context: RequestContext,
        *,
        idempotency_key: str | None = None,
    ) -> LabelPack:
        """The labels as one PDF to view, print or save, laid out as the request's print settings say."""
        self._check(request, admin)  # a refused role or quantity is told before a wrong print setting
        typed = request.serial_prefix
        # a layout that cannot print is refused before any database call and before labels exist
        layout = self._planner.plan(request, serial_length=self._serial_length(typed) if typed else None)
        checked = typed is None and self._planner.depends_on_serial(request)
        if checked:
            # On plain A4 and a bare roll a long serial widens the label, and the default serial holds the brand
            # code: the check-only call reads it, so the layout is final before the codes exist.
            ready = self._call_create(request, admin, context, idempotency_key, token_hashes=[])
            self._expect(ready, "READY", request)
            layout = self._planner.plan(request, serial_length=self._serial_length(self._default_prefix(ready)))
        job, labels = self._make(request, admin, context, idempotency_key, png=None, checked=checked)
        return self._print_file(job, lambda: self._pdfs.build(job, labels, layout))

    def _serial_length(self, prefix: str) -> int:
        return len(prefix) + self.SERIAL_DIGITS

    def _default_prefix(self, ready: dict[str, Any]) -> str:
        """The prefix fn_create_code_job gives a job without serial_prefix: <brand_code>-<YYMM>- (only its length
        matters here; should the brand code change before the job is made, its serials print smaller, never cut)."""
        brand = self._not_in_prefix.sub("", ready.get("brand_code") or "").upper()[:20] or "FS"
        return f"{brand}-YYMM-"

    def _print_file(self, job: dict[str, Any], build: Callable[[], LabelPack]) -> LabelPack:
        """The error boundary after the labels exist: whatever fails while drawing, the admin is told which job
        to revoke, since its labels are live but their only copy could not be sent."""
        try:
            return build()
        except Exception as exc:  # noqa: BLE001 - any failure here leaves live labels without a file
            reference = job["job_reference"]
            self._log.exception("print file of code job %s could not be made", reference)
            raise PrintFileFailedError(
                f"Labels were generated as job {reference}, but their print file could not be made. "
                f"Revoke job {reference} and generate the labels again."
            ) from exc

    def _check(self, request: LabelRequest, admin: AdminPrincipal) -> None:
        """The answers that need no database: the role from the token (the database checks again) and the quantity."""
        if admin.role not in self.ALLOWED_ROLES:
            raise RoleNotAllowedError(self._REFUSALS["NOT_ALLOWED"][1])
        if request.quantity > self._max_quantity:
            raise QuantityTooLargeError(
                f"At most {self._max_quantity} labels per request. Split larger print runs into several jobs."
            )

    def _make(
        self,
        request: LabelRequest,
        admin: AdminPrincipal,
        context: RequestContext,
        idempotency_key: str | None,
        *,
        png: QrLabelRenderer | None,
        checked: bool = False,
    ) -> tuple[dict[str, Any], list[PrintedLabel]]:
        """A new job and its labels; png draws a PNG copy of each at the request's size. With an idempotency_key,
        the same request sent again (its answer was lost) makes no second job: it is refused with the job already
        made, whose file cannot be sent twice. checked: the check-only call has already answered READY."""
        self._check(request, admin)

        if request.quantity >= self.CHECK_FIRST_FROM and not checked:
            self._expect(self._call_create(request, admin, context, idempotency_key, token_hashes=[]), "READY", request)

        tokens = [self._tokens.new_token() for _ in range(request.quantity)]
        links = [self._link_prefix + token for token in tokens]
        codes = [self._renderer.encode(link) for link in links]  # the slow step, before the database
        pngs = [png.png(code) for code in codes] if png is not None else [None] * len(codes)

        job = self._call_create(
            request, admin, context, idempotency_key, token_hashes=[self._hasher.hash(t) for t in tokens]
        )
        self._expect(job, "CREATED", request)

        # the database numbered the codes in the order of token_hashes
        labels = [
            PrintedLabel(serial=self._serial(job, index), link=link, qr=code, png=png)
            for index, (link, code, png) in enumerate(zip(links, codes, pngs, strict=True))
        ]
        return job, labels

    def revoke(
        self, job_id: UUID, request: CodeJobRevokeRequest, admin: AdminPrincipal, context: RequestContext
    ) -> CodeJobRevokeResponse:
        """For a lost or leaked print file: every label of the job not yet genuinely scanned stops verifying."""
        if admin.role not in self.ALLOWED_ROLES:
            raise RoleNotAllowedError(self._REFUSALS["NOT_ALLOWED"][1])
        row = self._jobs.revoke_job(
            job_id=job_id,
            admin_id=admin.platform_admin_id,
            allowed_roles=self.ALLOWED_ROLES,
            reason=request.reason,
            ip_address=context.parsed_ip,
            request_id=context.request_id,
        )
        if not row["allowed"]:
            raise RoleNotAllowedError(self._REFUSALS["NOT_ALLOWED"][1])
        if not row["job_found"]:
            raise CodeJobNotFoundError("This generation job does not exist.")
        return CodeJobRevokeResponse(job_id=job_id, status="CANCELLED", codes_revoked=row["codes_revoked"])

    def get(self, job_id: UUID) -> CodeJobInfo:
        row = self._jobs.get_job(job_id)
        if row is None:
            raise CodeJobNotFoundError("This generation job does not exist.")
        return self._info(row)

    def list_jobs(self, query: CodeJobListQuery) -> CodeJobListResponse:
        """Newest first, so a job whose response was lost is found again and can be revoked."""
        before_created_at, before_job_id = (
            self._cursor.decode(query.cursor, self._cursor.moment, UUID) if query.cursor else (None, None)
        )
        rows = self._jobs.list_jobs(
            brand_id=query.brand_id,
            product_id=query.product_id,
            batch_id=query.batch_id,
            requested_by=query.requested_by,
            status=query.status,
            before_created_at=before_created_at,
            before_job_id=before_job_id,
            row_limit=query.limit + 1,  # one extra row says whether there is a next page
        )
        page = rows[: query.limit]
        return CodeJobListResponse(
            items=[self._info(row) for row in page],
            next_cursor=self._cursor.encode(page[-1]["created_at"].isoformat(), str(page[-1]["job_id"]))
            if len(rows) > query.limit
            else None,
        )

    def _info(self, row: dict[str, Any]) -> CodeJobInfo:
        return CodeJobInfo(
            **row,
            first_serial=self._serial(row, 0),
            last_serial=self._serial(row, row["quantity"] - 1),
        )

    def _call_create(
        self,
        request: LabelRequest,
        admin: AdminPrincipal,
        context: RequestContext,
        idempotency_key: str | None,
        *,
        token_hashes: list[str],
    ) -> dict[str, Any]:
        """fn_create_code_job; with no token hashes it only checks (READY) and writes nothing."""
        return self._jobs.create_job(
            admin_id=admin.platform_admin_id,
            product_id=request.product_id,
            batch_id=request.batch_id,
            serial_prefix=request.serial_prefix,
            token_hashes=token_hashes,
            allowed_roles=self.ALLOWED_ROLES,
            timezone=self._timezone,
            ip_address=context.parsed_ip,
            request_id=context.request_id,
            idempotency_key=idempotency_key,
        )

    def _expect(self, row: dict[str, Any], result: str, request: LabelRequest) -> None:
        if row["result"] in ("ALREADY_CREATED", "ALREADY_CANCELLED", "KEY_REUSED"):
            self._refuse_key(row, request)
        if row["result"] != result:
            self._refuse(row["result"])

    def _refuse_key(self, row: dict[str, Any], request: LabelRequest) -> NoReturn:
        """The Idempotency-Key already made a job. Only a repeat of the same request may be told to revoke it."""
        reference = row["job_reference"]
        # the quantity is compared here: the database does not know it when it only checks
        if row["result"] == "KEY_REUSED" or row["quantity"] != request.quantity:
            raise IdempotencyKeyReusedError(
                f"No labels were generated: this request used the Idempotency-Key of job {reference}, which was for "
                f"other labels. Keep that job and send this request again with a new Idempotency-Key."
            )
        if row["result"] == "ALREADY_CANCELLED":
            raise CodeJobCancelledError(
                f"These labels were generated as job {reference}, which has been cancelled since. "
                f"Send the request again with a new Idempotency-Key to generate new labels."
            )
        raise CodeJobRepeatedError(
            f"These labels were already generated as job {reference}, and its print file can't be "
            f"sent again. If you don't have the file, revoke that job and generate new labels."
        )

    def _serial(self, job: dict[str, Any], index: int) -> str:
        return f"{job['serial_prefix']}{job['serial_start_no'] + index:0{self.SERIAL_DIGITS}d}"

    def _refuse(self, result: str) -> NoReturn:
        refusal = self._REFUSALS.get(result)
        if refusal is None:
            raise RuntimeError(f"fn_create_code_job returned {result!r}")
        error_type, message = refusal
        raise error_type(message)
