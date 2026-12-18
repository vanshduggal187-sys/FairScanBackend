-- Runs after scripts/dummy_companies.py has generated and scanned the dummy labels: the states a real
-- catalog has too. Safe to run again: it only sets these values.

UPDATE public.brands SET status = 'INACTIVE'  WHERE brand_id = 'd0c0a000-0000-4000-8000-000000000106' AND status <> 'INACTIVE';
UPDATE public.brands SET status = 'SUSPENDED' WHERE brand_id = 'd0c0a000-0000-4000-8000-000000000107' AND status <> 'SUSPENDED';

-- a discontinued pack size
UPDATE public.products SET status = 'INACTIVE' WHERE product_id = 'd0c0a000-0000-4000-8000-000000000206' AND status <> 'INACTIVE';

-- recalls: one batch of ORS sachets and the ghee batch
UPDATE public.product_batches SET status = 'RECALLED', recall_reason = 'Seal defect found in quality audit'
WHERE batch_id = 'd0c0a000-0000-4000-8000-000000000312' AND status <> 'RECALLED';
UPDATE public.product_batches SET status = 'RECALLED', recall_reason = 'Supplier contamination notice'
WHERE batch_id = 'd0c0a000-0000-4000-8000-000000000319' AND status <> 'RECALLED';

-- a finished production run
UPDATE public.product_batches SET status = 'CLOSED'
WHERE batch_id = 'd0c0a000-0000-4000-8000-000000000317' AND status <> 'CLOSED';
