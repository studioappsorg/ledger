-- 0.9.10: reminders for overdue invoices.
ALTER TABLE documents ADD COLUMN reminded_at TEXT;               -- the last reminder emailed
ALTER TABLE documents ADD COLUMN reminders INTEGER NOT NULL DEFAULT 0;  -- how many have been emailed
