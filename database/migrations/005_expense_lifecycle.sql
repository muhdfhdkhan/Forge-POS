-- 005_expense_lifecycle.sql
-- Expenses become a first-class module: posted records can be corrected while
-- their register shift is open and can be voided with a refund movement instead
-- of being deleted, so history and reports stay auditable.

ALTER TABLE expenses ADD COLUMN status TEXT NOT NULL DEFAULT 'posted'
    CHECK (status IN ('posted', 'void'));
ALTER TABLE expenses ADD COLUMN void_reason TEXT NOT NULL DEFAULT '';
ALTER TABLE expenses ADD COLUMN voided_at TEXT;
ALTER TABLE expenses ADD COLUMN voided_by INTEGER REFERENCES users (id);
ALTER TABLE expenses ADD COLUMN updated_at TEXT;

CREATE INDEX IF NOT EXISTS idx_expenses_status ON expenses (status);
CREATE INDEX IF NOT EXISTS idx_expenses_paid_from ON expenses (paid_from);
