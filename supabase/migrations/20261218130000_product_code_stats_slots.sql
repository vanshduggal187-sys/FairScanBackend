-- Spread each product's label counters over 16 rows ("slots") so scans of one product do not queue.
--
-- Every scan updates its product's counters and keeps that row locked until the scan commits. With
-- one row per product, simultaneous scans of a popular product waited for each other. Now each write
-- picks one of 16 rows at random, so two scans meet on the same row about once in 16, and readers add
-- the slots up (16 small rows per product). Several products in one statement are still written in
-- product_id order, so writers cannot deadlock.

ALTER TABLE public.product_code_stats ADD COLUMN slot smallint DEFAULT 0 NOT NULL;
ALTER TABLE public.product_code_stats
    DROP CONSTRAINT pk_product_code_stats,
    ADD CONSTRAINT pk_product_code_stats PRIMARY KEY (product_id, slot),
    ADD CONSTRAINT ck_product_code_stats_slot CHECK (slot BETWEEN 0 AND 15);
COMMENT ON COLUMN public.product_code_stats.slot IS
    'One of 16 rows per product, picked at random per write so concurrent scans rarely share a row lock. Sum the slots to read.';

CREATE OR REPLACE FUNCTION public.fn_product_code_stats_apply(p_new public.auth_codes[], p_old public.auth_codes[])
RETURNS void
LANGUAGE sql
SET search_path = public
AS $$
    WITH changes AS (
        SELECT product_id, brand_id, status, total_scan_count, 1 AS sign FROM unnest(p_new)
        UNION ALL
        SELECT product_id, brand_id, status, total_scan_count, -1 FROM unnest(p_old)
    ), delta AS (
        SELECT product_id, brand_id,
               sum(sign)                                                AS codes_total,
               sum(CASE WHEN status = 'ACTIVE'   THEN sign ELSE 0 END) AS codes_active,
               sum(CASE WHEN status = 'CONSUMED' THEN sign ELSE 0 END) AS codes_consumed,
               sum(CASE WHEN status = 'EXPIRED'  THEN sign ELSE 0 END) AS codes_expired,
               sum(CASE WHEN status = 'REVOKED'  THEN sign ELSE 0 END) AS codes_revoked,
               sum(CASE WHEN total_scan_count > 0 THEN sign ELSE 0 END) AS codes_scanned,
               sum(CASE WHEN total_scan_count > 1 THEN sign ELSE 0 END) AS codes_rescanned,
               sum(total_scan_count::bigint * sign)                     AS scans_total
        FROM changes
        GROUP BY product_id, brand_id
    )
    INSERT INTO public.product_code_stats AS s
        (product_id, slot, brand_id, codes_total, codes_active, codes_consumed, codes_expired, codes_revoked,
         codes_scanned, codes_rescanned, scans_total, last_issued_at, last_scanned_at)
    SELECT product_id, floor(random() * 16)::smallint, brand_id, codes_total, codes_active, codes_consumed,
           codes_expired, codes_revoked, codes_scanned, codes_rescanned, scans_total,
           CASE WHEN codes_total > 0 THEN now() END,
           CASE WHEN scans_total > 0 THEN now() END
    FROM delta
    -- an update that changed no counted column (metadata, updated_at) writes nothing
    WHERE (codes_total, codes_active, codes_consumed, codes_expired, codes_revoked,
           codes_scanned, codes_rescanned, scans_total) <> (0, 0, 0, 0, 0, 0, 0, 0)
    ORDER BY product_id
    ON CONFLICT (product_id, slot) DO UPDATE SET
        codes_total     = s.codes_total     + excluded.codes_total,
        codes_active    = s.codes_active    + excluded.codes_active,
        codes_consumed  = s.codes_consumed  + excluded.codes_consumed,
        codes_expired   = s.codes_expired   + excluded.codes_expired,
        codes_revoked   = s.codes_revoked   + excluded.codes_revoked,
        codes_scanned   = s.codes_scanned   + excluded.codes_scanned,
        codes_rescanned = s.codes_rescanned + excluded.codes_rescanned,
        scans_total     = s.scans_total     + excluded.scans_total,
        last_issued_at  = coalesce(excluded.last_issued_at, s.last_issued_at),
        last_scanned_at = coalesce(excluded.last_scanned_at, s.last_scanned_at),
        updated_at      = now();
$$;

REVOKE EXECUTE ON FUNCTION public.fn_product_code_stats_apply(public.auth_codes[], public.auth_codes[])
    FROM PUBLIC, anon, authenticated;

COMMENT ON FUNCTION public.fn_create_code_job(uuid, uuid, uuid, varchar, varchar[], varchar[], text, inet, varchar)
    IS 'Creates a code-generation job and its auth_codes from token hashes in one transaction. See migration 20261218100000_create_code_job.sql.';
