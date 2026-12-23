-- The Audit Log screen lists audit_logs newest first (created_at, then audit_id) and pages by those two
-- values, so every page is one short index scan however long the log grows. The existing indexes still
-- serve the per-company (brand_id) and per-admin (actor_id) filters.
CREATE INDEX IF NOT EXISTS idx_audit_time_id ON public.audit_logs (created_at DESC, audit_id DESC);
