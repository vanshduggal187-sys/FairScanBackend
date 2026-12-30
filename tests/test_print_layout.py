"""Print settings without a database: the layout planner, the sheet list, the preview, the test page, and labels
printed on sticker sheets, on plain A4 and on rolls at every QR size."""

import io
import json
import re
import zipfile
from typing import Any, get_args

import pytest

from app.core.labels import QrLabelRenderer
from app.core.security import LabelTokenGenerator
from app.schemas.code_jobs import PrintSettings, SheetPresetId
from app.services.errors import FieldNotValidError
from app.services.label_layout import LabelLayout, LabelLayoutPlanner
from test_code_jobs import BASE, LINK, Decoders, Harness
from test_label_pdf import DOWNLOAD, EXISTING, VIEW, PdfReader, send

SHEETS = "/api/v1/admin/code-jobs/sheets"
LAYOUT = "/api/v1/admin/code-jobs/layout"
TEST_PAGE = "/api/v1/admin/code-jobs/test-page"
GRID = re.compile(rb"q ([\d.]+) 0 0 [\d.]+ (-?[\d.]+) (-?[\d.]+) cm\n")
TEXT = re.compile(rb"BT /F1 ([\d.]+) Tf 1 0 0 -1 (-?[\d.]+) (-?[\d.]+) Tm \((.*?)\) Tj")
SHEET_24 = {"layout": "SHEET", "sheet": "A4_24_63x34"}
CUSTOM = {"columns": 2, "rows": 5, "label_width_mm": 99.1, "label_height_mm": 57.0, "left_mm": 4.65, "top_mm": 6.0,
          "pitch_x_mm": 101.6}


@pytest.fixture
def api() -> Harness:
    return Harness(max_quantity=1000)


def plan(api: Harness, **settings: Any) -> LabelLayout:
    return api.planner.plan(PrintSettings(**settings))


def refusal(api: Harness, **settings: Any) -> tuple[str, str]:
    with pytest.raises(FieldNotValidError) as caught:
        plan(api, **settings)
    return caught.value.fields[0]


def qrs(pdf: PdfReader, page: int) -> list[tuple[float, float, float]]:
    """(left, top, side with quiet zone) of each QR drawn on the page."""
    return [(float(x), float(y), float(unit) * 41) for unit, x, y in GRID.findall(pdf.pages[page])]


def texts(pdf: PdfReader, page: int) -> list[tuple[float, float, float, str]]:
    """(size, x, baseline, text) of each text on the page."""
    return [(float(s), float(x), float(y), t.decode("cp1252")) for s, x, y, t in TEXT.findall(pdf.pages[page])]


# ---- the planner -------------------------------------------------------------------------------

def test_the_presets_are_the_ones_the_schema_offers(api: Harness) -> None:
    assert {preset.id for preset in api.planner.presets()} == set(get_args(SheetPresetId))


@pytest.mark.parametrize(("sheet", "largest"), [("A4_24_63x34", 22.5), ("A4_24_70x37", 25.0), ("A4_21_63x38", 26.0)])
def test_the_largest_qr_each_sticker_takes(api: Harness, sheet: str, largest: float) -> None:
    assert plan(api, layout="SHEET", sheet=sheet).max_qr_size_mm == largest
    assert plan(api, layout="SHEET", sheet=sheet, qr_size_mm=largest).qr_size_mm == largest
    assert refusal(api, layout="SHEET", sheet=sheet, qr_size_mm=largest + 0.5) == (
        "qr_size_mm", f"On this paper the QR can be at most {largest:g} mm.")


@pytest.mark.parametrize(("qr_size", "columns", "rows"), [
    (20, 6, 8), (22.5, 6, 8), (25, 5, 7), (30, 4, 6), (35, 4, 5), (40, 3, 4), (50, 2, 4), (60, 2, 3)])
def test_plain_a4_holds_what_the_plan_promised(api: Harness, qr_size: float, columns: int, rows: int) -> None:
    layout = plan(api, qr_size_mm=qr_size)
    assert (layout.columns, layout.rows, layout.per_page, layout.max_per_page) == (columns, rows, columns * rows,
                                                                                   columns * rows)
    assert layout.printed_qr_mm == pytest.approx(qr_size * 41 / 33)  # 4 modules of white border on each side
    assert refusal(api, qr_size_mm=qr_size, per_page=columns * rows + 1) == (
        "per_page", f"At {qr_size:g} mm, an A4 page holds at most {columns * rows} labels.")
    assert plan(api, qr_size_mm=qr_size, per_page=1).per_page == 1


@pytest.mark.parametrize("sheet", get_args(SheetPresetId))
def test_every_label_sits_inside_its_sticker_at_every_size(api: Harness, sheet: str) -> None:
    largest = plan(api, layout="SHEET", sheet=sheet).max_qr_size_mm
    size = 20.0
    while size <= largest:
        layout = plan(api, layout="SHEET", sheet=sheet, qr_size_mm=size)
        for slot in range(layout.max_per_page):
            box_x, box_y = layout.box(slot)
            x, y = layout.qr_origin(slot)
            assert box_x + 1.5 - 1e-6 <= x and x + layout.printed_qr_mm <= box_x + layout.label_width - 1.5 + 1e-6
            assert box_y + 1.5 - 1e-6 <= y
            assert y + layout.printed_qr_mm + layout.caption_mm <= box_y + layout.label_height - 1.5 + 1e-6
            assert 0 <= box_x and box_x + layout.label_width <= 210 + 1e-6 and box_y + layout.label_height <= 297 + 1e-6
        size += 0.5


def test_a_part_used_sheet_starts_at_the_chosen_sticker(api: Harness) -> None:
    layout = plan(api, **SHEET_24, start_position=20)
    assert [list(page) for page in layout.places(30)] == [[19, 20, 21, 22, 23], list(range(24)), [0]]
    assert layout.pages(30) == 3 and layout.pages(5) == 1 and layout.pages(6) == 2
    assert plan(api, **SHEET_24, start_position=24).places(1) == [range(23, 24)]
    assert refusal(api, **SHEET_24, start_position=25) == (
        "start_position", "This sheet has 24 stickers: start between 1 and 24.")


@pytest.mark.parametrize(("field", "value", "only"), [
    ("sheet", "A4_24_63x34", "SHEET"), ("custom_sheet", CUSTOM, "SHEET"), ("start_position", 2, "SHEET"),
    ("per_page", 5, "A4"), ("cut_lines", False, "A4"), ("roll_label", {"width_mm": 50, "height_mm": 30}, "ROLL"),
])
def test_a_setting_for_another_layout_is_refused_by_name(api: Harness, field: str, value: Any, only: str) -> None:
    for layout in {"A4", "SHEET", "ROLL"} - {only}:
        settings = {"sheet": "A4_24_63x34"} if layout == "SHEET" and field != "custom_sheet" else {}
        assert refusal(api, layout=layout, **settings | {field: value}) == (
            field, f"{field} is only for layout {only}. Leave it out for layout {layout}.")


def test_a_sticker_sheet_needs_exactly_one_sheet(api: Harness) -> None:
    assert refusal(api, layout="SHEET")[0] == "sheet"
    assert refusal(api, layout="SHEET", sheet="A4_24_63x34", custom_sheet=CUSTOM) == (
        "custom_sheet", "Send sheet or custom_sheet, not both.")


def test_a_custom_sheet_is_measured_and_checked(api: Harness) -> None:
    layout = plan(api, layout="SHEET", custom_sheet=CUSTOM, qr_size_mm=40)
    assert (layout.sheet, layout.per_page, layout.pitch_y, layout.max_qr_size_mm) == (None, 10, 57.0, 41.0)
    assert refusal(api, layout="SHEET", custom_sheet=CUSTOM | {"pitch_x_mm": 99.0})[0] == "custom_sheet.pitch_x_mm"
    assert refusal(api, layout="SHEET", custom_sheet=CUSTOM | {"pitch_y_mm": 50.0})[0] == "custom_sheet.pitch_y_mm"
    field, message = refusal(api, layout="SHEET", custom_sheet=CUSTOM | {"rows": 6})
    assert field == "custom_sheet" and message.startswith("The stickers run past the bottom of the page")
    field, message = refusal(api, layout="SHEET", custom_sheet=CUSTOM | {"columns": 3})
    assert field == "custom_sheet" and message.startswith("The stickers run past the right edge of the page")
    small = {"columns": 4, "rows": 10, "label_width_mm": 48.5, "label_height_mm": 25.4, "left_mm": 8, "top_mm": 21.5}
    assert refusal(api, layout="SHEET", custom_sheet=small) == (
        "custom_sheet", "These stickers are too small for a 20 mm QR: it needs stickers of at least 27.85 x 30.37 mm.")
    letter = plan(api, layout="SHEET", custom_sheet=CUSTOM | {"page": "LETTER", "rows": 4})
    assert (letter.page_width, letter.page_height) == (215.9, 279.4)


def test_a_roll_label_sets_the_page(api: Harness) -> None:
    bare = plan(api, layout="ROLL")
    assert (bare.page_width, bare.page_height) == pytest.approx((24.85 + 2, 24.85 + 2.52 + 2), abs=0.01)
    roll = plan(api, layout="ROLL", roll_label={"width_mm": 50, "height_mm": 30}, offset_x_mm=1)
    assert (roll.page_width, roll.page_height, roll.max_qr_size_mm, roll.per_page) == (50, 30, 20.5, 1)
    assert plan(api, layout="ROLL", roll_label={"width_mm": 40, "height_mm": 40}).max_qr_size_mm == 28.5
    assert refusal(api, layout="ROLL", roll_label={"width_mm": 50, "height_mm": 25})[0] == "roll_label"
    assert refusal(api, layout="ROLL", offset_y_mm=-0.5)[0] == "offset_y_mm"  # the bare page is the label


def test_an_offset_moves_everything_but_never_off_the_page(api: Harness) -> None:
    still, moved = plan(api, **SHEET_24), plan(api, **SHEET_24, offset_x_mm=1.5, offset_y_mm=-2)
    assert [a - b for a, b in zip(moved.qr_origin(5), still.qr_origin(5), strict=True)] == pytest.approx([1.5, -2])
    roll = {"width_mm": 30, "height_mm": 32}
    assert plan(api, layout="ROLL", roll_label=roll, offset_x_mm=0.5).left == 0.5
    assert refusal(api, layout="ROLL", roll_label=roll, offset_x_mm=2.6)[0] == "offset_x_mm"
    assert refusal(api, layout="ROLL", roll_label=roll, offset_y_mm=-2.5)[0] == "offset_y_mm"


def test_a_server_default_too_big_for_the_paper_is_named(api: Harness) -> None:
    big = LabelLayoutPlanner(QrLabelRenderer(qr_size_mm=25), LabelTokenGenerator(), verify_base_url=BASE)
    with pytest.raises(FieldNotValidError) as caught:
        big.plan(PrintSettings(**SHEET_24))
    assert caught.value.fields[0] == ("qr_size_mm", "On this paper the QR can be at most 22.5 mm (the default is "
                                                    "25 mm): send qr_size_mm.")
    assert big.plan(PrintSettings()).qr_size_mm == 25  # plain A4 takes it


# ---- the three endpoints ---------------------------------------------------------------------

def test_the_sheet_list(api: Harness) -> None:
    res = api.client.get(SHEETS, headers=api.headers())
    assert res.status_code == 200, res.text
    items = res.json()["items"]
    assert [i["id"] for i in items] == ["A4_24_63x34", "A4_24_70x37", "A4_21_63x38"]
    assert items[0] == {"id": "A4_24_63x34", "name": "A4, 24 stickers, 63.5 x 33.9 mm", "page": "A4", "columns": 3,
                        "rows": 8, "label_width_mm": 63.5, "label_height_mm": 33.9, "left_mm": 7.25, "top_mm": 12.9,
                        "pitch_x_mm": 66.0, "pitch_y_mm": 33.9, "max_qr_size_mm": 22.5}


@pytest.mark.parametrize(("method", "url", "sent"), [
    ("GET", SHEETS, None), ("POST", LAYOUT, {"quantity": 5}), ("POST", TEST_PAGE, {})])
def test_who_may_use_the_print_settings(api: Harness, method: str, url: str, sent: Any) -> None:
    assert api.client.request(method, url, json=sent).status_code == 401
    for role in ("VIEWER", "SUPPORT"):
        res = api.client.request(method, url, json=sent, headers=api.headers(role))
        assert res.status_code == 403 and res.json()["error"]["code"] == "ROLE_NOT_ALLOWED"
    for role in ("SUPER_ADMIN", "OPERATIONS"):
        assert api.client.request(method, url, json=sent, headers=api.headers(role)).status_code == 200
    assert api.repo.calls == []  # never the database


def test_the_preview_answers_as_the_contract_says(api: Harness) -> None:
    res = api.client.post(LAYOUT, json=SHEET_24 | {"qr_size_mm": 20, "quantity": 1000}, headers=api.headers())
    assert res.status_code == 200, res.text
    assert res.json() == {"layout": "SHEET", "sheet": "A4_24_63x34", "page_width_mm": 210.0, "page_height_mm": 297.0,
                          "columns": 3, "rows": 8, "per_page": 24, "max_per_page": 24, "start_position": 1,
                          "quantity": 1000, "pages": 42, "qr_size_mm": 20.0, "min_qr_size_mm": 20.0,
                          "max_qr_size_mm": 22.5, "printed_qr_mm": 24.85, "label_width_mm": 63.5,
                          "label_height_mm": 33.9}
    plain = api.client.post(LAYOUT, json={"qr_size_mm": 30, "per_page": 20, "quantity": 45}, headers=api.headers()).json()
    assert (plain["layout"], plain["sheet"], plain["per_page"], plain["max_per_page"], plain["pages"]) == (
        "A4", None, 20, 24, 3)
    assert (plain["label_width_mm"], plain["label_height_mm"]) == (37.27, 39.79)  # the room each label takes


@pytest.mark.parametrize(("sent", "field"), [
    ({"qr_size_mm": 19.5}, "qr_size_mm"), ({"qr_size_mm": 60.5}, "qr_size_mm"), ({"qr_size_mm": 20.3}, "qr_size_mm"),
    ({"qr_size_mm": "big"}, "qr_size_mm"), ({"layout": "A3"}, "layout"), ({"layout": "sheet"}, "layout"),
    ({"sheet": "A4_99"}, "sheet"), ({"offset_x_mm": 5.5}, "offset_x_mm"), ({"offset_y_mm": -6}, "offset_y_mm"),
    ({"per_page": 0}, "per_page"), ({"start_position": 0}, "start_position"), ({"cut_lines": "maybe"}, "cut_lines"),
    ({"quantity": 0}, "quantity"), ({"quantity": None}, "quantity"), ({"paper": "A4"}, "paper"),
    ({"layout": "SHEET", "custom_sheet": CUSTOM | {"columns": 0}}, "custom_sheet.columns"),
    ({"layout": "SHEET", "custom_sheet": CUSTOM | {"page": "A5"}}, "custom_sheet.page"),
    ({"layout": "SHEET", "custom_sheet": CUSTOM | {"gap": 1}}, "custom_sheet.gap"),
    ({"layout": "ROLL", "roll_label": {"width_mm": 50}}, "roll_label.height_mm"),
    ({"layout": "ROLL", "roll_label": {"width_mm": 5, "height_mm": 30}}, "roll_label.width_mm"),
])
def test_a_wrong_setting_is_422_naming_it(api: Harness, sent: dict[str, Any], field: str) -> None:
    for url, base in ((LAYOUT, {"quantity": 10}), (TEST_PAGE, {})):
        if url == TEST_PAGE and field == "quantity":
            continue
        res = api.client.post(url, json=base | sent, headers=api.headers())
        assert res.status_code == 422, (url, res.text)
        assert res.json()["error"]["code"] == "VALIDATION_ERROR"
        assert field in [f["field"] for f in res.json()["error"]["fields"]], res.json()


def test_numbers_json_cannot_hold_are_refused(api: Harness) -> None:
    for raw in (b'{"quantity": 5, "qr_size_mm": NaN}', b'{"quantity": 5, "offset_x_mm": Infinity}',
                b'{"quantity": 5, "offset_y_mm": -Infinity}', b'{"quantity": 5, "qr_size_mm": 1e999}'):
        res = api.client.post(LAYOUT, content=raw, headers=api.headers() | {"Content-Type": "application/json"})
        assert res.status_code == 422, raw


def test_the_preview_keeps_the_printing_limit(api: Harness) -> None:
    res = api.client.post(LAYOUT, json={"quantity": 1001}, headers=api.headers())
    assert res.status_code == 422 and res.json()["error"]["code"] == "QUANTITY_TOO_LARGE"


def test_the_test_page_shows_every_sticker_and_scans_as_nothing(api: Harness) -> None:
    res = api.client.post(TEST_PAGE, json=SHEET_24 | {"start_position": 20, "offset_x_mm": 0.5}, headers=api.headers())
    assert res.status_code == 200, res.text
    assert res.headers["content-type"] == "application/pdf" and res.headers["cache-control"] == "no-store"
    assert res.headers["content-disposition"] == 'inline; filename="fairscan-test-page.pdf"'
    pdf = PdfReader(res.content)
    assert len(pdf.pages) == 1 and pdf.boxes[0] == pytest.approx((210, 297), abs=0.01)
    assert pdf.texts(0) == [f"TEST {n}" for n in range(20, 25)] and pdf.qr_count() == 0
    assert pdf.pages[0].count(b" re S Q\n") == 5 * 3  # sticker, white border, QR box
    whole = PdfReader(api.client.post(TEST_PAGE, json={"cut_lines": True}, headers=api.headers()).content)
    assert len(whole.texts(0)) == 48 + 2 and whole.pages[0].count(b" l S Q\n") == 48 * 2 + 5 + 7  # crosses, cuts


def test_the_test_page_never_scans(api: Harness) -> None:
    pdfium = pytest.importorskip("pypdfium2")
    zxing = pytest.importorskip("zxingcpp")
    numpy = Decoders().numpy
    page = pdfium.PdfDocument(api.client.post(TEST_PAGE, json=SHEET_24, headers=api.headers()).content)[0]
    image = numpy.ascontiguousarray(page.render(scale=300 / 72, grayscale=True).to_numpy().squeeze())
    assert [r for r in zxing.read_barcodes(image) if r.text] == []


# ---- labels printed with the settings --------------------------------------------------------

def test_sticker_sheet_labels_land_inside_their_stickers(api: Harness) -> None:
    res = send(api, VIEW, quantity=30, **SHEET_24, qr_size_mm=22.5, start_position=4)
    assert res.status_code == 201, res.text
    pdf = PdfReader(res.content)
    assert len(pdf.pages) == 2 and pdf.qr_count() == 30 and len(pdf.serials()) == 30
    assert all(box == pytest.approx((210, 297), abs=0.01) for box in pdf.boxes)
    assert len(pdf.texts(0)) == 21 and len(pdf.texts(1)) == 9  # serials only: no footer on a sticker sheet
    layout = plan(api, **SHEET_24, qr_size_mm=22.5)
    for page, first in ((0, 3), (1, 0)):
        for slot, (x, y, side) in enumerate(qrs(pdf, page), start=first):
            box_x, box_y = layout.box(slot)
            assert side == pytest.approx(22.5 * 41 / 33)
            assert box_x + 1.5 - 1e-3 <= x and x + side <= box_x + 63.5 - 1.5 + 1e-3
            assert box_y + 1.5 - 1e-3 <= y and y + side + 2.52 <= box_y + 33.9 - 1.5 + 1e-3


def serial_sizes(pdf: PdfReader, prefix: str) -> list[float]:
    return [size for page in range(len(pdf.pages)) for size, _x, _y, text in texts(pdf, page) if text.startswith(prefix)]


@pytest.mark.parametrize("layout", [{}, {"layout": "ROLL"}])
def test_a_long_serial_keeps_its_size_where_there_is_room(api: Harness, layout: dict[str, Any]) -> None:
    """Plain A4 and a bare roll widen the label instead, as before: 1.8 mm is the smallest legible size."""
    prefix = "A" * 30
    pdf = PdfReader(send(api, VIEW, quantity=6, serial_prefix=prefix, **layout).content)
    assert serial_sizes(pdf, prefix) == [1.8] * 6
    side, serial = 20 * 41 / 33, 0.6 * 1.8 * 40
    for page in range(len(pdf.pages)):
        for (x, _y, _side), (_s, text_x, _b, _t) in zip(qrs(pdf, page), [t for t in texts(pdf, page)
                                                                          if t[3].startswith(prefix)], strict=True):
            assert text_x == pytest.approx(x + side / 2 - serial / 2, abs=1e-3)  # centred under its own QR
    if layout:
        assert pdf.boxes[0] == pytest.approx((serial + 2, side + 2.52 + 2), abs=0.01)  # the page is the label
    else:
        assert api.planner.plan(PrintSettings(), serial_length=40).columns == 4  # 43.2 mm labels: 4 across, not 6
        lefts = sorted({round(x, 3) for x, _y, _s in qrs(pdf, 0)})
        assert all(b - a == pytest.approx(serial + 4, abs=1e-3) for a, b in zip(lefts, lefts[1:], strict=False))


def test_a_serial_shrinks_only_on_a_real_sticker_too_narrow_for_it(api: Harness) -> None:
    prefix = "A" * 30
    sheet = PdfReader(send(api, VIEW, quantity=3, serial_prefix=prefix, **SHEET_24).content)
    assert serial_sizes(sheet, prefix) == [1.8] * 3  # 63.5 mm stickers hold 40 characters at full size
    narrow = PdfReader(send(api, VIEW, quantity=1, serial_prefix=prefix, layout="ROLL",
                            roll_label={"width_mm": 30, "height_mm": 32}).content)
    (size,) = serial_sizes(narrow, prefix)
    assert size < 1.8 and 0.6 * size * 40 <= 30 - 2 + 0.005  # inside the sticker, 1 mm from each edge


def test_the_brands_default_prefix_is_known_before_the_codes(api: Harness) -> None:
    """Without serial_prefix the serial holds the brand code: the check-only call reads it first."""
    api.repo.brand_code = "B" * 20  # serial B...B-2612-0000000041: 36 characters
    res = send(api, VIEW, quantity=3, per_page=40)
    assert res.status_code == 422, res.text
    assert res.json()["error"]["fields"] == [{"field": "per_page", "message": "At 20 mm with serials of 36 characters, "
                                                                              "an A4 page holds at most 32 labels."}]
    assert [c["token_hashes"] for c in api.repo.calls] == [[]]  # only the check: no codes exist
    pdf = PdfReader(send(api, VIEW, quantity=5).content)
    assert serial_sizes(pdf, "B" * 20) == [1.8] * 5 and len(qrs(pdf, 0)) == 5


@pytest.mark.parametrize(("change", "calls"), [
    ({}, 2), ({"layout": "ROLL"}, 2),  # the label width follows the default serial: check first
    ({"serial_prefix": "TEA-"}, 1), (SHEET_24, 1), ({"layout": "ROLL", "roll_label": {"width_mm": 50, "height_mm": 30}}, 1),
])
def test_the_extra_check_runs_only_when_the_serial_sets_the_label_width(
    api: Harness, change: dict[str, Any], calls: int
) -> None:
    assert send(api, VIEW, quantity=2, **change).status_code == 201
    assert len(api.repo.calls) == calls
    assert send(api, VIEW, quantity=150, **change).status_code == 201  # a big job checks first anyway, once
    assert len(api.repo.calls) == calls + 2


def test_the_preview_takes_the_prefix_the_print_will_send(api: Harness) -> None:
    sent = {"quantity": 100, "serial_prefix": "A" * 30}
    res = api.client.post(LAYOUT, json=sent, headers=api.headers()).json()
    assert (res["columns"], res["per_page"], res["label_width_mm"]) == (4, 32, 43.2)
    plain = api.client.post(LAYOUT, json={"quantity": 100}, headers=api.headers()).json()
    assert (plain["columns"], plain["per_page"]) == (6, 48)
    bad = api.client.post(LAYOUT, json={"quantity": 1, "serial_prefix": "acme"}, headers=api.headers())
    assert bad.status_code == 422 and bad.json()["error"]["fields"][0]["field"] == "serial_prefix"


def test_the_server_default_qr_size_is_at_most_60_mm() -> None:
    from pydantic import ValidationError

    from app.core.config import Settings

    with pytest.raises(ValidationError, match="label_qr_size_mm"):
        Settings(label_qr_size_mm=60.5)  # type: ignore[call-arg]
    assert Settings(label_qr_size_mm=60).label_qr_size_mm == 60  # type: ignore[call-arg]


def test_a_default_larger_than_a_big_sticker_is_refused() -> None:
    """The default is checked against every sticker, also one whose largest QR is the 60 mm cap."""
    big = LabelLayoutPlanner(QrLabelRenderer(qr_size_mm=60), LabelTokenGenerator(), verify_base_url=BASE)
    sticker = {"columns": 1, "rows": 1, "label_width_mm": 76, "label_height_mm": 90, "left_mm": 10, "top_mm": 10}
    with pytest.raises(FieldNotValidError) as caught:
        big.plan(PrintSettings(layout="SHEET", custom_sheet=sticker))
    assert caught.value.fields[0] == ("qr_size_mm", "On this paper the QR can be at most 58.5 mm (the default is "
                                                    "60 mm): send qr_size_mm.")
    roomy = big.plan(PrintSettings(layout="SHEET", custom_sheet=sticker | {"label_width_mm": 80}))
    assert roomy.qr_size_mm == 60 and roomy.printed_qr_mm <= 80 - 3 + 1e-6
    a4 = big.plan(PrintSettings())
    assert a4.qr_size_mm <= a4.max_qr_size_mm


def test_a4_settings_reach_the_pdf(api: Harness) -> None:
    pdf = PdfReader(send(api, DOWNLOAD, quantity=25, qr_size_mm=40, per_page=10, cut_lines=True).content)
    assert len(pdf.pages) == 3 and len(pdf.serials()) == 25
    assert [len(qrs(pdf, page)) for page in range(3)] == [10, 10, 5]
    assert all(side == pytest.approx(40 * 41 / 33) for page in range(3) for *_, side in qrs(pdf, page))
    assert pdf.texts(2)[-1] == "Page 3 of 3"  # plain A4 keeps its footer
    assert pdf.pages[0].count(b" l S Q\n") == 2 + 3  # 3 columns, 4 rows of 10 labels


def test_roll_settings_reach_the_pdf(api: Harness) -> None:
    pdf = PdfReader(send(api, DOWNLOAD, quantity=2, layout="ROLL", roll_label={"width_mm": 50, "height_mm": 30},
                         qr_size_mm=20.5).content)
    assert pdf.boxes == [pytest.approx((50, 30), abs=0.01)] * 2 and len(pdf.texts(0)) == 1
    (x, y, side), = qrs(pdf, 0)
    assert x == pytest.approx((50 - side) / 2, abs=1e-3) and y == pytest.approx((30 - side - 2.52) / 2, abs=1e-3)


@pytest.mark.parametrize("url", [VIEW, DOWNLOAD])
def test_a_layout_that_cannot_print_makes_no_labels(api: Harness, url: str) -> None:
    for wrong in ({**SHEET_24, "qr_size_mm": 30}, {"per_page": 49}, {"layout": "SHEET"}, {"sheet": "A4_24_63x34"},
                  {"layout": "ROLL", "offset_x_mm": 1}):
        res = send(api, url, **wrong)
        assert res.status_code == 422 and res.json()["error"]["fields"], res.text
    assert api.repo.calls == []
    viewer = send(api, url, role="VIEWER", per_page=49)  # the role is told first
    assert viewer.status_code == 403


def test_the_panels_present_url_takes_print_settings_for_the_pdf(api: Harness) -> None:
    pdf_headers = {"Accept": "application/pdf"}
    res = send(api, EXISTING, headers=pdf_headers, quantity=3, include_png=True, **SHEET_24)
    assert res.status_code == 201 and len(PdfReader(res.content).texts(0)) == 3
    for field, value in (("sheet", "A4_24_63x34"), ("per_page", 4), ("cut_lines", True), ("offset_x_mm", 1),
                         ("start_position", 2), ("roll_label", {"width_mm": 50, "height_mm": 30})):
        zipped = send(api, EXISTING, **{field: value})  # a ZIP has no paper
        assert zipped.status_code == 422 and [f["field"] for f in zipped.json()["error"]["fields"]] == [field]
    assert len(api.repo.jobs) == 1


def test_the_zip_draws_the_chosen_size(api: Harness) -> None:
    res = send(api, EXISTING, quantity=2, qr_size_mm=30, include_png=True)
    assert res.status_code == 201, res.text
    with zipfile.ZipFile(io.BytesIO(res.content)) as archive:
        files = {name.partition("/")[2]: archive.read(name) for name in archive.namelist()}
    assert "QR 30 mm plus quiet zone" in files["README.txt"].decode()
    assert json.loads(files["job.json"])["qr"]["size_mm"] == 30
    svg = next(v for k, v in files.items() if k.startswith("labels/")).decode()
    assert re.search(r'width="([\d.]+)mm"', svg).group(1) == f"{30 * 41 / 33:.2f}"  # type: ignore[union-attr]
    default = send(api, EXISTING, quantity=1)
    with zipfile.ZipFile(io.BytesIO(default.content)) as archive:
        readme = next(archive.read(n) for n in archive.namelist() if n.endswith("README.txt")).decode()
    assert "QR 20 mm plus quiet zone" in readme


def test_a_print_file_that_fails_names_the_job_to_revoke(api: Harness, caplog: pytest.LogCaptureFixture) -> None:
    def broken(*args: Any, **kwargs: Any) -> Any:
        raise ValueError("drawing failed")

    api.code_jobs._pdfs.build = broken  # type: ignore[method-assign]
    res = send(api, VIEW, quantity=2)
    assert res.status_code == 500 and res.json()["error"]["code"] == "PRINT_FILE_FAILED"
    assert "JOB-261219-ABCD1234" in res.json()["error"]["message"] and "Revoke" in res.json()["error"]["message"]
    assert "drawing failed" not in res.text  # the cause goes to the log, never to the client
    assert any("JOB-261219-ABCD1234" in r.getMessage() and r.exc_info for r in caplog.records)
    api.code_jobs._packs.build = broken  # type: ignore[method-assign]
    assert send(api, EXISTING, quantity=1).json()["error"]["code"] == "PRINT_FILE_FAILED"


# ---- real readers on the printed pages -------------------------------------------------------

@pytest.mark.parametrize(("settings", "qr_size"), [
    (SHEET_24 | {"qr_size_mm": 20}, 20), (SHEET_24 | {"qr_size_mm": 22.5, "offset_x_mm": -1.5}, 22.5),
    ({"layout": "SHEET", "sheet": "A4_21_63x38", "qr_size_mm": 26, "start_position": 17}, 26),
    ({"qr_size_mm": 60, "cut_lines": True}, 60), ({"qr_size_mm": 33.5, "per_page": 7}, 33.5),
    ({"layout": "ROLL", "roll_label": {"width_mm": 40, "height_mm": 40}, "qr_size_mm": 28.5}, 28.5),
])
def test_a_qr_reader_gets_every_link_at_every_size(api: Harness, settings: dict[str, Any], qr_size: float) -> None:
    pdfium = pytest.importorskip("pypdfium2")
    zxing = pytest.importorskip("zxingcpp")
    numpy = Decoders().numpy
    quantity = 9
    res = send(api, DOWNLOAD, quantity=quantity, **settings)
    assert res.status_code == 201, res.text
    links: list[str] = []
    for page in pdfium.PdfDocument(res.content):
        image = numpy.ascontiguousarray(page.render(scale=300 / 72, grayscale=True).to_numpy().squeeze())
        found = [r for r in zxing.read_barcodes(image) if r.text]
        for r in found:
            assert abs(r.position.bottom_left.y - r.position.top_left.y) == pytest.approx(qr_size * 300 / 25.4, rel=0.03)
        found.sort(key=lambda r: (round(r.position.top_left.y / 60), r.position.top_left.x))
        links += [r.text for r in found]
    assert all(LINK.match(link) for link in links)
    assert [api.hasher.hash(LINK.match(link).group(1)) for link in links] == api.repo.calls[-1]["token_hashes"]  # type: ignore[union-attr]
