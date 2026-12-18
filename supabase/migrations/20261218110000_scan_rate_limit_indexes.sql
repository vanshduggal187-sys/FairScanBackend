-- Indexes for the wrong-code limit in scans.verify_scan (counted on every scan).
--
-- The limit reads the newest INVALID_CODE scans of one client network or one device inside a time
-- window. The general indexes (idx_scans_ip_time, idx_scans_device_time) also hold every genuine scan,
-- and idx_scans_result_time holds the wrong codes of every client: under an attack either one makes
-- each check read many rows. These partial indexes hold only INVALID_CODE rows, keyed by client and
-- time, so each check is a short index read however large scan_events grows.
--
-- The client network is the address for IPv4 and its /64 for IPv6 (one phone or home gets a whole
-- /64). Indexing the network itself, not the address, lets the query match it exactly; a range of
-- addresses would make the index read every wrong code the /64 ever sent.
CREATE INDEX idx_scans_invalid_net_time ON public.scan_events (
    (CASE family(ip_address) WHEN 6 THEN network(set_masklen(ip_address, 64)) ELSE network(ip_address) END),
    scanned_at DESC)
    WHERE scan_result = 'INVALID_CODE';
CREATE INDEX idx_scans_invalid_device_time ON public.scan_events (device_id, scanned_at DESC)
    WHERE scan_result = 'INVALID_CODE' AND device_id IS NOT NULL;
