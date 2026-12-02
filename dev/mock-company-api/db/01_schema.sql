-- Mock "Acme Retail India" business database, used only to test OpsPilot locally.
-- Everything lives in the PostgreSQL schema "sales", which matches
-- "schema_name": "sales" in opspilot-schema-import.json.

CREATE SCHEMA IF NOT EXISTS sales;

CREATE TABLE sales.regions (
    region_id    integer      PRIMARY KEY,
    region_name  varchar(50)  NOT NULL UNIQUE,
    zone         varchar(20)  NOT NULL,
    country      varchar(50)  NOT NULL DEFAULT 'India'
);

CREATE TABLE sales.sales_reps (
    sales_rep_id integer      PRIMARY KEY,
    full_name    varchar(100) NOT NULL,
    email        varchar(255) NOT NULL,
    region_id    integer      NOT NULL REFERENCES sales.regions (region_id),
    hire_date    date         NOT NULL,
    is_active    boolean      NOT NULL DEFAULT true
);

CREATE TABLE sales.customers (
    customer_id   integer      PRIMARY KEY,
    customer_name varchar(200) NOT NULL,
    segment       varchar(20)  NOT NULL CHECK (segment IN ('Retail', 'SMB', 'Enterprise')),
    city          varchar(100) NOT NULL,
    region_id     integer      NOT NULL REFERENCES sales.regions (region_id),
    email         varchar(255) NOT NULL,
    phone         varchar(20),
    signup_date   date         NOT NULL
);

CREATE TABLE sales.products (
    product_id   integer       PRIMARY KEY,
    product_name varchar(200)  NOT NULL,
    category     varchar(50)   NOT NULL,
    brand        varchar(50)   NOT NULL,
    unit_price   numeric(12,2) NOT NULL,
    unit_cost    numeric(12,2) NOT NULL,
    is_active    boolean       NOT NULL DEFAULT true
);

CREATE TABLE sales.orders (
    order_id      integer       PRIMARY KEY,
    customer_id   integer       NOT NULL REFERENCES sales.customers (customer_id),
    sales_rep_id  integer       NOT NULL REFERENCES sales.sales_reps (sales_rep_id),
    order_date    date          NOT NULL,
    status        varchar(20)   NOT NULL CHECK (status IN ('placed', 'shipped', 'delivered', 'cancelled', 'returned')),
    channel       varchar(20)   NOT NULL CHECK (channel IN ('online', 'store', 'partner')),
    payment_method varchar(20)  NOT NULL,
    total_amount  numeric(12,2) NOT NULL DEFAULT 0
);

CREATE TABLE sales.order_items (
    order_item_id integer       PRIMARY KEY,
    order_id      integer       NOT NULL REFERENCES sales.orders (order_id),
    product_id    integer       NOT NULL REFERENCES sales.products (product_id),
    quantity      integer       NOT NULL CHECK (quantity > 0),
    unit_price    numeric(12,2) NOT NULL,
    discount_pct  numeric(5,2)  NOT NULL DEFAULT 0,
    line_total    numeric(12,2) NOT NULL
);

CREATE INDEX orders_customer_idx ON sales.orders (customer_id);
CREATE INDEX orders_date_idx ON sales.orders (order_date);
CREATE INDEX order_items_order_idx ON sales.order_items (order_id);
CREATE INDEX order_items_product_idx ON sales.order_items (product_id);
