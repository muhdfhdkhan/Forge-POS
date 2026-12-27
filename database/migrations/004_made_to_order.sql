-- 004_made_to_order.sql
-- Made-to-order products (for example pizzas) are prepared fresh for each
-- order and do not track stock. They never block a sale when stock is zero
-- and are excluded from stock deductions, low-stock alerts and stock reports.

ALTER TABLE products
    ADD COLUMN made_to_order INTEGER NOT NULL DEFAULT 0 CHECK (made_to_order IN (0, 1));
