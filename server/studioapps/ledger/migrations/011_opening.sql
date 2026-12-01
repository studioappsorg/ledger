-- 0.9.9: opening balances when switching from another system.
-- An invoice or bill still owing on the switch date, brought in with its old number
-- (kept in `reference`); it posts receivable or payable against the opening-balance account.
ALTER TABLE documents ADD COLUMN opening INTEGER NOT NULL DEFAULT 0;
