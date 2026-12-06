-- 014: StudioHub's automations calling Ledger (contract 2). A call that worked is kept for 7
-- days under its Idempotency-Key in the books it changed, so the hub's retries never do it twice.
CREATE TABLE hub_actions (
    key         TEXT PRIMARY KEY,
    action      TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    reply       TEXT NOT NULL,
    created_at  TEXT NOT NULL
);
CREATE INDEX hub_actions_by_age ON hub_actions (created_at);
