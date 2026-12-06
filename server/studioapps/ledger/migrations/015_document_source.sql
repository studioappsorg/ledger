-- 015: where a sale came from, when another Studio app or an automation made it:
-- {"app": "timekeeper", "id": "bkg_…", "name": "Massage, 60 minutes"}. Ledger keeps payments;
-- this lets "paid" be matched back to the booking or order it was for (StudioHub design §6.5).
ALTER TABLE documents ADD COLUMN source TEXT NOT NULL DEFAULT '{}';
