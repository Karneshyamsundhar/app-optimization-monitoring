-- Each index exists because profiling showed a query that needed it.
-- PostgreSQL indexes primary keys automatically, but not foreign keys.

-- Find a customer by email, ignoring case.
CREATE UNIQUE INDEX IF NOT EXISTS ix_customers_email ON customers (lower(email));

-- One customer's orders, newest first: finds the rows already sorted.
CREATE INDEX IF NOT EXISTS ix_orders_customer_created ON orders (customer_id, created_at DESC, id DESC);

-- Orders in one status, newest first.
CREATE INDEX IF NOT EXISTS ix_orders_status_created ON orders (status, created_at DESC, id DESC);

-- All orders newest first, and the date range in the top products report.
CREATE INDEX IF NOT EXISTS ix_orders_created ON orders (created_at DESC, id DESC);

-- The items of an order. INCLUDE lets reports read the index without visiting the table.
CREATE INDEX IF NOT EXISTS ix_order_items_order ON order_items (order_id) INCLUDE (product_id, quantity, unit_price);
