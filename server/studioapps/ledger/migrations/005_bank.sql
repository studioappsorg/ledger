-- 005: bank statement lines, matching rules.

CREATE TABLE bank_imports (
    id              TEXT PRIMARY KEY,
    bank_account_id TEXT NOT NULL REFERENCES accounts (id),
    filename        TEXT NOT NULL,
    format          TEXT NOT NULL,           -- csv, ofx, qif
    lines_added     INTEGER NOT NULL,
    lines_skipped   INTEGER NOT NULL,        -- already imported
    created_by      TEXT NOT NULL,
    created_at      TEXT NOT NULL
);

-- One line of a bank statement. `fingerprint` makes imports idempotent: the bank's own
-- transaction id when the file has one (OFX), otherwise a hash of date, amount,
-- description and how many identical lines came before it in the same file.
CREATE TABLE bank_lines (
    id              TEXT PRIMARY KEY,
    bank_account_id TEXT NOT NULL REFERENCES accounts (id),
    import_id       TEXT NOT NULL REFERENCES bank_imports (id),
    date            TEXT NOT NULL,
    description     TEXT NOT NULL,
    amount          INTEGER NOT NULL,         -- cents: money in positive, money out negative
    fingerprint     TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'unmatched' CHECK (status IN ('unmatched', 'matched', 'ignored')),
    matched_type    TEXT,                     -- transaction or payment
    matched_id      TEXT,
    created_at      TEXT NOT NULL,
    UNIQUE (bank_account_id, fingerprint)
);
CREATE INDEX bank_lines_by_status ON bank_lines (bank_account_id, status, date);
CREATE UNIQUE INDEX bank_lines_by_match ON bank_lines (matched_type, matched_id) WHERE matched_id IS NOT NULL;

-- "When a line's description contains X, record it against account Y."
CREATE TABLE bank_rules (
    id          TEXT PRIMARY KEY,
    contains    TEXT NOT NULL,               -- case-insensitive
    direction   TEXT NOT NULL DEFAULT 'any' CHECK (direction IN ('any', 'in', 'out')),
    account_id  TEXT NOT NULL REFERENCES accounts (id),
    tax_code    TEXT,
    contact_id  TEXT REFERENCES contacts (id),
    description TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL
);
