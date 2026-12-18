"""QR label generation without a database: the images, the print file, the rules and the HTTP layer."""

import csv
import io
import json
import re
import zipfile
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
import segno
from fastapi.testclient import TestClient

from app.core.labels import QrLabelRenderer
from app.core.security import AccessTokenIssuer, LabelTokenGenerator, PasswordHasher, RefreshTokenCodec, TokenHasher
from app.main import FairScanApplication
from app.schemas.admin_auth import AdminPrincipal
from app.schemas.code_jobs import CodeJobRequest
from app.services import AdminAuthService, CodeJobService, RequestContext
from app.services.label_pack import LabelPackBuilder

KEY = "unit-test-jwt-secret-key-0123456789"
PEPPER = "unit-test-token-pepper-0123456789abcdef"
BASE = "https://verify.fairscans.com"
LINK = re.compile(r"^https://verify\.fairscans\.com/v/([A-Za-z0-9_-]{22})$")
URL = "/api/v1/admin/code-jobs"


class SvgRaster:
    """Turns our SVG path back into a module grid, so a test can compare it with segno's own QR."""

    _RUN = re.compile(r"M(\d+) (\d+)h(\d+)v1h-\d+z")

    def grid(self, svg: str, quiet: int, size: int) -> list[list[int]]:
        cells = [[0] * size for _ in range(size)]
        path = re.search(r'<path fill="#000" [^>]*d="([^"]+)"', svg).group(1)  # type: ignore[union-attr]
        for x, y, run in self._RUN.findall(path):
            for i in range(int(run)):
                cells[int(y) - quiet][int(x) - quiet + i] = 1
        return cells


class FakeCodeJobRepository:
    def __init__(self) -> None:
        self.result = "CREATED"
        self.calls: list[dict[str, Any]] = []
        self.jobs: dict[UUID, dict[str, Any]] = {}

    def create_job(self, **p: Any) -> dict[str, Any]:
        self.calls.append(p)
        if not p["token_hashes"]:  # check only
            return {"result": "READY" if self.result == "CREATED" else self.result}
        job_id = uuid4()
        row = {"result": self.result, "job_id": job_id, "job_reference": "JOB-261219-ABCD1234",
               "serial_prefix": p["serial_prefix"] or "ACME-2612-", "serial_start_no": 41,
               "quantity": len(p["token_hashes"]), "created_at": datetime(2026, 12, 19, 9, 30, tzinfo=UTC),
               "brand_code": "ACME", "brand_name": "Acme <Foods> & Co", "sku": "SKU-1", "product_name": "Tea 250 g",
               "batch_number": "B-7", "expiry_date": date(2027, 12, 31)}
        self.jobs[job_id] = row | {"status": "COMPLETED", "codes_generated": row["quantity"],
                                   "requested_by": p["admin_id"], "completed_at": row["created_at"]}
        return row

    def get_job(self, job_id: UUID) -> dict[str, Any] | None:
        return self.jobs.get(job_id)

    def revoke_job(self, **p: Any) -> dict[str, Any]:
        self.calls.append(p)
        found = p["job_id"] in self.jobs
        return {"allowed": self.result != "NOT_ALLOWED", "job_found": found, "codes_revoked": 3 if found else 0}


class Harness:
    def __init__(self, *, max_quantity: int = 50) -> None:
        self.repo = FakeCodeJobRepository()
        self.hasher = TokenHasher(PEPPER)
        renderer = QrLabelRenderer(qr_size_mm=20)
        self.code_jobs = CodeJobService(
            self.repo, LabelTokenGenerator(), self.hasher, renderer,  # type: ignore[arg-type]
            LabelPackBuilder(renderer, qr_size_mm=20),
            verify_base_url=BASE, max_quantity=max_quantity, timezone="Asia/Kolkata")
        self.tokens = AccessTokenIssuer(KEY, lifetime_seconds=900)
        self.admin_auth = AdminAuthService(
            None, PasswordHasher("unit-test-password-secret-0123456789", rounds=4),  # type: ignore[arg-type]
            self.tokens, RefreshTokenCodec(KEY), email_domain="fairscans.com", signup_enabled=True)
        app = FairScanApplication().build()
        app.state.services = self
        self.client = TestClient(app, raise_server_exceptions=False)

    def headers(self, role: str = "OPERATIONS") -> dict[str, str]:
        token = self.tokens.issue(user_id=uuid4(), user_type="platform_admin", session_id=uuid4(), role=role)
        return {"Authorization": f"Bearer {token}"}

    def post(self, body: dict[str, Any], role: str = "OPERATIONS"):  # noqa: ANN201
        return self.client.post(URL, json=body, headers=self.headers(role))


@pytest.fixture
def api() -> Harness:
    return Harness()


def body(**change: Any) -> dict[str, Any]:
    return {"product_id": str(uuid4()), "batch_id": str(uuid4()), "quantity": 3} | change


def unzip(content: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        return {name.partition("/")[2]: archive.read(name) for name in archive.namelist()}


# ---- the QR images -------------------------------------------------------------------------

def test_svg_draws_exactly_the_encoded_qr_at_print_size() -> None:
    renderer = QrLabelRenderer(qr_size_mm=20)
    link = f"{BASE}/v/{LabelTokenGenerator().new_token()}"
    qr = renderer.encode(link)
    assert qr.version <= 4  # a 22-character token keeps the QR small: fast to scan, fits 20 mm
    assert qr.error in ("M", "Q", "H")  # never below M
    svg = renderer.svg(qr, "ACME-2612-0000000001")
    size = qr.symbol_size(border=0)[0]
    assert SvgRaster().grid(svg, QrLabelRenderer.QUIET_ZONE, size) == [list(row) for row in qr.matrix]
    side = size + 2 * QrLabelRenderer.QUIET_ZONE
    assert f'width="{side * 20 / size:.2f}mm"' in svg  # 20 mm of QR plus the quiet zone; the serial fits in it
    assert 'transform="translate(0.00 0)"' in svg
    assert ">ACME-2612-0000000001</text>" in svg


def test_a_long_serial_widens_the_label_instead_of_shrinking_the_text() -> None:
    renderer = QrLabelRenderer(qr_size_mm=20)
    qr = renderer.encode(f"{BASE}/v/{LabelTokenGenerator().new_token()}")
    size = qr.symbol_size(border=0)[0]
    font_mm = float(re.search(r'font-size="([0-9.]+)"', renderer.svg(qr, "A" * 40)).group(1)) * 20 / size  # type: ignore[union-attr]
    assert font_mm == pytest.approx(QrLabelRenderer.CAPTION_MM, abs=0.01)
    width_mm = float(re.search(r'width="([0-9.]+)mm"', renderer.svg(qr, "A" * 40)).group(1))  # type: ignore[union-attr]
    assert width_mm > (size + 8) * 20 / size  # wider than QR + quiet zone, so 40 characters stay 1.8 mm high


def test_caption_is_escaped() -> None:
    renderer = QrLabelRenderer(qr_size_mm=20)
    assert "A&amp;B&lt;1&gt;" in renderer.svg(renderer.encode(f"{BASE}/v/x"), "A&B<1>")


def test_png_carries_a_dpi_that_prints_it_at_the_same_size() -> None:
    renderer = QrLabelRenderer(qr_size_mm=20)
    png = renderer.png(renderer.encode(f"{BASE}/v/{LabelTokenGenerator().new_token()}"))
    assert png.startswith(b"\x89PNG") and b"pHYs" in png


class Decoders:
    """Real QR readers standing in for phone cameras, when installed (they are not app requirements).

    zxing-cpp is the engine of many Android scanner apps; OpenCV's ArUco-based detector is a second,
    independent reader. OpenCV's older QRCodeDetector is left out: it misses about 1% of valid codes
    that the other two read, so it would make the test fail for the reader's fault, not the label's.
    """

    def __init__(self) -> None:
        self.numpy = pytest.importorskip("numpy")
        self.readers: list[Any] = []
        try:
            import zxingcpp

            self.readers.append(lambda img: next((r.text for r in zxingcpp.read_barcodes(img)), ""))
        except ImportError:
            pass
        try:
            import cv2

            aruco = cv2.QRCodeDetectorAruco()
            self.readers.append(lambda img: aruco.detectAndDecode(img)[0])
            self.cv2 = cv2
        except (ImportError, AttributeError):
            self.cv2 = None
        if not self.readers:
            pytest.skip("no QR decoder installed (zxing-cpp or opencv-python-headless)")

    def png(self, data: bytes) -> Any:
        if self.cv2 is not None:
            return self.cv2.imdecode(self.numpy.frombuffer(data, self.numpy.uint8), self.cv2.IMREAD_GRAYSCALE)
        pytest.skip("reading PNG files needs opencv-python-headless")

    def read_all(self, image: Any) -> list[str]:
        return [read(image) for read in self.readers]


def test_real_decoders_read_the_link_from_the_png_and_from_the_svg() -> None:
    decoders = Decoders()
    numpy = decoders.numpy
    renderer = QrLabelRenderer(qr_size_mm=20)
    quiet = QrLabelRenderer.QUIET_ZONE
    for _ in range(20):
        link = f"{BASE}/v/{LabelTokenGenerator().new_token()}"
        qr = renderer.encode(link)
        assert set(decoders.read_all(decoders.png(renderer.png(qr)))) == {link}
        size = qr.symbol_size(border=0)[0]
        grid = numpy.zeros((size + 2 * quiet, size + 2 * quiet), numpy.uint8)
        grid[quiet:quiet + size, quiet:quiet + size] = SvgRaster().grid(renderer.svg(qr, "S"), quiet, size)
        image = numpy.kron(255 - grid * 255, numpy.ones((10, 10), numpy.uint8)).astype(numpy.uint8)
        assert set(decoders.read_all(image)) == {link}


# ---- the service and its print file ----------------------------------------------------------

def test_each_label_in_the_zip_matches_the_hash_and_serial_stored_for_it(api: Harness) -> None:
    res = api.post(body(quantity=4))
    assert res.status_code == 201, res.text
    files = unzip(res.content)
    rows = list(csv.DictReader(io.StringIO(files["codes.csv"].decode())))
    call = api.repo.calls[0]
    assert [r["code_serial"] for r in rows] == [f"ACME-2612-{n:010d}" for n in range(41, 45)]
    tokens = [LINK.match(r["verify_url"]).group(1) for r in rows]  # type: ignore[union-attr]
    assert [api.hasher.hash(t) for t in tokens] == call["token_hashes"]  # same order as the database numbered them
    assert len(set(tokens)) == 4
    assert all(f"labels/{r['code_serial']}.svg" in files for r in rows)
    assert not any(name.startswith("png/") for name in files)
    assert call["allowed_roles"] == ("SUPER_ADMIN", "OPERATIONS") and call["timezone"] == "Asia/Kolkata"
    summary = json.loads(files["job.json"])
    assert summary["first_serial"] == "ACME-2612-0000000041" and summary["last_serial"] == "ACME-2612-0000000044"
    assert files["print_sheet.html"].decode().count("<svg") == 4
    assert "CONFIDENTIAL" in files["README.txt"].decode()


def test_zip_headers_and_png_option(api: Harness) -> None:
    res = api.post(body(quantity=2, include_png=True, serial_prefix="TEA-B7-"))
    assert res.status_code == 201
    assert res.headers["content-type"] == "application/zip"
    assert res.headers["content-disposition"] == 'attachment; filename="JOB-261219-ABCD1234.zip"'
    assert res.headers["cache-control"] == "no-store"
    assert res.headers["x-job-reference"] == "JOB-261219-ABCD1234" and UUID(res.headers["x-job-id"])
    files = unzip(res.content)
    assert {n for n in files if n.startswith("png/")} == {"png/TEA-B7-0000000041.png", "png/TEA-B7-0000000042.png"}
    assert api.repo.calls[0]["serial_prefix"] == "TEA-B7-"


def test_names_are_escaped_in_the_print_sheet_and_job_file() -> None:
    api = Harness()
    original = api.repo.create_job

    def with_markup(**p: Any) -> dict[str, Any]:
        return original(**p) | {"product_name": "Tea <b>&</b>"}

    api.repo.create_job = with_markup  # type: ignore[method-assign]
    files = unzip(api.post(body(quantity=1)).content)
    sheet = files["print_sheet.html"].decode()
    assert "Tea &lt;b&gt;&amp;&lt;/b&gt;" in sheet and "<b>" not in sheet
    assert json.loads(files["job.json"])["product"]["name"] == "Tea <b>&</b>"


@pytest.mark.parametrize("role", ["VIEWER", "SUPPORT"])
def test_read_only_roles_cannot_generate_and_cost_no_database_call(api: Harness, role: str) -> None:
    res = api.post(body(), role=role)
    assert res.status_code == 403 and res.json()["error"]["code"] == "ROLE_NOT_ALLOWED"
    assert api.repo.calls == []


def test_quantity_above_the_setting_is_refused_before_any_work(api: Harness) -> None:
    res = api.post(body(quantity=51))
    assert res.status_code == 422 and res.json()["error"]["code"] == "QUANTITY_TOO_LARGE"
    assert "50" in res.json()["error"]["message"] and api.repo.calls == []


@pytest.mark.parametrize(("result", "status", "code"), [
    ("NOT_ALLOWED", 403, "ROLE_NOT_ALLOWED"),  # role changed in the database since the token was issued
    ("PRODUCT_NOT_FOUND", 404, "PRODUCT_NOT_FOUND"),
    ("BATCH_NOT_FOUND", 404, "BATCH_NOT_FOUND"),
    ("PRODUCT_NOT_ACTIVE", 409, "LABEL_GENERATION_BLOCKED"),
    ("BATCH_NOT_ACTIVE", 409, "LABEL_GENERATION_BLOCKED"),
    ("BRAND_NOT_ACTIVE", 409, "LABEL_GENERATION_BLOCKED"),
    ("SERIAL_TAKEN", 409, "SERIAL_RANGE_UNAVAILABLE"),
    ("SERIAL_RANGE_FULL", 409, "SERIAL_RANGE_UNAVAILABLE"),
    ("SOMETHING_NEW", 500, "INTERNAL_ERROR"),
])
def test_database_refusals_become_clear_errors(api: Harness, result: str, status: int, code: str) -> None:
    api.repo.result = result
    res = api.post(body())
    assert res.status_code == status and res.json()["error"]["code"] == code


@pytest.mark.parametrize("change", [
    {"quantity": 0}, {"quantity": 2001}, {"serial_prefix": "acme-"}, {"serial_prefix": "-ACME"},
    {"serial_prefix": "A" * 31}, {"serial_prefix": "AC ME"}, {"product_id": "nope"}, {"batch_id": None},
])
def test_invalid_requests_are_422(api: Harness, change: dict[str, Any]) -> None:
    res = api.post(body(**change))
    assert res.status_code == 422 and res.json()["error"]["code"] == "VALIDATION_ERROR"
    assert api.repo.calls == []


def test_needs_an_admin_access_token(api: Harness) -> None:
    assert api.client.post(URL, json=body()).status_code == 401
    assert api.client.get(f"{URL}/{uuid4()}").status_code == 401


def test_any_admin_can_read_a_job_without_tokens(api: Harness) -> None:
    job_id = api.post(body(quantity=3)).headers["x-job-id"]
    res = api.client.get(f"{URL}/{job_id}", headers=api.headers("VIEWER"))
    assert res.status_code == 200
    info = res.json()
    assert (info["first_serial"], info["last_serial"]) == ("ACME-2612-0000000041", "ACME-2612-0000000043")
    assert info["status"] == "COMPLETED" and "token" not in json.dumps(info)
    missing = api.client.get(f"{URL}/{uuid4()}", headers=api.headers())
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "CODE_JOB_NOT_FOUND"


def test_a_big_job_is_checked_before_its_qr_work() -> None:
    api = Harness(max_quantity=200)
    res = api.post(body(quantity=150))
    assert res.status_code == 201
    assert [len(c["token_hashes"]) for c in api.repo.calls] == [0, 150]  # check, then create
    api.repo.result = "BATCH_NOT_FOUND"
    api.repo.calls.clear()
    refused = api.post(body(quantity=150))
    assert refused.status_code == 404 and [len(c["token_hashes"]) for c in api.repo.calls] == [0]
    api.repo.calls.clear()
    small = api.post(body(quantity=99))  # small jobs: the QR work is cheaper than an extra round trip
    assert small.status_code == 404 and [len(c["token_hashes"]) for c in api.repo.calls] == [99]


def test_revoke_a_job_whose_print_file_was_lost(api: Harness) -> None:
    job_id = api.post(body(quantity=3)).headers["x-job-id"]
    res = api.client.post(f"{URL}/{job_id}/revoke", json={"reason": "print file lost"}, headers=api.headers())
    assert res.status_code == 200, res.text
    assert res.json() == {"job_id": job_id, "status": "CANCELLED", "codes_revoked": 3}
    call = api.repo.calls[-1]
    assert call["reason"] == "print file lost" and call["allowed_roles"] == ("SUPER_ADMIN", "OPERATIONS")


def test_revoke_refusals(api: Harness) -> None:
    job_id = api.post(body(quantity=1)).headers["x-job-id"]
    calls = len(api.repo.calls)
    viewer = api.client.post(f"{URL}/{job_id}/revoke", json={"reason": "lost"}, headers=api.headers("VIEWER"))
    assert viewer.status_code == 403 and len(api.repo.calls) == calls  # refused from the token, no database call
    missing = api.client.post(f"{URL}/{uuid4()}/revoke", json={"reason": "lost"}, headers=api.headers())
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "CODE_JOB_NOT_FOUND"
    api.repo.result = "NOT_ALLOWED"  # the role was taken away in the database
    demoted = api.client.post(f"{URL}/{job_id}/revoke", json={"reason": "lost"}, headers=api.headers())
    assert demoted.status_code == 403 and demoted.json()["error"]["code"] == "ROLE_NOT_ALLOWED"
    for reason in ("", "ab", "x" * 501, "nul\x00"):
        bad = api.client.post(f"{URL}/{job_id}/revoke", json={"reason": reason}, headers=api.headers())
        assert bad.status_code == 422, reason


def test_service_builds_links_from_the_setting_without_a_double_slash() -> None:
    renderer = QrLabelRenderer(qr_size_mm=20)
    repo = FakeCodeJobRepository()
    service = CodeJobService(repo, LabelTokenGenerator(), TokenHasher(PEPPER), renderer,  # type: ignore[arg-type]
                             LabelPackBuilder(renderer, qr_size_mm=20), verify_base_url=BASE + "/",
                             max_quantity=5, timezone="UTC")
    pack = service.create(CodeJobRequest(product_id=uuid4(), batch_id=uuid4(), quantity=1),
                          AdminPrincipal(platform_admin_id=uuid4(), session_id=uuid4(), role="SUPER_ADMIN"),
                          RequestContext())
    link = unzip(pack.content)["codes.csv"].decode().splitlines()[1].split(",")[1]
    assert LINK.match(link)


def test_segno_is_the_pinned_version() -> None:
    assert segno.__version__ == "1.6.6"
