-- Dummy catalog for trying out label generation and scanning: one brand, one product, one batch.
-- Fixed ids, so it can run any number of times without making duplicates (scripts/dummy_labels.py).
-- Not a migration: never needed in production.

INSERT INTO public.brands (brand_id, brand_code, brand_name, support_email, support_phone)
VALUES ('f5d3e0a0-0000-4000-8000-000000000001', 'FSDEMO', 'FairScan Demo Brand',
        'support@fairscans.com', '+911800000000')
ON CONFLICT DO NOTHING;

INSERT INTO public.products (product_id, brand_id, sku, product_name, description, category, attributes)
VALUES ('f5d3e0a0-0000-4000-8000-000000000002', 'f5d3e0a0-0000-4000-8000-000000000001',
        'DEMO-TEA-250', 'FairScan Demo Tea 250 g', 'Dummy product for testing QR labels.', 'Beverages',
        '{"weight": "250 g"}')
ON CONFLICT DO NOTHING;

INSERT INTO public.product_batches (batch_id, product_id, batch_number, manufacturing_date, expiry_date,
                                    manufacturing_location)
VALUES ('f5d3e0a0-0000-4000-8000-000000000003', 'f5d3e0a0-0000-4000-8000-000000000002',
        'DEMO-B001', DATE '2026-12-01', greatest(DATE '2027-12-31', current_date + 365), 'Demo plant, Pune')
-- keep the demo batch usable: fn_create_code_job refuses labels for a batch past its expiry
ON CONFLICT (batch_id) DO UPDATE SET expiry_date = greatest(product_batches.expiry_date, EXCLUDED.expiry_date);
