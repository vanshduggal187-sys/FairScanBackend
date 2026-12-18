-- Label counters per product, for the admin panel's company pages.
--
-- Counting auth_codes and scan_events on every page view gets slower with every label printed and
-- every scan. These counters are kept current by statement-level triggers on auth_codes instead:
-- a statement adds one upsert per product it touched (a 1000-label job: one; a scan: one), so a
-- company page reads a few counter rows whatever the number of labels.
--
-- Lock order stays codes first, counters second (the trigger runs after the code rows are written),
-- and several products are upserted in product_id order, so concurrent writers cannot deadlock.

CREATE TABLE public.product_code_stats (
    product_id      uuid NOT NULL,
    brand_id        uuid NOT NULL,
    codes_total     bigint DEFAULT 0 NOT NULL,  -- labels issued
    codes_active    bigint DEFAULT 0 NOT NULL,  -- not yet verified
    codes_consumed  bigint DEFAULT 0 NOT NULL,  -- verified genuine once
    codes_expired   bigint DEFAULT 0 NOT NULL,
    codes_revoked   bigint DEFAULT 0 NOT NULL,
    codes_scanned   bigint DEFAULT 0 NOT NULL,  -- scanned at least once, any result
    codes_rescanned bigint DEFAULT 0 NOT NULL,  -- scanned more than once: possible copies
    scans_total     bigint DEFAULT 0 NOT NULL,  -- every scan of these labels, any result
    last_issued_at  timestamptz,
    last_scanned_at timestamptz,
    updated_at      timestamptz DEFAULT now() NOT NULL,
    CONSTRAINT pk_product_code_stats PRIMARY KEY (product_id),
    CONSTRAINT fk_product_code_stats_product FOREIGN KEY (product_id, brand_id)
        REFERENCES public.products (product_id, brand_id) ON DELETE CASCADE
);
COMMENT ON TABLE public.product_code_stats IS
    'Label counters per product, kept by triggers on auth_codes. Read by the admin company pages.';

CREATE INDEX idx_product_code_stats_brand ON public.product_code_stats (brand_id);
ALTER TABLE public.product_code_stats ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.product_code_stats FROM anon, authenticated;

-- Pages of the company list and of one company's products, in name order.
CREATE INDEX idx_brands_name ON public.brands (brand_name, brand_id) WHERE deleted_at IS NULL;
CREATE INDEX idx_products_brand_name ON public.products (brand_id, product_name, product_id)
    WHERE deleted_at IS NULL;


-- Adds what p_new holds and takes away what p_old held, per product. Either array may be NULL.
CREATE FUNCTION public.fn_product_code_stats_apply(p_new public.auth_codes[], p_old public.auth_codes[])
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
        (product_id, brand_id, codes_total, codes_active, codes_consumed, codes_expired, codes_revoked,
         codes_scanned, codes_rescanned, scans_total, last_issued_at, last_scanned_at)
    SELECT product_id, brand_id, codes_total, codes_active, codes_consumed, codes_expired, codes_revoked,
           codes_scanned, codes_rescanned, scans_total,
           CASE WHEN codes_total > 0 THEN now() END,
           CASE WHEN scans_total > 0 THEN now() END
    FROM delta
    -- an update that changed no counted column (metadata, updated_at) writes nothing
    WHERE (codes_total, codes_active, codes_consumed, codes_expired, codes_revoked,
           codes_scanned, codes_rescanned, scans_total) <> (0, 0, 0, 0, 0, 0, 0, 0)
    ORDER BY product_id
    ON CONFLICT (product_id) DO UPDATE SET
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

-- Transition tables exist only for the events that have them, so each event reads its own. Their
-- rows are plain records, hence the cast to the table's row type.
CREATE FUNCTION public.trg_product_code_stats() RETURNS trigger
LANGUAGE plpgsql
SET search_path = public
AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        PERFORM public.fn_product_code_stats_apply(
            (SELECT array_agg(n::public.auth_codes) FROM new_codes n), NULL::public.auth_codes[]);
    ELSIF TG_OP = 'UPDATE' THEN
        PERFORM public.fn_product_code_stats_apply(
            (SELECT array_agg(n::public.auth_codes) FROM new_codes n),
            (SELECT array_agg(o::public.auth_codes) FROM old_codes o));
    ELSE
        PERFORM public.fn_product_code_stats_apply(
            NULL::public.auth_codes[], (SELECT array_agg(o::public.auth_codes) FROM old_codes o));
    END IF;
    RETURN NULL;
END;
$$;

REVOKE EXECUTE ON FUNCTION public.fn_product_code_stats_apply(public.auth_codes[], public.auth_codes[])
    FROM PUBLIC, anon, authenticated;
REVOKE EXECUTE ON FUNCTION public.trg_product_code_stats() FROM PUBLIC, anon, authenticated;

-- Creating the triggers locks auth_codes against writes until this migration commits, so the
-- counts below and the triggers start from the same state: no label or scan is missed or counted twice.
CREATE TRIGGER trg_auth_codes_stats_insert AFTER INSERT ON public.auth_codes
    REFERENCING NEW TABLE AS new_codes FOR EACH STATEMENT EXECUTE FUNCTION public.trg_product_code_stats();
CREATE TRIGGER trg_auth_codes_stats_update AFTER UPDATE ON public.auth_codes
    REFERENCING OLD TABLE AS old_codes NEW TABLE AS new_codes
    FOR EACH STATEMENT EXECUTE FUNCTION public.trg_product_code_stats();
CREATE TRIGGER trg_auth_codes_stats_delete AFTER DELETE ON public.auth_codes
    REFERENCING OLD TABLE AS old_codes FOR EACH STATEMENT EXECUTE FUNCTION public.trg_product_code_stats();

-- The labels that exist already.
INSERT INTO public.product_code_stats
    (product_id, brand_id, codes_total, codes_active, codes_consumed, codes_expired, codes_revoked,
     codes_scanned, codes_rescanned, scans_total, last_issued_at, last_scanned_at)
SELECT c.product_id, c.brand_id,
       count(*),
       count(*) FILTER (WHERE c.status = 'ACTIVE'),
       count(*) FILTER (WHERE c.status = 'CONSUMED'),
       count(*) FILTER (WHERE c.status = 'EXPIRED'),
       count(*) FILTER (WHERE c.status = 'REVOKED'),
       count(*) FILTER (WHERE c.total_scan_count > 0),
       count(*) FILTER (WHERE c.total_scan_count > 1),
       coalesce(sum(c.total_scan_count), 0),
       max(c.created_at),
       (SELECT max(s.scanned_at) FROM public.scan_events s
        JOIN public.auth_codes sc ON sc.code_id = s.code_id
        WHERE sc.product_id = c.product_id)
FROM public.auth_codes c
GROUP BY c.product_id, c.brand_id;
