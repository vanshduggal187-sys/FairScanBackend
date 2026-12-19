"""Situations from daily use on the real database: bad mobile networks, shared IPs, an admin under attack,
a lost print file, short-shelf-life batches. Everything is rolled back.

RUN_DB_TESTS=1 pytest -m integration -s.
"""

import os
import secrets
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.security import AccessTokenIssuer, TokenHasher
from app.main import FairScanApplication
from rollback import RolledBack
from test_integration_code_jobs import SEED

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("RUN_DB_TESTS") != "1", reason="set RUN_DB_TESTS=1 to run against DATABASE_URL"),
]

# documentation addresses (TEST-NET), never real visitors
BUYER, CARRIER, STRANGER, STRANGER_2, OFFICE, HOME = (
    "203.0.113.21", "203.0.113.22", "198.51.100.23", "198.51.100.24", "203.0.113.25", "2001:db8:25:25::1")
PASSWORD = "integration test password"


class Scene:
    """The whole app on the real database; every client has its own IP address."""

    def __init__(self, app: Any) -> None:
        self.app = app
        self.db = app.state.db
        self.settings = app.state.settings

    def client(self, ip: str) -> TestClient:
        return TestClient(self.app, client=(ip, 50000))

    def sql(self, text: str, **params: Any) -> list[dict[str, Any]]:
        with self.db.acquire() as conn:
            return conn.execute(text, params).fetchall()

    def bearer(self, admin_id: Any, role: str) -> dict[str, str]:
        issuer = AccessTokenIssuer(self.settings.jwt_secret_key.get_secret_value(), lifetime_seconds=60)
        token = issuer.issue(user_id=admin_id, user_type="platform_admin", session_id=uuid4(), role=role)
        return {"Authorization": f"Bearer {token}"}

    def seed(self) -> dict[str, Any]:
        code = f"RV{uuid4().hex[:6].upper()}"
        [row] = self.sql(SEED, brand_code=code, ops_email=f"ops-{code}@fairscans.com",
                         viewer_email=f"viewer-{code}@fairscans.com")
        [brand] = self.sql("SELECT brand_id FROM public.products WHERE product_id = %(p)s", p=row["product_id"])
        return row | brand


class FakeLabelScenes:
    """A customer holds one fake pack on a patchy 4G connection."""

    def __init__(self, scene: Scene) -> None:
        self.scene = scene

    def scan(self, ip: str, token: str, key: str | None, **body: Any):  # noqa: ANN201
        headers = {"Idempotency-Key": key} if key else {}
        return self.scene.client(ip).post("/api/v1/scans/verify", json={"token": token} | body, headers=headers)

    def phone(self, ip: str) -> str:
        res = self.scene.client(ip).post("/api/v1/devices/register",
                                         json={"device_fingerprint": secrets.token_urlsafe(24)})
        return res.json()["device_id"]

    def alert_count(self, source: str) -> int:
        [row] = self.scene.sql("SELECT coalesce(max((details ->> 'scan_count')::int), 0) AS n FROM public.fraud_alerts "
                               "WHERE alert_type = 'INVALID_CODE_SCAN' AND details ->> 'source' = %(s)s", s=source)
        return row["n"]

    def stored(self, device: str) -> int:
        [row] = self.scene.sql("SELECT count(*) AS n FROM public.scan_events WHERE device_id = %(d)s", d=device)
        return row["n"]

    def run(self) -> None:
        phone, fake, key = self.phone(BUYER), secrets.token_urlsafe(16), str(uuid4())
        first = self.scan(BUYER, fake, key, device_id=phone)
        assert first.json()["result"] == "INVALID_CODE"
        for _ in range(6):  # reloads and retries of the same scan, also after the phone moved to Wi-Fi
            for ip in (BUYER, STRANGER_2):
                assert self.scan(ip, fake, key, device_id=phone).json() == first.json()
        assert self.stored(phone) == 1 and self.alert_count(f"device:{phone}") == 1

        # real repeats still count: scanned again later (new key), another fake pack, no key at all
        assert self.scan(BUYER, fake, str(uuid4()), device_id=phone).json()["scan_ref"] != first.json()["scan_ref"]
        other_pack = secrets.token_urlsafe(16)
        assert self.scan(BUYER, other_pack, key, device_id=phone).json()["scan_ref"] != first.json()["scan_ref"]
        self.scan(BUYER, fake, None, device_id=phone)
        assert self.stored(phone) == 4 and self.alert_count(f"device:{phone}") == 4

        # at the wrong-code limit: new scans wait, but reloading the already answered page still works
        while (latest := self.scan(BUYER, secrets.token_urlsafe(16), str(uuid4()), device_id=phone)).status_code == 200:
            pass
        assert latest.status_code == 429 and int(latest.headers["Retry-After"]) >= 1
        assert self.scan(BUYER, fake, key, device_id=phone).json() == first.json()
        assert self.scan(BUYER, fake, str(uuid4()), device_id=phone).status_code == 429

        # the next day the key is forgotten: it is a new scan
        hasher = TokenHasher(self.scene.settings.token_pepper.get_secret_value())
        for hours, remembered in ((23, True), (25, False)):
            token, old_key = secrets.token_urlsafe(16), str(uuid4())
            [old] = self.scene.sql(
                "INSERT INTO public.scan_events (scan_result, submitted_token_hash, metadata, scanned_at) VALUES "
                "('INVALID_CODE', %(t)s, jsonb_build_object('idempotency_key', %(k)s::text), "
                "now() - make_interval(hours => %(h)s)) RETURNING scan_ref", t=hasher.hash(token), k=old_key, h=hours)
            answer = self.scan(STRANGER, token, old_key).json()
            assert (answer["scan_ref"] == str(old["scan_ref"])) is remembered, hours

        # many customers behind one carrier IP (Jio / Airtel): one faulty phone does not stop the others
        noisy = self.phone(CARRIER)
        for _ in range(10):
            assert self.scan(CARRIER, secrets.token_urlsafe(16), None, device_id=noisy).status_code == 200
        assert self.scan(CARRIER, secrets.token_urlsafe(16), None, device_id=noisy).status_code == 429
        assert self.scan(CARRIER, secrets.token_urlsafe(16), None, device_id=self.phone(CARRIER)).status_code == 200


class LockoutScenes:
    """A stranger keeps entering wrong passwords for an admin who has to work."""

    def __init__(self, scene: Scene) -> None:
        self.scene = scene
        self.email = f"it-{uuid4().hex[:10]}@fairscans.com"

    def login(self, ip: str, password: str = PASSWORD) -> int:
        res = self.scene.client(ip).post("/api/v1/admin/auth/login", json={"email": self.email, "password": password})
        return res.status_code

    def account(self) -> dict[str, Any]:
        [row] = self.scene.sql("SELECT platform_admin_id, failed_login_count, locked_until > now() AS locked "
                               "FROM public.platform_admins WHERE email = %(e)s", e=self.email)
        return row

    def run(self) -> None:
        signup = {"first_name": "Asha", "last_name": "Verma", "email": self.email, "password": PASSWORD,
                  "phone_number": f"+999{uuid4().int % 10**11:011d}"}
        assert self.scene.client(OFFICE).post("/api/v1/admin/auth/signup", json=signup).status_code == 201
        assert self.login(OFFICE) == 200 and self.login(HOME) == 200  # the admin's own networks

        for _ in range(5):
            assert self.login(STRANGER, "guess") == 401
        assert self.account()["locked"]
        for ip in (STRANGER, STRANGER_2):  # even with the right password: the lock holds for unknown networks
            assert self.login(ip) == 401
        assert self.login(OFFICE) == 200 and self.login("2001:db8:25:25::77") == 200  # the owner keeps working
        assert self.account()["locked"]  # and the stranger gets no new guesses out of it
        assert self.login(STRANGER) == 401

        # the owner's network has an allowance of its own, not a free pass: 5 wrong passwords close it too
        for _ in range(5):
            assert self.login(OFFICE, "typo") == 401
        assert self.login(OFFICE) == 401
        assert self.login(HOME) == 200  # the other known network still works
        actions = self.scene.sql(
            "SELECT action, count(*) AS n FROM public.audit_logs WHERE actor_id = %(a)s GROUP BY 1",
            a=self.account()["platform_admin_id"])
        assert {r["action"]: r["n"] for r in actions} == {
            "admin.signup": 1, "admin.login": 5, "admin.login_failed": 4 + 5, "admin.locked": 1}

        # 40 logins sent together all read "allowance left" before any failure was saved: starting the
        # session counts again, so the right password among them is refused once 5 have failed
        service = self.scene.app.state.services.admin_auth
        find = service._admins.find_for_login
        service._admins.find_for_login = lambda **p: find(**p) | {"lock_exempt": True, "is_locked": False}
        assert self.login(OFFICE) == 401 and self.login(HOME) == 200
        del service._admins.find_for_login

        # a network not used for 30 days is a stranger again
        self.scene.sql("UPDATE public.user_sessions SET created_at = now() - interval '31 days' "
                       "WHERE platform_admin_id = %(a)s RETURNING 1 AS x", a=self.account()["platform_admin_id"])
        assert self.login(HOME) == 401

        # the lock ends as before, and a normal login clears the count
        self.scene.sql("UPDATE public.platform_admins SET locked_until = now() - interval '1 second' "
                       "WHERE email = %(e)s RETURNING 1 AS x", e=self.email)
        assert self.login(STRANGER_2) == 200
        assert self.account() | {"locked": None} == self.account() and self.account()["failed_login_count"] == 0

        # a disabled admin stays out from every network, a known one too
        self.scene.sql("UPDATE public.platform_admins SET status = 'DISABLED' WHERE email = %(e)s RETURNING 1 AS x",
                       e=self.email)
        assert self.login(STRANGER_2) == 403


class PrintRequestScenes:
    """An operator clicks Generate, the connection drops, and they click again."""

    def __init__(self, scene: Scene) -> None:
        self.scene = scene
        self.url = "/api/v1/admin/code-jobs"

    def run(self) -> None:
        seed = self.scene.seed()
        ops, viewer = self.scene.bearer(seed["ops_id"], "OPERATIONS"), self.scene.bearer(seed["viewer_id"], "VIEWER")
        client = self.scene.client(OFFICE)
        body = {"product_id": str(seed["product_id"]), "batch_id": str(seed["batch_id"]), "quantity": 3}
        key = {"Idempotency-Key": str(uuid4())}

        recalled = body | {"batch_id": str(seed["recalled_batch_id"])}
        assert client.post(self.url, json=recalled, headers=ops | key).status_code == 409  # wrong batch chosen first
        made = client.post(self.url, json=body, headers=ops | key)
        assert made.status_code == 201, made.text  # a refused request does not use up the key
        again = client.post(self.url, json=body, headers=ops | key)
        assert (again.status_code, again.json()["error"]["code"]) == (409, "CODE_JOB_ALREADY_CREATED")
        assert made.headers["x-job-reference"] in again.json()["error"]["message"]
        assert self.labels(seed) == 3
        same = client.post(self.url, json=body | {"serial_prefix": self.prefix(made)}, headers=ops | key)
        assert same.json()["error"]["code"] == "CODE_JOB_ALREADY_CREATED"  # the default prefix, typed out
        # the key kept by mistake while asking for other labels (100: checked before the QR work)
        for change in ({"quantity": 100}, {"quantity": 4}, {"batch_id": str(seed["recalled_batch_id"])},
                       {"product_id": str(uuid4())}, {"serial_prefix": "OTHER-"}):
            other = client.post(self.url, json=body | change, headers=ops | key)
            assert (other.status_code, other.json()["error"]["code"]) == (409, "IDEMPOTENCY_KEY_REUSED"), change
        assert self.labels(seed) == 3

        # without the response nobody knows the job id: the list finds it, and it can be revoked
        found = client.get(self.url, params={"batch_id": body["batch_id"], "requested_by": str(seed["ops_id"])},
                           headers=viewer)
        assert found.status_code == 200, found.text
        [job] = found.json()["items"]
        assert (job["job_id"], job["quantity"], job["status"]) == (made.headers["x-job-id"], 3, "COMPLETED")
        assert job == client.get(f"{self.url}/{job['job_id']}", headers=viewer).json()
        revoked = client.post(f"{self.url}/{job['job_id']}/revoke", json={"reason": "download lost"}, headers=ops)
        assert revoked.json()["codes_revoked"] == 3
        cancelled = client.post(self.url, json=body, headers=ops | key)  # the key stays with that job
        assert (cancelled.status_code, cancelled.json()["error"]["code"]) == (409, "CODE_JOB_CANCELLED")
        assert client.post(self.url, json=body, headers=ops | {"Idempotency-Key": str(uuid4())}).status_code == 201

        # every filter, and paging over jobs saved at the same moment
        brand = {"brand_id": str(seed["brand_id"])}
        assert len(client.get(self.url, params=brand, headers=viewer).json()["items"]) == 2
        assert len(client.get(self.url, params=brand | {"status": "CANCELLED"}, headers=viewer).json()["items"]) == 1
        for nobody in ("brand_id", "product_id", "batch_id", "requested_by"):
            assert client.get(self.url, params={nobody: str(uuid4())}, headers=viewer).json()["items"] == []
        page = client.get(self.url, params=brand | {"limit": 1}, headers=viewer).json()
        rest = client.get(self.url, params=brand | {"limit": 1, "cursor": page["next_cursor"]}, headers=viewer).json()
        assert len({page["items"][0]["job_id"], rest["items"][0]["job_id"]}) == 2 and rest["next_cursor"] is None

        # a removed product keeps its jobs listed: its labels are still on packs and may need revoking
        self.scene.sql("UPDATE public.products SET deleted_at = now() WHERE product_id = %(p)s RETURNING 1 AS x",
                       p=seed["product_id"])
        assert len(client.get(self.url, params=brand, headers=viewer).json()["items"]) == 2

        # a server still running the old code calls the function without the new argument
        [old] = self.scene.sql(
            "SELECT out_result FROM public.fn_create_code_job(p_admin_id => %(a)s, p_product_id => %(p)s, "
            "p_batch_id => %(b)s, p_serial_prefix => NULL, p_token_hashes => '{}', "
            "p_allowed_roles => '{OPERATIONS}', p_timezone => 'Asia/Kolkata')",
            a=seed["ops_id"], p=seed["product_id"], b=seed["batch_id"])
        assert old["out_result"] == "PRODUCT_NOT_FOUND"
        rights = self.scene.sql("SELECT r.rolname FROM pg_roles r, pg_proc p WHERE p.proname IN "
                                "('fn_create_code_job', 'fn_verify_scan') AND r.rolname IN ('anon', 'authenticated') "
                                "AND has_function_privilege(r.oid, p.oid, 'EXECUTE')")
        assert rights == []  # never callable through Supabase's public Data API

    def prefix(self, made: Any) -> str:
        [job] = self.scene.sql("SELECT serial_prefix FROM public.code_generation_jobs WHERE job_id = %(j)s",
                               j=made.headers["x-job-id"])
        return job["serial_prefix"]

    def labels(self, seed: dict[str, Any]) -> int:
        [row] = self.scene.sql("SELECT count(*) AS n FROM public.auth_codes WHERE product_id = %(p)s",
                               p=seed["product_id"])
        return row["n"]


class PdfScenes:
    """An operator opens labels to print, then saves a set for the roll printer; each QR really verifies."""

    def __init__(self, scene: Scene) -> None:
        self.scene = scene

    def run(self) -> None:
        seed = self.scene.seed()
        ops = self.scene.bearer(seed["ops_id"], "OPERATIONS")
        client, url = self.scene.client(OFFICE), "/api/v1/admin/code-jobs"
        body = {"product_id": str(seed["product_id"]), "batch_id": str(seed["batch_id"])}
        ends = []
        for path, quantity, layout, shown in (("view", 120, "A4", "inline"), ("download", 2, "ROLL", "attachment")):
            res = client.post(f"{url}/{path}", json=body | {"quantity": quantity, "layout": layout}, headers=ops)
            assert res.status_code == 201, res.text
            assert res.content.startswith(b"%PDF-") and res.headers["content-disposition"].startswith(f"{shown}; ")
            job = client.get(f"{url}/{res.headers['x-job-id']}", headers=ops).json()
            assert (job["quantity"], job["status"]) == (quantity, "COMPLETED")
            assert res.headers["x-job-reference"] == job["job_reference"]
            stored = self.scene.sql("SELECT count(*) AS n, min(code_serial) AS first, max(code_serial) AS last "
                                    "FROM public.auth_codes WHERE job_id = %(j)s", j=job["job_id"])
            assert stored == [{"n": quantity, "first": job["first_serial"], "last": job["last_serial"]}]
            ends.append((job["first_serial"], job["last_serial"]))
        assert ends[0][1] < ends[1][0]  # the second set continues the numbers of the first
        refused = client.post(f"{url}/view", json=body | {"batch_id": str(seed["recalled_batch_id"]), "quantity": 5},
                              headers=ops)
        assert (refused.status_code, refused.headers["content-type"]) == (409, "application/json")


class CopiedLabelScenes:
    """One genuine label is photocopied onto many packs, and somebody scans a copy in a loop."""

    def __init__(self, scene: Scene) -> None:
        self.scene = scene

    def scan(self, token: str) -> str:
        res = self.scene.client(STRANGER).post("/api/v1/scans/verify", json={"token": token})
        assert res.status_code == 200, res.text
        return res.json()["result"]

    def label(self, batch_id: Any, seed: dict[str, Any]) -> tuple[str, Any]:
        token = secrets.token_urlsafe(16)
        hasher = TokenHasher(self.scene.settings.token_pepper.get_secret_value())
        [row] = self.scene.sql(
            "INSERT INTO public.auth_codes (code_serial, token_hash, brand_id, product_id, batch_id) "
            "VALUES (%(s)s, %(t)s, %(br)s, %(p)s, %(b)s) RETURNING code_id",
            s=f"IT-{uuid4().hex[:20].upper()}", t=hasher.hash(token), br=seed["brand_id"], p=seed["product_id"], b=batch_id)
        return token, row["code_id"]

    def alerts(self, code_id: Any) -> list[dict[str, Any]]:
        return self.scene.sql("SELECT alert_id, alert_type, severity, title, scan_id, details FROM public.fraud_alerts "
                              "WHERE code_id = %(c)s ORDER BY created_at, alert_type, alert_id", c=code_id)

    def run(self) -> None:
        seed = self.scene.seed()
        token, code = self.label(seed["batch_id"], seed)
        assert self.scan(token) == "GENUINE_FIRST_SCAN" and self.alerts(code) == []
        assert self.scan(token) == "ALREADY_SCANNED"
        [alert] = self.alerts(code)
        assert (alert["severity"], alert["details"]["scan_count"], alert["details"]["scan_no"]) == ("MEDIUM", 1, 2)
        for _ in range(10):
            self.scan(token)
        [again] = self.alerts(code)  # still one line in the list
        assert (again["alert_id"], again["scan_id"], again["severity"]) == (alert["alert_id"], alert["scan_id"], "HIGH")
        assert (again["details"]["scan_count"], again["details"]["scan_no"]) == (11, 12)
        assert again["title"].endswith("scanned again (scan #12)")
        assert again["details"]["first_scanned_at"] == alert["details"]["first_scanned_at"]
        assert again["details"]["last_scan_id"] > alert["scan_id"]
        [scans] = self.scene.sql("SELECT count(*) AS n FROM public.scan_events WHERE code_id = %(c)s", c=code)
        assert scans["n"] == 12  # every scan is still logged

        # other labels have their own alert, and a closed or a day-old one is not reopened
        other, other_code = self.label(seed["batch_id"], seed)
        self.scan(other), self.scan(other)
        assert len(self.alerts(other_code)) == 1
        for change in ("status = 'RESOLVED'", "created_at = now() - interval '25 hours'"):
            before = len(self.alerts(code))
            self.scene.sql(f"UPDATE public.fraud_alerts SET {change} WHERE code_id = %(c)s RETURNING 1 AS x", c=code)
            self.scan(token), self.scan(token)
            assert len(self.alerts(code)) == before + 1, change

        # an alert saved before this change has no scan_count: it counts as one scan
        self.scene.sql("UPDATE public.fraud_alerts SET details = details - 'scan_count' WHERE code_id = %(c)s "
                       "RETURNING 1 AS x", c=other_code)
        self.scan(other)
        assert self.alerts(other_code)[0]["details"]["scan_count"] == 2

        # recalled batch: one recall alert and, from the second scan on, one duplicate alert
        token, code = self.label(seed["recalled_batch_id"], seed)
        results = [self.scan(token) for _ in range(5)]
        assert results == ["GENUINE_FIRST_SCAN"] + ["ALREADY_SCANNED"] * 4
        found = {a["alert_type"]: a for a in self.alerts(code)}
        assert len(self.alerts(code)) == 2 and set(found) == {"DUPLICATE_SCAN", "RECALLED_BATCH_SCAN"}
        recall = found["RECALLED_BATCH_SCAN"]["details"]
        assert (recall["scan_result"], recall["last_scan_result"]) == ("GENUINE_FIRST_SCAN", "ALREADY_SCANNED")
        assert (recall["scan_count"], found["DUPLICATE_SCAN"]["details"]["scan_count"]) == (5, 4)

        # a revoked label
        token, code = self.label(seed["batch_id"], seed)
        self.scene.sql("UPDATE public.auth_codes SET status = 'REVOKED' WHERE code_id = %(c)s RETURNING 1 AS x", c=code)
        assert {self.scan(token) for _ in range(4)} == {"REVOKED"}
        [revoked] = self.alerts(code)
        assert (revoked["alert_type"], revoked["severity"], revoked["details"]["scan_count"]) == (
            "REVOKED_CODE_SCAN", "HIGH", 4)


class ShelfLifeScenes:
    """Milk and bakery batches expire within days; spices in years; a typed year is easily wrong."""

    def __init__(self, scene: Scene) -> None:
        self.scene = scene

    def run(self) -> None:
        seed = self.scene.seed()
        ops, client = self.scene.bearer(seed["ops_id"], "OPERATIONS"), self.scene.client(OFFICE)
        url = f"/api/v1/admin/companies/{seed['brand_id']}/products/{seed['product_id']}/batches"
        today = datetime.now(ZoneInfo(self.scene.settings.expiry_timezone)).date()

        typo = client.post(url, headers=ops, json={"batch_number": "MILK-1", "expiry_date": str(today - timedelta(days=1))})
        assert typo.status_code == 422 and typo.json()["error"]["fields"][0]["field"] == "expiry_date"
        # the corrected form is accepted, and a batch that expires today can still be labelled today
        milk = client.post(url, headers=ops, json={"batch_number": "MILK-1", "manufacturing_date": str(today),
                                                   "expiry_date": str(today)})
        assert milk.status_code == 201, milk.text
        job = {"product_id": str(seed["product_id"]), "batch_id": milk.json()["batch_id"], "quantity": 1}
        assert client.post("/api/v1/admin/code-jobs", headers=ops, json=job).status_code == 201
        salt = client.post(url, headers=ops, json={"batch_number": "SALT-1"})  # no expiry at all
        assert salt.status_code == 201 and salt.json()["expiry_date"] is None


@pytest.mark.parametrize("scenes", [FakeLabelScenes, LockoutScenes, PrintRequestScenes, PdfScenes,
                                    CopiedLabelScenes, ShelfLifeScenes],
                         ids=lambda c: c.__name__)
def test_daily_situations(scenes: Any) -> None:
    # the in-memory login limit has its own tests; here it would only slow these scenes down
    settings = Settings(admin_login_limit_per_ip_per_minute=1000, scan_limit_per_device_per_minute=1000,  # type: ignore[call-arg]
                        scan_limit_per_ip_per_minute=1000)
    app = FairScanApplication(settings=settings).build()
    with TestClient(app):
        with RolledBack(app.state.db).run():  # type: ignore[attr-defined]
            scenes(Scene(app)).run()
