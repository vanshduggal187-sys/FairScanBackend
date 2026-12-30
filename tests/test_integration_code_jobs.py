"""QR label generation on the real database, then scanning the generated labels; everything is rolled back.

RUN_DB_TESTS=1 pytest -m integration -s. Needs every migration to be applied.
"""

import csv
import io
import os
import re
import time
import zipfile
import zlib
from datetime import datetime
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.core.security import AccessTokenIssuer
from app.main import FairScanApplication
from rollback import RolledBack

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("RUN_DB_TESTS") != "1", reason="set RUN_DB_TESTS=1 to run against DATABASE_URL"),
]

SEED = """
WITH b AS (
    INSERT INTO public.brands (brand_code, brand_name) VALUES (%(brand_code)s, 'Label Test Brand') RETURNING brand_id
), p AS (
    INSERT INTO public.products (brand_id, sku, product_name)
    SELECT brand_id, 'LT-SKU-1', 'Label Test Product' FROM b RETURNING product_id
), bt AS (
    INSERT INTO public.product_batches (product_id, batch_number, expiry_date)
    SELECT product_id, 'LT-LOT-1', current_date + 365 FROM p RETURNING batch_id, product_id
), recalled AS (
    INSERT INTO public.product_batches (product_id, batch_number, status, recall_reason)
    SELECT product_id, 'LT-LOT-R', 'RECALLED', 'test' FROM p RETURNING batch_id
), ops AS (
    INSERT INTO public.platform_admins (full_name, email, role, status)
    VALUES ('Label Ops', %(ops_email)s, 'OPERATIONS', 'ACTIVE') RETURNING platform_admin_id
), viewer AS (
    INSERT INTO public.platform_admins (full_name, email, role, status)
    VALUES ('Label Viewer', %(viewer_email)s, 'VIEWER', 'ACTIVE') RETURNING platform_admin_id
)
SELECT bt.product_id, bt.batch_id, recalled.batch_id AS recalled_batch_id,
       ops.platform_admin_id AS ops_id, viewer.platform_admin_id AS viewer_id
FROM bt, recalled, ops, viewer
"""

IMPORTED = """
INSERT INTO public.auth_codes (code_serial, token_hash, brand_id, product_id, batch_id)
SELECT %(serial)s, md5(random()::text) || md5(random()::text), p.brand_id, p.product_id, b.batch_id
FROM public.product_batches b JOIN public.products p USING (product_id) WHERE b.batch_id = %(batch_id)s
"""


def test_generate_labels_then_scan_them() -> None:
    app = FairScanApplication().build()
    with TestClient(app) as client:
        db = app.state.db  # type: ignore[attr-defined]
        issuer = AccessTokenIssuer(app.state.settings.jwt_secret_key.get_secret_value(),  # type: ignore[attr-defined]
                                   lifetime_seconds=60)
        brand_code = f"LABELTEST{uuid4().hex[:8].upper()}"  # long: its serials are wider than a 20 mm QR

        def auth(admin_id: Any, role: str = "OPERATIONS") -> dict[str, str]:
            token = issuer.issue(user_id=admin_id, user_type="platform_admin", session_id=uuid4(), role=role)
            return {"Authorization": f"Bearer {token}"}

        with RolledBack(db).run():
            with db.acquire() as conn:
                seed = conn.execute(SEED, {"brand_code": brand_code, "ops_email": f"ops-{brand_code}@fairscans.com",
                                           "viewer_email": f"viewer-{brand_code}@fairscans.com"}).fetchone()
            job = {"product_id": str(seed["product_id"]), "batch_id": str(seed["batch_id"]), "quantity": 3}

            start = time.perf_counter()
            res = client.post("/api/v1/admin/code-jobs", json=job, headers=auth(seed["ops_id"]))
            elapsed = (time.perf_counter() - start) * 1000
            assert res.status_code == 201, res.text
            with zipfile.ZipFile(io.BytesIO(res.content)) as archive:
                reference = res.headers["x-job-reference"]
                rows = list(csv.DictReader(io.StringIO(archive.read(f"{reference}/codes.csv").decode())))
            # default prefix <brand_code>-<YYMM>-, the month in the expiry time zone
            month = datetime.now(ZoneInfo(app.state.settings.expiry_timezone)).strftime("%y%m")  # type: ignore[attr-defined]
            assert [r["code_serial"] for r in rows] == [f"{brand_code}-{month}-{n:010d}" for n in (1, 2, 3)]

            # every printed QR verifies as genuine, once
            for row in rows:
                token = row["verify_url"].rsplit("/", 1)[1]
                scan = client.post("/api/v1/scans/verify", json={"token": token}).json()
                assert scan["result"] == "GENUINE_FIRST_SCAN", scan
                assert scan["code"]["code_serial"] == row["code_serial"]
                assert scan["product"]["name"] == "Label Test Product" and scan["batch"]["batch_number"] == "LT-LOT-1"

            # the next job of the same prefix continues the numbering
            again = client.post("/api/v1/admin/code-jobs", json=job | {"quantity": 2}, headers=auth(seed["ops_id"]))
            assert again.status_code == 201
            info = client.get(f"/api/v1/admin/code-jobs/{again.headers['x-job-id']}", headers=auth(seed["viewer_id"],
                                                                                                    "VIEWER")).json()
            assert (info["first_serial"], info["last_serial"]) == (f"{brand_code}-{month}-0000000004",
                                                                   f"{brand_code}-{month}-0000000005")
            assert info["status"] == "COMPLETED" and info["codes_generated"] == 2 and info["sku"] == "LT-SKU-1"

            # a PDF on plain A4 with the default prefix reads the brand code first (check-only call): its
            # 33-character serials are wider than the 20 mm QR, so 4 labels fit across, not 6, before codes exist
            too_many = client.post("/api/v1/admin/code-jobs/view", json=job | {"per_page": 40}, headers=auth(seed["ops_id"]))
            assert too_many.status_code == 422, too_many.text
            assert too_many.json()["error"]["fields"][0]["message"] == (
                "At 20 mm with serials of 33 characters, an A4 page holds at most 32 labels.")
            pdf = client.post("/api/v1/admin/code-jobs/view", json=job | {"per_page": 32}, headers=auth(seed["ops_id"]))
            assert pdf.status_code == 201, pdf.text
            stream = re.search(rb"stream\n(.*?)\nendstream", pdf.content, re.S).group(1)  # type: ignore[union-attr]
            serials = re.findall(rb"BT /F1 ([\d.]+) Tf [^(]*\((" + brand_code.encode() + rb"-[^)]*)\) Tj",
                                 zlib.decompress(stream))
            assert [(size, text.decode()) for size, text in serials] == [
                (b"1.8000", f"{brand_code}-{month}-{n:010d}") for n in (6, 7, 8)]  # full size, after job 2's

            # a serial imported without a job is skipped; 100 labels also run the check-only step first
            with db.acquire() as conn:
                conn.execute(IMPORTED, {"serial": f"{brand_code}-X-0000000001", "batch_id": seed["batch_id"]})
            custom = client.post("/api/v1/admin/code-jobs", headers=auth(seed["ops_id"]),
                                 json=job | {"quantity": 100, "serial_prefix": f"{brand_code}-X-"})
            assert custom.status_code == 201, custom.text
            info = client.get(f"/api/v1/admin/code-jobs/{custom.headers['x-job-id']}", headers=auth(seed["ops_id"])).json()
            assert (info["first_serial"], info["last_serial"]) == (f"{brand_code}-X-0000000002", f"{brand_code}-X-0000000101")

            # the database checks the role too: a token saying OPERATIONS for a VIEWER account is refused
            forged = client.post("/api/v1/admin/code-jobs", json=job, headers=auth(seed["viewer_id"]))
            assert forged.status_code == 403 and forged.json()["error"]["code"] == "ROLE_NOT_ALLOWED"
            recalled = client.post("/api/v1/admin/code-jobs", headers=auth(seed["ops_id"]),
                                   json=job | {"batch_id": str(seed["recalled_batch_id"])})
            assert recalled.status_code == 409 and recalled.json()["error"]["code"] == "LABEL_GENERATION_BLOCKED"
            wrong = client.post("/api/v1/admin/code-jobs", headers=auth(seed["ops_id"]),
                                json=job | {"product_id": str(uuid4())})
            assert wrong.status_code == 404 and wrong.json()["error"]["code"] == "PRODUCT_NOT_FOUND"

            # the first job's print file is "lost": its unscanned labels stop verifying, scanned ones keep history
            first_job = res.headers["x-job-id"]
            unscanned_job = again.headers["x-job-id"]
            revoked = client.post(f"/api/v1/admin/code-jobs/{first_job}/revoke", json={"reason": "file lost"},
                                  headers=auth(seed["ops_id"]))
            assert revoked.json() == {"job_id": first_job, "status": "CANCELLED", "codes_revoked": 0}  # all 3 scanned
            revoked = client.post(f"/api/v1/admin/code-jobs/{unscanned_job}/revoke", json={"reason": "file lost"},
                                  headers=auth(seed["ops_id"]))
            assert revoked.json()["codes_revoked"] == 2
            repeat = client.post(f"/api/v1/admin/code-jobs/{unscanned_job}/revoke", json={"reason": "again"},
                                 headers=auth(seed["ops_id"]))
            assert repeat.json()["codes_revoked"] == 0
            denied = client.post(f"/api/v1/admin/code-jobs/{unscanned_job}/revoke", json={"reason": "x" * 5},
                                 headers=auth(seed["viewer_id"]))
            assert denied.status_code == 403
            info = client.get(f"/api/v1/admin/code-jobs/{unscanned_job}", headers=auth(seed["ops_id"])).json()
            assert info["status"] == "CANCELLED"

            with db.acquire() as conn:
                states = conn.execute("SELECT c.status, count(*) AS n FROM public.auth_codes c WHERE c.job_id = %s "
                                      "GROUP BY 1", (unscanned_job,)).fetchall()
                history = conn.execute("SELECT count(*) AS n FROM public.code_status_history h JOIN public.auth_codes c "
                                       "USING (code_id) WHERE c.job_id = %s AND h.to_status = 'REVOKED'",
                                       (unscanned_job,)).fetchone()["n"]
            assert [(s["status"], s["n"]) for s in states] == [("REVOKED", 2)] and history == 2

            with db.acquire() as conn:
                codes = conn.execute("SELECT count(*) AS n FROM public.auth_codes c JOIN public.brands b USING (brand_id) "
                                     "WHERE b.brand_code = %s", (brand_code,)).fetchone()["n"]
                audit = conn.execute("SELECT count(*) AS n FROM public.audit_logs WHERE action = 'code_job.create' "
                                     "AND actor_id = %s", (seed["ops_id"],)).fetchone()["n"]
            assert codes == 109 and audit == 4  # refused requests wrote nothing (revokes are code_job.revoke)

        print(f"\nPOST /admin/code-jobs with 3 labels: {elapsed:.0f} ms")
