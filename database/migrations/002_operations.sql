-- 002_operations.sql
-- Restaurant operations schema: roles, restaurant settings, catalogue,
-- customers, dining tables, register shifts, orders, payments, inventory,
-- purchases and expenses.

-- ---------------------------------------------------------------------------
-- Roles and permissions
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS roles (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    code        TEXT    NOT NULL UNIQUE,
    name        TEXT    NOT NULL,
    description TEXT    NOT NULL DEFAULT '',
    permissions TEXT    NOT NULL DEFAULT '[]',
    is_system   INTEGER NOT NULL DEFAULT 1 CHECK (is_system IN (0, 1)),
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);

INSERT OR IGNORE INTO roles (code, name, description, permissions) VALUES
('admin', 'Administrator', 'Full access to every module and setting',
 '["dashboard.view","pos.use","orders.manage","sales.view","sales.void","products.manage","customers.manage","shifts.manage","users.manage","settings.manage","reports.view"]'),
('manager', 'Manager', 'Runs daily operations, catalogue, customers and register',
 '["dashboard.view","pos.use","orders.manage","sales.view","sales.void","products.manage","customers.manage","shifts.manage","reports.view"]'),
('cashier', 'Cashier', 'Takes orders, payments and manages the register shift',
 '["dashboard.view","pos.use","orders.manage","sales.view","customers.manage","shifts.manage"]'),
('kitchen', 'Kitchen Staff', 'Views the dashboard and open orders',
 '["dashboard.view"]'),
('accountant', 'Accountant', 'Reviews sales records and reports',
 '["dashboard.view","sales.view","reports.view"]');

-- ---------------------------------------------------------------------------
-- Restaurant settings (key/value)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS settings (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

INSERT OR IGNORE INTO settings (key, value) VALUES
('restaurant_name', 'ForgePOS Restaurant'),
('restaurant_address', ''),
('restaurant_phone', ''),
('restaurant_logo', ''),
('currency_code', 'PKR'),
('currency_symbol', 'Rs.'),
('tax_enabled', '0'),
('tax_percent', '0'),
('receipt_footer', 'Thank you for dining with us!'),
('receipt_width', '80'),
('backup_location', ''),
('auto_close_enabled', '0'),
('closing_time', '23:59'),
('auto_close_grace_minutes', '15');

-- ---------------------------------------------------------------------------
-- Catalogue: categories and products
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS categories (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT    NOT NULL COLLATE NOCASE UNIQUE,
    sort_order INTEGER NOT NULL DEFAULT 0,
    is_active  INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);

INSERT OR IGNORE INTO categories (name, sort_order) VALUES
('Burgers', 1),
('Pizza', 2),
('Sandwiches', 3),
('Fries & Sides', 4),
('Drinks', 5),
('Desserts', 6);

CREATE TABLE IF NOT EXISTS products (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    sku            TEXT    NOT NULL UNIQUE,
    name           TEXT    NOT NULL,
    description    TEXT    NOT NULL DEFAULT '',
    category_id    INTEGER REFERENCES categories (id) ON DELETE SET NULL,
    price_paisa    INTEGER NOT NULL CHECK (price_paisa >= 0),
    stock_quantity INTEGER NOT NULL DEFAULT 0,
    is_active      INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE INDEX IF NOT EXISTS idx_products_category ON products (category_id);
CREATE INDEX IF NOT EXISTS idx_products_name ON products (name);

-- ---------------------------------------------------------------------------
-- Customers
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS customers (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT    NOT NULL,
    phone         TEXT    NOT NULL DEFAULT '',
    address       TEXT    NOT NULL DEFAULT '',
    notes         TEXT    NOT NULL DEFAULT '',
    balance_paisa INTEGER NOT NULL DEFAULT 0,
    is_active     INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    is_default    INTEGER NOT NULL DEFAULT 0 CHECK (is_default IN (0, 1)),
    created_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE INDEX IF NOT EXISTS idx_customers_phone ON customers (phone);
CREATE INDEX IF NOT EXISTS idx_customers_name ON customers (name);

INSERT OR IGNORE INTO customers (id, name, phone, address, notes, is_default)
VALUES (1, 'Walk-in Customer', '', '', 'Default counter customer', 1);

-- ---------------------------------------------------------------------------
-- Dining tables
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dining_tables (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT    NOT NULL UNIQUE,
    capacity   INTEGER NOT NULL DEFAULT 4 CHECK (capacity > 0),
    is_active  INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);

INSERT OR IGNORE INTO dining_tables (name, capacity) VALUES
('T-01', 4), ('T-02', 4), ('T-03', 4), ('T-04', 4),
('T-05', 6), ('T-06', 6), ('T-07', 2), ('T-08', 2);

-- ---------------------------------------------------------------------------
-- Register shifts and cash movements
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS shifts (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    opened_by           INTEGER NOT NULL REFERENCES users (id),
    opened_at           TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    opening_cash_paisa  INTEGER NOT NULL DEFAULT 0 CHECK (opening_cash_paisa >= 0),
    closed_by           INTEGER REFERENCES users (id),
    closed_at           TEXT,
    expected_cash_paisa INTEGER,
    counted_cash_paisa  INTEGER,
    difference_paisa    INTEGER,
    closing_note        TEXT    NOT NULL DEFAULT '',
    close_reason        TEXT    NOT NULL DEFAULT '',
    status              TEXT    NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed', 'auto_closed'))
);

-- Only one register shift may be open at a time on this terminal.
CREATE UNIQUE INDEX IF NOT EXISTS idx_shifts_one_open ON shifts (status) WHERE status = 'open';
CREATE INDEX IF NOT EXISTS idx_shifts_opened_at ON shifts (opened_at);

CREATE TABLE IF NOT EXISTS cash_movements (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    shift_id      INTEGER NOT NULL REFERENCES shifts (id) ON DELETE CASCADE,
    movement_type TEXT    NOT NULL CHECK (movement_type IN ('sale', 'expense', 'refund', 'deposit', 'withdrawal')),
    amount_paisa  INTEGER NOT NULL,
    reference_type TEXT,
    reference_id  INTEGER,
    note          TEXT    NOT NULL DEFAULT '',
    created_by    INTEGER REFERENCES users (id),
    created_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE INDEX IF NOT EXISTS idx_cash_movements_shift ON cash_movements (shift_id);

-- ---------------------------------------------------------------------------
-- Orders, order items and payments
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS orders (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    order_no            TEXT UNIQUE,
    invoice_no          TEXT UNIQUE,
    order_type          TEXT    NOT NULL CHECK (order_type IN ('takeaway', 'delivery', 'dine_in')),
    status              TEXT    NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'completed', 'cancelled')),
    table_id            INTEGER REFERENCES dining_tables (id) ON DELETE SET NULL,
    customer_id         INTEGER REFERENCES customers (id),
    customer_name       TEXT    NOT NULL DEFAULT '',
    customer_phone      TEXT    NOT NULL DEFAULT '',
    delivery_address    TEXT    NOT NULL DEFAULT '',
    delivery_charge_paisa INTEGER NOT NULL DEFAULT 0 CHECK (delivery_charge_paisa >= 0),
    notes               TEXT    NOT NULL DEFAULT '',
    subtotal_paisa      INTEGER NOT NULL DEFAULT 0,
    discount_paisa      INTEGER NOT NULL DEFAULT 0 CHECK (discount_paisa >= 0),
    tax_paisa           INTEGER NOT NULL DEFAULT 0,
    total_paisa         INTEGER NOT NULL DEFAULT 0,
    paid_paisa          INTEGER NOT NULL DEFAULT 0,
    due_paisa           INTEGER NOT NULL DEFAULT 0,
    shift_id            INTEGER REFERENCES shifts (id),
    created_by          INTEGER NOT NULL REFERENCES users (id),
    created_at          TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at          TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    completed_at        TEXT,
    cancelled_at        TEXT,
    cancel_reason       TEXT    NOT NULL DEFAULT '',
    payment_summary     TEXT    NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_orders_status ON orders (status);
CREATE INDEX IF NOT EXISTS idx_orders_type ON orders (order_type);
CREATE INDEX IF NOT EXISTS idx_orders_completed_at ON orders (completed_at);
CREATE INDEX IF NOT EXISTS idx_orders_customer ON orders (customer_id);
-- One table can only carry one open order.
CREATE UNIQUE INDEX IF NOT EXISTS idx_orders_one_open_table
    ON orders (table_id) WHERE status = 'open' AND table_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS order_items (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id         INTEGER NOT NULL REFERENCES orders (id) ON DELETE CASCADE,
    product_id       INTEGER REFERENCES products (id) ON DELETE SET NULL,
    product_name     TEXT    NOT NULL,
    sku              TEXT    NOT NULL DEFAULT '',
    unit_price_paisa INTEGER NOT NULL CHECK (unit_price_paisa >= 0),
    quantity         INTEGER NOT NULL CHECK (quantity > 0),
    line_total_paisa INTEGER NOT NULL CHECK (line_total_paisa >= 0),
    notes            TEXT    NOT NULL DEFAULT '',
    created_at       TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE INDEX IF NOT EXISTS idx_order_items_order ON order_items (order_id);
CREATE INDEX IF NOT EXISTS idx_order_items_product ON order_items (product_id);

CREATE TABLE IF NOT EXISTS payments (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id       INTEGER NOT NULL REFERENCES orders (id) ON DELETE CASCADE,
    method         TEXT    NOT NULL CHECK (method IN ('cash', 'card', 'bank', 'credit')),
    amount_paisa   INTEGER NOT NULL CHECK (amount_paisa > 0),
    reference      TEXT    NOT NULL DEFAULT '',
    received_paisa INTEGER,
    change_paisa   INTEGER NOT NULL DEFAULT 0,
    shift_id       INTEGER REFERENCES shifts (id),
    created_by     INTEGER NOT NULL REFERENCES users (id),
    created_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE INDEX IF NOT EXISTS idx_payments_order ON payments (order_id);
CREATE INDEX IF NOT EXISTS idx_payments_shift ON payments (shift_id);

-- ---------------------------------------------------------------------------
-- Inventory movements (stock ledger)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS inventory_movements (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id     INTEGER NOT NULL REFERENCES products (id) ON DELETE CASCADE,
    change_qty     INTEGER NOT NULL,
    quantity_after INTEGER NOT NULL,
    reason         TEXT    NOT NULL CHECK (reason IN ('opening', 'sale', 'purchase', 'adjustment')),
    reference_type TEXT,
    reference_id   INTEGER,
    note           TEXT    NOT NULL DEFAULT '',
    user_id        INTEGER REFERENCES users (id),
    created_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE INDEX IF NOT EXISTS idx_inventory_product ON inventory_movements (product_id);

-- ---------------------------------------------------------------------------
-- Purchases and expenses (records for upcoming modules and reporting)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS purchases (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    purchase_no   TEXT UNIQUE,
    supplier_name TEXT    NOT NULL,
    invoice_ref   TEXT    NOT NULL DEFAULT '',
    total_paisa   INTEGER NOT NULL DEFAULT 0 CHECK (total_paisa >= 0),
    paid_paisa    INTEGER NOT NULL DEFAULT 0 CHECK (paid_paisa >= 0),
    notes         TEXT    NOT NULL DEFAULT '',
    status        TEXT    NOT NULL DEFAULT 'posted' CHECK (status IN ('posted', 'void')),
    created_by    INTEGER REFERENCES users (id),
    created_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS purchase_items (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    purchase_id      INTEGER NOT NULL REFERENCES purchases (id) ON DELETE CASCADE,
    description      TEXT    NOT NULL,
    quantity         INTEGER NOT NULL DEFAULT 1 CHECK (quantity > 0),
    unit_cost_paisa  INTEGER NOT NULL DEFAULT 0 CHECK (unit_cost_paisa >= 0),
    line_total_paisa INTEGER NOT NULL DEFAULT 0 CHECK (line_total_paisa >= 0)
);

CREATE TABLE IF NOT EXISTS expenses (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    category     TEXT    NOT NULL,
    description  TEXT    NOT NULL,
    amount_paisa INTEGER NOT NULL CHECK (amount_paisa > 0),
    paid_from    TEXT    NOT NULL DEFAULT 'cash' CHECK (paid_from IN ('cash', 'bank')),
    shift_id     INTEGER REFERENCES shifts (id),
    created_by   INTEGER REFERENCES users (id),
    created_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE INDEX IF NOT EXISTS idx_expenses_created_at ON expenses (created_at);
