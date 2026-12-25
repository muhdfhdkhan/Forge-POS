-- 003_operations_expansion.sql
-- Purchases, suppliers and expenses expansion; udhaar ledgers (customer and
-- employee advances); printing jobs; backup history; and settings for
-- printing, scheduled backups and activation e-mail delivery.

-- ---------------------------------------------------------------------------
-- Suppliers
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS suppliers (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    name           TEXT    NOT NULL COLLATE NOCASE UNIQUE,
    contact_person TEXT    NOT NULL DEFAULT '',
    phone          TEXT    NOT NULL DEFAULT '',
    address        TEXT    NOT NULL DEFAULT '',
    notes          TEXT    NOT NULL DEFAULT '',
    is_active      INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- ---------------------------------------------------------------------------
-- Purchases / purchase items / expenses / users: new optional columns
-- ---------------------------------------------------------------------------
ALTER TABLE purchases ADD COLUMN supplier_id INTEGER REFERENCES suppliers (id);
ALTER TABLE purchases ADD COLUMN paid_from TEXT NOT NULL DEFAULT 'cash'
    CHECK (paid_from IN ('cash', 'bank', 'credit'));
ALTER TABLE purchases ADD COLUMN posted_at TEXT;
ALTER TABLE purchases ADD COLUMN void_reason TEXT NOT NULL DEFAULT '';
ALTER TABLE purchases ADD COLUMN voided_at TEXT;

ALTER TABLE purchase_items ADD COLUMN product_id INTEGER REFERENCES products (id);
ALTER TABLE purchase_items ADD COLUMN unit TEXT NOT NULL DEFAULT 'pcs';

ALTER TABLE expenses ADD COLUMN payee TEXT NOT NULL DEFAULT '';
ALTER TABLE expenses ADD COLUMN notes TEXT NOT NULL DEFAULT '';

ALTER TABLE users ADD COLUMN advance_balance_paisa INTEGER NOT NULL DEFAULT 0;

-- ---------------------------------------------------------------------------
-- Customer udhaar ledger
-- Amounts are signed from the customer's point of view: a charge (credit sale)
-- increases what the customer owes (positive); a payment reduces it (negative).
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS customer_ledger (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id         INTEGER NOT NULL REFERENCES customers (id),
    entry_type          TEXT    NOT NULL
                        CHECK (entry_type IN ('opening', 'credit_sale', 'payment', 'adjustment', 'reopen')),
    amount_paisa        INTEGER NOT NULL,
    balance_after_paisa INTEGER NOT NULL,
    reference_type      TEXT    NOT NULL DEFAULT '',
    reference_id        INTEGER,
    note                TEXT    NOT NULL DEFAULT '',
    created_by          INTEGER REFERENCES users (id),
    created_at          TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE INDEX IF NOT EXISTS idx_customer_ledger_customer ON customer_ledger (customer_id, id);

-- Backfill credit history for credit sales completed before this migration.
INSERT INTO customer_ledger
    (customer_id, entry_type, amount_paisa, balance_after_paisa, reference_type,
     reference_id, note, created_by, created_at)
SELECT customer_id, 'credit_sale', amount_paisa,
       SUM(amount_paisa) OVER (PARTITION BY customer_id ORDER BY completed_at, order_id),
       'order', order_id, note, created_by, completed_at
FROM (
    SELECT o.id AS order_id,
           o.customer_id AS customer_id,
           o.due_paisa AS amount_paisa,
           COALESCE(o.completed_at, o.created_at) AS completed_at,
           'Credit sale ' || COALESCE(o.invoice_no, o.order_no, '') AS note,
           o.created_by AS created_by
    FROM orders o
    WHERE o.status = 'completed' AND o.due_paisa > 0 AND o.customer_id IS NOT NULL
);

-- ---------------------------------------------------------------------------
-- Employee advance ledger
-- Positive entries are advances (staff owes the business); repayments are
-- negative. Employee advances are never mixed with customer sales.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS employee_ledger (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id             INTEGER NOT NULL REFERENCES users (id),
    entry_type          TEXT    NOT NULL CHECK (entry_type IN ('advance', 'repayment', 'adjustment')),
    amount_paisa        INTEGER NOT NULL,
    balance_after_paisa INTEGER NOT NULL,
    note                TEXT    NOT NULL DEFAULT '',
    created_by          INTEGER REFERENCES users (id),
    created_at          TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE INDEX IF NOT EXISTS idx_employee_ledger_user ON employee_ledger (user_id, id);

-- ---------------------------------------------------------------------------
-- Print jobs (receipts, kitchen slips, purchase vouchers and reports)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS print_jobs (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id       INTEGER REFERENCES orders (id) ON DELETE SET NULL,
    job_type       TEXT    NOT NULL CHECK (job_type IN ('customer', 'kitchen', 'purchase', 'report')),
    reference_type TEXT    NOT NULL DEFAULT '',
    reference_id   INTEGER,
    printer_name   TEXT    NOT NULL DEFAULT '',
    copies         INTEGER NOT NULL DEFAULT 1 CHECK (copies > 0),
    is_reprint     INTEGER NOT NULL DEFAULT 0 CHECK (is_reprint IN (0, 1)),
    status         TEXT    NOT NULL CHECK (status IN ('printed', 'preview', 'failed')),
    error          TEXT    NOT NULL DEFAULT '',
    created_by     INTEGER REFERENCES users (id),
    created_at     TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE INDEX IF NOT EXISTS idx_print_jobs_order ON print_jobs (order_id);

-- ---------------------------------------------------------------------------
-- Backup history
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS backup_runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    file_name   TEXT    NOT NULL,
    file_path   TEXT    NOT NULL,
    size_bytes  INTEGER NOT NULL DEFAULT 0,
    trigger     TEXT    NOT NULL CHECK (trigger IN ('manual', 'scheduled', 'pre_restore', 'pre_reset')),
    status      TEXT    NOT NULL CHECK (status IN ('ok', 'failed')),
    message     TEXT    NOT NULL DEFAULT '',
    created_by  INTEGER REFERENCES users (id),
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE INDEX IF NOT EXISTS idx_backup_runs_created_at ON backup_runs (created_at);

-- ---------------------------------------------------------------------------
-- New settings: printing, backup schedule, activation e-mail delivery
-- ---------------------------------------------------------------------------
INSERT OR IGNORE INTO settings (key, value) VALUES
('print_mode', 'both'),
('receipt_printer', ''),
('kitchen_printer', ''),
('kitchen_show_prices', '0'),
('backup_enabled', '0'),
('backup_times', ''),
('backup_retention', '30'),
('license_email', ''),
('smtp_host', 'smtp.gmail.com'),
('smtp_port', '587'),
('smtp_username', ''),
('smtp_password', '');

-- ---------------------------------------------------------------------------
-- Role permissions for the new modules
-- ---------------------------------------------------------------------------
UPDATE roles SET permissions =
    '["dashboard.view","pos.use","orders.manage","sales.view","sales.void","products.manage","customers.manage","shifts.manage","users.manage","settings.manage","reports.view","purchases.manage","udhaar.manage"]'
WHERE code = 'admin';

UPDATE roles SET permissions =
    '["dashboard.view","pos.use","orders.manage","sales.view","sales.void","products.manage","customers.manage","shifts.manage","reports.view","purchases.manage","udhaar.manage"]'
WHERE code = 'manager';

UPDATE roles SET permissions =
    '["dashboard.view","pos.use","orders.manage","sales.view","customers.manage","shifts.manage","udhaar.manage"]'
WHERE code = 'cashier';
