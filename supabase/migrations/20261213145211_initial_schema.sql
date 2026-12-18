-- FairScan Authenticity - PostgreSQL / Supabase schema
-- Generated from the data model spec (same source as FairScan_Data_Model.xlsx).
-- Target: Supabase Postgres 15+. Run in the SQL editor or as a migration.
-- Login is handled by the FastAPI auth module (password_hash, user_sessions, auth_tokens); Supabase Auth is not used.

-- gen_random_uuid() is built into Postgres 13+; token HMAC is computed in the backend.

-- FairScan's customers (one row per brand / company). Every label, product and scan belongs to one brand; customer_users log in to see only their brand.
CREATE TABLE public.brands (
    brand_id uuid DEFAULT gen_random_uuid() NOT NULL,
    brand_code varchar(50) NOT NULL,
    brand_name varchar(200) NOT NULL,
    support_email varchar(320),
    support_phone varchar(30),
    status varchar(30) DEFAULT 'ACTIVE' NOT NULL,
    created_at timestamptz DEFAULT now() NOT NULL,
    updated_at timestamptz DEFAULT now() NOT NULL,
    deleted_at timestamptz,
    CONSTRAINT pk_brands PRIMARY KEY (brand_id),
    CONSTRAINT uq_brands_brand_code UNIQUE (brand_code),
    CONSTRAINT ck_brands_status CHECK (status IN ('ACTIVE', 'INACTIVE', 'SUSPENDED'))
);
COMMENT ON COLUMN public.brands.brand_id IS 'Internal primary key.';
COMMENT ON COLUMN public.brands.brand_code IS 'Short unique code used in admin panel, serials and URLs.';
COMMENT ON COLUMN public.brands.brand_name IS 'Display name shown to consumers on the verify screen.';
COMMENT ON COLUMN public.brands.support_email IS 'Where consumers send complaints.';
COMMENT ON COLUMN public.brands.support_phone IS 'Customer care number, E.164 preferred.';
COMMENT ON COLUMN public.brands.status IS 'Lifecycle state of the brand.';
COMMENT ON COLUMN public.brands.created_at IS 'When the row was created (UTC).';
COMMENT ON COLUMN public.brands.updated_at IS 'Last change time; maintained by trigger trg_set_updated_at.';
COMMENT ON COLUMN public.brands.deleted_at IS 'Soft delete marker. NULL = live. Rows are never hard-deleted so scan history stays valid.';
COMMENT ON TABLE public.brands IS 'FairScan''s customers (one row per brand / company). Every label, product and scan belongs to one brand; customer_users log in to see only their brand.';

-- FairScan's own staff who use the admin panel. Not tied to any customer; they can see all customers.
CREATE TABLE public.platform_admins (
    platform_admin_id uuid DEFAULT gen_random_uuid() NOT NULL,
    full_name varchar(200) NOT NULL,
    email varchar(320) NOT NULL,
    role varchar(30) DEFAULT 'VIEWER' NOT NULL,
    status varchar(30) DEFAULT 'INVITED' NOT NULL,
    password_hash varchar(255),
    password_changed_at timestamptz,
    failed_login_count smallint DEFAULT 0 NOT NULL,
    locked_until timestamptz,
    last_login_at timestamptz,
    created_at timestamptz DEFAULT now() NOT NULL,
    updated_at timestamptz DEFAULT now() NOT NULL,
    deleted_at timestamptz,
    CONSTRAINT pk_platform_admins PRIMARY KEY (platform_admin_id),
    CONSTRAINT ck_platform_admins_role CHECK (role IN ('SUPER_ADMIN', 'OPERATIONS', 'SUPPORT', 'VIEWER')),
    CONSTRAINT ck_platform_admins_status CHECK (status IN ('INVITED', 'ACTIVE', 'DISABLED')),
    CONSTRAINT ck_platform_admins_failed_login_count_range CHECK (failed_login_count >= 0)
);
COMMENT ON COLUMN public.platform_admins.platform_admin_id IS 'Primary key.';
COMMENT ON COLUMN public.platform_admins.full_name IS 'Display name in the panel and audit logs.';
COMMENT ON COLUMN public.platform_admins.email IS 'Login email, stored lower-case. Unique among live (not deleted) users, ignoring case.';
COMMENT ON COLUMN public.platform_admins.role IS 'FairScan staff permission level.';
COMMENT ON COLUMN public.platform_admins.status IS 'INVITED until the invite link is used to set a password; DISABLED blocks login.';
COMMENT ON COLUMN public.platform_admins.password_hash IS 'Argon2id hash of the password (includes salt and parameters). NEVER the plain password. 255 fits argon2 / bcrypt / future formats. NULL = invited, password not set yet.';
COMMENT ON COLUMN public.platform_admins.password_changed_at IS 'Last password change; tokens issued before this are rejected.';
COMMENT ON COLUMN public.platform_admins.failed_login_count IS 'Consecutive wrong passwords. Reset to 0 on success.';
COMMENT ON COLUMN public.platform_admins.locked_until IS 'Login blocked until this time after too many failures (default 5 fails -> 15 min).';
COMMENT ON COLUMN public.platform_admins.last_login_at IS 'Last successful login.';
COMMENT ON COLUMN public.platform_admins.created_at IS 'When the row was created (UTC).';
COMMENT ON COLUMN public.platform_admins.updated_at IS 'Last change time; maintained by trigger trg_set_updated_at.';
COMMENT ON COLUMN public.platform_admins.deleted_at IS 'Soft delete marker. NULL = live. Rows are never hard-deleted so scan history stays valid.';
COMMENT ON TABLE public.platform_admins IS 'FairScan''s own staff who use the admin panel. Not tied to any customer; they can see all customers.';

-- People from a customer company who log in to the customer portal to track their own labels, scans, alerts and reports. Always tied to one brand.
CREATE TABLE public.customer_users (
    customer_user_id uuid DEFAULT gen_random_uuid() NOT NULL,
    brand_id uuid NOT NULL,
    full_name varchar(200) NOT NULL,
    email varchar(320) NOT NULL,
    phone varchar(30),
    designation varchar(100),
    role varchar(30) DEFAULT 'CUSTOMER_VIEWER' NOT NULL,
    status varchar(30) DEFAULT 'INVITED' NOT NULL,
    password_hash varchar(255),
    password_changed_at timestamptz,
    failed_login_count smallint DEFAULT 0 NOT NULL,
    locked_until timestamptz,
    last_login_at timestamptz,
    invited_by uuid,
    created_at timestamptz DEFAULT now() NOT NULL,
    updated_at timestamptz DEFAULT now() NOT NULL,
    deleted_at timestamptz,
    CONSTRAINT pk_customer_users PRIMARY KEY (customer_user_id),
    CONSTRAINT ck_customer_users_role CHECK (role IN ('CUSTOMER_ADMIN', 'CUSTOMER_MANAGER', 'CUSTOMER_VIEWER')),
    CONSTRAINT ck_customer_users_status CHECK (status IN ('INVITED', 'ACTIVE', 'DISABLED')),
    CONSTRAINT ck_customer_users_failed_login_count_range CHECK (failed_login_count >= 0)
);
COMMENT ON COLUMN public.customer_users.customer_user_id IS 'Primary key.';
COMMENT ON COLUMN public.customer_users.brand_id IS 'The customer this user belongs to. Every portal query is filtered by it.';
COMMENT ON COLUMN public.customer_users.full_name IS 'Display name in the portal and audit logs.';
COMMENT ON COLUMN public.customer_users.email IS 'Login email, stored lower-case. Unique among live (not deleted) users, ignoring case.';
COMMENT ON COLUMN public.customer_users.phone IS 'Contact number.';
COMMENT ON COLUMN public.customer_users.designation IS 'Job title, shown in the customer''s user list.';
COMMENT ON COLUMN public.customer_users.role IS 'What the user can do in the customer portal.';
COMMENT ON COLUMN public.customer_users.status IS 'INVITED until the invite link is used to set a password; DISABLED blocks login.';
COMMENT ON COLUMN public.customer_users.password_hash IS 'Argon2id hash of the password (includes salt and parameters). NEVER the plain password. 255 fits argon2 / bcrypt / future formats. NULL = invited, password not set yet.';
COMMENT ON COLUMN public.customer_users.password_changed_at IS 'Last password change; tokens issued before this are rejected.';
COMMENT ON COLUMN public.customer_users.failed_login_count IS 'Consecutive wrong passwords. Reset to 0 on success.';
COMMENT ON COLUMN public.customer_users.locked_until IS 'Login blocked until this time after too many failures (default 5 fails -> 15 min).';
COMMENT ON COLUMN public.customer_users.last_login_at IS 'Last successful login.';
COMMENT ON COLUMN public.customer_users.invited_by IS 'FairScan staff who created the first user of this customer (NULL when added by a CUSTOMER_ADMIN; see audit_logs).';
COMMENT ON COLUMN public.customer_users.created_at IS 'When the row was created (UTC).';
COMMENT ON COLUMN public.customer_users.updated_at IS 'Last change time; maintained by trigger trg_set_updated_at.';
COMMENT ON COLUMN public.customer_users.deleted_at IS 'Soft delete marker. NULL = live. Rows are never hard-deleted so scan history stays valid.';
COMMENT ON TABLE public.customer_users IS 'People from a customer company who log in to the customer portal to track their own labels, scans, alerts and reports. Always tied to one brand.';

-- Products (SKUs) of a brand. A code is always tied to one product.
CREATE TABLE public.products (
    product_id uuid DEFAULT gen_random_uuid() NOT NULL,
    brand_id uuid NOT NULL,
    sku varchar(100) NOT NULL,
    product_name varchar(300) NOT NULL,
    description text,
    category varchar(100),
    image_url text,
    attributes jsonb DEFAULT '{}'::jsonb NOT NULL,
    status varchar(30) DEFAULT 'ACTIVE' NOT NULL,
    created_at timestamptz DEFAULT now() NOT NULL,
    updated_at timestamptz DEFAULT now() NOT NULL,
    deleted_at timestamptz,
    CONSTRAINT pk_products PRIMARY KEY (product_id),
    CONSTRAINT uq_products_brand_sku UNIQUE (brand_id, sku),
    CONSTRAINT uq_products_product_brand UNIQUE (product_id, brand_id),
    CONSTRAINT ck_products_status CHECK (status IN ('ACTIVE', 'INACTIVE'))
);
COMMENT ON COLUMN public.products.product_id IS 'Internal primary key.';
COMMENT ON COLUMN public.products.brand_id IS 'Owning brand.';
COMMENT ON COLUMN public.products.sku IS 'Brand''s own product code. Unique within a brand.';
COMMENT ON COLUMN public.products.product_name IS 'Name shown on the verify screen.';
COMMENT ON COLUMN public.products.description IS 'Long description for the verify screen.';
COMMENT ON COLUMN public.products.category IS 'Top-level category for reports.';
COMMENT ON COLUMN public.products.image_url IS 'OPTIONAL product image (Supabase Storage or CDN). Filled only if the customer provides one; NULL is normal. The verify screen shows name, SKU, batch and dates when there is no image.';
COMMENT ON COLUMN public.products.attributes IS 'Free-form attributes (size, colour, ingredients) without schema changes.';
COMMENT ON COLUMN public.products.status IS 'ACTIVE products can receive new codes.';
COMMENT ON COLUMN public.products.created_at IS 'When the row was created (UTC).';
COMMENT ON COLUMN public.products.updated_at IS 'Last change time; maintained by trigger trg_set_updated_at.';
COMMENT ON COLUMN public.products.deleted_at IS 'Soft delete marker. NULL = live. Rows are never hard-deleted so scan history stays valid.';
COMMENT ON TABLE public.products IS 'Products (SKUs) of a brand. A code is always tied to one product.';

-- Manufacturing batches / lots of a product. Lets you recall or analyse a whole batch at once.
CREATE TABLE public.product_batches (
    batch_id uuid DEFAULT gen_random_uuid() NOT NULL,
    product_id uuid NOT NULL,
    batch_number varchar(100) NOT NULL,
    manufacturing_date date,
    expiry_date date,
    manufacturing_location varchar(300),
    status varchar(30) DEFAULT 'ACTIVE' NOT NULL,
    recall_reason text,
    created_at timestamptz DEFAULT now() NOT NULL,
    updated_at timestamptz DEFAULT now() NOT NULL,
    deleted_at timestamptz,
    CONSTRAINT pk_product_batches PRIMARY KEY (batch_id),
    CONSTRAINT uq_batches_product_batchno UNIQUE (product_id, batch_number),
    CONSTRAINT uq_batches_batch_product UNIQUE (batch_id, product_id),
    CONSTRAINT ck_product_batches_status CHECK (status IN ('ACTIVE', 'RECALLED', 'CLOSED')),
    CONSTRAINT ck_product_batches_dates CHECK (expiry_date IS NULL OR manufacturing_date IS NULL OR expiry_date >= manufacturing_date)
);
COMMENT ON COLUMN public.product_batches.batch_id IS 'Internal primary key.';
COMMENT ON COLUMN public.product_batches.product_id IS 'Product made in this batch.';
COMMENT ON COLUMN public.product_batches.batch_number IS 'Lot number printed on the pack. Unique per product.';
COMMENT ON COLUMN public.product_batches.manufacturing_date IS 'Date of manufacture.';
COMMENT ON COLUMN public.product_batches.expiry_date IS 'Product expiry date AND the expiry of every label in this batch. Labels expire at the end of this day (time zone from setting expiry.timezone, default Asia/Kolkata). NULL = product and labels never expire.';
COMMENT ON COLUMN public.product_batches.manufacturing_location IS 'Plant / city of manufacture.';
COMMENT ON COLUMN public.product_batches.status IS 'ACTIVE, RECALLED or CLOSED (no new labels). RECALLED: every scan of its labels returns the recall warning and raises a RECALLED_BATCH_SCAN alert (fn_verify_scan).';
COMMENT ON COLUMN public.product_batches.recall_reason IS 'Why the batch was recalled.';
COMMENT ON COLUMN public.product_batches.created_at IS 'When the row was created (UTC).';
COMMENT ON COLUMN public.product_batches.updated_at IS 'Last change time; maintained by trigger trg_set_updated_at.';
COMMENT ON COLUMN public.product_batches.deleted_at IS 'Soft delete marker. NULL = live. Rows are never hard-deleted so scan history stays valid.';
COMMENT ON TABLE public.product_batches IS 'Manufacturing batches / lots of a product. Lets you recall or analyse a whole batch at once.';

-- One row per bulk code-generation request from the admin panel. Tracks progress and the print export file.
CREATE TABLE public.code_generation_jobs (
    job_id uuid DEFAULT gen_random_uuid() NOT NULL,
    job_reference varchar(100) NOT NULL,
    brand_id uuid NOT NULL,
    product_id uuid NOT NULL,
    batch_id uuid NOT NULL,
    quantity integer NOT NULL,
    serial_prefix varchar(30) NOT NULL,
    serial_start_no bigint NOT NULL,
    code_format varchar(30) DEFAULT 'QR' NOT NULL,
    status varchar(30) DEFAULT 'QUEUED' NOT NULL,
    codes_generated integer DEFAULT 0 NOT NULL,
    export_file_path text,
    error_message text,
    requested_by uuid NOT NULL,
    completed_at timestamptz,
    created_at timestamptz DEFAULT now() NOT NULL,
    updated_at timestamptz DEFAULT now() NOT NULL,
    CONSTRAINT pk_code_generation_jobs PRIMARY KEY (job_id),
    CONSTRAINT uq_code_generation_jobs_job_reference UNIQUE (job_reference),
    CONSTRAINT ck_code_generation_jobs_quantity_range CHECK (quantity BETWEEN 1 AND 5000000),
    CONSTRAINT ck_code_generation_jobs_serial_start_no_range CHECK (serial_start_no >= 0),
    CONSTRAINT ck_code_generation_jobs_code_format CHECK (code_format IN ('QR')),
    CONSTRAINT ck_code_generation_jobs_status CHECK (status IN ('QUEUED', 'PROCESSING', 'COMPLETED', 'FAILED', 'CANCELLED')),
    CONSTRAINT ck_code_generation_jobs_codes_generated_range CHECK (codes_generated >= 0)
);
COMMENT ON COLUMN public.code_generation_jobs.job_id IS 'Internal primary key.';
COMMENT ON COLUMN public.code_generation_jobs.job_reference IS 'Human-readable job number shown in the panel.';
COMMENT ON COLUMN public.code_generation_jobs.brand_id IS 'Brand the codes are for.';
COMMENT ON COLUMN public.code_generation_jobs.product_id IS 'Product the codes are for.';
COMMENT ON COLUMN public.code_generation_jobs.batch_id IS 'Batch the labels belong to. Required: the batch''s expiry_date is the label''s expiry.';
COMMENT ON COLUMN public.code_generation_jobs.quantity IS 'Number of codes requested.';
COMMENT ON COLUMN public.code_generation_jobs.serial_prefix IS 'Prefix of code_serial values in this job.';
COMMENT ON COLUMN public.code_generation_jobs.serial_start_no IS 'First running number; serial = prefix + zero-padded number.';
COMMENT ON COLUMN public.code_generation_jobs.code_format IS 'Symbology to print. v1 allows only QR (the format every phone camera and scanner app opens as a link).';
COMMENT ON COLUMN public.code_generation_jobs.status IS 'Job progress state.';
COMMENT ON COLUMN public.code_generation_jobs.codes_generated IS 'Progress counter.';
COMMENT ON COLUMN public.code_generation_jobs.export_file_path IS 'Path of the encrypted CSV/ZIP in a private Supabase Storage bucket. Holds the raw tokens; delete after printing.';
COMMENT ON COLUMN public.code_generation_jobs.error_message IS 'Failure reason when status = FAILED.';
COMMENT ON COLUMN public.code_generation_jobs.requested_by IS 'FairScan staff who started the job (labels are generated by FairScan, not by customers).';
COMMENT ON COLUMN public.code_generation_jobs.completed_at IS 'Worker finish time.';
COMMENT ON COLUMN public.code_generation_jobs.created_at IS 'When the row was created (UTC).';
COMMENT ON COLUMN public.code_generation_jobs.updated_at IS 'Last change time; maintained by trigger trg_set_updated_at.';
COMMENT ON TABLE public.code_generation_jobs IS 'One row per bulk code-generation request from the admin panel. Tracks progress and the print export file.';

-- CORE TABLE. One row per printed barcode / QR. Holds the code's state; the first successful scan sets it to CONSUMED (expired for further use).
CREATE TABLE public.auth_codes (
    code_id uuid DEFAULT gen_random_uuid() NOT NULL,
    code_serial varchar(64) NOT NULL,
    token_hash varchar(64) NOT NULL,
    brand_id uuid NOT NULL,
    product_id uuid NOT NULL,
    batch_id uuid NOT NULL,
    job_id uuid,
    status varchar(30) DEFAULT 'ACTIVE' NOT NULL,
    consumed_at timestamptz,
    consumed_scan_id bigint,
    total_scan_count integer DEFAULT 0 NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamptz DEFAULT now() NOT NULL,
    updated_at timestamptz DEFAULT now() NOT NULL,
    CONSTRAINT pk_auth_codes PRIMARY KEY (code_id),
    CONSTRAINT uq_auth_codes_code_serial UNIQUE (code_serial),
    CONSTRAINT uq_auth_codes_token_hash UNIQUE (token_hash),
    CONSTRAINT ck_auth_codes_status CHECK (status IN ('ACTIVE', 'CONSUMED', 'EXPIRED', 'REVOKED')),
    CONSTRAINT ck_auth_codes_total_scan_count_range CHECK (total_scan_count >= 0)
);
COMMENT ON COLUMN public.auth_codes.code_id IS 'Internal primary key used in joins. Never printed.';
COMMENT ON COLUMN public.auth_codes.code_serial IS 'ADMIN-FACING KEY. The identifier the admin panel shows, searches and exports; printed in small text under the barcode so support can trace any pack.';
COMMENT ON COLUMN public.auth_codes.token_hash IS 'HMAC-SHA256 (hex) of the secret token inside the barcode. The raw token is never stored, so a database leak cannot be used to print valid codes.';
COMMENT ON COLUMN public.auth_codes.brand_id IS 'Owning brand.';
COMMENT ON COLUMN public.auth_codes.product_id IS 'Product this code is on.';
COMMENT ON COLUMN public.auth_codes.batch_id IS 'Batch the labels belong to. Required: the batch''s expiry_date is the label''s expiry.';
COMMENT ON COLUMN public.auth_codes.job_id IS 'Job that generated the code. NULL for codes imported from outside.';
COMMENT ON COLUMN public.auth_codes.status IS 'Lifecycle state. Inserted as ACTIVE (no activation step); ACTIVE -> CONSUMED happens on the first genuine scan.';
COMMENT ON COLUMN public.auth_codes.consumed_at IS 'Timestamp of the first genuine scan, i.e. when the code expired for use.';
COMMENT ON COLUMN public.auth_codes.consumed_scan_id IS 'WHO, WHEN and WHERE the code was consumed: join to scan_events for consumer, device, IP, GPS and city.';
COMMENT ON COLUMN public.auth_codes.total_scan_count IS 'All scans of this code, any result.';
COMMENT ON COLUMN public.auth_codes.metadata IS 'Extra data (printer line, carton id, imported reference).';
COMMENT ON COLUMN public.auth_codes.created_at IS 'When the row was created (UTC).';
COMMENT ON COLUMN public.auth_codes.updated_at IS 'Last change time; maintained by trigger trg_set_updated_at.';
COMMENT ON TABLE public.auth_codes IS 'CORE TABLE. One row per printed barcode / QR. Holds the code''s state; the first successful scan sets it to CONSUMED (expired for further use).';

-- End users who scan. Registered consumers log in with email or phone + password; guest rows are created from device data so anonymous scanners can still be tracked.
CREATE TABLE public.consumers (
    consumer_id uuid DEFAULT gen_random_uuid() NOT NULL,
    full_name varchar(200),
    email varchar(320),
    phone varchar(30),
    email_verified boolean DEFAULT false NOT NULL,
    phone_verified boolean DEFAULT false NOT NULL,
    password_hash varchar(255),
    password_changed_at timestamptz,
    failed_login_count smallint DEFAULT 0 NOT NULL,
    locked_until timestamptz,
    last_login_at timestamptz,
    location_consent boolean DEFAULT false NOT NULL,
    consent_updated_at timestamptz,
    status varchar(30) DEFAULT 'ACTIVE' NOT NULL,
    created_at timestamptz DEFAULT now() NOT NULL,
    updated_at timestamptz DEFAULT now() NOT NULL,
    deleted_at timestamptz,
    CONSTRAINT pk_consumers PRIMARY KEY (consumer_id),
    CONSTRAINT ck_consumers_failed_login_count_range CHECK (failed_login_count >= 0),
    CONSTRAINT ck_consumers_status CHECK (status IN ('ACTIVE', 'BLOCKED'))
);
COMMENT ON COLUMN public.consumers.consumer_id IS 'Internal primary key.';
COMMENT ON COLUMN public.consumers.full_name IS 'Name, if provided.';
COMMENT ON COLUMN public.consumers.email IS 'Email, if provided. Stored lower-case; login identifier.';
COMMENT ON COLUMN public.consumers.phone IS 'Mobile number, E.164. Login identifier (unique among live accounts).';
COMMENT ON COLUMN public.consumers.email_verified IS 'Email confirmed through an emailed link (auth_tokens purpose EMAIL_VERIFY).';
COMMENT ON COLUMN public.consumers.phone_verified IS 'Phone verified via OTP.';
COMMENT ON COLUMN public.consumers.password_hash IS 'Argon2id hash of the password (includes salt and parameters). NEVER the plain password. 255 fits argon2 / bcrypt / future formats. NULL = guest (no account yet).';
COMMENT ON COLUMN public.consumers.password_changed_at IS 'Last password change; tokens issued before this are rejected.';
COMMENT ON COLUMN public.consumers.failed_login_count IS 'Consecutive wrong passwords. Reset to 0 on success.';
COMMENT ON COLUMN public.consumers.locked_until IS 'Login blocked until this time after too many failures (default 5 fails -> 15 min).';
COMMENT ON COLUMN public.consumers.last_login_at IS 'Last successful login.';
COMMENT ON COLUMN public.consumers.location_consent IS 'Allowed GPS capture during scans.';
COMMENT ON COLUMN public.consumers.consent_updated_at IS 'When consents last changed (privacy law evidence).';
COMMENT ON COLUMN public.consumers.status IS 'BLOCKED users are still logged but get a generic response.';
COMMENT ON COLUMN public.consumers.created_at IS 'When the row was created (UTC).';
COMMENT ON COLUMN public.consumers.updated_at IS 'Last change time; maintained by trigger trg_set_updated_at.';
COMMENT ON COLUMN public.consumers.deleted_at IS 'Soft delete marker. NULL = live. Rows are never hard-deleted so scan history stays valid.';
COMMENT ON TABLE public.consumers IS 'End users who scan. Registered consumers log in with email or phone + password; guest rows are created from device data so anonymous scanners can still be tracked.';

-- Browsers / app installs used to scan, identified by a random device ID. Links scans from the same phone even when nobody signs in. Approximate on the web: clearing storage, private mode or another app's in-app browser gives the same phone a new device_id.
CREATE TABLE public.consumer_devices (
    device_id uuid DEFAULT gen_random_uuid() NOT NULL,
    consumer_id uuid,
    device_fingerprint varchar(128) NOT NULL,
    platform varchar(30) DEFAULT 'WEB' NOT NULL,
    device_model varchar(100),
    app_version varchar(30),
    is_blocked boolean DEFAULT false NOT NULL,
    last_seen_at timestamptz,
    created_at timestamptz DEFAULT now() NOT NULL,
    CONSTRAINT pk_consumer_devices PRIMARY KEY (device_id),
    CONSTRAINT uq_consumer_devices_device_fingerprint UNIQUE (device_fingerprint),
    CONSTRAINT ck_consumer_devices_platform CHECK (platform IN ('ANDROID', 'IOS', 'WEB', 'OTHER'))
);
COMMENT ON COLUMN public.consumer_devices.device_id IS 'Internal primary key.';
COMMENT ON COLUMN public.consumer_devices.consumer_id IS 'Last consumer seen on this device.';
COMMENT ON COLUMN public.consumer_devices.device_fingerprint IS 'Random device ID: created by the verify page on first visit and kept in a first-party cookie + local storage (web), or the app''s install ID. NOT a hardware ID (IMEI, MAC) and NOT browser fingerprinting. Changes if the user clears site data, uses private mode or scans from a different app''s in-app browser.';
COMMENT ON COLUMN public.consumer_devices.platform IS 'Client platform.';
COMMENT ON COLUMN public.consumer_devices.device_model IS 'Model from browser client hints (Android Chrome) or from the app. iPhones on the web report only ''iPhone''; NULL when the browser does not say.';
COMMENT ON COLUMN public.consumer_devices.app_version IS 'FairScan app version. NULL for web scans (no app).';
COMMENT ON COLUMN public.consumer_devices.is_blocked IS 'Block a device used for abuse.';
COMMENT ON COLUMN public.consumer_devices.last_seen_at IS 'Latest scan.';
COMMENT ON COLUMN public.consumer_devices.created_at IS 'When the row was created (UTC).';
COMMENT ON TABLE public.consumer_devices IS 'Browsers / app installs used to scan, identified by a random device ID. Links scans from the same phone even when nobody signs in. Approximate on the web: clearing storage, private mode or another app''s in-app browser gives the same phone a new device_id.';

-- IMMUTABLE LOG of every scan attempt: who, when, where, which code, what result. Never updated or deleted by the application.
CREATE TABLE public.scan_events (
    scan_id bigint GENERATED ALWAYS AS IDENTITY NOT NULL,
    scan_ref uuid DEFAULT gen_random_uuid() NOT NULL,
    code_id uuid,
    brand_id uuid,
    consumer_id uuid,
    device_id uuid,
    scan_result varchar(30) NOT NULL,
    scan_sequence_no integer,
    scanned_at timestamptz DEFAULT now() NOT NULL,
    scan_channel varchar(30) DEFAULT 'WEB' NOT NULL,
    submitted_token_hash varchar(64),
    ip_address inet,
    user_agent text,
    latitude numeric(9,6),
    longitude numeric(9,6),
    country_code varchar(2),
    city varchar(100),
    request_id varchar(64),
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    CONSTRAINT pk_scan_events PRIMARY KEY (scan_id),
    CONSTRAINT uq_scan_events_scan_ref UNIQUE (scan_ref),
    CONSTRAINT ck_scan_events_scan_result CHECK (scan_result IN ('GENUINE_FIRST_SCAN', 'ALREADY_SCANNED', 'INVALID_CODE', 'EXPIRED', 'REVOKED', 'RATE_LIMITED', 'ERROR')),
    CONSTRAINT ck_scan_events_scan_sequence_no_range CHECK (scan_sequence_no >= 1),
    CONSTRAINT ck_scan_events_scan_channel CHECK (scan_channel IN ('MOBILE_APP', 'WEB', 'WHATSAPP')),
    CONSTRAINT ck_scan_events_latitude_range CHECK (latitude BETWEEN -90 AND 90),
    CONSTRAINT ck_scan_events_longitude_range CHECK (longitude BETWEEN -180 AND 180),
    CONSTRAINT ck_scan_events_token_hash_invalid_only CHECK (code_id IS NULL OR submitted_token_hash IS NULL),
    CONSTRAINT ck_scan_events_gps_pair CHECK ((latitude IS NULL) = (longitude IS NULL))
);
COMMENT ON COLUMN public.scan_events.scan_id IS 'Sequential primary key (fast inserts, natural time order).';
COMMENT ON COLUMN public.scan_events.scan_ref IS 'Public, non-guessable reference returned to the client and used in reports.';
COMMENT ON COLUMN public.scan_events.code_id IS 'Scanned code. NULL when the token matched no code (INVALID_CODE).';
COMMENT ON COLUMN public.scan_events.brand_id IS 'Copied from the code for brand dashboards and RLS.';
COMMENT ON COLUMN public.scan_events.consumer_id IS 'WHO scanned (signed-in or guest consumer).';
COMMENT ON COLUMN public.scan_events.device_id IS 'Device that scanned.';
COMMENT ON COLUMN public.scan_events.scan_result IS 'Outcome returned to the user.';
COMMENT ON COLUMN public.scan_events.scan_sequence_no IS 'Nth scan of this code (1 = first).';
COMMENT ON COLUMN public.scan_events.scanned_at IS 'Server timestamp of the scan (trusted).';
COMMENT ON COLUMN public.scan_events.scan_channel IS 'How the scan arrived.';
COMMENT ON COLUMN public.scan_events.submitted_token_hash IS 'Hash of the submitted token, stored ONLY when no label matched (INVALID_CODE, also RATE_LIMITED / ERROR). NULL when code_id is set, because auth_codes.token_hash already holds it. Groups repeated fake attempts.';
COMMENT ON COLUMN public.scan_events.ip_address IS 'Client IP (X-Forwarded-For, trusted only from our own proxy). Mobile networks share one IP among many users (CGNAT), so IP limits are only a loose backstop.';
COMMENT ON COLUMN public.scan_events.user_agent IS 'Raw User-Agent header.';
COMMENT ON COLUMN public.scan_events.latitude IS 'GPS latitude, only if the buyer allows location (often NULL: denied, or not offered by in-app scanners). Accuracy in metres goes in metadata.gps_accuracy_m.';
COMMENT ON COLUMN public.scan_events.longitude IS 'GPS longitude. Set together with latitude (CHECK).';
COMMENT ON COLUMN public.scan_events.country_code IS 'Country from offline GeoIP on ip_address.';
COMMENT ON COLUMN public.scan_events.city IS 'City from offline GeoIP on ip_address. APPROXIMATE: mobile networks often resolve to a gateway city. Fine for maps and trends; never the only input of a geo-anomaly alert.';
COMMENT ON COLUMN public.scan_events.request_id IS 'Correlation id shared with API logs.';
COMMENT ON COLUMN public.scan_events.metadata IS 'Extras from the client, e.g. gps_accuracy_m, camera type, app build. Avoids schema changes.';
COMMENT ON TABLE public.scan_events IS 'IMMUTABLE LOG of every scan attempt: who, when, where, which code, what result. Never updated or deleted by the application.';

-- Every status change of a code (consume, expire, revoke) with who and why. Answers 'what happened to this code'.
CREATE TABLE public.code_status_history (
    history_id bigint GENERATED ALWAYS AS IDENTITY NOT NULL,
    code_id uuid NOT NULL,
    from_status varchar(30),
    to_status varchar(30) NOT NULL,
    change_source varchar(30) NOT NULL,
    changed_by_platform_admin_id uuid,
    changed_by_customer_user_id uuid,
    scan_id bigint,
    reason varchar(500),
    changed_at timestamptz DEFAULT now() NOT NULL,
    CONSTRAINT pk_code_status_history PRIMARY KEY (history_id),
    CONSTRAINT ck_code_status_history_from_status CHECK (from_status IN ('ACTIVE', 'CONSUMED', 'EXPIRED', 'REVOKED')),
    CONSTRAINT ck_code_status_history_to_status CHECK (to_status IN ('ACTIVE', 'CONSUMED', 'EXPIRED', 'REVOKED')),
    CONSTRAINT ck_code_status_history_change_source CHECK (change_source IN ('PLATFORM_ADMIN', 'CUSTOMER_USER', 'SYSTEM', 'SCAN')),
    CONSTRAINT ck_code_status_history_actor CHECK (CASE change_source WHEN 'SCAN' THEN scan_id IS NOT NULL AND num_nonnulls(changed_by_platform_admin_id, changed_by_customer_user_id) = 0 WHEN 'PLATFORM_ADMIN' THEN changed_by_platform_admin_id IS NOT NULL AND num_nonnulls(changed_by_customer_user_id, scan_id) = 0 WHEN 'CUSTOMER_USER' THEN changed_by_customer_user_id IS NOT NULL AND num_nonnulls(changed_by_platform_admin_id, scan_id) = 0 ELSE num_nonnulls(changed_by_platform_admin_id, changed_by_customer_user_id, scan_id) = 0 END)
);
COMMENT ON COLUMN public.code_status_history.history_id IS 'Primary key.';
COMMENT ON COLUMN public.code_status_history.code_id IS 'Code that changed.';
COMMENT ON COLUMN public.code_status_history.from_status IS 'Previous status (NULL when created).';
COMMENT ON COLUMN public.code_status_history.to_status IS 'New status.';
COMMENT ON COLUMN public.code_status_history.change_source IS 'What caused the change.';
COMMENT ON COLUMN public.code_status_history.changed_by_platform_admin_id IS 'FairScan staff, when change_source = PLATFORM_ADMIN.';
COMMENT ON COLUMN public.code_status_history.changed_by_customer_user_id IS 'Customer user, when change_source = CUSTOMER_USER (e.g. customer revoked a label).';
COMMENT ON COLUMN public.code_status_history.scan_id IS 'Scan, when change_source = SCAN.';
COMMENT ON COLUMN public.code_status_history.reason IS 'Free-text reason.';
COMMENT ON COLUMN public.code_status_history.changed_at IS 'When it changed.';
COMMENT ON TABLE public.code_status_history IS 'Every status change of a code (consume, expire, revoke) with who and why. Answers ''what happened to this code''.';

-- Reports raised by consumers after a suspicious result (e.g. ALREADY_SCANNED), with purchase details and photos.
CREATE TABLE public.counterfeit_reports (
    report_id uuid DEFAULT gen_random_uuid() NOT NULL,
    report_number varchar(30) NOT NULL,
    brand_id uuid,
    code_id uuid,
    scan_id bigint,
    consumer_id uuid,
    reporter_phone varchar(30),
    seller_name varchar(300),
    purchase_location varchar(500),
    purchase_date date,
    description text,
    evidence_files jsonb DEFAULT '[]'::jsonb NOT NULL,
    status varchar(30) DEFAULT 'NEW' NOT NULL,
    assigned_customer_user_id uuid,
    assigned_platform_admin_id uuid,
    resolution_notes text,
    created_at timestamptz DEFAULT now() NOT NULL,
    updated_at timestamptz DEFAULT now() NOT NULL,
    CONSTRAINT pk_counterfeit_reports PRIMARY KEY (report_id),
    CONSTRAINT uq_counterfeit_reports_report_number UNIQUE (report_number),
    CONSTRAINT ck_counterfeit_reports_status CHECK (status IN ('NEW', 'UNDER_REVIEW', 'CONFIRMED_FAKE', 'NOT_FAKE', 'CLOSED')),
    CONSTRAINT ck_counterfeit_reports_one_assignee CHECK (num_nonnulls(assigned_customer_user_id, assigned_platform_admin_id) <= 1)
);
COMMENT ON COLUMN public.counterfeit_reports.report_id IS 'Internal primary key.';
COMMENT ON COLUMN public.counterfeit_reports.report_number IS 'Ticket number shown to consumer and admin.';
COMMENT ON COLUMN public.counterfeit_reports.brand_id IS 'Brand concerned (from the code if known).';
COMMENT ON COLUMN public.counterfeit_reports.code_id IS 'Code reported (if it exists).';
COMMENT ON COLUMN public.counterfeit_reports.scan_id IS 'Scan that triggered the report.';
COMMENT ON COLUMN public.counterfeit_reports.consumer_id IS 'Reporter.';
COMMENT ON COLUMN public.counterfeit_reports.reporter_phone IS 'Phone given on the form.';
COMMENT ON COLUMN public.counterfeit_reports.seller_name IS 'Shop / website where bought.';
COMMENT ON COLUMN public.counterfeit_reports.purchase_location IS 'Address or URL of purchase.';
COMMENT ON COLUMN public.counterfeit_reports.purchase_date IS 'Date bought.';
COMMENT ON COLUMN public.counterfeit_reports.description IS 'What the consumer noticed.';
COMMENT ON COLUMN public.counterfeit_reports.evidence_files IS 'Storage paths of uploaded photos / bill.';
COMMENT ON COLUMN public.counterfeit_reports.status IS 'Investigation state.';
COMMENT ON COLUMN public.counterfeit_reports.assigned_customer_user_id IS 'Customer user handling the report (their own brand only).';
COMMENT ON COLUMN public.counterfeit_reports.assigned_platform_admin_id IS 'FairScan staff handling the report (needed when brand_id is NULL, e.g. invalid-code attacks).';
COMMENT ON COLUMN public.counterfeit_reports.resolution_notes IS 'Outcome notes.';
COMMENT ON COLUMN public.counterfeit_reports.created_at IS 'When the row was created (UTC).';
COMMENT ON COLUMN public.counterfeit_reports.updated_at IS 'Last change time; maintained by trigger trg_set_updated_at.';
COMMENT ON TABLE public.counterfeit_reports IS 'Reports raised by consumers after a suspicious result (e.g. ALREADY_SCANNED), with purchase details and photos.';

-- Alerts raised automatically by fraud rules (duplicate scans, geo anomalies, brute-force attempts) for admins to review.
CREATE TABLE public.fraud_alerts (
    alert_id uuid DEFAULT gen_random_uuid() NOT NULL,
    brand_id uuid,
    alert_type varchar(50) NOT NULL,
    severity varchar(30) DEFAULT 'MEDIUM' NOT NULL,
    code_id uuid,
    scan_id bigint,
    title varchar(300) NOT NULL,
    details jsonb DEFAULT '{}'::jsonb NOT NULL,
    status varchar(30) DEFAULT 'OPEN' NOT NULL,
    assigned_customer_user_id uuid,
    assigned_platform_admin_id uuid,
    resolution_notes text,
    created_at timestamptz DEFAULT now() NOT NULL,
    updated_at timestamptz DEFAULT now() NOT NULL,
    CONSTRAINT pk_fraud_alerts PRIMARY KEY (alert_id),
    CONSTRAINT ck_fraud_alerts_alert_type CHECK (alert_type IN ('DUPLICATE_SCAN', 'REVOKED_CODE_SCAN', 'GEO_ANOMALY', 'HIGH_VELOCITY', 'BRUTE_FORCE_INVALID', 'RECALLED_BATCH_SCAN')),
    CONSTRAINT ck_fraud_alerts_severity CHECK (severity IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')),
    CONSTRAINT ck_fraud_alerts_status CHECK (status IN ('OPEN', 'ACKNOWLEDGED', 'RESOLVED', 'DISMISSED')),
    CONSTRAINT ck_fraud_alerts_one_assignee CHECK (num_nonnulls(assigned_customer_user_id, assigned_platform_admin_id) <= 1)
);
COMMENT ON COLUMN public.fraud_alerts.alert_id IS 'Internal primary key.';
COMMENT ON COLUMN public.fraud_alerts.brand_id IS 'Brand concerned.';
COMMENT ON COLUMN public.fraud_alerts.alert_type IS 'Rule that fired.';
COMMENT ON COLUMN public.fraud_alerts.severity IS 'Priority.';
COMMENT ON COLUMN public.fraud_alerts.code_id IS 'Code involved.';
COMMENT ON COLUMN public.fraud_alerts.scan_id IS 'Scan that triggered it.';
COMMENT ON COLUMN public.fraud_alerts.title IS 'One-line summary for the alert list.';
COMMENT ON COLUMN public.fraud_alerts.details IS 'Rule inputs (distance, time gap, counts).';
COMMENT ON COLUMN public.fraud_alerts.status IS 'Handling state.';
COMMENT ON COLUMN public.fraud_alerts.assigned_customer_user_id IS 'Customer user handling the alert (their own brand only).';
COMMENT ON COLUMN public.fraud_alerts.assigned_platform_admin_id IS 'FairScan staff handling the alert (needed when brand_id is NULL, e.g. invalid-code attacks).';
COMMENT ON COLUMN public.fraud_alerts.resolution_notes IS 'Notes.';
COMMENT ON COLUMN public.fraud_alerts.created_at IS 'When the row was created (UTC).';
COMMENT ON COLUMN public.fraud_alerts.updated_at IS 'Last change time; maintained by trigger trg_set_updated_at.';
COMMENT ON TABLE public.fraud_alerts IS 'Alerts raised automatically by fraud rules (duplicate scans, geo anomalies, brute-force attempts) for admins to review.';

-- Append-only record of every admin / system action (create, update, revoke, export download, login).
CREATE TABLE public.audit_logs (
    audit_id bigint GENERATED ALWAYS AS IDENTITY NOT NULL,
    actor_type varchar(30) NOT NULL,
    actor_id uuid,
    brand_id uuid,
    action varchar(100) NOT NULL,
    entity_type varchar(50) NOT NULL,
    entity_id varchar(100),
    old_values jsonb,
    new_values jsonb,
    ip_address inet,
    request_id varchar(64),
    created_at timestamptz DEFAULT now() NOT NULL,
    CONSTRAINT pk_audit_logs PRIMARY KEY (audit_id),
    CONSTRAINT ck_audit_logs_actor_type CHECK (actor_type IN ('PLATFORM_ADMIN', 'CUSTOMER_USER', 'CONSUMER', 'SYSTEM'))
);
COMMENT ON COLUMN public.audit_logs.audit_id IS 'Primary key.';
COMMENT ON COLUMN public.audit_logs.actor_type IS 'Kind of actor.';
COMMENT ON COLUMN public.audit_logs.actor_id IS 'platform_admin_id / customer_user_id / consumer_id of the actor (no FK; table depends on actor_type).';
COMMENT ON COLUMN public.audit_logs.brand_id IS 'Brand context.';
COMMENT ON COLUMN public.audit_logs.action IS 'Dotted action name.';
COMMENT ON COLUMN public.audit_logs.entity_type IS 'Table / object affected.';
COMMENT ON COLUMN public.audit_logs.entity_id IS 'Key of the object (text to fit uuid, bigint or serial).';
COMMENT ON COLUMN public.audit_logs.old_values IS 'Changed fields before.';
COMMENT ON COLUMN public.audit_logs.new_values IS 'Changed fields after.';
COMMENT ON COLUMN public.audit_logs.ip_address IS 'Actor IP.';
COMMENT ON COLUMN public.audit_logs.request_id IS 'Correlation id.';
COMMENT ON COLUMN public.audit_logs.created_at IS 'When it happened.';
COMMENT ON TABLE public.audit_logs IS 'Append-only record of every admin / system action (create, update, revoke, export download, login).';

-- Key-value settings, global (brand_id NULL) or per brand: fraud thresholds, rate limits, whether login is required to verify, etc.
CREATE TABLE public.system_settings (
    setting_id uuid DEFAULT gen_random_uuid() NOT NULL,
    brand_id uuid,
    setting_key varchar(100) NOT NULL,
    setting_value jsonb NOT NULL,
    created_at timestamptz DEFAULT now() NOT NULL,
    updated_at timestamptz DEFAULT now() NOT NULL,
    CONSTRAINT pk_system_settings PRIMARY KEY (setting_id),
    CONSTRAINT uq_settings_brand_key UNIQUE NULLS NOT DISTINCT (brand_id, setting_key)
);
COMMENT ON COLUMN public.system_settings.setting_id IS 'Primary key.';
COMMENT ON COLUMN public.system_settings.brand_id IS 'NULL = platform default; otherwise brand override.';
COMMENT ON COLUMN public.system_settings.setting_key IS 'Setting name.';
COMMENT ON COLUMN public.system_settings.setting_value IS 'Value of any type.';
COMMENT ON COLUMN public.system_settings.created_at IS 'When the row was created (UTC).';
COMMENT ON COLUMN public.system_settings.updated_at IS 'Last change time; maintained by trigger trg_set_updated_at.';
COMMENT ON TABLE public.system_settings IS 'Key-value settings, global (brand_id NULL) or per brand: fraud thresholds, rate limits, whether login is required to verify, etc.';

-- One row per login session. Holds the hashed refresh token so a session can be listed, revoked (logout, password change) or expired. Exactly one of platform_admin_id / customer_user_id / consumer_id is set.
CREATE TABLE public.user_sessions (
    session_id uuid DEFAULT gen_random_uuid() NOT NULL,
    platform_admin_id uuid,
    customer_user_id uuid,
    consumer_id uuid,
    refresh_token_hash varchar(64) NOT NULL,
    ip_address inet,
    user_agent text,
    created_at timestamptz DEFAULT now() NOT NULL,
    last_used_at timestamptz,
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    CONSTRAINT pk_user_sessions PRIMARY KEY (session_id),
    CONSTRAINT uq_user_sessions_refresh_token_hash UNIQUE (refresh_token_hash),
    CONSTRAINT ck_user_sessions_one_owner CHECK (num_nonnulls(platform_admin_id, customer_user_id, consumer_id) = 1)
);
COMMENT ON COLUMN public.user_sessions.session_id IS 'Primary key; also the ''sid'' claim inside the access token.';
COMMENT ON COLUMN public.user_sessions.platform_admin_id IS 'Set for FairScan staff.';
COMMENT ON COLUMN public.user_sessions.customer_user_id IS 'Set for customer portal users.';
COMMENT ON COLUMN public.user_sessions.consumer_id IS 'Set for consumer sessions.';
COMMENT ON COLUMN public.user_sessions.refresh_token_hash IS 'SHA-256 of the refresh token. Rotated on every refresh; raw token only on the client.';
COMMENT ON COLUMN public.user_sessions.ip_address IS 'IP at login.';
COMMENT ON COLUMN public.user_sessions.user_agent IS 'Browser / app at login (for ''your devices'' screen).';
COMMENT ON COLUMN public.user_sessions.created_at IS 'Login time.';
COMMENT ON COLUMN public.user_sessions.last_used_at IS 'Last refresh.';
COMMENT ON COLUMN public.user_sessions.expires_at IS 'Hard expiry (staff and customer users 12 h, consumers 30 days).';
COMMENT ON COLUMN public.user_sessions.revoked_at IS 'Set on logout, password change, or admin disable.';
COMMENT ON TABLE public.user_sessions IS 'One row per login session. Holds the hashed refresh token so a session can be listed, revoked (logout, password change) or expired. Exactly one of platform_admin_id / customer_user_id / consumer_id is set.';

-- One-time tokens and codes: admin invites, password resets, email and phone verification. Only hashes are stored; each token works once and expires.
CREATE TABLE public.auth_tokens (
    token_id uuid DEFAULT gen_random_uuid() NOT NULL,
    platform_admin_id uuid,
    customer_user_id uuid,
    consumer_id uuid,
    purpose varchar(30) NOT NULL,
    token_hash varchar(64) NOT NULL,
    sent_to varchar(320),
    attempt_count smallint DEFAULT 0 NOT NULL,
    expires_at timestamptz NOT NULL,
    used_at timestamptz,
    created_at timestamptz DEFAULT now() NOT NULL,
    CONSTRAINT pk_auth_tokens PRIMARY KEY (token_id),
    CONSTRAINT uq_auth_tokens_token_hash UNIQUE (token_hash),
    CONSTRAINT ck_auth_tokens_purpose CHECK (purpose IN ('USER_INVITE', 'PASSWORD_RESET', 'EMAIL_VERIFY', 'PHONE_VERIFY')),
    CONSTRAINT ck_auth_tokens_attempt_count_range CHECK (attempt_count BETWEEN 0 AND 10),
    CONSTRAINT ck_auth_tokens_one_owner CHECK (num_nonnulls(platform_admin_id, customer_user_id, consumer_id) = 1)
);
COMMENT ON COLUMN public.auth_tokens.token_id IS 'Primary key.';
COMMENT ON COLUMN public.auth_tokens.platform_admin_id IS 'Set for FairScan staff.';
COMMENT ON COLUMN public.auth_tokens.customer_user_id IS 'Set for customer portal users.';
COMMENT ON COLUMN public.auth_tokens.consumer_id IS 'Set for consumer tokens.';
COMMENT ON COLUMN public.auth_tokens.purpose IS 'What the token is for.';
COMMENT ON COLUMN public.auth_tokens.token_hash IS 'SHA-256 of the link token or OTP code (codes hashed with the user id to avoid collisions).';
COMMENT ON COLUMN public.auth_tokens.sent_to IS 'Email or phone it was sent to.';
COMMENT ON COLUMN public.auth_tokens.attempt_count IS 'Wrong-code attempts; token is dead after 5.';
COMMENT ON COLUMN public.auth_tokens.expires_at IS 'Invite 72 h, reset link 30 min, OTP 10 min.';
COMMENT ON COLUMN public.auth_tokens.used_at IS 'When it was used. Used tokens are rejected.';
COMMENT ON COLUMN public.auth_tokens.created_at IS 'When it was issued.';
COMMENT ON TABLE public.auth_tokens IS 'One-time tokens and codes: admin invites, password resets, email and phone verification. Only hashes are stored; each token works once and expires.';

-- ===================== foreign keys (added after all tables so order does not matter)
ALTER TABLE public.customer_users ADD CONSTRAINT fk_customer_users_brand_id FOREIGN KEY (brand_id) REFERENCES public.brands (brand_id) ON DELETE RESTRICT;
ALTER TABLE public.customer_users ADD CONSTRAINT fk_customer_users_invited_by FOREIGN KEY (invited_by) REFERENCES public.platform_admins (platform_admin_id) ON DELETE RESTRICT;
ALTER TABLE public.products ADD CONSTRAINT fk_products_brand_id FOREIGN KEY (brand_id) REFERENCES public.brands (brand_id) ON DELETE RESTRICT;
ALTER TABLE public.product_batches ADD CONSTRAINT fk_product_batches_product_id FOREIGN KEY (product_id) REFERENCES public.products (product_id) ON DELETE RESTRICT;
ALTER TABLE public.code_generation_jobs ADD CONSTRAINT fk_code_generation_jobs_brand_id FOREIGN KEY (brand_id) REFERENCES public.brands (brand_id) ON DELETE RESTRICT;
ALTER TABLE public.code_generation_jobs ADD CONSTRAINT fk_code_generation_jobs_product_id FOREIGN KEY (product_id) REFERENCES public.products (product_id) ON DELETE RESTRICT;
ALTER TABLE public.code_generation_jobs ADD CONSTRAINT fk_code_generation_jobs_batch_id FOREIGN KEY (batch_id) REFERENCES public.product_batches (batch_id) ON DELETE RESTRICT;
ALTER TABLE public.code_generation_jobs ADD CONSTRAINT fk_code_generation_jobs_requested_by FOREIGN KEY (requested_by) REFERENCES public.platform_admins (platform_admin_id) ON DELETE RESTRICT;
ALTER TABLE public.auth_codes ADD CONSTRAINT fk_auth_codes_brand_id FOREIGN KEY (brand_id) REFERENCES public.brands (brand_id) ON DELETE RESTRICT;
ALTER TABLE public.auth_codes ADD CONSTRAINT fk_auth_codes_product_id FOREIGN KEY (product_id) REFERENCES public.products (product_id) ON DELETE RESTRICT;
ALTER TABLE public.auth_codes ADD CONSTRAINT fk_auth_codes_batch_id FOREIGN KEY (batch_id) REFERENCES public.product_batches (batch_id) ON DELETE RESTRICT;
ALTER TABLE public.auth_codes ADD CONSTRAINT fk_auth_codes_job_id FOREIGN KEY (job_id) REFERENCES public.code_generation_jobs (job_id) ON DELETE RESTRICT;
ALTER TABLE public.auth_codes ADD CONSTRAINT fk_auth_codes_consumed_scan_id FOREIGN KEY (consumed_scan_id) REFERENCES public.scan_events (scan_id) ON DELETE RESTRICT;
ALTER TABLE public.consumer_devices ADD CONSTRAINT fk_consumer_devices_consumer_id FOREIGN KEY (consumer_id) REFERENCES public.consumers (consumer_id) ON DELETE RESTRICT;
ALTER TABLE public.scan_events ADD CONSTRAINT fk_scan_events_code_id FOREIGN KEY (code_id) REFERENCES public.auth_codes (code_id) ON DELETE RESTRICT;
ALTER TABLE public.scan_events ADD CONSTRAINT fk_scan_events_brand_id FOREIGN KEY (brand_id) REFERENCES public.brands (brand_id) ON DELETE RESTRICT;
ALTER TABLE public.scan_events ADD CONSTRAINT fk_scan_events_consumer_id FOREIGN KEY (consumer_id) REFERENCES public.consumers (consumer_id) ON DELETE RESTRICT;
ALTER TABLE public.scan_events ADD CONSTRAINT fk_scan_events_device_id FOREIGN KEY (device_id) REFERENCES public.consumer_devices (device_id) ON DELETE RESTRICT;
ALTER TABLE public.code_status_history ADD CONSTRAINT fk_code_status_history_code_id FOREIGN KEY (code_id) REFERENCES public.auth_codes (code_id) ON DELETE RESTRICT;
ALTER TABLE public.code_status_history ADD CONSTRAINT fk_code_status_history_changed_by_platform_admin_id FOREIGN KEY (changed_by_platform_admin_id) REFERENCES public.platform_admins (platform_admin_id) ON DELETE RESTRICT;
ALTER TABLE public.code_status_history ADD CONSTRAINT fk_code_status_history_changed_by_customer_user_id FOREIGN KEY (changed_by_customer_user_id) REFERENCES public.customer_users (customer_user_id) ON DELETE RESTRICT;
ALTER TABLE public.code_status_history ADD CONSTRAINT fk_code_status_history_scan_id FOREIGN KEY (scan_id) REFERENCES public.scan_events (scan_id) ON DELETE RESTRICT;
ALTER TABLE public.counterfeit_reports ADD CONSTRAINT fk_counterfeit_reports_brand_id FOREIGN KEY (brand_id) REFERENCES public.brands (brand_id) ON DELETE RESTRICT;
ALTER TABLE public.counterfeit_reports ADD CONSTRAINT fk_counterfeit_reports_code_id FOREIGN KEY (code_id) REFERENCES public.auth_codes (code_id) ON DELETE RESTRICT;
ALTER TABLE public.counterfeit_reports ADD CONSTRAINT fk_counterfeit_reports_scan_id FOREIGN KEY (scan_id) REFERENCES public.scan_events (scan_id) ON DELETE RESTRICT;
ALTER TABLE public.counterfeit_reports ADD CONSTRAINT fk_counterfeit_reports_consumer_id FOREIGN KEY (consumer_id) REFERENCES public.consumers (consumer_id) ON DELETE RESTRICT;
ALTER TABLE public.counterfeit_reports ADD CONSTRAINT fk_counterfeit_reports_assigned_customer_user_id FOREIGN KEY (assigned_customer_user_id) REFERENCES public.customer_users (customer_user_id) ON DELETE RESTRICT;
ALTER TABLE public.counterfeit_reports ADD CONSTRAINT fk_counterfeit_reports_assigned_platform_admin_id FOREIGN KEY (assigned_platform_admin_id) REFERENCES public.platform_admins (platform_admin_id) ON DELETE RESTRICT;
ALTER TABLE public.fraud_alerts ADD CONSTRAINT fk_fraud_alerts_brand_id FOREIGN KEY (brand_id) REFERENCES public.brands (brand_id) ON DELETE RESTRICT;
ALTER TABLE public.fraud_alerts ADD CONSTRAINT fk_fraud_alerts_code_id FOREIGN KEY (code_id) REFERENCES public.auth_codes (code_id) ON DELETE RESTRICT;
ALTER TABLE public.fraud_alerts ADD CONSTRAINT fk_fraud_alerts_scan_id FOREIGN KEY (scan_id) REFERENCES public.scan_events (scan_id) ON DELETE RESTRICT;
ALTER TABLE public.fraud_alerts ADD CONSTRAINT fk_fraud_alerts_assigned_customer_user_id FOREIGN KEY (assigned_customer_user_id) REFERENCES public.customer_users (customer_user_id) ON DELETE RESTRICT;
ALTER TABLE public.fraud_alerts ADD CONSTRAINT fk_fraud_alerts_assigned_platform_admin_id FOREIGN KEY (assigned_platform_admin_id) REFERENCES public.platform_admins (platform_admin_id) ON DELETE RESTRICT;
ALTER TABLE public.audit_logs ADD CONSTRAINT fk_audit_logs_brand_id FOREIGN KEY (brand_id) REFERENCES public.brands (brand_id) ON DELETE RESTRICT;
ALTER TABLE public.system_settings ADD CONSTRAINT fk_system_settings_brand_id FOREIGN KEY (brand_id) REFERENCES public.brands (brand_id) ON DELETE RESTRICT;
ALTER TABLE public.user_sessions ADD CONSTRAINT fk_user_sessions_platform_admin_id FOREIGN KEY (platform_admin_id) REFERENCES public.platform_admins (platform_admin_id) ON DELETE RESTRICT;
ALTER TABLE public.user_sessions ADD CONSTRAINT fk_user_sessions_customer_user_id FOREIGN KEY (customer_user_id) REFERENCES public.customer_users (customer_user_id) ON DELETE RESTRICT;
ALTER TABLE public.user_sessions ADD CONSTRAINT fk_user_sessions_consumer_id FOREIGN KEY (consumer_id) REFERENCES public.consumers (consumer_id) ON DELETE RESTRICT;
ALTER TABLE public.auth_tokens ADD CONSTRAINT fk_auth_tokens_platform_admin_id FOREIGN KEY (platform_admin_id) REFERENCES public.platform_admins (platform_admin_id) ON DELETE RESTRICT;
ALTER TABLE public.auth_tokens ADD CONSTRAINT fk_auth_tokens_customer_user_id FOREIGN KEY (customer_user_id) REFERENCES public.customer_users (customer_user_id) ON DELETE RESTRICT;
ALTER TABLE public.auth_tokens ADD CONSTRAINT fk_auth_tokens_consumer_id FOREIGN KEY (consumer_id) REFERENCES public.consumers (consumer_id) ON DELETE RESTRICT;
-- composite consistency keys: a label / job's batch must be of its product, and the product of its brand
ALTER TABLE public.code_generation_jobs ADD CONSTRAINT fk_code_generation_jobs_batch_product FOREIGN KEY (batch_id, product_id) REFERENCES public.product_batches (batch_id, product_id) ON DELETE RESTRICT;
ALTER TABLE public.code_generation_jobs ADD CONSTRAINT fk_code_generation_jobs_product_brand FOREIGN KEY (product_id, brand_id) REFERENCES public.products (product_id, brand_id) ON DELETE RESTRICT;
ALTER TABLE public.auth_codes ADD CONSTRAINT fk_auth_codes_batch_product FOREIGN KEY (batch_id, product_id) REFERENCES public.product_batches (batch_id, product_id) ON DELETE RESTRICT;
ALTER TABLE public.auth_codes ADD CONSTRAINT fk_auth_codes_product_brand FOREIGN KEY (product_id, brand_id) REFERENCES public.products (product_id, brand_id) ON DELETE RESTRICT;

-- ===================== indexes
CREATE INDEX idx_brands_status ON public.brands (status);
CREATE UNIQUE INDEX uq_platform_admins_email_live ON public.platform_admins (lower(email)) WHERE deleted_at IS NULL;
CREATE UNIQUE INDEX uq_customer_users_email_live ON public.customer_users (lower(email)) WHERE deleted_at IS NULL;
CREATE INDEX idx_customer_users_brand ON public.customer_users (brand_id);
CREATE INDEX idx_products_brand ON public.products (brand_id);
CREATE INDEX idx_batches_product ON public.product_batches (product_id);
CREATE INDEX idx_batches_expiry ON public.product_batches (expiry_date);
CREATE INDEX idx_jobs_brand_created ON public.code_generation_jobs (brand_id, created_at DESC);
CREATE INDEX idx_jobs_status ON public.code_generation_jobs (status);
CREATE INDEX idx_codes_brand_status ON public.auth_codes (brand_id, status);
CREATE INDEX idx_codes_batch ON public.auth_codes (batch_id);
CREATE INDEX idx_codes_product ON public.auth_codes (product_id);
CREATE INDEX idx_codes_job ON public.auth_codes (job_id);
CREATE UNIQUE INDEX uq_consumers_email_live ON public.consumers (lower(email)) WHERE deleted_at IS NULL;
CREATE UNIQUE INDEX uq_consumers_phone_live ON public.consumers (phone) WHERE deleted_at IS NULL;
CREATE INDEX idx_devices_consumer ON public.consumer_devices (consumer_id);
CREATE INDEX idx_scans_code_time ON public.scan_events (code_id, scanned_at);
CREATE INDEX idx_scans_brand_time ON public.scan_events (brand_id, scanned_at DESC);
CREATE INDEX idx_scans_consumer_time ON public.scan_events (consumer_id, scanned_at DESC);
CREATE INDEX idx_scans_device_time ON public.scan_events (device_id, scanned_at DESC);
CREATE INDEX idx_scans_ip_time ON public.scan_events (ip_address, scanned_at DESC);
CREATE INDEX idx_scans_result_time ON public.scan_events (scan_result, scanned_at DESC);
CREATE INDEX brin_scans_scanned_at ON public.scan_events USING brin (scanned_at);
CREATE INDEX idx_code_history_code ON public.code_status_history (code_id, changed_at);
CREATE INDEX idx_reports_brand_status ON public.counterfeit_reports (brand_id, status);
CREATE INDEX idx_reports_code ON public.counterfeit_reports (code_id);
CREATE INDEX idx_alerts_brand_status ON public.fraud_alerts (brand_id, status, created_at DESC);
CREATE INDEX idx_alerts_code ON public.fraud_alerts (code_id);
CREATE INDEX idx_audit_brand_time ON public.audit_logs (brand_id, created_at DESC);
CREATE INDEX idx_audit_entity ON public.audit_logs (entity_type, entity_id);
CREATE INDEX idx_audit_actor ON public.audit_logs (actor_id, created_at DESC);
CREATE INDEX idx_sessions_consumer ON public.user_sessions (consumer_id);
CREATE INDEX idx_sessions_platform_admin ON public.user_sessions (platform_admin_id);
CREATE INDEX idx_sessions_customer_user ON public.user_sessions (customer_user_id);
CREATE INDEX idx_auth_tokens_consumer ON public.auth_tokens (consumer_id, purpose);
CREATE INDEX idx_auth_tokens_platform_admin ON public.auth_tokens (platform_admin_id);
CREATE INDEX idx_auth_tokens_customer_user ON public.auth_tokens (customer_user_id);

-- ===================== updated_at trigger
CREATE OR REPLACE FUNCTION public.trg_set_updated_at() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN NEW.updated_at := now(); RETURN NEW; END; $$;
CREATE TRIGGER trg_brands_updated_at BEFORE UPDATE ON public.brands FOR EACH ROW EXECUTE FUNCTION public.trg_set_updated_at();
CREATE TRIGGER trg_platform_admins_updated_at BEFORE UPDATE ON public.platform_admins FOR EACH ROW EXECUTE FUNCTION public.trg_set_updated_at();
CREATE TRIGGER trg_customer_users_updated_at BEFORE UPDATE ON public.customer_users FOR EACH ROW EXECUTE FUNCTION public.trg_set_updated_at();
CREATE TRIGGER trg_products_updated_at BEFORE UPDATE ON public.products FOR EACH ROW EXECUTE FUNCTION public.trg_set_updated_at();
CREATE TRIGGER trg_product_batches_updated_at BEFORE UPDATE ON public.product_batches FOR EACH ROW EXECUTE FUNCTION public.trg_set_updated_at();
CREATE TRIGGER trg_code_generation_jobs_updated_at BEFORE UPDATE ON public.code_generation_jobs FOR EACH ROW EXECUTE FUNCTION public.trg_set_updated_at();
CREATE TRIGGER trg_auth_codes_updated_at BEFORE UPDATE ON public.auth_codes FOR EACH ROW EXECUTE FUNCTION public.trg_set_updated_at();
CREATE TRIGGER trg_consumers_updated_at BEFORE UPDATE ON public.consumers FOR EACH ROW EXECUTE FUNCTION public.trg_set_updated_at();
CREATE TRIGGER trg_counterfeit_reports_updated_at BEFORE UPDATE ON public.counterfeit_reports FOR EACH ROW EXECUTE FUNCTION public.trg_set_updated_at();
CREATE TRIGGER trg_fraud_alerts_updated_at BEFORE UPDATE ON public.fraud_alerts FOR EACH ROW EXECUTE FUNCTION public.trg_set_updated_at();
CREATE TRIGGER trg_system_settings_updated_at BEFORE UPDATE ON public.system_settings FOR EACH ROW EXECUTE FUNCTION public.trg_set_updated_at();

-- ===================== immutability of logs
CREATE OR REPLACE FUNCTION public.trg_block_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION '% is append-only', TG_TABLE_NAME; END; $$;
CREATE TRIGGER trg_scan_events_no_update BEFORE UPDATE OR DELETE ON public.scan_events FOR EACH ROW EXECUTE FUNCTION public.trg_block_change();
CREATE TRIGGER trg_audit_logs_no_update BEFORE UPDATE OR DELETE ON public.audit_logs FOR EACH ROW EXECUTE FUNCTION public.trg_block_change();

-- ===================== Row Level Security: ON for every table. The FastAPI backend uses the
-- service-role key (bypasses RLS). Add read policies later only if the admin UI queries Supabase directly.
ALTER TABLE public.brands ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.platform_admins ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.customer_users ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.products ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.product_batches ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.code_generation_jobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.auth_codes ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.consumers ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.consumer_devices ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.scan_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.code_status_history ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.counterfeit_reports ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.fraud_alerts ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.audit_logs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.system_settings ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.user_sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.auth_tokens ENABLE ROW LEVEL SECURITY;

-- =====================================================================
-- fn_verify_scan: the ONE place where a code is checked and expired.
-- Row lock (FOR UPDATE) makes two simultaneous scans of the same code safe:
-- exactly one gets GENUINE_FIRST_SCAN, the other gets ALREADY_SCANNED.
-- Called by the backend with the service role (supabase.rpc / SQL).
-- =====================================================================
CREATE OR REPLACE FUNCTION public.fn_verify_scan(
    p_token_hash   varchar(64),
    p_consumer_id  uuid        DEFAULT NULL,
    p_device_id    uuid        DEFAULT NULL,
    p_scan_channel varchar(30) DEFAULT 'WEB',
    p_ip_address   inet        DEFAULT NULL,
    p_user_agent   text        DEFAULT NULL,
    p_latitude     numeric     DEFAULT NULL,
    p_longitude    numeric     DEFAULT NULL,
    p_country_code varchar(2)  DEFAULT NULL,
    p_city         varchar(100) DEFAULT NULL,
    p_request_id   varchar(64) DEFAULT NULL,
    p_metadata     jsonb       DEFAULT '{}'::jsonb,
    p_timezone     text        DEFAULT 'Asia/Kolkata'   -- setting expiry.timezone
)
RETURNS TABLE (
    out_scan_id          bigint,
    out_scan_ref         uuid,
    out_scan_result      varchar(30),
    out_code_id          uuid,
    out_code_serial      varchar(64),
    out_scan_sequence_no integer,
    out_first_scanned_at timestamptz,
    out_batch_status     varchar(30),
    out_recall_reason    text
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
    v_code     public.auth_codes%ROWTYPE;
    v_result   varchar(30);
    v_after    varchar(30);
    v_now      timestamptz := now();
    v_seq      integer;
    v_scan_id  bigint;
    v_scan_ref uuid;
    v_expiry   date;
    v_batch_status  varchar(30);
    v_recall_reason text;
BEGIN
    IF p_device_id IS NOT NULL THEN
        UPDATE public.consumer_devices SET last_seen_at = v_now WHERE device_id = p_device_id;
    END IF;

    SELECT * INTO v_code FROM public.auth_codes WHERE token_hash = p_token_hash FOR UPDATE;

    IF NOT FOUND THEN
        INSERT INTO public.scan_events (consumer_id, device_id, scan_result, scan_channel, submitted_token_hash,
                                        ip_address, user_agent, latitude, longitude, country_code, city,
                                        request_id, metadata, scanned_at)
        VALUES (p_consumer_id, p_device_id, 'INVALID_CODE', p_scan_channel, p_token_hash,
                p_ip_address, p_user_agent, p_latitude, p_longitude, p_country_code, p_city,
                p_request_id, p_metadata, v_now)
        RETURNING scan_id, scan_ref INTO v_scan_id, v_scan_ref;
        RETURN QUERY SELECT v_scan_id, v_scan_ref, 'INVALID_CODE'::varchar(30), NULL::uuid, NULL::varchar(64), NULL::integer, NULL::timestamptz,
                            NULL::varchar(30), NULL::text;
        RETURN;
    END IF;

    -- label expiry = product expiry: end of batch.expiry_date in p_timezone (NULL = never expires)
    -- batch status RECALLED: the result is decided as usual, plus a recall warning and alert
    SELECT expiry_date, status, recall_reason INTO v_expiry, v_batch_status, v_recall_reason
    FROM public.product_batches WHERE batch_id = v_code.batch_id;

    v_after := v_code.status;
    IF v_code.status = 'REVOKED' THEN
        v_result := 'REVOKED';
    ELSIF v_code.status = 'CONSUMED' THEN
        v_result := 'ALREADY_SCANNED';
    ELSIF v_code.status = 'EXPIRED' OR (v_expiry IS NOT NULL AND (v_now AT TIME ZONE p_timezone)::date > v_expiry) THEN
        v_result := 'EXPIRED';
        v_after  := 'EXPIRED';
    ELSE
        v_result := 'GENUINE_FIRST_SCAN';
        v_after  := 'CONSUMED';
    END IF;

    v_seq := v_code.total_scan_count + 1;

    -- submitted_token_hash stays NULL here: auth_codes.token_hash already holds it
    INSERT INTO public.scan_events (code_id, brand_id, consumer_id, device_id, scan_result, scan_sequence_no,
                                    scan_channel, ip_address, user_agent, latitude, longitude,
                                    country_code, city, request_id, metadata, scanned_at)
    VALUES (v_code.code_id, v_code.brand_id, p_consumer_id, p_device_id, v_result, v_seq,
            p_scan_channel, p_ip_address, p_user_agent, p_latitude, p_longitude,
            p_country_code, p_city, p_request_id, p_metadata, v_now)
    RETURNING scan_id, scan_ref INTO v_scan_id, v_scan_ref;

    UPDATE public.auth_codes SET
        status           = v_after,
        total_scan_count = v_seq,
        consumed_at      = CASE WHEN v_result = 'GENUINE_FIRST_SCAN' THEN v_now     ELSE consumed_at END,
        consumed_scan_id = CASE WHEN v_result = 'GENUINE_FIRST_SCAN' THEN v_scan_id ELSE consumed_scan_id END
    WHERE code_id = v_code.code_id;

    IF v_after IS DISTINCT FROM v_code.status THEN
        INSERT INTO public.code_status_history (code_id, from_status, to_status, change_source, scan_id, reason, changed_at)
        VALUES (v_code.code_id, v_code.status, v_after, 'SCAN', v_scan_id,
                CASE v_after WHEN 'CONSUMED' THEN 'First genuine scan' ELSE 'Product expiry date passed' END, v_now);
    END IF;

    IF v_result IN ('ALREADY_SCANNED', 'REVOKED') THEN
        INSERT INTO public.fraud_alerts (brand_id, alert_type, severity, code_id, scan_id, title, details)
        VALUES (v_code.brand_id,
                CASE v_result WHEN 'REVOKED' THEN 'REVOKED_CODE_SCAN' ELSE 'DUPLICATE_SCAN' END,
                CASE WHEN v_result = 'REVOKED' OR v_seq >= 4 THEN 'HIGH' ELSE 'MEDIUM' END,
                v_code.code_id, v_scan_id,
                'Code ' || v_code.code_serial || ' scanned again (scan #' || v_seq || ')',
                jsonb_build_object('first_scanned_at', v_code.consumed_at, 'scan_no', v_seq));
    END IF;

    -- recalled batch: warn on every scan (a REVOKED label already raised its own HIGH alert)
    IF v_batch_status = 'RECALLED' AND v_result <> 'REVOKED' THEN
        INSERT INTO public.fraud_alerts (brand_id, alert_type, severity, code_id, scan_id, title, details)
        VALUES (v_code.brand_id, 'RECALLED_BATCH_SCAN', 'HIGH', v_code.code_id, v_scan_id,
                'Recalled batch: code ' || v_code.code_serial || ' scanned',
                jsonb_build_object('batch_id', v_code.batch_id, 'scan_result', v_result, 'recall_reason', v_recall_reason));
    END IF;

    RETURN QUERY SELECT v_scan_id, v_scan_ref, v_result, v_code.code_id, v_code.code_serial, v_seq,
                        CASE WHEN v_result = 'GENUINE_FIRST_SCAN' THEN v_now ELSE v_code.consumed_at END,
                        v_batch_status, v_recall_reason;
END;
$$;

REVOKE ALL ON FUNCTION public.fn_verify_scan FROM PUBLIC, anon, authenticated;

