-- An admin sets an alert's status (PATCH /admin/alerts/{alert_id}) without breaking how scans are grouped.
--
-- Invalid-code scans add to the OPEN alert of their source (device, else IP address) that was updated in the
-- last hour, newest first (fn_verify_scan). Every UPDATE sets updated_at, so reopening an old alert of a source
-- would make it the newest and take the scans away from the alert that is collecting them, splitting the count.
-- Reopening such an alert is therefore refused (OPEN_ALERT_EXISTS) while another OPEN alert of the same source
-- has collected a scan in the last hour. The source's advisory lock, the one its scans take, is held first, so
-- a scan arriving at the same moment cannot slip a new alert in between the check and the change.
--
-- Label alerts (DUPLICATE_SCAN, REVOKED_CODE_SCAN, RECALLED_BATCH_SCAN) are grouped by created_at, which a status
-- change never moves, so reopening one never takes scans from another.
--
-- The status, the audit_logs row and the answer come from one call: one round trip, saved together or not at all.

CREATE OR REPLACE FUNCTION public.fn_change_alert_status(
    p_admin_id      uuid,
    p_alert_id      uuid,
    p_status        varchar(30),      -- OPEN, ACKNOWLEDGED or RESOLVED (checked by the caller and the table)
    p_allowed_roles varchar(30)[],
    p_ip_address    inet        DEFAULT NULL,
    p_request_id    varchar(64) DEFAULT NULL
)
RETURNS TABLE (
    out_result        varchar(30),    -- CHANGED, UNCHANGED, NOT_ALLOWED, NOT_FOUND or OPEN_ALERT_EXISTS
    out_alert_id      uuid,
    out_alert_type    varchar(50),
    out_severity      varchar(30),
    out_status        varchar(30),
    out_title         varchar(300),
    out_details       jsonb,
    out_brand_id      uuid,
    out_code_id       uuid,
    out_scan_id       bigint,
    out_created_at    timestamptz,
    out_updated_at    timestamptz,
    out_open_alert_id uuid            -- OPEN_ALERT_EXISTS: the alert collecting the source's scans
)
LANGUAGE plpgsql
SET search_path = public
AS $$
DECLARE
    v_now    timestamptz := now();
    v_alert  fraud_alerts%ROWTYPE;
    v_old    varchar(30);
    v_source text;
    v_open   uuid;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM platform_admins a
                   WHERE a.platform_admin_id = p_admin_id AND a.deleted_at IS NULL
                     AND a.status = 'ACTIVE' AND a.role = ANY (p_allowed_roles)) THEN
        RETURN QUERY SELECT 'NOT_ALLOWED'::varchar(30), NULL::uuid, NULL::varchar(50), NULL::varchar(30),
                            NULL::varchar(30), NULL::varchar(300), NULL::jsonb, NULL::uuid, NULL::uuid, NULL::bigint,
                            NULL::timestamptz, NULL::timestamptz, NULL::uuid;
        RETURN;
    END IF;

    -- reopening an invalid-code alert: its source's lock first, in the same order as its scans take locks
    -- (the type and source of an alert never change, so reading them unlocked is safe)
    IF p_status = 'OPEN' THEN
        SELECT f.details ->> 'source' INTO v_source
        FROM fraud_alerts f
        WHERE f.alert_id = p_alert_id AND f.alert_type = 'INVALID_CODE_SCAN';
        IF v_source IS NOT NULL THEN
            PERFORM pg_advisory_xact_lock(hashtextextended('invalid-code-alert:' || v_source, 0));
        END IF;
    END IF;

    -- two admins changing it at once take turns; each reads the status the other left
    SELECT * INTO v_alert FROM fraud_alerts f WHERE f.alert_id = p_alert_id FOR UPDATE;
    IF NOT FOUND THEN
        RETURN QUERY SELECT 'NOT_FOUND'::varchar(30), NULL::uuid, NULL::varchar(50), NULL::varchar(30),
                            NULL::varchar(30), NULL::varchar(300), NULL::jsonb, NULL::uuid, NULL::uuid, NULL::bigint,
                            NULL::timestamptz, NULL::timestamptz, NULL::uuid;
        RETURN;
    END IF;

    IF v_alert.status = p_status THEN  -- a double click: nothing to write, no audit row
        RETURN QUERY SELECT 'UNCHANGED'::varchar(30), v_alert.alert_id, v_alert.alert_type, v_alert.severity,
                            v_alert.status, v_alert.title, v_alert.details, v_alert.brand_id, v_alert.code_id,
                            v_alert.scan_id, v_alert.created_at, v_alert.updated_at, NULL::uuid;
        RETURN;
    END IF;

    IF v_source IS NOT NULL THEN  -- the same rule fn_verify_scan uses to pick the alert a scan adds to
        SELECT f.alert_id INTO v_open
        FROM fraud_alerts f
        WHERE f.alert_type = 'INVALID_CODE_SCAN'
          AND f.status = 'OPEN'
          AND f.details ->> 'source' = v_source
          AND f.updated_at > v_now - interval '1 hour'
          AND f.alert_id <> p_alert_id
        ORDER BY f.updated_at DESC
        LIMIT 1;
        IF v_open IS NOT NULL THEN
            RETURN QUERY SELECT 'OPEN_ALERT_EXISTS'::varchar(30), v_alert.alert_id, v_alert.alert_type,
                                v_alert.severity, v_alert.status, v_alert.title, v_alert.details, v_alert.brand_id,
                                v_alert.code_id, v_alert.scan_id, v_alert.created_at, v_alert.updated_at, v_open;
            RETURN;
        END IF;
    END IF;

    v_old := v_alert.status;
    UPDATE fraud_alerts f SET status = p_status WHERE f.alert_id = p_alert_id RETURNING f.* INTO v_alert;

    INSERT INTO audit_logs (actor_type, actor_id, brand_id, action, entity_type, entity_id,
                            old_values, new_values, ip_address, request_id, created_at)
    VALUES ('PLATFORM_ADMIN', p_admin_id, v_alert.brand_id, 'alert.status_change', 'fraud_alerts',
            v_alert.alert_id::text, jsonb_build_object('status', v_old), jsonb_build_object('status', p_status),
            p_ip_address, p_request_id, v_now);

    RETURN QUERY SELECT 'CHANGED'::varchar(30), v_alert.alert_id, v_alert.alert_type, v_alert.severity,
                        v_alert.status, v_alert.title, v_alert.details, v_alert.brand_id, v_alert.code_id,
                        v_alert.scan_id, v_alert.created_at, v_alert.updated_at, NULL::uuid;
END;
$$;

COMMENT ON FUNCTION public.fn_change_alert_status(uuid, uuid, varchar, varchar[], inet, varchar) IS
    'Sets an alert''s status with its audit_logs row. Refuses to reopen an invalid-code alert while another OPEN alert of its source collected a scan in the last hour (OPEN_ALERT_EXISTS).';
