# FairScanBackend

FairScan product-authenticity API (FastAPI + Supabase Postgres), on Python 3.13.

The code is **sync**: endpoints, services and repositories are plain `def`, and the database
driver is psycopg 3 with a connection pool. FastAPI runs each request on a worker thread.

## Layout

```
app/
  main.py          # creates the app: loads YAML queries, opens the DB pool, mounts routes
  core/            # settings (.env) and token hashing
  api/             # HTTP routes only            -> call services
  services/        # business rules              -> call database repositories
  database/        # pool + repositories, no SQL -> fetch SQL by name from queries/
  queries/         # *.yaml: every SQL statement
  schemas/         # Pydantic request / response models
supabase/migrations/  # schema migrations (never edit an applied one; add a new file)
tests/
```

The flow is always **api → services → database → queries (YAML)**. Tests enforce it:
`tests/test_architecture.py` fails if a layer imports the wrong package, if SQL text
appears in any Python file, if a query is used but missing from YAML (or defined
but never used), or if anything other than the startup hook is `async def`.

## Adding a query and an endpoint

1. **SQL**: add it to `app/queries/<area>.yaml` with `:name` parameters:
   ```yaml
   get_product:
     description: One product by id.
     sql: |
       SELECT product_id, product_name FROM public.products WHERE product_id = :product_id
   ```
2. **Repository** (`app/database/<area>_repository.py`): call it by name:
   `self._db.fetch_one("products.get_product", product_id=product_id)`.
   Use `fetch_one`, `fetch_all`, `fetch_value` or `execute`. Every parameter is required.
   The repository class extends `BaseRepository`, which gives it `self._db`.
3. **Service** (`app/services/<area>_service.py`): business rules; it receives its repositories in
   `__init__`. Build it once in `ServiceContainer` (`app/services/container.py`).
   Group several writes with `with db.transaction():`.
4. **Controller** (`app/api/<area>.py`): a class extending `BaseController` whose endpoints are
   plain `def` methods registered in `register_routes()`. Get the service with `Depends(provider.<area>)`
   (`app/api/deps.py`), then add the controller to `ApiRouter` in `app/api/__init__.py`.

### Code rules (enforced by tests)

- OOP only: every behaviour lives in a class and uses `self`. There are no module-level functions
  and no `@staticmethod` or `@classmethod`.
- Repositories, services and controllers are created once at startup and shared by all requests.
- No `async def` (only `lifespan` in `app/main.py`, which FastAPI requires). The driver is sync, so an
  async endpoint would block every other request while it waits on the database.

### Latency rules

- **One database round trip per request where possible.** Each trip costs a full network round trip
  (about 300 ms from India to the current Sydney database). `scans.verify_scan` does the device check,
  the verify and the page details in one statement.
- Look up related rows with `LATERAL ( ... OFFSET 0 )` on a key so the planner uses index lookups,
  and check new queries with `EXPLAIN`.
- Run the API in the **same region as the database**. For users in India, a Mumbai (ap-south-1)
  Supabase project plus an API in the same region removes most of the wait.
- The pool keeps warm connections (`DB_POOL_MIN_SIZE`), and a query that keeps running is prepared once
  per connection. `DB_POOL_MAX_SIZE` caps how many requests use the database at the same moment; the
  others wait up to `DB_ACQUIRE_TIMEOUT_SECONDS` for a free connection.
- Opening a connection to the current database takes about 1.7 s, so keep enough warm ones
  (`DB_POOL_MIN_SIZE`) for normal traffic; a burst above that waits while the pool opens more.

### Stuck connections

The pool destroys and replaces bad connections on its own (`app/database/connection.py`):
a connection unused for `DB_CHECK_IDLE_SECONDS` is tested before reuse, one that errors is
thrown away, TCP keepalives notice a dropped network in about 25 s, the server cancels
statements past `DB_STATEMENT_TIMEOUT_SECONDS` and sessions stuck in a transaction past
`DB_IDLE_IN_TRANSACTION_TIMEOUT_SECONDS`, and every connection is replaced after
`DB_POOL_MAX_LIFETIME_SECONDS`. The server-side limits are set by `session.configure_session`
when a connection opens, because Supabase's pooler drops limits passed at connect time.

## Admin signup, login and logout

| Endpoint (under `/api/v1`) | Body | Success |
|---|---|---|
| `POST /admin/auth/signup` | `first_name`, `last_name`, `phone_number`, `email`, `password` | 201, the account |
| `POST /admin/auth/login` | `email`, `password` | 200, `access_token` (JWT, 15 min) + `refresh_token` |
| `POST /admin/auth/refresh` | `refresh_token` | 200, a new pair; each refresh token works once |
| `POST /admin/auth/logout` | `refresh_token` | 204, no body; the session is ended, calling it again is fine |

- Only `@fairscans.com` emails (`ADMIN_EMAIL_DOMAIN`). Signup does **not** prove that the person owns
  the address, so new accounts get the lowest role (`VIEWER`); set `ADMIN_SIGNUP_ENABLED=false` to close it.
- One live account per email and per phone number; a duplicate gets 409 saying which one is in use.
- `tests/test_field_lengths.py` checks that no request field is longer than its database column.
- Passwords: 12 to 128 characters, stored as `bcrypt(HMAC-SHA256(PASSWORD_SECRET_KEY, password))`. This
  replaces the argon2id named in the HLD.
- 5 wrong passwords lock the account for 15 minutes. A session ends 12 hours after login. Using an old
  refresh token again revokes its session. Every one of these events is written to `audit_logs`.
- Logout ends the session, so it cannot be refreshed. An access token already handed out stays valid until
  it expires (15 minutes at most), so the page must delete both tokens.
- Needs the migrations `20261214090000_platform_admin_signup_fields.sql` and
  `20261214120000_platform_admin_unique_phone.sql` (in `supabase/migrations/`).

## Verifying a scan: retries

The page sends an `Idempotency-Key` header with `POST /scans/verify`: a random value of 16 to 64
characters (a UUID is fine), made once per scan, kept in `sessionStorage` and sent again on every
retry or reload. A repeat within 24 hours then gets the original result, so a lost response does not
turn a genuine product into "already scanned". Needs `20261215090000_verify_scan_idempotency.sql`.

## Invalid QR scans and the alert list

A scan whose token matches no label answers `INVALID_CODE` (HTTP 200). The device is **not** blocked:
the scan is logged and raises an `INVALID_CODE_SCAN` alert instead. Repeats from the same device (or the
same IP address when no `device_id` is sent) add to one open alert while it has seen a scan in the last
hour, so a script sending thousands of codes makes one alert with a count:

| Scans in the alert | Severity |
|---|---|
| 1 to 4 | `LOW` |
| 5 to 19 | `MEDIUM` |
| 20 or more | `HIGH` |

`details` holds `scan_count`, `device_id`, `ip_address`, `user_agent`, `first_scanned_at` and
`last_scanned_at`. Once the alert is acknowledged, resolved or dismissed, the next invalid scan opens a
new one. Blocking a device stays a manual decision (`consumer_devices.is_blocked`).

`GET /api/v1/admin/alerts` lists every alert type for the admin panel, newest first:

- Header `Authorization: Bearer <access_token>`; missing, expired or forged tokens get 401
  `INVALID_ACCESS_TOKEN`. Only the signature and expiry are checked (no database round trip), so
  a token stays valid until it expires even after logout.
- Optional filters: `status`, `alert_type`, `severity`; `limit` 1 to 100 (default 50).
- `next_cursor` in the answer: send it as `cursor` for the next page; it is `null` on the last page.

Needs `20261218090000_invalid_code_alerts.sql`.

## Deploying

- `CORS_ALLOWED_ORIGINS`: the addresses of the verify page, admin panel and customer portal. Without
  it browsers block those pages from calling the API.
- `TRUSTED_PROXIES`: the IPs or networks of the CDN / load balancer in front of the API. Without it
  every scan and audit row keeps the proxy's IP, and those rows cannot be corrected later.

## Errors

Every failure is `{"error": {"code": "...", "message": "..."}}` (`app/api/errors.py`). A 422 also lists
`fields`, without the rejected values. Services raise a `ServiceError` subclass with its status and code;
anything unexpected is logged and answered as a plain 500.

## Running

```
py install 3.13               # once, if Python 3.13 is not installed (py -0 lists them)
py -V:3.13 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
copy .env.example .env        # then fill in DATABASE_URL and the three secrets
.venv\Scripts\python -m uvicorn app.main:app --reload
```

API docs: http://127.0.0.1:8000/docs

## Tests

```
.venv\Scripts\python -m pytest                                  # unit, API and architecture tests
```

Against `DATABASE_URL`, everything rolled back (`2 passed` means they ran; `skipped` means the variable was not set):

```
$env:RUN_DB_TESTS='1'; .venv\Scripts\python -m pytest -m integration            # PowerShell
set "RUN_DB_TESTS=1" && .venv\Scripts\python -m pytest -m integration             # cmd
```

## Package versions

`requirements.txt` pins mature releases rather than the newest ones. On this Windows setup,
Smart App Control refuses compiled wheels that are too new to have a reputation yet
(`DLL load failed ... An Application Control policy has blocked this file`): psycopg-binary
3.2.13 and 3.3.x are blocked, 3.2.10 loads. Before upgrading a package with compiled code
(psycopg, pydantic-core, PyYAML), check that it still imports on Python 3.13.
