-- 0.21.0: what another app's invoice is for (StudioHub F7). JSON {app, id, name}: the booking or
-- order behind it. `invoice.paid` carries it back, so "paid" can be matched to what was sold.

ALTER TABLE documents ADD COLUMN source TEXT NOT NULL DEFAULT '';
