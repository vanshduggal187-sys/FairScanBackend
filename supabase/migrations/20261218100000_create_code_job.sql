-- fn_create_code_job: one label-generation request in a single round trip.
--
-- The API makes the random tokens and sends only their HMAC hashes (p_token_hashes); the raw
-- tokens never reach the database. In one transaction this function
--   1. checks that the admin is still ACTIVE and has a role in p_allowed_roles (the access
--      token may be up to 15 minutes old, so its role is checked again here),
--   2. checks that the product, its batch and its brand are live and ACTIVE,
--   3. takes the next free serial numbers for the prefix (an advisory lock per prefix makes two
--      jobs with the same prefix wait for each other instead of colliding; serials that already
--      exist, e.g. codes imported without a job, are skipped),
--   4. writes the job (COMPLETED at once: generation is synchronous), one auth_codes row per
--      hash, in the order given, and the audit_logs row.
-- Serial = prefix + the running number padded to 10 digits, e.g. ACME-2612-0000000001.
-- The first column says what happened: CREATED, or why nothing was written.
-- Check only: with an empty p_token_hashes it runs steps 1 and 2 and answers READY, writing nothing.
-- The API uses that before encoding a big job, so a wrong id does not cost seconds of QR work.

-- the next serial number of a prefix is found from its earlier jobs
CREATE INDEX idx_jobs_serial_prefix ON public.code_generation_jobs (serial_prefix);

CREATE FUNCTION public.fn_create_code_job(
    p_admin_id      uuid,
    p_product_id    uuid,
    p_batch_id      uuid,
    p_serial_prefix varchar(30),      -- NULL: <brand_code>-<YYMM>-
    p_token_hashes  varchar(64)[],
    p_allowed_roles varchar(30)[],
    p_timezone      text,             -- setting expiry.timezone: the YYMM of the default prefix
    p_ip_address    inet        DEFAULT NULL,
    p_request_id    varchar(64) DEFAULT NULL
)
RETURNS TABLE (
    out_result          varchar(30),
    out_job_id          uuid,
    out_job_reference   varchar(100),
    out_serial_prefix   varchar(30),
    out_serial_start_no bigint,
    out_quantity        integer,
    out_created_at      timestamptz,
    out_brand_code      varchar(50),
    out_brand_name      varchar(200),
    out_sku             varchar(100),
    out_product_name    varchar(300),
    out_batch_number    varchar(100),
    out_expiry_date     date
)
LANGUAGE plpgsql
SET search_path = public
AS $$
DECLARE
    c_max_serial CONSTANT bigint := 9999999999;  -- 10 digits
    v_now      timestamptz := now();
    v_quantity integer := coalesce(cardinality(p_token_hashes), 0);
    v_job_id   uuid := gen_random_uuid();
    v_admin    record;
    v_product  record;
    v_batch    record;
    v_brand    record;
    v_prefix   varchar(30);
    v_start    bigint;
    v_ref      varchar(100);
    v_constraint text;
    v_taken    bigint;
BEGIN
    SELECT role, status INTO v_admin
    FROM platform_admins WHERE platform_admin_id = p_admin_id AND deleted_at IS NULL;
    IF NOT FOUND OR v_admin.status <> 'ACTIVE' OR NOT (v_admin.role = ANY (p_allowed_roles)) THEN
        RETURN QUERY SELECT 'NOT_ALLOWED'::varchar(30), NULL::uuid, NULL::varchar(100), NULL::varchar(30), NULL::bigint,
                            v_quantity, NULL::timestamptz, NULL::varchar(50), NULL::varchar(200), NULL::varchar(100),
                            NULL::varchar(300), NULL::varchar(100), NULL::date;
        RETURN;
    END IF;

    SELECT brand_id, sku, product_name, status INTO v_product
    FROM products WHERE product_id = p_product_id AND deleted_at IS NULL;
    SELECT batch_number, expiry_date, status INTO v_batch
    FROM product_batches WHERE batch_id = p_batch_id AND product_id = p_product_id AND deleted_at IS NULL;
    SELECT brand_code, brand_name, status INTO v_brand
    FROM brands WHERE brand_id = v_product.brand_id AND deleted_at IS NULL;

    RETURN QUERY SELECT r.result, NULL::uuid, NULL::varchar(100), NULL::varchar(30), NULL::bigint,
                        v_quantity, NULL::timestamptz, NULL::varchar(50), NULL::varchar(200), NULL::varchar(100),
                        NULL::varchar(300), NULL::varchar(100), NULL::date
    FROM (SELECT CASE
                     WHEN v_product.brand_id IS NULL      THEN 'PRODUCT_NOT_FOUND'
                     WHEN v_product.status <> 'ACTIVE'    THEN 'PRODUCT_NOT_ACTIVE'
                     WHEN v_batch.batch_number IS NULL    THEN 'BATCH_NOT_FOUND'
                     WHEN v_batch.status <> 'ACTIVE'      THEN 'BATCH_NOT_ACTIVE'
                     -- labels of an expired batch would scan as EXPIRED from the first scan (fn_verify_scan)
                     WHEN v_batch.expiry_date IS NOT NULL
                      AND (v_now AT TIME ZONE p_timezone)::date > v_batch.expiry_date THEN 'BATCH_EXPIRED'
                     WHEN v_brand.brand_code IS NULL
                       OR v_brand.status <> 'ACTIVE'      THEN 'BRAND_NOT_ACTIVE'
                 END::varchar(30) AS result) r
    WHERE r.result IS NOT NULL;
    IF FOUND THEN
        RETURN;
    END IF;

    IF v_quantity = 0 THEN  -- check only
        RETURN QUERY SELECT 'READY'::varchar(30), NULL::uuid, NULL::varchar(100), NULL::varchar(30), NULL::bigint,
                            0, NULL::timestamptz, v_brand.brand_code, v_brand.brand_name, v_product.sku,
                            v_product.product_name, v_batch.batch_number, v_batch.expiry_date;
        RETURN;
    END IF;

    -- brand_code has no format rule, so keep only what a typed prefix may hold (A-Z, 0-9, dash): the
    -- serial is printed and used as a file name in the print ZIP
    v_prefix := coalesce(p_serial_prefix,
                         coalesce(nullif(left(upper(regexp_replace(v_brand.brand_code, '[^A-Za-z0-9-]', '', 'g')), 20), ''),
                                  'FS')
                         || '-' || to_char(v_now AT TIME ZONE p_timezone, 'YYMM') || '-');

    -- jobs with the same prefix take turns; the lock ends with the transaction
    PERFORM pg_advisory_xact_lock(hashtextextended('code-serial-prefix:' || v_prefix, 0));
    SELECT coalesce(max(serial_start_no + quantity), 1) INTO v_start
    FROM code_generation_jobs WHERE serial_prefix = v_prefix;

    -- skip serials that exist without a job of this prefix (imported codes): look up exactly the
    -- serials this job would use (index lookups on uq_auth_codes_code_serial, no table scan) and
    -- start after the highest one found; a few rounds cover scattered imports
    FOR attempt IN 1..5 LOOP
        EXIT WHEN v_start + v_quantity - 1 > c_max_serial;
        SELECT max(right(code_serial, 10)::bigint) INTO v_taken
        FROM auth_codes
        WHERE code_serial = ANY (ARRAY(SELECT v_prefix || lpad(n::text, 10, '0')
                                       FROM generate_series(v_start, v_start + v_quantity - 1) AS n));
        EXIT WHEN v_taken IS NULL;
        v_start := v_taken + 1;
    END LOOP;

    IF v_start + v_quantity - 1 > c_max_serial THEN
        RETURN QUERY SELECT 'SERIAL_RANGE_FULL'::varchar(30), NULL::uuid, NULL::varchar(100), v_prefix, NULL::bigint,
                            v_quantity, NULL::timestamptz, NULL::varchar(50), NULL::varchar(200), NULL::varchar(100),
                            NULL::varchar(300), NULL::varchar(100), NULL::date;
        RETURN;
    END IF;

    v_ref := 'JOB-' || to_char(v_now AT TIME ZONE p_timezone, 'YYMMDD') || '-'
             || upper(left(replace(v_job_id::text, '-', ''), 8));

    BEGIN
        INSERT INTO code_generation_jobs (job_id, job_reference, brand_id, product_id, batch_id, quantity,
                                          serial_prefix, serial_start_no, code_format, status, codes_generated,
                                          requested_by, completed_at, created_at, updated_at)
        VALUES (v_job_id, v_ref, v_product.brand_id, p_product_id, p_batch_id, v_quantity,
                v_prefix, v_start, 'QR', 'COMPLETED', v_quantity,
                p_admin_id, v_now, v_now, v_now);

        INSERT INTO auth_codes (code_serial, token_hash, brand_id, product_id, batch_id, job_id, created_at, updated_at)
        SELECT v_prefix || lpad((v_start + t.ord - 1)::text, 10, '0'), t.token_hash,
               v_product.brand_id, p_product_id, p_batch_id, v_job_id, v_now, v_now
        FROM unnest(p_token_hashes) WITH ORDINALITY AS t(token_hash, ord);
    EXCEPTION WHEN unique_violation THEN
        -- serials still taken after the skipping above; nothing is kept.
        -- Any other duplicate (job_reference, token_hash) is not the prefix's fault: let it fail.
        GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
        IF v_constraint IS DISTINCT FROM 'uq_auth_codes_code_serial' THEN
            RAISE;
        END IF;
        RETURN QUERY SELECT 'SERIAL_TAKEN'::varchar(30), NULL::uuid, NULL::varchar(100), v_prefix, v_start,
                            v_quantity, NULL::timestamptz, NULL::varchar(50), NULL::varchar(200), NULL::varchar(100),
                            NULL::varchar(300), NULL::varchar(100), NULL::date;
        RETURN;
    END;

    INSERT INTO audit_logs (actor_type, actor_id, brand_id, action, entity_type, entity_id, new_values,
                            ip_address, request_id, created_at)
    VALUES ('PLATFORM_ADMIN', p_admin_id, v_product.brand_id, 'code_job.create', 'code_generation_jobs', v_job_id::text,
            jsonb_build_object('job_reference', v_ref, 'quantity', v_quantity,
                               'product_id', p_product_id, 'batch_id', p_batch_id,
                               'first_serial', v_prefix || lpad(v_start::text, 10, '0'),
                               'last_serial',  v_prefix || lpad((v_start + v_quantity - 1)::text, 10, '0')),
            p_ip_address, p_request_id, v_now);

    RETURN QUERY SELECT 'CREATED'::varchar(30), v_job_id, v_ref, v_prefix, v_start, v_quantity, v_now,
                        v_brand.brand_code, v_brand.brand_name, v_product.sku, v_product.product_name,
                        v_batch.batch_number, v_batch.expiry_date;
END;
$$;

-- Only the API's own database role may run it: never the public Data API roles.
REVOKE ALL ON FUNCTION public.fn_create_code_job(uuid, uuid, uuid, varchar, varchar[], varchar[], text, inet, varchar) FROM PUBLIC;
DO $$
DECLARE r text;
BEGIN
    FOREACH r IN ARRAY ARRAY['anon', 'authenticated', 'service_role'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
            EXECUTE format('REVOKE ALL ON FUNCTION public.fn_create_code_job(uuid, uuid, uuid, varchar, varchar[], varchar[], text, inet, varchar) FROM %I', r);
        END IF;
    END LOOP;
END;
$$;

COMMENT ON FUNCTION public.fn_create_code_job(uuid, uuid, uuid, varchar, varchar[], varchar[], text, inet, varchar)
    IS 'Creates a code-generation job and its auth_codes from token hashes in one transaction. See migration 20261218100000_create_code_job.sql.';
