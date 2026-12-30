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
- 5 wrong passwords lock the account for 15 minutes. The lock does not apply to an IP network the admin
  logged in from in the last 30 days: that network has its own 5 wrong passwords per 15 minutes, so a stranger
  who keeps the account locked does not keep the admin out. From a new network (a new office, a phone
  hotspot) the admin has to wait until the lock ends. A session ends 12 hours after login. Using an old
  refresh token again revokes its session. Every one of these events is written to `audit_logs`.
- Logout ends the session, so it cannot be refreshed. An access token already handed out stays valid until
  it expires (15 minutes at most), so the page must delete both tokens.
- Needs the migrations `20261214090000_platform_admin_signup_fields.sql` and
  `20261214120000_platform_admin_unique_phone.sql` (in `supabase/migrations/`).

## The scan page: `GET /v/<token>`

The link in every QR is `<VERIFY_BASE_URL>/v/<token>`. This server answers that path itself with a small
mobile page (`app/web/verify.html`, mounted at the site root, not under `/api/v1`): it registers the
phone (`POST /devices/register`, a random id kept in `localStorage`), calls `POST /scans/verify` on the
same origin and shows the result, the product, the batch and the brand's support phone. 403, 422, 429
and 503 each have their own message; 429 and 503 show `Retry-After`. The token is read from the
address and never put in the HTML; the page sends no referrer and allows only its own script (CSP hash).

To scan labels with a phone, set `VERIFY_BASE_URL` to this server's address (on Render:
`https://fairscanbackend.onrender.com`) **before** generating them: a label keeps the address it was
printed with. Use the Render address for test labels only; real products need a domain kept for good.

## Verifying a scan: retries

The page sends an `Idempotency-Key` header with `POST /scans/verify`: a random value of 16 to 64
characters (a UUID is fine), made once per scan, kept in `sessionStorage` and sent again on every
retry or reload. A repeat within 24 hours then gets the original result, so a lost response does not
turn a genuine product into "already scanned". Needs `20261215090000_verify_scan_idempotency.sql`.

A code that matches no label works the same way: a retry gets the first answer again, is not logged and
does not raise the alert's count (needs `20261219130000_invalid_scan_retry.sql`). A new scan of the same fake label
has a new key and counts.

## Rate limits on the public endpoints

Two layers stop a script that sends fake QR codes or makes up device ids. Neither one blocks a device
for good, and a refused scan never touches the code, so a genuine label is not used up by it.

| Layer | Where | Default | Answer |
|---|---|---|---|
| Requests per IP network | memory of each worker, before any database work | 60 scans/min, 20 device registrations/min | 429 `RATE_LIMITED` + `Retry-After` |
| Requests per device | memory of each worker | 20 scans/min | 429 |
| Admin signup / login / refresh per IP network | memory of each worker, before any password work | 5 / 10 / 60 per min | 429 |
| Wrong codes per IP network | database, inside the one scan query; shared by every worker | 30 `INVALID_CODE` in 10 min | 429, logged as a `RATE_LIMITED` scan |
| Wrong codes per device | database, same query | 10 `INVALID_CODE` in 10 min | 429, logged |

- **Made-up device ids do not help:** the IP limits apply whatever device id is sent, and a device id
  the database does not know is treated as no device.
- **IP network:** the address for IPv4, its /64 for IPv6 (one phone or home gets a whole /64).
- **Shared IPs:** many mobile users in India share one carrier IP (CGNAT), so the IP limits are generous;
  the device limits are the tight ones.
- **Behind a CDN or load balancer set `TRUSTED_PROXIES`**, or every visitor seems to come from the proxy's
  IP and they all share one limit.
- A scan counts against its IP and its device together, and only when both allow it: one phone that
  is refused does not use up the allowance of others on the same Wi-Fi.
- `GET /health` has no limit but asks the database at most once every 3 seconds per worker; other calls get
  the last answer, so a flood of health checks takes no connections from scans.
- The memory layer counts per worker: with N workers a client can get up to N times its numbers. A flood
  far beyond these limits belongs to the CDN / WAF in front of the API.
- The wrong-code limit is approximate under a burst: scans that arrive at the same moment are counted
  from the same snapshot, so a few may get past it together. The memory limits above bound how many.
  Making it exact would add a lock and a round trip to every scan.
- Settings: `SCAN_LIMIT_PER_IP_PER_MINUTE`, `SCAN_LIMIT_PER_DEVICE_PER_MINUTE`,
  `DEVICE_REGISTER_LIMIT_PER_IP_PER_MINUTE`, `ADMIN_SIGNUP_LIMIT_PER_IP_PER_MINUTE`,
  `ADMIN_LOGIN_LIMIT_PER_IP_PER_MINUTE`, `ADMIN_REFRESH_LIMIT_PER_IP_PER_MINUTE`, `INVALID_SCAN_LIMIT_PER_IP`, `INVALID_SCAN_LIMIT_PER_DEVICE`,
  `INVALID_SCAN_WINDOW_SECONDS`, `RATE_LIMIT_MAX_KEYS`. Needs `20261218110000_scan_rate_limit_indexes.sql`.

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
- Optional filters: `status`, `alert_type`, `severity`; `limit` 1 to 100 (default 15).
- `next_cursor` in the answer: send it as `cursor` for the next page; it is `null` on the last page.

Repeat scans of a real label (`DUPLICATE_SCAN`, `REVOKED_CODE_SCAN`, `RECALLED_BATCH_SCAN`) add to one open
alert per label, type and day, with `scan_count`, `last_scan_id` and `last_scanned_at` in `details`, so one
copied label scanned in a loop cannot bury the other alerts.

`PATCH /api/v1/admin/alerts/{alert_id}` with `{"status": "ACKNOWLEDGED"}` handles an alert (the Suspicious
Reports ticket). Needs `20261224090000_alert_status_change.sql` (`fn_change_alert_status`).

- **Status:** `OPEN`, `ACKNOWLEDGED` or `RESOLVED`. Any of the three may follow any other, so a resolved
  alert can be reopened. `DISMISSED` stays readable on older alerts but is no longer set.
- **Who:** `SUPER_ADMIN`, `OPERATIONS`, `SUPPORT`; a `VIEWER` gets 403 `ROLE_NOT_ALLOWED`. The database checks
  the role and status again in the same statement, and the refusal comes before 404.
- **One call:** the alert is locked, its status set and an `alert.status_change` audit row written (old and
  new status, admin, IP address, request id); both are saved or neither. Two admins at once take turns.
  The status it already has: 200 with the alert, nothing written and no audit row.
- **Answer:** the alert as the list shows it, with the new `status` and `updated_at`.
- **Scans:** only an `OPEN` alert collects new scans, and the scan checks the status again under the same
  lock, so after a change away from `OPEN` the next suspicious scan opens a new alert.
- **Reopening an invalid-code alert:** its scans go to the open alert of the device (or IP address) changed
  most recently in the last hour, and any update changes `updated_at`. A reopened old alert would take the
  scans from the one collecting them and split the count, so this is 409 `OPEN_ALERT_EXISTS` while another
  open alert of the same source has had a scan in the last hour (its id is in the message). The source's
  advisory lock, the one its scans take, is held during the check, so a scan at the same moment cannot slip
  in. With nothing collecting, the reopened alert collects the next scans. Label alerts are grouped by
  `created_at`, which a status change never moves, so reopening them is never refused.
- **Status codes:** 200; 401 `INVALID_ACCESS_TOKEN`; 403 `ROLE_NOT_ALLOWED`; 404 `ALERT_NOT_FOUND`; 409
  `OPEN_ALERT_EXISTS`; 422 `VALIDATION_ERROR` (a status outside the three, an unknown field, a malformed
  `alert_id`); 503 with `Retry-After`.

Needs `20261218090000_invalid_code_alerts.sql` and `20261219150000_group_label_alerts.sql`.

## QR labels (code generation)

| Endpoint (under `/api/v1`) | Who | Answer |
|---|---|---|
| `POST /admin/code-jobs/view` | `SUPER_ADMIN`, `OPERATIONS` | 201, every label in one PDF, `Content-Disposition: inline` (opens in the viewer) |
| `POST /admin/code-jobs/download` | `SUPER_ADMIN`, `OPERATIONS` | 201, the same PDF, `Content-Disposition: attachment` (saved) |
| `POST /admin/code-jobs` | `SUPER_ADMIN`, `OPERATIONS` | 201, the print file: a PDF when `Accept` names `application/pdf`, else the ZIP |
| `GET /admin/code-jobs?brand_id=&product_id=&batch_id=&requested_by=&status=&limit=&cursor=` | any admin | jobs newest first, same shape as one job |
| `GET /admin/code-jobs/{job_id}` | any admin | the job: product, batch, quantity, serial range (no tokens) |
| `POST /admin/code-jobs/{job_id}/revoke` | `SUPER_ADMIN`, `OPERATIONS` | body `reason`; the job's unscanned labels become `REVOKED`, the job `CANCELLED` |

Body of the three POSTs: `product_id`, `batch_id`, `quantity` (1 to `CODE_JOB_MAX_QUANTITY`, default 1000),
optional `serial_prefix` (default `<brand_code>-<YYMM>-`), plus the print settings below. The ZIP takes
`qr_size_mm` and `include_png` only; `POST /admin/code-jobs` takes every print setting when it answers with a PDF.
Unknown fields are refused with 422 before any label is made. Every call makes a **new** set of labels, so to
save what `/view` shows, save that PDF.

### Print settings (paper, QR size, labels per page)

| Endpoint (under `/api/v1`) | Who | Answer |
|---|---|---|
| `GET /admin/code-jobs/sheets` | `SUPER_ADMIN`, `OPERATIONS` | the sticker sheet presets, each with the largest QR it takes |
| `POST /admin/code-jobs/layout` | `SUPER_ADMIN`, `OPERATIONS` | settings + `quantity`: per page, pages, the QR sizes the paper allows |
| `POST /admin/code-jobs/test-page` | `SUPER_ADMIN`, `OPERATIONS` | 200, a one-page PDF showing where each label prints; nothing on it scans |

These three make no labels and need no database (a few ms, never 503). The settings, shared by them and the PDF:

| Field | Layout | Rule |
|---|---|---|
| `layout` | all | `A4` (default: plain paper cut by hand), `SHEET` (pre-cut stickers, one label each), `ROLL` (label printer) |
| `qr_size_mm` | all | 20 to 60 in 0.5 steps, at most what the paper allows; default `LABEL_QR_SIZE_MM` |
| `sheet` or `custom_sheet` | `SHEET` | a preset (`A4_24_63x34`, `A4_24_70x37`, `A4_21_63x38`), or the sheet's own measures: `page` (`A4`/`LETTER`), `columns`, `rows`, `label_width_mm`, `label_height_mm`, `left_mm`, `top_mm`, `pitch_x_mm`, `pitch_y_mm` |
| `start_position` | `SHEET` | the first sticker to use (1 = top left), for a part-used sheet |
| `per_page`, `cut_lines` | `A4` | fewer labels per page than fit; lines in the 4 mm gaps to cut along |
| `roll_label` | `ROLL` | `width_mm`, `height_mm` of the roll's sticker; without it the page is the label itself |
| `offset_x_mm`, `offset_y_mm` | all | -5 to 5: moves everything right/down for one printer (on `ROLL` only with `roll_label`) |

- A field sent with a layout it does not apply to, a QR too big for the sticker, more per page than fit, a
  custom sheet whose stickers overlap or run off the page, and a first sticker outside the sheet are all 422
  `VALIDATION_ERROR` naming the field (`LabelLayoutPlanner`, `app/services/label_layout.py`), decided **before**
  any label exists. The planner measures the QR from a real label link, so its numbers match the printed file.
- Largest QR: 22.5 mm on the 24-sticker 63.5 x 33.9 mm sheet, 25 mm on 70 x 37 mm, 26 mm on 63.5 x 38.1 mm
  (1.5 mm free inside each sticker edge; 1 mm on a roll). Plain A4 holds 48 at 20 mm, 24 at 30 mm, 12 at 40 mm.
- The serial keeps its 1.8 mm size wherever there is room: on plain A4 and on a roll without `roll_label`, a
  serial wider than the QR widens each label (fewer per page), as before. Without `serial_prefix` that width
  depends on the brand code, so those two layouts read it first with the check-only call (one extra round trip
  under 100 labels) and the layout is final before codes exist. `/layout` takes `serial_prefix` for the same
  reason. Only on a real sticker, a serial too wide for it is printed smaller.
- `LABEL_QR_SIZE_MM` is at most 60, like a request's `qr_size_mm`, and is checked against every paper.
- On a sticker the QR and serial are centred, and there is no footer (the page edge may be stickers). Preset margins differ between brands: print the test page on plain
  paper, hold it against a sticker sheet, and use `custom_sheet` or an offset when they differ.
- If a print file cannot be made after its labels exist (never expected), the answer is 500
  `PRINT_FILE_FAILED` naming the job to revoke; the cause goes to the server log only.

- **What is in each QR:** only `<VERIFY_BASE_URL>/v/<token>`, a full https link. That is what makes the
  phone camera, Google Lens, scanner apps and 2D barcode scanners offer to open the verify page; 1D
  barcodes (Code 128, EAN) are only ever shown as text, so they are not used (HLD 6.3).
- **The token:** 128 random bits (22 characters). Only `HMAC-SHA256(TOKEN_PEPPER, token)` is stored, so the
  **print file is the only copy of the links**: keep it private, give it only to the printer, delete it after
  printing. A lost or leaked file cannot be downloaded again: call `revoke` on the job (its labels that were
  never scanned stop verifying; scanned ones keep their history), then generate a new job.
- **If the download is lost** (timeout, closed tab): the job exists. Find it with `GET /admin/code-jobs?batch_id=...`,
  revoke it and generate again. Send an `Idempotency-Key` header with the POST (16 to 64 characters, made once per
  print request, sent again on a retry) and a repeat answers 409 `CODE_JOB_ALREADY_CREATED` with the job's
  reference instead of making the labels twice. Needs `20261219131000_code_job_repeat_and_list.sql`, applied
  **before** this code is deployed. The same key with a request for other labels answers 409
  `IDEMPOTENCY_KEY_REUSED`, and the key of a job revoked since 409 `CODE_JOB_CANCELLED`: send a new key
  (needs `20261219151000_code_job_key_reuse.sql`).
- **Print rules (built into the files):** error correction level M or higher, 4-module quiet zone, QR at
  least 20 mm (the request's `qr_size_mm`, default `LABEL_QR_SIZE_MM`). The serial is printed under the QR for support.
- **The PDF** (`app/core/pdf.py`, no library needed): vector QRs, the serial under each, the job reference as its
  title. Print at 100%. Its font has Western European letters only, so a Hindi product name is replaced by
  the SKU in the page footer.
- **The ZIP:** `codes.csv` (serial + link, for the printer's variable-data software), `labels/*.svg` at the
  exact print size, optional `png/*.png`, `print_sheet.html` (all labels on A4: print at 100% or scan
  straight from the screen) and `job.json`.
- **Latency:** generation is synchronous. The QR encoding (about 5 ms per label) runs before the single
  database round trip (`fn_create_code_job`: checks, serial range, job, codes and audit row in one
  transaction), so no connection is held while it works; refused requests cost no QR work.
  1000 labels answer in about 5 to 8 seconds (at most 2000 per request); split bigger print runs into
  several jobs. The encoding uses the CPU of its worker process, so in production run uvicorn with
  `--workers 2` or more: while one worker makes a big job, the others serve consumer scans at full speed.
- The database re-checks the admin's current role, so a role taken away works at once, not 15 minutes later.
- Refused: a batch that is recalled, closed or past its expiry date, an inactive product or brand.
- Needs `20261218100000_create_code_job.sql`, `segno` (pure Python) and `VERIFY_BASE_URL` in `.env`.

**Dummy labels to try with a phone:** `supabase/seed/dummy_data.sql` adds a demo brand, product and batch.

```powershell
.venv\Scripts\python scripts\dummy_labels.py --admin-id <your platform_admin_id> --quantity 10
```

It seeds the demo catalog, generates the labels through the same service as the API and writes them to
`output/dummy_labels/` (git-ignored). Open `print_sheet.html` and scan the screen with a phone camera or
Google Lens; send a link's token to `POST /scans/verify` to see the genuine result.

## Companies (admin panel)

Read-only, for every signed-in admin role (VIEWER included). Needs `20261218120000_product_code_stats.sql` and `20261218130000_product_code_stats_slots.sql`.

| Endpoint | Returns |
|---|---|
| `GET /admin/companies?q=&status=&limit=&cursor=` | Companies in name order, each with product counts and label numbers |
| `GET /admin/companies/{brand_id}` | One company, same shape |
| `GET /admin/companies/{brand_id}/products?q=&status=&limit=&cursor=` | Its products in name order, with batch counts and label numbers |

- **Label numbers** (`labels`): `issued`, `unused` (not verified yet), `verified`, `expired`, `revoked`,
  `scanned` (at least once), `scanned_more_than_once` (possible copies), `total_scans`, `last_issued_at`,
  `last_scanned_at`.
- **Fast at any size:** triggers on `auth_codes` keep these numbers per product in `product_code_stats`
  (one counter update per statement: a 1000-label job or one scan), so a page reads a few counter rows
  instead of counting labels and scans. Each call is one database round trip.
- **Search** `q` matches part of the name or code (SKU for products); `%` and `_` are matched literally.
- **Paging:** 15 records per page unless `limit` (1 to 100) says otherwise, on every list of the admin API.
  Send `next_cursor` back as `cursor`; `null` means the last page. A broken cursor is 422
  `INVALID_CURSOR`. Unknown query parameters are refused (422), not ignored.
- **Safe JSON:** only the listed fields are sent (no hashes, files or admin ids); an `image_url` that is not
  an http(s) link is sent as `null`; responses carry `Cache-Control: no-store`.
- **Status codes:** 200; 401 `INVALID_ACCESS_TOKEN`; 404 `BRAND_NOT_FOUND`; 405 wrong method;
  422 `VALIDATION_ERROR` / `INVALID_CURSOR`; 503 `SERVICE_BUSY` / `SERVICE_UNAVAILABLE` with `Retry-After`;
  500 `INTERNAL_ERROR` (details only in the server log).

### Customer users

`GET /admin/companies/{brand_id}/users?q=&status=&role=&limit=&cursor=` (`SUPER_ADMIN`, `OPERATIONS`,
`SUPPORT`): the brand's customer portal users, newest first, so a new invite is on top of page 1. No extra
migration is needed.

- **Personal data:** names, emails and phones, so a `VIEWER` gets 403 `ROLE_NOT_ALLOWED`. The database checks
  the admin's role and status again in the same query: an admin demoted, disabled or removed since login is
  refused at once. The refusal comes before 404, so it tells nothing about which companies exist.

- **Fields:** `customer_user_id`, `brand_id`, `full_name`, `email`, `phone`, `designation`, `role`
  (`CUSTOMER_ADMIN`, `CUSTOMER_MANAGER`, `CUSTOMER_VIEWER`), `status` (`INVITED`, `ACTIVE`, `DISABLED`),
  `last_login_at`, `created_at`, `locked_until` (only while a login lock lasts). The password hash and
  login counters are never read. Removed users are left out.
- **Filters:** `q` (part of the name or email, `%` and `_` literal), `status`, `role`; empty means no filter.
- **Status codes:** 200 (an empty list when the brand has no users); 401; 403 `ROLE_NOT_ALLOWED`; 404 `BRAND_NOT_FOUND` (also a
  removed brand); 422 `VALIDATION_ERROR` / `INVALID_CURSOR`; 503 with `Retry-After`.

### Batches

Every QR label belongs to a batch, and the batch's expiry date is the labels' expiry. No extra migration is needed.

| Endpoint | Who | Does |
|---|---|---|
| `GET /admin/companies/{brand_id}/products/{product_id}/batches?status=&limit=&cursor=` | Every admin role | The product's batches, newest first; `status` is `ACTIVE`, `RECALLED` or `CLOSED` |
| `POST /admin/companies/{brand_id}/products/{product_id}/batches` | `SUPER_ADMIN`, `OPERATIONS` | Adds a batch (`ACTIVE`) and its audit row in one statement; 201 with the batch |

- **Body:** `batch_number` (required, at most 100 characters, once per product), `manufacturing_date` and
  `expiry_date` (`YYYY-MM-DD`, years 2000 to 2199, expiry not before manufacturing and not already passed), `manufacturing_location`
  (at most 300 characters). An empty optional field means not given; unknown fields are refused.
- **Status codes:** as above, plus 403 `ROLE_NOT_ALLOWED`, 404 `PRODUCT_NOT_FOUND` (also when the product
  belongs to another company) and 409 `BATCH_NUMBER_TAKEN` (a removed batch keeps its number). A product
  without batches is 200 with an empty list.

**Dummy companies** for the admin panel (7 made-up brands, 17 products, about 2,900 labels, scans,
copies and revoked labels, all through the real services):
`.venv\Scripts\python scripts\dummy_companies.py --admin-id <platform_admin_id>`. Safe to run again:
products that already have labels are skipped. The label tokens are never saved, so these labels cannot
be printed.

## Scan Activity (admin panel)

Every verification scan, linked to its label, product, batch, company and device.

| Endpoint | Who | Does |
|---|---|---|
| `GET /admin/scans` | Every admin role | Scans newest first (`scanned_at`, then `scan_id`), one page at a time |
| `GET /admin/scans/{scan_id}` | `SUPER_ADMIN`, `OPERATIONS`, `SUPPORT` | One scan with IP address, browser, GPS, device, the label's history and its newest 10 alerts |

- **Filters** (all optional, they combine; an empty value means no filter): `result`, `channel`, `brand_id`,
  `product_id`, `batch_id`, `code_serial` (one label's history; typed in small letters it still matches),
  `device_id` (every scan from one phone), `from_date` / `to_date` (`YYYY-MM-DD`, days in India time, both
  included), `limit` (1 to 100, default 15), `cursor`. A filter that matches nothing is 200 with an empty list.
- **Personal data:** the list carries only city and country. IP address, user agent and GPS are only in
  the detail, and the database checks the role again (a demoted or removed admin gets 403 at once).
  GPS accuracy that a client wrote into `metadata` is shown only for a scan with coordinates and only
  when it is a number from 0 to 100 km.
- A made-up code (`INVALID_CODE`) has `label`, `product`, `batch`, `brand` and `scan_number` null. Removed
  companies and products still show: a scan is history.
- **Status codes:** 200; 401 `INVALID_ACCESS_TOKEN`; 403 `ROLE_NOT_ALLOWED` (detail only); 404
  `SCAN_NOT_FOUND`; 422 `VALIDATION_ERROR` / `INVALID_CURSOR`; 503 `SERVICE_BUSY` / `SERVICE_UNAVAILABLE`
  with `Retry-After`.
- **Migration** `20261223090000_scan_activity_index.sql`: one index on `(scanned_at DESC, scan_id DESC)` so
  the unfiltered list and date ranges read a few index rows instead of sorting every scan. The API works
  without it, only slower as scans grow.

## Audit Log (admin panel)

`GET /admin/audit-logs` (`SUPER_ADMIN` only): who did what, and when, newest first (`created_at`, then
`audit_id`), 15 per page by default. `audit_logs` is append-only: each entry is written in the same statement
as the change it records, and a trigger refuses any update or delete.

- **Actions written today:** `admin.signup`, `admin.login`, `admin.login_failed`, `admin.locked`,
  `admin.logout`, `admin.refresh_token_reused`, `admin.role_change` (by `SYSTEM`), `alert.status_change`,
  `batch.create`, `code_job.create` (labels generated), `code_job.revoke` (labels cancelled).
- **Fields:** `audit_id`, `created_at`, `action`, `actor` (`type`, `id`, `name`, `email`; all null but
  `type` for `SYSTEM`), `brand` (null for actions outside a company, such as a login), `entity` (`type`, `id`:
  the record changed), `old_values` / `new_values` (the changed fields or the action's details),
  `ip_address`, `request_id` (the `X-Request-ID` of the request that did it). Removed admins, users and
  companies still show: the log is history.
- **Filters** (all optional, they combine; an empty value means no filter): `action` (exact, capitals are
  lowered), `actor_type`, `actor_id`, `brand_id`, `entity_type`, `entity_id`, `from_date` / `to_date`
  (`YYYY-MM-DD`, days in India time, both included), `limit` (1 to 100), `cursor`.
- **Personal data:** other admins' emails, IP addresses and failed logins, so every other role gets 403
  `ROLE_NOT_ALLOWED`, and the database checks the role and status again in the same query (a demoted,
  disabled or removed admin is refused at once).
- **Values that cannot be sent never break the page:** `old_values` / `new_values` come back null unless
  they are a JSON object of at most 16 KB, at most 20 levels deep, with no number too long to read. Only a
  bug could write such a value; the entry itself still shows.
- **Status codes:** 200 (an empty list when nothing matches); 401 `INVALID_ACCESS_TOKEN`; 403
  `ROLE_NOT_ALLOWED`; 422 `VALIDATION_ERROR` / `INVALID_CURSOR`; 503 `SERVICE_BUSY` / `SERVICE_UNAVAILABLE`
  with `Retry-After`.
- **Migration** `20261223120000_audit_log_index.sql` (applied): one index on `(created_at DESC, audit_id DESC)`,
  so every page reads only its own rows however long the log grows.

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
