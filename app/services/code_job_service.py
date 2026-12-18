from typing import Any, NoReturn
from uuid import UUID

from app.core.labels import QrLabelRenderer
from app.core.security import LabelTokenGenerator, TokenHasher
from app.database import CodeJobRepository
from app.schemas.admin_auth import AdminPrincipal
from app.schemas.code_jobs import CodeJobInfo, CodeJobRequest, CodeJobRevokeRequest, CodeJobRevokeResponse
from app.services.errors import (
    BatchNotFoundError,
    CodeJobNotFoundError,
    LabelsNotAllowedError,
    ProductNotFoundError,
    QuantityTooLargeError,
    RoleNotAllowedError,
    SerialRangeUnavailableError,
    ServiceError,
)
from app.services.label_pack import LabelPack, LabelPackBuilder, PrintedLabel
from app.services.request_context import RequestContext


class CodeJobService:
    """Generates printable QR labels synchronously: tokens, QR images, one database round trip, ZIP.

    Latency: the slow part (QR encoding, about 5 ms per label) runs before the database call, so
    no connection is held while it works, and a refused request (role, quantity) costs no
    database round trip at all. The raw tokens live only in memory and in the returned ZIP.
    """

    ALLOWED_ROLES = ("SUPER_ADMIN", "OPERATIONS")  # VIEWER and SUPPORT may only read jobs
    SERIAL_DIGITS = 10
    # From this many labels the QR work (about 5 ms each) costs more than one round trip (about 0.3 s),
    # so the product, batch and role are checked first: a wrong id is refused before seconds of work.
    CHECK_FIRST_FROM = 100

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
        tokens: LabelTokenGenerator,
        hasher: TokenHasher,
        renderer: QrLabelRenderer,
        packs: LabelPackBuilder,
        *,
        verify_base_url: str,
        max_quantity: int,
        timezone: str,
    ) -> None:
        self._jobs = jobs
        self._tokens = tokens
        self._hasher = hasher
        self._renderer = renderer
        self._packs = packs
        self._link_prefix = f"{verify_base_url.rstrip('/')}/v/"
        self._max_quantity = max_quantity
        self._timezone = timezone

    def create(self, request: CodeJobRequest, admin: AdminPrincipal, context: RequestContext) -> LabelPack:
        if admin.role not in self.ALLOWED_ROLES:  # fast answer from the token; the database checks again
            raise RoleNotAllowedError(self._REFUSALS["NOT_ALLOWED"][1])
        if request.quantity > self._max_quantity:
            raise QuantityTooLargeError(
                f"At most {self._max_quantity} labels per request. Split larger print runs into several jobs."
            )

        if request.quantity >= self.CHECK_FIRST_FROM:
            self._expect(self._call_create(request, admin, context, token_hashes=[]), "READY")

        tokens = [self._tokens.new_token() for _ in range(request.quantity)]
        links = [self._link_prefix + token for token in tokens]
        codes = [self._renderer.encode(link) for link in links]  # the slow step, before the database
        pngs = [self._renderer.png(code) for code in codes] if request.include_png else [None] * len(codes)

        job = self._call_create(request, admin, context, token_hashes=[self._hasher.hash(t) for t in tokens])
        self._expect(job, "CREATED")

        # the database numbered the codes in the order of token_hashes
        labels = [
            PrintedLabel(serial=self._serial(job, index), link=link, qr=code, png=png)
            for index, (link, code, png) in enumerate(zip(links, codes, pngs, strict=True))
        ]
        return self._packs.build(job, labels)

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
        return CodeJobInfo(
            **row,
            first_serial=self._serial(row, 0),
            last_serial=self._serial(row, row["quantity"] - 1),
        )

    def _call_create(
        self, request: CodeJobRequest, admin: AdminPrincipal, context: RequestContext, *, token_hashes: list[str]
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
        )

    def _expect(self, row: dict[str, Any], result: str) -> None:
        if row["result"] != result:
            self._refuse(row["result"])

    def _serial(self, job: dict[str, Any], index: int) -> str:
        return f"{job['serial_prefix']}{job['serial_start_no'] + index:0{self.SERIAL_DIGITS}d}"

    def _refuse(self, result: str) -> NoReturn:
        refusal = self._REFUSALS.get(result)
        if refusal is None:
            raise RuntimeError(f"fn_create_code_job returned {result!r}")
        error_type, message = refusal
        raise error_type(message)
