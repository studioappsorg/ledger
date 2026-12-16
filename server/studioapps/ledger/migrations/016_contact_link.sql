-- 0.22.0: StudioHub's Contact app's id for each contact, once the hub says (people.link, F10).
-- Ledger still matches by email without it.
ALTER TABLE contacts ADD COLUMN hub_contact_id TEXT NOT NULL DEFAULT '';
