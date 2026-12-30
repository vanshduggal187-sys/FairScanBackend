"""The PDF print file without a database: the two endpoints, the sheets, and QR readers on rendered pages."""

import re
import zlib
from typing import Any
from uuid import UUID, uuid4

import pytest

from app.core.pdf import PdfText
from app.schemas.code_jobs import PrintSettings
from test_code_jobs import LINK, Decoders, Harness, body

VIEW = "/api/v1/admin/code-jobs/view"
DOWNLOAD = "/api/v1/admin/code-jobs/download"
EXISTING = "/api/v1/admin/code-jobs"
MM = 72 / 25.4


class PdfReader:
    """Reads back what our own writer wrote, and checks the file's cross-reference table on the way."""

    def __init__(self, content: bytes) -> None:
        assert content.startswith(b"%PDF-1.6") and content.endswith(b"%%EOF\n")
        table_at = int(re.search(rb"startxref\n(\d+)\n%%EOF\n$", content).group(1))  # type: ignore[union-attr]
        assert content[table_at:].startswith(b"xref\n0 ")
        offsets = [int(o) for o in re.findall(rb"(\d{10}) 00000 n \n", content[table_at:])]
        assert offsets and all(content[o:].startswith(f"{n} 0 obj\n".encode()) for n, o in enumerate(offsets, start=1))
        self.content = content
        self.boxes = [tuple(float(v) / MM for v in box.split()[2:])
                      for box in re.findall(rb"/MediaBox \[([^\]]+)\]", content)]
        self.pages = []
        for match in re.finditer(rb"<< /Length (\d+) /Filter /FlateDecode >>\nstream\n", content):
            self.pages.append(zlib.decompress(content[match.end(): match.end() + int(match.group(1))]))

    def texts(self, page: int) -> list[str]:
        return [t.decode("cp1252") for t in re.findall(rb"Tm \((.*?)\) Tj", self.pages[page])]

    def serials(self, prefix: str = "ACME-2612-") -> list[str]:
        return [t for page in range(len(self.pages)) for t in self.texts(page)
                if re.fullmatch(re.escape(prefix) + r"\d{10}", t)]

    def qr_count(self) -> int:
        return sum(page.count(b"f Q\n") for page in self.pages)


@pytest.fixture
def api() -> Harness:
    return Harness(max_quantity=1000)


def send(api: Harness, url: str, role: str = "OPERATIONS", headers: dict[str, str] | None = None, **change: Any):  # noqa: ANN201
    return api.client.post(url, json=body(**change), headers=api.headers(role) | (headers or {}))


def with_job_values(api: Harness, **values: Any) -> None:
    """The database answers with these values (names, prefix) in its job row."""
    original = api.repo.create_job
    api.repo.create_job = lambda **p: original(**p) | values  # type: ignore[method-assign]


# ---- the endpoints --------------------------------------------------------------------------

@pytest.mark.parametrize(("url", "disposition"), [(VIEW, "inline"), (DOWNLOAD, "attachment")])
def test_view_opens_in_the_browser_and_download_saves(api: Harness, url: str, disposition: str) -> None:
    res = send(api, url, quantity=5)
    assert res.status_code == 201, res.text
    assert res.headers["content-type"] == "application/pdf"
    assert res.headers["content-disposition"] == f'{disposition}; filename="JOB-261219-ABCD1234.pdf"'
    assert res.headers["cache-control"] == "no-store" and res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["x-job-reference"] == "JOB-261219-ABCD1234" and UUID(res.headers["x-job-id"])
    assert int(res.headers["content-length"]) == len(res.content)
    pdf = PdfReader(res.content)
    assert pdf.serials() == [f"ACME-2612-{n:010d}" for n in range(41, 46)] and pdf.qr_count() == 5
    assert b"/Title (JOB-261219-ABCD1234)" in pdf.content and b"/PrintScaling /None" in pdf.content
    info = api.client.get(f"{EXISTING}/{res.headers['x-job-id']}", headers=api.headers("VIEWER"))
    assert info.status_code == 200 and info.json()["quantity"] == 5


@pytest.mark.parametrize(("accept", "media_type"), [
    ("application/pdf, application/zip, application/json", "application/pdf"),  # what the admin panel sends
    ("Application/PDF", "application/pdf"),
    ("*/*", "application/zip"), ("application/zip", "application/zip"), ("", "application/zip"),
])
def test_the_panels_present_url_answers_with_what_it_accepts(api: Harness, accept: str, media_type: str) -> None:
    res = send(api, EXISTING, headers={"Accept": accept}, quantity=2, include_png=True)
    assert res.status_code == 201 and res.headers["content-type"] == media_type
    assert res.headers["content-disposition"].startswith("attachment; ")


@pytest.mark.parametrize("url", [VIEW, DOWNLOAD])
@pytest.mark.parametrize("change", [
    {"quantity": 0}, {"quantity": -5}, {"quantity": 2001}, {"quantity": "ten"}, {"quantity": 2.5}, {"quantity": None},
    {"product_id": "nope"}, {"batch_id": None}, {"serial_prefix": "acme"}, {"serial_prefix": "A" * 31},
    {"layout": "A3"}, {"layout": "a4"}, {"layout": None}, {"quantty": 5},
])
def test_bad_input_is_422_and_makes_nothing(api: Harness, url: str, change: dict[str, Any]) -> None:
    res = send(api, url, **change)
    assert res.status_code == 422 and res.json()["error"]["code"] == "VALIDATION_ERROR"
    assert api.repo.calls == []


def test_the_panels_present_url_takes_a_layout_for_the_pdf(api: Harness) -> None:
    pdf = {"Accept": "application/pdf"}
    assert len(PdfReader(send(api, EXISTING, headers=pdf, quantity=3, layout="ROLL").content).pages) == 3
    assert len(PdfReader(send(api, EXISTING, headers=pdf, quantity=3, layout="A4").content).pages) == 1
    assert len(PdfReader(send(api, EXISTING, headers=pdf, quantity=3, layout=None).content).pages) == 1


@pytest.mark.parametrize(("accept", "change", "field"), [
    ("application/zip", {"layout": "ROLL"}, "layout"),  # a ZIP has no layout
    ("application/pdf", {"layout": "A3"}, "layout"),
    ("application/pdf", {"serial_prefx": "TEA-"}, "serial_prefx"),
    ("application/zip", {"serial_prefx": "TEA-"}, "serial_prefx"),
])
def test_an_option_that_cannot_be_honoured_is_refused_before_labels_exist(
    api: Harness, accept: str, change: dict[str, Any], field: str
) -> None:
    res = send(api, EXISTING, headers={"Accept": accept}, **change)
    assert res.status_code == 422 and [f["field"] for f in res.json()["error"]["fields"]] == [field]
    assert api.repo.calls == []


@pytest.mark.parametrize("url", [VIEW, DOWNLOAD])
def test_who_may_generate(api: Harness, url: str) -> None:
    assert api.client.post(url, json=body()).status_code == 401
    for role in ("VIEWER", "SUPPORT"):
        res = send(api, url, role=role)
        assert res.status_code == 403 and res.json()["error"]["code"] == "ROLE_NOT_ALLOWED"
    assert api.repo.calls == []


@pytest.mark.parametrize("url", [VIEW, DOWNLOAD])
def test_refusals_are_json_errors_never_a_broken_pdf(api: Harness, url: str) -> None:
    res = send(api, url, quantity=1001)
    assert res.status_code == 422 and res.json()["error"]["code"] == "QUANTITY_TOO_LARGE"
    for result, status, code in (("BATCH_NOT_FOUND", 404, "BATCH_NOT_FOUND"),
                                 ("BATCH_NOT_ACTIVE", 409, "LABEL_GENERATION_BLOCKED"),
                                 ("SERIAL_RANGE_FULL", 409, "SERIAL_RANGE_UNAVAILABLE")):
        api.repo.result = result
        res = send(api, url)
        assert res.status_code == status and res.json()["error"]["code"] == code
        assert res.headers["content-type"] == "application/json" and "content-disposition" not in res.headers


def test_a_double_click_makes_one_set_of_labels(api: Harness) -> None:
    sent = body(quantity=2)
    headers = api.headers() | {"Idempotency-Key": uuid4().hex}
    assert api.client.post(VIEW, json=sent, headers=headers).status_code == 201
    again = api.client.post(VIEW, json=sent, headers=headers)
    assert again.status_code == 409 and again.json()["error"]["code"] == "CODE_JOB_ALREADY_CREATED"
    assert len(api.repo.jobs) == 1


# ---- the sheets -----------------------------------------------------------------------------

def test_a4_pages_fill_up_before_a_new_one_starts(api: Harness) -> None:
    per_page = len(PdfReader(send(api, VIEW, quantity=200).content).texts(0)) - 2  # minus the two footer texts
    assert per_page >= 30
    for quantity, pages in ((1, 1), (per_page - 1, 1), (per_page, 1), (per_page + 1, 2), (2 * per_page, 2)):
        pdf = PdfReader(send(api, VIEW, quantity=quantity).content)
        assert len(pdf.pages) == pages and pdf.qr_count() == len(pdf.serials()) == quantity
        assert pdf.texts(pages - 1)[-1] == f"Page {pages} of {pages}"
        assert all(box == pytest.approx((210, 297), abs=0.01) for box in pdf.boxes)


def test_roll_has_one_label_per_page_and_no_footer(api: Harness) -> None:
    pdf = PdfReader(send(api, DOWNLOAD, quantity=3, layout="ROLL").content)
    assert len(pdf.pages) == 3 and all(len(pdf.texts(page)) == 1 for page in range(3))
    assert all(20 < side < 45 for box in pdf.boxes for side in box)


@pytest.mark.parametrize("qr_size", [20, 20.5, 22.5, 25, 30, 33.5, 40, 50, 60])
def test_labels_stay_on_the_paper_and_never_overlap(api: Harness, qr_size: float) -> None:
    sheet = api.planner.plan(PrintSettings(qr_size_mm=qr_size))
    width, height = sheet.label_width, sheet.label_height
    places = [sheet.box(slot) for slot in range(sheet.per_page)]
    assert len(set(places)) == sheet.per_page
    for x, y in places:
        assert 10 - 1e-9 <= x and x + width <= 200 + 1e-9 and 10 <= y and y + height <= 297 - 15 + 1e-9
    for (x1, y1), (x2, y2) in zip(places, places[1:], strict=False):
        assert x2 - x1 >= width + 4 - 1e-9 or y2 - y1 >= height + 4 - 1e-9


def test_the_longest_serial_is_printed_whole(api: Harness) -> None:
    prefix = "A" * 30
    pdf = PdfReader(send(api, VIEW, quantity=30, serial_prefix=prefix).content)
    assert pdf.serials(prefix) == [f"{prefix}{n:010d}" for n in range(41, 71)]


@pytest.mark.parametrize(("name", "shown"), [
    ("Tea (250 g) \\ strong", "Tea \\(250 g\\) \\\\ strong"),
    ("Café Crème", "Café Crème"),
    ("हल्दी पाउडर", "SKU-1"),  # the built-in font has no Devanagari: the SKU names the product instead
    ("Masala 🌶", "SKU-1"),
    ("Tea\nGreen", "SKU-1"),
    ("N" * 300, "NNN..."),
])
def test_any_product_name_prints(api: Harness, name: str, shown: str) -> None:
    with_job_values(api, product_name=name)
    res = send(api, VIEW, quantity=1)
    assert res.status_code == 201
    footer = PdfReader(res.content).texts(0)[-2]
    assert footer.startswith("JOB-261219-ABCD1234 | Print at 100%") and footer.endswith(shown)


def test_missing_names_leave_no_gap_in_the_footer(api: Harness) -> None:
    with_job_values(api, product_name=None, sku="हल्दी", batch_number="बैच")
    assert PdfReader(send(api, VIEW, quantity=1).content).texts(0)[-2] == "JOB-261219-ABCD1234 | Print at 100%"


def test_text_is_cut_to_its_width() -> None:
    text = PdfText()
    assert text.shortened("ABCDEFGHIJ", size_mm=1, width_mm=6) == "ABCDEFGHIJ"
    assert text.shortened("ABCDEFGHIJK", size_mm=1, width_mm=6) == "ABCDEFG..."
    assert [text.shortened("ABC", size_mm=1, width_mm=w) for w in (0, 0.6, 1.2)] == ["", ".", ".."]


# ---- real readers on the rendered pages -------------------------------------------------------

@pytest.mark.parametrize(("layout", "quantity", "prefix"), [("A4", 45, None), ("A4", 13, "A" * 30), ("ROLL", 4, None)])
def test_a_qr_reader_gets_every_link_from_the_rendered_pages(
    api: Harness, layout: str, quantity: int, prefix: str | None
) -> None:
    """Renders at 300 dpi, an ordinary office printer, and scans whole pages."""
    pdfium = pytest.importorskip("pypdfium2")
    zxing = pytest.importorskip("zxingcpp")
    decoders = Decoders()
    res = send(api, DOWNLOAD, quantity=quantity, layout=layout, **({"serial_prefix": prefix} if prefix else {}))
    document = pdfium.PdfDocument(res.content)
    assert document.get_metadata_value("Title") == "JOB-261219-ABCD1234"
    hashes: list[str] = []
    for page in document:
        image = decoders.numpy.ascontiguousarray(page.render(scale=300 / 72, grayscale=True).to_numpy().squeeze())
        found = [r for r in zxing.read_barcodes(image) if r.text]
        height = max((abs(r.position.bottom_left.y - r.position.top_left.y) for r in found), default=0)
        assert height == pytest.approx(20 * 300 / 25.4, rel=0.03)  # 20 mm on paper
        # reading order: rows from the top, each from left to right
        found.sort(key=lambda r: (round(r.position.top_left.y / 60), r.position.top_left.x))
        hashes += [api.hasher.hash(LINK.match(r.text).group(1)) for r in found]  # type: ignore[union-attr]
    # the nth QR on paper is the nth code the database numbered, so it sits above its own serial
    assert hashes == api.repo.calls[-1]["token_hashes"] and len(hashes) == quantity
