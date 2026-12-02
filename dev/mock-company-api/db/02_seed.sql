-- Seed data: 8 regions, 16 sales reps, 240 customers, 30 products and about
-- 3,600 orders from January 2025 to November 2026. setseed() makes the data
-- the same on every machine, so everyone gets the same answers.

SELECT setseed(0.42);

INSERT INTO sales.regions (region_id, region_name, zone) VALUES
    (1, 'Kerala',       'South'),
    (2, 'Karnataka',    'South'),
    (3, 'Tamil Nadu',   'South'),
    (4, 'Telangana',    'South'),
    (5, 'Maharashtra',  'West'),
    (6, 'Gujarat',      'West'),
    (7, 'Delhi',        'North'),
    (8, 'West Bengal',  'East');

INSERT INTO sales.sales_reps (sales_rep_id, full_name, email, region_id, hire_date, is_active) VALUES
    (1,  'Anjali Menon',     'anjali.menon@acme-retail.example',     1, '2021-04-12', true),
    (2,  'Rahul Nair',       'rahul.nair@acme-retail.example',       1, '2023-01-09', true),
    (3,  'Kiran Gowda',      'kiran.gowda@acme-retail.example',      2, '2020-08-03', true),
    (4,  'Divya Rao',        'divya.rao@acme-retail.example',        2, '2022-06-20', true),
    (5,  'Arun Kumar',       'arun.kumar@acme-retail.example',       3, '2019-11-18', true),
    (6,  'Meena Subramanian','meena.s@acme-retail.example',          3, '2024-02-05', true),
    (7,  'Srinivas Reddy',   'srinivas.reddy@acme-retail.example',   4, '2021-09-27', true),
    (8,  'Lakshmi Prasad',   'lakshmi.prasad@acme-retail.example',   4, '2025-03-10', true),
    (9,  'Rohan Deshmukh',   'rohan.deshmukh@acme-retail.example',   5, '2018-05-14', true),
    (10, 'Sneha Kulkarni',   'sneha.kulkarni@acme-retail.example',   5, '2022-10-03', true),
    (11, 'Hardik Patel',     'hardik.patel@acme-retail.example',     6, '2020-01-20', true),
    (12, 'Nisha Shah',       'nisha.shah@acme-retail.example',       6, '2023-07-17', false),
    (13, 'Amit Sharma',      'amit.sharma@acme-retail.example',      7, '2019-03-04', true),
    (14, 'Pooja Verma',      'pooja.verma@acme-retail.example',      7, '2024-08-26', true),
    (15, 'Sourav Banerjee',  'sourav.banerjee@acme-retail.example',  8, '2021-12-06', true),
    (16, 'Riya Chatterjee',  'riya.chatterjee@acme-retail.example',  8, '2025-06-02', true);

INSERT INTO sales.products (product_id, product_name, category, brand, unit_price, unit_cost) VALUES
    (1,  'Galaxy A55 Smartphone',          'Electronics',     'Samsung',  32999.00, 26500.00),
    (2,  'Redmi Note 13 Pro',              'Electronics',     'Xiaomi',   24999.00, 19800.00),
    (3,  'iPhone 15 128GB',                'Electronics',     'Apple',    69900.00, 61000.00),
    (4,  'IdeaPad Slim 3 Laptop',          'Electronics',     'Lenovo',   45990.00, 38200.00),
    (5,  'Pavilion 15 Laptop',             'Electronics',     'HP',       58990.00, 49500.00),
    (6,  'Rockerz 450 Headphones',         'Electronics',     'boAt',      1499.00,   820.00),
    (7,  'Smart TV 43 inch 4K',            'Electronics',     'Sony',     42990.00, 35400.00),
    (8,  'Double Door Refrigerator 340L',  'Home Appliances', 'LG',       38990.00, 31200.00),
    (9,  'Front Load Washing Machine 7kg', 'Home Appliances', 'Bosch',    33490.00, 26900.00),
    (10, 'Split AC 1.5 Ton',               'Home Appliances', 'Voltas',   36990.00, 29800.00),
    (11, 'Mixer Grinder 750W',             'Home Appliances', 'Preethi',   4299.00,  2950.00),
    (12, 'Microwave Oven 28L',             'Home Appliances', 'IFB',      13990.00, 10600.00),
    (13, 'Water Purifier RO+UV',           'Home Appliances', 'Kent',     16490.00, 11900.00),
    (14, 'Ceiling Fan 1200mm',             'Home Appliances', 'Havells',   2899.00,  1980.00),
    (15, 'Office Chair Ergonomic',         'Furniture',       'Green Soul', 12499.00, 8300.00),
    (16, 'Study Table Engineered Wood',    'Furniture',       'Nilkamal',  6999.00,  4400.00),
    (17, '3 Seater Fabric Sofa',           'Furniture',       'Urban Ladder', 34999.00, 24500.00),
    (18, 'Queen Bed with Storage',         'Furniture',       'Wakefit',  27999.00, 19900.00),
    (19, 'Bookshelf 5 Tier',               'Furniture',       'Nilkamal',  5499.00,  3600.00),
    (20, 'Running Shoes',                  'Fashion',         'Puma',      4999.00,  2600.00),
    (21, 'Cotton Kurta Set',               'Fashion',         'Fabindia',  2499.00,  1250.00),
    (22, 'Denim Jeans Slim Fit',           'Fashion',         'Levis',     3299.00,  1700.00),
    (23, 'Silk Saree Kanchipuram',         'Fashion',         'Nalli',    18999.00, 12800.00),
    (24, 'Analog Wrist Watch',             'Fashion',         'Titan',     6995.00,  4100.00),
    (25, 'Basmati Rice 5kg',               'Grocery',         'India Gate',  749.00,   560.00),
    (26, 'Sunflower Oil 5L',               'Grocery',         'Fortune',     899.00,   720.00),
    (27, 'Filter Coffee Powder 500g',      'Grocery',         'Bru',         379.00,   250.00),
    (28, 'Assam Tea 1kg',                  'Grocery',         'Tata Tea',    549.00,   390.00),
    (29, 'Dry Fruits Gift Box 1kg',        'Grocery',         'Happilo',    1299.00,   820.00),
    (30, 'Pressure Cooker 5L',             'Kitchen',         'Prestige',   2799.00,  1850.00);

-- Customers: Retail customers are people, SMB and Enterprise are companies.
INSERT INTO sales.customers (customer_id, customer_name, segment, city, region_id, email, phone, signup_date)
SELECT
    g AS customer_id,
    CASE seg
        WHEN 'Retail' THEN fn || ' ' || ln
        ELSE ln || ' ' || (ARRAY['Traders', 'Enterprises', 'Retail Pvt Ltd', 'Distributors', 'Technologies', 'Stores', 'Industries', 'Mart'])[1 + (g % 8)]
    END AS customer_name,
    seg,
    city,
    region_id,
    lower(replace(fn || '.' || ln, ' ', '')) || g || '@example.com' AS email,
    '+91 9' || lpad((floor(random() * 1000000000))::bigint::text, 9, '0') AS phone,
    DATE '2022-01-01' + (floor(random() * 1400))::int AS signup_date
FROM (
    SELECT
        g,
        (ARRAY['Aarav','Vivaan','Aditya','Ishaan','Arjun','Sai','Ananya','Diya','Aadhya','Kavya','Meera','Nikhil','Priya','Rohit','Sanjay','Neha','Vikram','Deepa','Manoj','Swathi'])[1 + floor(random() * 20)::int] AS fn,
        (ARRAY['Pillai','Iyer','Nair','Reddy','Gupta','Joshi','Mehta','Das','Sen','Singh','Kapoor','Menon','Varghese','Thomas','Hegde','Shetty','Bose','Agarwal','Naidu','Kurian'])[1 + floor(random() * 20)::int] AS ln,
        CASE WHEN random() < 0.62 THEN 'Retail' WHEN random() < 0.75 THEN 'SMB' ELSE 'Enterprise' END AS seg,
        r.region_id,
        r.city
    FROM generate_series(1, 240) AS g
    CROSS JOIN LATERAL (
        SELECT region_id, city FROM (VALUES
            (1, 'Kochi'), (1, 'Thiruvananthapuram'), (1, 'Kozhikode'),
            (2, 'Bengaluru'), (2, 'Mysuru'), (2, 'Mangaluru'),
            (3, 'Chennai'), (3, 'Coimbatore'), (3, 'Madurai'),
            (4, 'Hyderabad'), (4, 'Warangal'),
            (5, 'Mumbai'), (5, 'Pune'), (5, 'Nagpur'),
            (6, 'Ahmedabad'), (6, 'Surat'),
            (7, 'New Delhi'), (7, 'Dwarka'),
            (8, 'Kolkata'), (8, 'Siliguri')
        ) AS c (region_id, city)
        ORDER BY random() + g * 0  -- re-evaluated per row
        LIMIT 1
    ) AS r
) AS base;

-- Orders: about 5 per day on average, with a festive-season bump in October and November.
INSERT INTO sales.orders (order_id, customer_id, sales_rep_id, order_date, status, channel, payment_method)
SELECT
    row_number() OVER (ORDER BY d, n) AS order_id,
    c.customer_id,
    (SELECT sr.sales_rep_id FROM sales.sales_reps sr
      WHERE sr.region_id = c.region_id ORDER BY sr.sales_rep_id
      OFFSET (n % 2) LIMIT 1) AS sales_rep_id,
    d AS order_date,
    CASE
        WHEN d > DATE '2026-11-20' AND random() < 0.6 THEN (ARRAY['placed', 'shipped'])[1 + floor(random() * 2)::int]
        WHEN random() < 0.07 THEN 'cancelled'
        WHEN random() < 0.04 THEN 'returned'
        ELSE 'delivered'
    END AS status,
    (ARRAY['online', 'online', 'online', 'store', 'store', 'partner'])[1 + floor(random() * 6)::int] AS channel,
    (ARRAY['UPI', 'UPI', 'UPI', 'Credit Card', 'Debit Card', 'Net Banking', 'Cash on Delivery'])[1 + floor(random() * 7)::int] AS payment_method
FROM generate_series(DATE '2025-01-01', DATE '2026-11-30', INTERVAL '1 day') AS days (dt)
CROSS JOIN LATERAL (SELECT dt::date AS d) AS dd
CROSS JOIN LATERAL generate_series(1, 2 + floor(random() * (CASE WHEN extract(month FROM dt) IN (10, 11) THEN 8 ELSE 5 END))::int) AS n
CROSS JOIN LATERAL (SELECT 1 + floor(random() * 240)::int + n * 0 AS pick) AS rc
JOIN sales.customers c ON c.customer_id = rc.pick;

-- Order lines: 1 to 3 products per order, cheaper categories more often.
INSERT INTO sales.order_items (order_item_id, order_id, product_id, quantity, unit_price, discount_pct, line_total)
SELECT
    row_number() OVER (ORDER BY o.order_id, k) AS order_item_id,
    o.order_id,
    p.product_id,
    q.quantity,
    p.unit_price,
    q.discount_pct,
    round(p.unit_price * q.quantity * (1 - q.discount_pct / 100), 2) AS line_total
FROM sales.orders o
CROSS JOIN LATERAL generate_series(1, 1 + floor(random() * 3)::int + o.order_id * 0) AS k
CROSS JOIN LATERAL (
    SELECT (ARRAY[25,26,27,28,29,30,6,11,14,20,21,22,24,19,16,
                  1,2,4,6,7,12,13,15,25,27,30,21,20,3,5,
                  8,9,10,17,18,23])[1 + floor(random() * 36)::int + k * 0] AS pick
) AS rp
JOIN sales.products p ON p.product_id = rp.pick
CROSS JOIN LATERAL (
    SELECT
        CASE WHEN p.unit_price < 3000 THEN 1 + floor(random() * 4)::int ELSE 1 END AS quantity,
        (ARRAY[0, 0, 0, 5, 10, 15])[1 + floor(random() * 6)::int + k * 0]::numeric AS discount_pct
) AS q;

UPDATE sales.orders o
SET total_amount = s.total
FROM (SELECT order_id, sum(line_total) AS total FROM sales.order_items GROUP BY order_id) AS s
WHERE s.order_id = o.order_id;

ANALYZE;
