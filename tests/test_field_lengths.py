"""Nothing the API accepts may be longer than the database column it is saved in.

A new text field in any request fails here until it has a max_length and is listed in SAVED_IN
or NOT_SAVED, so it cannot reach Postgres and fail there as a server error.
"""

import os
import re
from pathlib import Path
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import FairScanApplication
from rollback import RolledBack
from test_admin_auth import SIGNUP, Harness

MIGRATIONS = Path(__file__).resolve().parents[1] / "supabase" / "migrations"

# request field -> the columns it is written to
SAVED_IN = {
    "AdminSignupRequest.first_name": ["platform_admins.first_name"],
    "AdminSignupRequest.last_name": ["platform_admins.last_name"],
    "AdminSignupRequest.phone_number": ["platform_admins.phone"],
    "AdminSignupRequest.email": ["platform_admins.email"],
    "DeviceRegisterRequest.device_fingerprint": ["consumer_devices.device_fingerprint"],
    "DeviceRegisterRequest.device_model": ["consumer_devices.device_model"],
    "DeviceRegisterRequest.app_version": ["consumer_devices.app_version"],
    "LabelPdfRequest.serial_prefix": ["code_generation_jobs.serial_prefix"],
    "CodeJobRequest.serial_prefix": ["code_generation_jobs.serial_prefix"],  # + 10 digits in auth_codes.code_serial
    "BatchCreateRequest.batch_number": ["product_batches.batch_number"],
    "BatchCreateRequest.manufacturing_location": ["product_batches.manufacturing_location"],
    "header.Idempotency-Key": ["code_generation_jobs.idempotency_key"],  # for a scan: inside jsonb metadata
    "CodeJobRevokeRequest.reason": ["code_status_history.reason"],  # also code_generation_jobs.error_message (text)
}
# only compared, or saved as a hash of fixed length, or inside a jsonb column
NOT_SAVED = {
    "AdminSignupRequest.password", "AdminLoginRequest.email", "AdminLoginRequest.password",
    "AdminRefreshRequest.refresh_token", "VerifyRequest.token",
    "query.cursor", "query.q",
    "query.code_serial",  # Scan Activity filter: compared with auth_codes.code_serial
    "query.action", "query.entity_type", "query.entity_id",  # Audit Log filters: compared with audit_logs
    "LayoutPreviewRequest.serial_prefix",  # only measured for the layout preview, never stored
}


class Columns:
    """Column lengths as the migrations define them."""

    _TABLE = re.compile(r"(?:CREATE TABLE|ALTER TABLE) public\.(\w+)(.*?);", re.DOTALL)
    _COLUMN = re.compile(r"^\s+(?:ADD COLUMN )?(\w+) varchar\((\d+)\)", re.MULTILINE)

    def lengths(self) -> dict[str, int]:
        found: dict[str, int] = {}
        for file in sorted(MIGRATIONS.glob("*.sql")):
            for table, body in self._TABLE.findall(file.read_text(encoding="utf-8")):
                found |= {f"{table}.{column}": int(size) for column, size in self._COLUMN.findall(body)}
        return found


class ApiFields:
    """Every free-text request field with its max_length, read from the API description."""

    def __init__(self) -> None:
        self._spec = FairScanApplication().build().openapi()

    def lengths(self) -> dict[str, int | None]:
        found: dict[str, int | None] = {}
        for path in self._spec["paths"].values():
            for operation in path.values():
                for parameter in operation.get("parameters", []):
                    self._add(found, f"{parameter['in']}.{parameter['name']}", parameter["schema"])
                body = operation.get("requestBody")
                if body:
                    self._add_model(found, body["content"]["application/json"]["schema"])
        return found

    def _add_model(self, found: dict[str, int | None], schema: dict[str, Any]) -> None:
        name = schema["$ref"].rsplit("/", 1)[1]
        for field, rules in self._spec["components"]["schemas"][name].get("properties", {}).items():
            self._add(found, f"{name}.{field}", rules)

    def _add(self, found: dict[str, int | None], name: str, rules: dict[str, Any]) -> None:
        for option in rules.get("anyOf", [rules]):
            if "$ref" in option:
                self._add_model(found, option)
            elif option.get("type") == "string" and "enum" not in option and option.get("format") not in {"uuid", "date"}:
                found[name] = option.get("maxLength")


def test_every_text_field_is_limited_and_fits_its_column() -> None:
    fields, columns = ApiFields().lengths(), Columns().lengths()
    assert set(fields) == set(SAVED_IN) | NOT_SAVED, "list every text field in SAVED_IN or NOT_SAVED"
    for field, limit in fields.items():
        assert limit is not None, f"{field} needs a max_length"
        for column in SAVED_IN.get(field, []):
            assert limit <= columns[column], f"{field} allows {limit} characters, {column} holds {columns[column]}"
    full_name = (fields["AdminSignupRequest.first_name"] or 0) + 1 + (fields["AdminSignupRequest.last_name"] or 0)
    assert full_name <= columns["platform_admins.full_name"]
    serial = (fields["CodeJobRequest.serial_prefix"] or 0) + 10  # CodeJobService.SERIAL_DIGITS
    assert serial <= columns["auth_codes.code_serial"]


def longest_signup() -> dict[str, str]:
    domain = "@fairscans.com"
    return {"first_name": "अ" * 99, "last_name": "b" * 99, "phone_number": "+999" + "1" * 12,
            "email": uuid4().hex.ljust(254 - len(domain), "x") + domain, "password": "p" * 128}


@pytest.mark.parametrize("field", list(SIGNUP))
def test_longest_signup_value_is_accepted_and_one_more_is_not(field: str) -> None:
    longest = longest_signup()
    assert Harness().post("signup", longest).status_code == 201
    first, rest = longest[field][0], longest[field][1:]
    res = Harness().post("signup", longest | {field: first + "1" + rest})
    assert res.status_code == 422 and [f["field"] for f in res.json()["error"]["fields"]] == [field]


@pytest.mark.integration
@pytest.mark.skipif(os.environ.get("RUN_DB_TESTS") != "1", reason="set RUN_DB_TESTS=1 to run against DATABASE_URL")
def test_live_database_has_these_lengths_and_stores_the_longest_values() -> None:
    dsn = Settings().database_url.get_secret_value()  # type: ignore[call-arg]
    with psycopg.connect(dsn, connect_timeout=10, autocommit=True) as conn:
        live = {f"{table}.{column}": size for table, column, size in conn.execute(
            "SELECT table_name, column_name, character_maximum_length FROM information_schema.columns "
            "WHERE table_schema = 'public' AND data_type = 'character varying'")}
    assert Columns().lengths() == live

    with TestClient(FairScanApplication().build()) as client:
        with RolledBack(client.app.state.db).run():  # type: ignore[attr-defined]
            res = client.post("/api/v1/admin/auth/signup", json=longest_signup(), headers={"X-Request-ID": "r" * 500})
            assert res.status_code == 201, res.text
            device = {"device_fingerprint": uuid4().hex.ljust(128, "x"), "device_model": "म" * 100, "app_version": "9" * 30}
            res = client.post("/api/v1/devices/register", json=device)
            assert res.status_code == 200, res.text
