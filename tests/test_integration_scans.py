"""The Scan Activity API on the real database: real scans through /scans/verify, then the list and the
detail as the admin panel reads them; everything is rolled back.

RUN_DB_TESTS=1 pytest -m integration -s. Applies the Scan Activity index migration inside the test's
transaction while it is not live yet.
"""

import json
import os
import secrets
import time
from datetime import timedelta
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.core.security import AccessTokenIssuer, TokenHasher
from app.main import FairScanApplication
from rollback import RolledBack
from test_integration_code_jobs import SEED

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("RUN_DB_TESTS") != "1", reason="set RUN_DB_TESTS=1 to run against DATABASE_URL"),
]

PEER = "203.0.113.91"  # documentation address (TEST-NET-3), never a real visitor
URL = "/api/v1/admin/scans"
BROWSER = "Mozilla/5.0 (Linux; Android 14; Redmi Note 13 Pro) Chrome/131.0 Mobile Safari/537.36"


class ScanActivityScenario:
    def __init__(self, app: Any, client: TestClient) -> None:
        self.app = app
        self.db = app.state.db
        self.client = client
        settings = app.state.settings
        self.issuer = AccessTokenIssuer(settings.jwt_secret_key.get_secret_value(), lifetime_seconds=60)
        self.hasher = TokenHasher(settings.token_pepper.get_secret_value())
        self.india = ZoneInfo(settings.expiry_timezone)

    def headers(self, admin_id: Any, role: str) -> dict[str, str]:
        token = self.issuer.issue(user_id=admin_id, user_type="platform_admin", session_id=uuid4(), role=role)
        return {"Authorization": f"Bearer {token}"}

    def sql(self, text: str, **params: Any) -> list[dict[str, Any]]:
        with self.db.acquire() as conn:
            return conn.execute(text, params).fetchall()

    def seed(self) -> dict[str, Any]:
        code = f"SA{uuid4().hex[:6].upper()}"
        [row] = self.sql(SEED, brand_code=code, ops_email=f"ops-{code}@fairscans.com",
                         viewer_email=f"viewer-{code}@fairscans.com")
        [brand] = self.sql("SELECT brand_id FROM public.products WHERE product_id = %(p)s", p=row["product_id"])
        return row | brand | {"brand_code": code}

    def label(self, seed: dict[str, Any], serial: str) -> str:
        token = secrets.token_urlsafe(16)
        self.sql("INSERT INTO public.auth_codes (code_serial, token_hash, brand_id, product_id, batch_id) "
                 "VALUES (%(s)s, %(t)s, %(br)s, %(p)s, %(b)s) RETURNING code_id",
                 s=serial, t=self.hasher.hash(token), br=seed["brand_id"], p=seed["product_id"], b=seed["batch_id"])
        return token

    def scan(self, token: str, **body: Any) -> dict[str, Any]:
        res = self.client.post("/api/v1/scans/verify", json={"token": token} | body, headers={"User-Agent": BROWSER})
        assert res.status_code == 200, res.text
        return res.json()

    def listed(self, headers: dict[str, str], **params: Any) -> list[dict[str, Any]]:
        res = self.client.get(URL, headers=headers, params=params)
        assert res.status_code == 200, res.text
        assert res.headers["cache-control"] == "no-store"
        return res.json()["items"]

    def refused(self, res: Any, status: int, code: str) -> None:
        assert (res.status_code, res.json()["error"]["code"]) == (status, code), res.text

    def run(self) -> None:
        seed, other = self.seed(), self.seed()
        ops, viewer = self.headers(seed["ops_id"], "OPERATIONS"), self.headers(seed["viewer_id"], "VIEWER")
        brand = {"brand_id": str(seed["brand_id"])}
        serial = f"{seed['brand_code']}-0000000001"
        first, second, elsewhere = self.label(seed, serial), self.label(seed, f"{seed['brand_code']}-0000000002"), \
            self.label(other, f"{other['brand_code']}-0000000001")

        device = self.client.post("/api/v1/devices/register", json={
            "device_fingerprint": uuid4().hex, "platform": "ANDROID", "device_model": "Redmi Note 13 Pro"})
        assert device.status_code in (200, 201), device.text
        device_id = device.json()["device_id"]

        # a shopper verifies a pack, a copy of it is scanned again, another pack, a fake code, another brand
        here = {"device_id": device_id, "location": {"latitude": 26.7509, "longitude": 94.2037, "accuracy_m": 12.5}}
        genuine = self.scan(first, **here)
        again = self.scan(first)
        self.scan(second, scan_channel="MOBILE_APP")
        fake = self.scan(secrets.token_urlsafe(16), device_id=device_id)
        self.scan(elsewhere)
        assert (genuine["result"], again["result"], fake["result"]) == ("GENUINE_FIRST_SCAN", "ALREADY_SCANNED",
                                                                        "INVALID_CODE")

        # one company's scans, newest first, each linked to its label, product, batch and company
        start = time.perf_counter()
        scans = self.listed(viewer, **brand)
        print(f"\nscan list: {(time.perf_counter() - start) * 1000:.0f} ms (one database round trip)")
        assert [s["scan_ref"] for s in scans][-2:] == [again["scan_ref"], genuine["scan_ref"]]
        assert len(scans) == 3 and [s["scan_id"] for s in scans] == sorted((s["scan_id"] for s in scans), reverse=True)
        top = next(s for s in scans if s["scan_ref"] == genuine["scan_ref"])
        assert (top["result"], top["is_genuine"], top["scan_number"], top["channel"]) == (
            "GENUINE_FIRST_SCAN", True, 1, "WEB")
        assert top["label"] == {"code_serial": serial, "status": "CONSUMED"}  # its status now, after the scan
        assert top["product"] == {"product_id": str(seed["product_id"]), "sku": "LT-SKU-1", "name": "Label Test Product"}
        assert (top["batch"]["batch_id"], top["batch"]["batch_number"]) == (str(seed["batch_id"]), "LT-LOT-1")
        assert top["brand"] == {"brand_id": str(seed["brand_id"]), "brand_code": seed["brand_code"],
                                "name": "Label Test Brand"}
        assert top["device"] == {"device_id": device_id, "platform": "ANDROID"}
        assert PEER not in json.dumps(scans) and "26.75" not in json.dumps(scans)  # no personal data in the list

        # every filter, alone and together
        product, batch = {"product_id": str(seed["product_id"])}, {"batch_id": str(seed["batch_id"])}
        assert len(self.listed(viewer, **product)) == len(self.listed(viewer, **batch)) == 3
        assert [s["result"] for s in self.listed(viewer, code_serial=serial.lower())] == [
            "ALREADY_SCANNED", "GENUINE_FIRST_SCAN"]  # typed in small letters: still found
        assert [s["result"] for s in self.listed(viewer, device_id=device_id)] == ["INVALID_CODE", "GENUINE_FIRST_SCAN"]
        [made_up] = self.listed(viewer, device_id=device_id, result="INVALID_CODE")
        assert made_up["scan_ref"] == fake["scan_ref"]
        assert made_up["label"] is made_up["product"] is made_up["batch"] is made_up["brand"] is None
        assert [s["channel"] for s in self.listed(viewer, channel="MOBILE_APP", **brand)] == ["MOBILE_APP"]
        assert self.listed(viewer, result="REVOKED", **brand) == []
        assert self.listed(viewer, brand_id=str(seed["brand_id"]), product_id=str(other["product_id"])) == []
        assert self.listed(viewer, code_serial="NO-SUCH-LABEL") == []
        assert self.listed(viewer, **brand, product_id="", batch_id="", result="", channel="") == scans

        # days on the Indian clock: today has them, yesterday and tomorrow do not
        [now] = self.sql("SELECT now() AS at")
        today = now["at"].astimezone(self.india).date()
        assert len(self.listed(viewer, from_date=str(today), to_date=str(today), **brand)) == 3
        assert self.listed(viewer, to_date=str(today - timedelta(days=1)), **brand) == []
        assert self.listed(viewer, from_date=str(today + timedelta(days=1)), **brand) == []

        # paging one at a time gives the same scans; in one transaction they share a moment, so the id decides
        walked, cursor = [], None
        for _ in range(5):
            res = self.client.get(URL, headers=viewer, params=brand | {"limit": 1} | ({"cursor": cursor} if cursor else {}))
            walked += res.json()["items"]
            cursor = res.json()["next_cursor"]
            if cursor is None:
                break
        assert walked == scans

        # one scan in detail
        detail = self.client.get(f"{URL}/{top['scan_id']}", headers=ops)
        assert detail.status_code == 200, detail.text
        assert detail.headers["cache-control"] == "no-store"
        body = detail.json()
        assert {k: body[k] for k in top if k not in ("label", "device")} == {
            k: v for k, v in top.items() if k not in ("label", "device")}
        assert body["label"]["code_serial"] == serial and body["device"]["device_id"] == device_id
        assert body["network"] == {"ip_address": PEER, "user_agent": BROWSER}
        assert body["gps"] == {"latitude": 26.7509, "longitude": 94.2037, "accuracy_m": 12.5}
        assert (body["device"]["model"], body["device"]["is_blocked"]) == ("Redmi Note 13 Pro", False)
        assert (body["label"]["total_scans"], body["label"]["first_verified_scan_id"]) == (2, top["scan_id"])
        assert body["label"]["first_verified_at"] is not None
        assert [a["alert_type"] for a in body["label_alerts"]] == ["DUPLICATE_SCAN"]

        fake_detail = self.client.get(f"{URL}/{made_up['scan_id']}", headers=ops).json()
        assert fake_detail["label"] is None and fake_detail["label_alerts"] == [] and fake_detail["gps"] is None

        # GPS accuracy sent by a client in metadata, without a location or as junk, is never trusted or crashing
        # (1e400 and 1e-400 are valid JSON numbers that no float can hold)
        junk = ['"far"', "1e400", "-1e400", "1e-400", "1e308", "-5", '{"m": 1}', "[1]", "null", "true", "100001",
                '"12.5"', '"NaN"']
        for value in junk:
            [row] = self.sql(
                "INSERT INTO public.scan_events (scan_result, scan_channel, submitted_token_hash, latitude, longitude, "
                "metadata) VALUES ('INVALID_CODE', 'WEB', md5(random()::text), 26.75, 94.2, %(m)s::jsonb) "
                "RETURNING scan_id", m='{"gps_accuracy_m": ' + value + "}")
            res = self.client.get(f"{URL}/{row['scan_id']}", headers=ops)
            assert res.status_code == 200, (value, res.text)
            assert res.json()["gps"]["accuracy_m"] in (None, 0.0), value  # 1e-400 is a tiny real number: 0 m
            assert res.json()["gps"]["accuracy_m"] is None or value == "1e-400", value
        [row] = self.sql("INSERT INTO public.scan_events (scan_result, scan_channel, metadata) "
                         "VALUES ('INVALID_CODE', 'WEB', '{\"gps_accuracy_m\": 5}') RETURNING scan_id")
        assert self.client.get(f"{URL}/{row['scan_id']}", headers=ops).json()["gps"] is None  # no coordinates

        # who may open it: a viewer never; a token that says SUPER_ADMIN for a viewer neither
        self.refused(self.client.get(f"{URL}/{top['scan_id']}", headers=viewer), 403, "ROLE_NOT_ALLOWED")
        self.refused(self.client.get(f"{URL}/{top['scan_id']}", headers=self.headers(seed["viewer_id"], "SUPER_ADMIN")),
                     403, "ROLE_NOT_ALLOWED")
        self.refused(self.client.get(f"{URL}/{top['scan_id']}", headers=self.headers(uuid4(), "SUPPORT")),
                     403, "ROLE_NOT_ALLOWED")  # an admin who was removed
        [largest] = self.sql("SELECT coalesce(max(scan_id), 0) + 1000000 AS id FROM public.scan_events")
        self.refused(self.client.get(f"{URL}/{largest['id']}", headers=ops), 404, "SCAN_NOT_FOUND")
        self.refused(self.client.get(f"{URL}/{2**63 - 1}", headers=ops), 404, "SCAN_NOT_FOUND")

        # removed products and companies keep their history on the screen
        self.sql("UPDATE public.products SET deleted_at = now() WHERE product_id = %(p)s RETURNING 1 AS x",
                 p=seed["product_id"])
        self.sql("UPDATE public.brands SET deleted_at = now() WHERE brand_id = %(b)s RETURNING 1 AS x",
                 b=seed["brand_id"])
        assert self.listed(viewer, **brand) == scans

        # page links at the edges of a timestamp and of a bigint never break the query
        cursor_codec = self.app.state.services.scan_activity._cursor
        for moment in ("0001-01-01T00:00:00+14:00", "9999-12-31T23:59:59-23:59", "2026-12-23T10:00:00+05:30"):
            for scan_id in ("1", str(2**63 - 1)):
                edge = {"cursor": cursor_codec.encode(moment, scan_id)}
                assert self.client.get(URL, headers=viewer, params=edge).status_code == 200, (moment, scan_id)
        for day in ("2000-01-01", "2199-12-31"):
            assert self.client.get(URL, headers=viewer, params={"from_date": day, "to_date": day}).status_code == 200

        # the unfiltered first page and a date range read the new index instead of sorting every scan
        plan = self.sql("EXPLAIN SELECT scan_id FROM public.scan_events ORDER BY scanned_at DESC, scan_id DESC LIMIT 51")
        print("plan:", " / ".join(r["QUERY PLAN"].strip() for r in plan))
        assert any("idx_scans_time_id" in r["QUERY PLAN"] for r in plan)


def test_scan_activity_on_the_real_database() -> None:
    app = FairScanApplication().build()
    with TestClient(app, client=(PEER, 50000)) as client:
        with RolledBack(app.state.db).run():  # type: ignore[attr-defined]
            ScanActivityScenario(app, client).run()
