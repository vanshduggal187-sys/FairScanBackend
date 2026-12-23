-- Scan Activity screen of the admin panel: every scan, newest first, one page at a time.
--
-- The list is sorted by (scanned_at DESC, scan_id DESC) and pages continue after the last row's pair.
-- Without this index the unfiltered first page sorts the whole table (seconds once there are millions of
-- scans); with it a page is a short index read. A date range ("scans on 18 Dec") is a range of the same
-- index. Filtered lists keep using the existing indexes: brand, result, device and label (idx_scans_*).
--
-- scan_events is append-only, so the index only grows at its newest end: one more small write per scan.

CREATE INDEX IF NOT EXISTS idx_scans_time_id ON public.scan_events (scanned_at DESC, scan_id DESC);
