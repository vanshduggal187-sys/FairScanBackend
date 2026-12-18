-- Dummy companies for the admin panel: 7 made-up brands, their products and batches.
-- Fixed ids and ON CONFLICT DO NOTHING, so it can run any number of times without making duplicates
-- (scripts/dummy_companies.py). Not a migration: never needed in production.
--
-- Everything starts ACTIVE so labels can be generated and scanned; dummy_companies_final.sql then
-- sets the inactive / suspended companies, the inactive product and the recalled batches.
-- Contact emails use the reserved .example domain: they can never reach a real company.

INSERT INTO public.brands (brand_id, brand_code, brand_name, support_email, support_phone) VALUES
    ('d0c0a000-0000-4000-8000-000000000101', 'MRTEA',    'Misty Ridge Tea Co.',     'care@mistyridge.example',    '+91-80-4000-0101'),
    ('d0c0a000-0000-4000-8000-000000000102', 'KGSPICE',  'Kesari Grove Spices',     'support@kesarigrove.example', '+91-22-4000-0102'),
    ('d0c0a000-0000-4000-8000-000000000103', 'MEDIVALE', 'Medivale Labs',           'quality@medivale.example',   '+91-40-4000-0103'),
    ('d0c0a000-0000-4000-8000-000000000104', 'LUMORA',   'Lumora Skincare',         'hello@lumora.example',       '+91-11-4000-0104'),
    ('d0c0a000-0000-4000-8000-000000000105', 'VOLTAXIS', 'Voltaxis Electronics',    'service@voltaxis.example',   '+91-20-4000-0105'),
    ('d0c0a000-0000-4000-8000-000000000106', 'RTAUTO',   'Rapid Torque Auto Parts', 'parts@rapidtorque.example',  '+91-44-4000-0106'),
    ('d0c0a000-0000-4000-8000-000000000107', 'OLDMILL',  'Old Mill Dairy',          'contact@oldmill.example',    '+91-79-4000-0107')
ON CONFLICT DO NOTHING;

INSERT INTO public.products (product_id, brand_id, sku, product_name, description, category, attributes) VALUES
    ('d0c0a000-0000-4000-8000-000000000201', 'd0c0a000-0000-4000-8000-000000000101', 'MR-ASSAM-250',  'Assam Gold Tea 250 g',          'Strong CTC black tea.',              'Beverages',       '{"weight": "250 g"}'),
    ('d0c0a000-0000-4000-8000-000000000202', 'd0c0a000-0000-4000-8000-000000000101', 'MR-GREEN-100',  'Mountain Green Tea 100 g',      'Whole-leaf green tea.',              'Beverages',       '{"weight": "100 g"}'),
    ('d0c0a000-0000-4000-8000-000000000203', 'd0c0a000-0000-4000-8000-000000000101', 'MR-MASALA-500', 'Masala Chai Blend 500 g',       'Black tea with cardamom and ginger.', 'Beverages',       '{"weight": "500 g"}'),
    ('d0c0a000-0000-4000-8000-000000000204', 'd0c0a000-0000-4000-8000-000000000102', 'KG-SAFF-1',     'Kashmiri Saffron 1 g',          'Grade A1 saffron threads.',          'Spices',          '{"weight": "1 g"}'),
    ('d0c0a000-0000-4000-8000-000000000205', 'd0c0a000-0000-4000-8000-000000000102', 'KG-GARAM-100',  'Garam Masala 100 g',            'Whole-spice blend, stone ground.',   'Spices',          '{"weight": "100 g"}'),
    ('d0c0a000-0000-4000-8000-000000000206', 'd0c0a000-0000-4000-8000-000000000102', 'KG-TURM-200',   'Turmeric Powder 200 g',         'Discontinued pack size.',            'Spices',          '{"weight": "200 g"}'),
    ('d0c0a000-0000-4000-8000-000000000207', 'd0c0a000-0000-4000-8000-000000000103', 'MV-PARA-500',   'Paracetamol 500 mg, 10 tablets', 'Fever and pain relief.',             'Pharmaceuticals', '{"strength": "500 mg", "pack": "10 tablets"}'),
    ('d0c0a000-0000-4000-8000-000000000208', 'd0c0a000-0000-4000-8000-000000000103', 'MV-VITD-60K',   'Vitamin D3 60K, 4 capsules',    'Weekly vitamin D3 supplement.',      'Pharmaceuticals', '{"strength": "60000 IU", "pack": "4 capsules"}'),
    ('d0c0a000-0000-4000-8000-000000000209', 'd0c0a000-0000-4000-8000-000000000103', 'MV-ORS-21',     'ORS Sachet 21 g',               'Oral rehydration salts.',            'Pharmaceuticals', '{"weight": "21 g"}'),
    ('d0c0a000-0000-4000-8000-000000000210', 'd0c0a000-0000-4000-8000-000000000104', 'LU-SERUM-30',   'Vitamin C Serum 30 ml',         'Brightening face serum.',            'Cosmetics',       '{"volume": "30 ml"}'),
    ('d0c0a000-0000-4000-8000-000000000211', 'd0c0a000-0000-4000-8000-000000000104', 'LU-SPF50-50',   'Sunscreen SPF 50, 50 ml',       'Broad spectrum, matte finish.',      'Cosmetics',       '{"volume": "50 ml"}'),
    ('d0c0a000-0000-4000-8000-000000000212', 'd0c0a000-0000-4000-8000-000000000105', 'VX-CHG-65W',    '65 W USB-C Charger',            'GaN fast charger.',                  'Electronics',     '{"power": "65 W"}'),
    ('d0c0a000-0000-4000-8000-000000000213', 'd0c0a000-0000-4000-8000-000000000105', 'VX-PB-20K',     'Power Bank 20000 mAh',          'Dual USB-C power bank.',             'Electronics',     '{"capacity": "20000 mAh"}'),
    ('d0c0a000-0000-4000-8000-000000000214', 'd0c0a000-0000-4000-8000-000000000106', 'RT-BRAKE-F',    'Front Brake Pads',              'Ceramic pads, hatchbacks.',          'Automotive',      '{"position": "front"}'),
    ('d0c0a000-0000-4000-8000-000000000215', 'd0c0a000-0000-4000-8000-000000000106', 'RT-OILF-01',    'Oil Filter',                    'Spin-on oil filter.',                'Automotive',      '{}'),
    ('d0c0a000-0000-4000-8000-000000000216', 'd0c0a000-0000-4000-8000-000000000107', 'OM-GHEE-1L',    'Desi Ghee 1 L',                 'Cow ghee in a jar.',                 'Dairy',           '{"volume": "1 L"}'),
    ('d0c0a000-0000-4000-8000-000000000217', 'd0c0a000-0000-4000-8000-000000000107', 'OM-PANEER-200', 'Fresh Paneer 200 g',            'Not yet labelled.',                  'Dairy',           '{"weight": "200 g"}')
ON CONFLICT DO NOTHING;

-- Expiry dates stay ahead of today, so labels can be generated for them (fn_create_code_job refuses
-- an expired batch) on any later run.
INSERT INTO public.product_batches (batch_id, product_id, batch_number, manufacturing_date, expiry_date,
                                    manufacturing_location) VALUES
    ('d0c0a000-0000-4000-8000-000000000301', 'd0c0a000-0000-4000-8000-000000000201', 'MR-2611-A', DATE '2026-11-05', greatest(DATE '2028-11-04', current_date + 365), 'Jorhat, Assam'),
    ('d0c0a000-0000-4000-8000-000000000302', 'd0c0a000-0000-4000-8000-000000000201', 'MR-2612-B', DATE '2026-12-02', greatest(DATE '2028-12-01', current_date + 365), 'Jorhat, Assam'),
    ('d0c0a000-0000-4000-8000-000000000303', 'd0c0a000-0000-4000-8000-000000000202', 'MR-2611-G', DATE '2026-11-12', greatest(DATE '2028-05-11', current_date + 365), 'Darjeeling, West Bengal'),
    ('d0c0a000-0000-4000-8000-000000000304', 'd0c0a000-0000-4000-8000-000000000203', 'MR-2612-M', DATE '2026-12-08', greatest(DATE '2028-06-07', current_date + 365), 'Kolkata, West Bengal'),
    ('d0c0a000-0000-4000-8000-000000000305', 'd0c0a000-0000-4000-8000-000000000204', 'KG-SF-2610', DATE '2026-10-20', greatest(DATE '2029-10-19', current_date + 365), 'Pampore, Jammu and Kashmir'),
    ('d0c0a000-0000-4000-8000-000000000306', 'd0c0a000-0000-4000-8000-000000000205', 'KG-GM-2611', DATE '2026-11-15', greatest(DATE '2027-11-14', current_date + 365), 'Unjha, Gujarat'),
    ('d0c0a000-0000-4000-8000-000000000307', 'd0c0a000-0000-4000-8000-000000000206', 'KG-TU-2609', DATE '2026-09-01', greatest(DATE '2027-08-31', current_date + 365), 'Erode, Tamil Nadu'),
    ('d0c0a000-0000-4000-8000-000000000308', 'd0c0a000-0000-4000-8000-000000000207', 'MVP2611A', DATE '2026-11-01', greatest(DATE '2029-10-31', current_date + 365), 'Baddi, Himachal Pradesh'),
    ('d0c0a000-0000-4000-8000-000000000309', 'd0c0a000-0000-4000-8000-000000000207', 'MVP2612B', DATE '2026-12-01', greatest(DATE '2029-11-30', current_date + 365), 'Baddi, Himachal Pradesh'),
    ('d0c0a000-0000-4000-8000-000000000310', 'd0c0a000-0000-4000-8000-000000000208', 'MVD2611A', DATE '2026-11-10', greatest(DATE '2028-11-09', current_date + 365), 'Hyderabad, Telangana'),
    ('d0c0a000-0000-4000-8000-000000000311', 'd0c0a000-0000-4000-8000-000000000209', 'MVO2610A', DATE '2026-10-05', greatest(DATE '2028-10-04', current_date + 365), 'Hyderabad, Telangana'),
    ('d0c0a000-0000-4000-8000-000000000312', 'd0c0a000-0000-4000-8000-000000000209', 'MVO2611B', DATE '2026-11-05', greatest(DATE '2028-11-04', current_date + 365), 'Hyderabad, Telangana'),
    ('d0c0a000-0000-4000-8000-000000000313', 'd0c0a000-0000-4000-8000-000000000210', 'LU-S-2611', DATE '2026-11-18', greatest(DATE '2028-05-17', current_date + 365), 'Navi Mumbai, Maharashtra'),
    ('d0c0a000-0000-4000-8000-000000000314', 'd0c0a000-0000-4000-8000-000000000211', 'LU-U-2611', DATE '2026-11-22', greatest(DATE '2028-11-21', current_date + 365), 'Navi Mumbai, Maharashtra'),
    ('d0c0a000-0000-4000-8000-000000000315', 'd0c0a000-0000-4000-8000-000000000212', 'VX-C-2612', DATE '2026-12-03', NULL, 'Noida, Uttar Pradesh'),
    ('d0c0a000-0000-4000-8000-000000000316', 'd0c0a000-0000-4000-8000-000000000213', 'VX-P-2611', DATE '2026-11-25', NULL, 'Noida, Uttar Pradesh'),
    ('d0c0a000-0000-4000-8000-000000000317', 'd0c0a000-0000-4000-8000-000000000214', 'RT-B-2608', DATE '2026-08-14', NULL, 'Chennai, Tamil Nadu'),
    ('d0c0a000-0000-4000-8000-000000000318', 'd0c0a000-0000-4000-8000-000000000215', 'RT-O-2608', DATE '2026-08-20', NULL, 'Chennai, Tamil Nadu'),
    ('d0c0a000-0000-4000-8000-000000000319', 'd0c0a000-0000-4000-8000-000000000216', 'OM-G-2611', DATE '2026-11-28', greatest(DATE '2027-11-27', current_date + 365), 'Anand, Gujarat'),
    ('d0c0a000-0000-4000-8000-000000000320', 'd0c0a000-0000-4000-8000-000000000217', 'OM-P-2612', DATE '2026-12-15', greatest(DATE '2027-01-14', current_date + 30), 'Anand, Gujarat')
ON CONFLICT DO NOTHING;
