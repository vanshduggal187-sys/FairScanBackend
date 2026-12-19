-- A retry of an unrecognised scan (same token, same Idempotency-Key, within 24 hours) gets the original
-- answer and is not counted again.
--
-- Until now only retries of known labels were recognised: reloading the page of one fake label ten times
-- stored ten INVALID_CODE scans, raised the alert to "10 invalid QR codes" and could rate-limit the buyer.
-- A scan without an Idempotency-Key, or with another key, is logged and counted as before.
--
-- fn_verify_scan keeps the same arguments and result, so running servers keep working.
-- Only the start of the IF NOT FOUND block (invalid code) changes.

-- finds the earlier scan of one retry. scan_id is included because the lookup takes the first by scan_id:
-- without it the planner walks the primary key instead, reading the whole table for a key it has not seen.
CREATE INDEX idx_scans_invalid_retry
    ON public.scan_events (submitted_token_hash, (metadata ->> 'idempotency_key'), scan_id)
    WHERE scan_result = 'INVALID_CODE' AND (metadata ->> 'idempotency_key') IS NOT NULL;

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
    v_source   text;
    v_alert_id uuid;
    v_count    integer;
BEGIN
    IF p_device_id IS NOT NULL THEN
        UPDATE public.consumer_devices SET last_seen_at = v_now WHERE device_id = p_device_id;
    END IF;

    SELECT * INTO v_code FROM public.auth_codes WHERE token_hash = p_token_hash FOR UPDATE;

    IF NOT FOUND THEN
        -- retry of an unrecognised scan already answered: the same answer again, nothing logged and no
        -- alert count. The lock makes a retry that overlaps the first request wait for it and find its row.
        IF p_metadata ? 'idempotency_key' THEN
            PERFORM pg_advisory_xact_lock(hashtextextended(
                'invalid-code-retry:' || p_token_hash || ':' || (p_metadata ->> 'idempotency_key'), 0));
            SELECT scan_id, scan_ref INTO v_scan_id, v_scan_ref
            FROM public.scan_events
            WHERE scan_result = 'INVALID_CODE'
              AND submitted_token_hash = p_token_hash
              AND metadata ->> 'idempotency_key' = p_metadata ->> 'idempotency_key'
              AND scanned_at > v_now - interval '24 hours'
            ORDER BY scan_id
            LIMIT 1;
            IF FOUND THEN
                RETURN QUERY SELECT v_scan_id, v_scan_ref, 'INVALID_CODE'::varchar(30), NULL::uuid, NULL::varchar(64),
                                    NULL::integer, NULL::timestamptz, NULL::varchar(30), NULL::text;
                RETURN;
            END IF;
        END IF;

        INSERT INTO public.scan_events (consumer_id, device_id, scan_result, scan_channel, submitted_token_hash,
                                        ip_address, user_agent, latitude, longitude, country_code, city,
                                        request_id, metadata, scanned_at)
        VALUES (p_consumer_id, p_device_id, 'INVALID_CODE', p_scan_channel, p_token_hash,
                p_ip_address, p_user_agent, p_latitude, p_longitude, p_country_code, p_city,
                p_request_id, p_metadata, v_now)
        RETURNING scan_id, scan_ref INTO v_scan_id, v_scan_ref;

        -- alert for the admin panel, one open alert per source (device, else IP address)
        v_source := CASE WHEN p_device_id IS NOT NULL THEN 'device:' || p_device_id::text
                         ELSE 'ip:' || COALESCE(host(p_ip_address), 'unknown') END;
        -- two invalid scans from one source at the same moment add to one alert instead of opening two
        PERFORM pg_advisory_xact_lock(hashtextextended('invalid-code-alert:' || v_source, 0));

        SELECT alert_id, (details ->> 'scan_count')::integer + 1
          INTO v_alert_id, v_count
        FROM public.fraud_alerts
        WHERE alert_type = 'INVALID_CODE_SCAN'
          AND status = 'OPEN'
          AND details ->> 'source' = v_source
          AND updated_at > v_now - interval '1 hour'
        ORDER BY updated_at DESC
        LIMIT 1
        FOR UPDATE;

        IF FOUND THEN
            UPDATE public.fraud_alerts SET
                severity = CASE WHEN v_count >= 20 THEN 'HIGH' WHEN v_count >= 5 THEN 'MEDIUM' ELSE 'LOW' END,
                title    = v_count || ' invalid QR codes scanned from one '
                           || CASE WHEN p_device_id IS NOT NULL THEN 'device' ELSE 'IP address' END,
                details  = details || jsonb_build_object(
                               'scan_count',      v_count,
                               'last_scan_id',    v_scan_id,
                               'last_scanned_at', v_now,
                               'ip_address',      host(p_ip_address),
                               'user_agent',      left(p_user_agent, 300),
                               'scan_channel',    p_scan_channel)
            WHERE alert_id = v_alert_id;
        ELSE
            INSERT INTO public.fraud_alerts (brand_id, alert_type, severity, code_id, scan_id, title, details)
            VALUES (NULL, 'INVALID_CODE_SCAN', 'LOW', NULL, v_scan_id,
                    'Invalid QR code scanned',
                    jsonb_build_object(
                        'source',           v_source,
                        'device_id',        p_device_id,
                        'ip_address',       host(p_ip_address),
                        'user_agent',       left(p_user_agent, 300),
                        'scan_channel',     p_scan_channel,
                        'city',             p_city,
                        'scan_count',       1,
                        'first_scanned_at', v_now,
                        'last_scan_id',     v_scan_id,
                        'last_scanned_at',  v_now));
        END IF;

        RETURN QUERY SELECT v_scan_id, v_scan_ref, 'INVALID_CODE'::varchar(30), NULL::uuid, NULL::varchar(64), NULL::integer, NULL::timestamptz,
                            NULL::varchar(30), NULL::text;
        RETURN;
    END IF;

    -- label expiry = product expiry: end of batch.expiry_date in p_timezone (NULL = never expires)
    -- batch status RECALLED: the result is decided as usual, plus a recall warning and alert
    SELECT expiry_date, status, recall_reason INTO v_expiry, v_batch_status, v_recall_reason
    FROM public.product_batches WHERE batch_id = v_code.batch_id;

    -- retry of a scan already answered (response lost, page reloaded): give the original result
    -- again and log nothing. Checked after the row lock, so a retry that overlaps the first
    -- request waits for it and then finds its row.
    IF p_metadata ? 'idempotency_key' THEN
        SELECT scan_id, scan_ref, scan_result, scan_sequence_no
          INTO v_scan_id, v_scan_ref, v_result, v_seq
        FROM public.scan_events
        WHERE code_id = v_code.code_id
          AND scanned_at > v_now - interval '24 hours'
          AND metadata ->> 'idempotency_key' = p_metadata ->> 'idempotency_key'
        ORDER BY scan_id
        LIMIT 1;
        IF FOUND THEN
            RETURN QUERY SELECT v_scan_id, v_scan_ref, v_result, v_code.code_id, v_code.code_serial, v_seq,
                                v_code.consumed_at, v_batch_status, v_recall_reason;
            RETURN;
        END IF;
    END IF;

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
