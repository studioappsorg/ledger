-- 003: contacts, items, money in / money out, attachments, and bank accounts.

ALTER TABLE accounts ADD COLUMN bank INTEGER NOT NULL DEFAULT 0 CHECK (bank IN (0, 1)); -- money moves through it

CREATE TABLE contacts (
    id              TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    kind            TEXT NOT NULL DEFAULT 'customer' CHECK (kind IN ('customer', 'supplier', 'both')),
    email           TEXT NOT NULL DEFAULT '',
    phone           TEXT NOT NULL DEFAULT '',
    address         TEXT NOT NULL DEFAULT '',
    business_number TEXT NOT NULL DEFAULT '',  -- ABN, NZBN, EIN ...
    tax_id          TEXT NOT NULL DEFAULT '',  -- US: the payee's TIN for 1099s
    is_1099         INTEGER NOT NULL DEFAULT 0 CHECK (is_1099 IN (0, 1)),
    notes           TEXT NOT NULL DEFAULT '',
    archived_at     TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE INDEX contacts_by_name ON contacts (name COLLATE NOCASE);

CREATE TABLE items (
    id                  TEXT PRIMARY KEY,
    code                TEXT NOT NULL UNIQUE COLLATE NOCASE,
    name                TEXT NOT NULL,
    description         TEXT NOT NULL DEFAULT '',
    kind                TEXT NOT NULL DEFAULT 'service' CHECK (kind IN ('product', 'service')),
    sale_price          INTEGER,                 -- cents, before tax
    sale_account_id     TEXT REFERENCES accounts (id),
    sale_tax_code       TEXT,
    purchase_price      INTEGER,
    purchase_account_id TEXT REFERENCES accounts (id),
    purchase_tax_code   TEXT,
    archived_at         TEXT,
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL
);

-- Money in or out of a bank account with no invoice or bill: cash sales, bank fees,
-- donations, owner contributions. Each posts one journal entry; voiding reverses it.
CREATE TABLE transactions (
    id              TEXT PRIMARY KEY,
    direction       TEXT NOT NULL CHECK (direction IN ('in', 'out')),
    date            TEXT NOT NULL,
    bank_account_id TEXT NOT NULL REFERENCES accounts (id),
    contact_id      TEXT REFERENCES contacts (id),
    reference       TEXT NOT NULL DEFAULT '',
    description     TEXT NOT NULL DEFAULT '',
    amounts         TEXT NOT NULL CHECK (amounts IN ('inclusive', 'exclusive')),
    total           INTEGER NOT NULL,
    entry_id        TEXT NOT NULL REFERENCES journal_entries (id),
    voided_at       TEXT,
    void_entry_id   TEXT REFERENCES journal_entries (id),
    created_at      TEXT NOT NULL
);
CREATE INDEX transactions_by_date ON transactions (date, id);

CREATE TABLE transaction_lines (
    transaction_id TEXT NOT NULL REFERENCES transactions (id),
    line_no        INTEGER NOT NULL,
    account_id     TEXT NOT NULL REFERENCES accounts (id),
    item_id        TEXT REFERENCES items (id),
    description    TEXT NOT NULL DEFAULT '',
    amount         INTEGER NOT NULL,             -- as entered (inclusive or exclusive)
    tax_code       TEXT,
    PRIMARY KEY (transaction_id, line_no)
);

-- Receipts and documents. The file lives in the data folder; this row describes it.
CREATE TABLE attachments (
    id           TEXT PRIMARY KEY,
    object_type  TEXT NOT NULL,                  -- transaction, contact, invoice, bill ...
    object_id    TEXT NOT NULL,
    filename     TEXT NOT NULL,
    content_type TEXT NOT NULL,
    size         INTEGER NOT NULL,
    sha256       TEXT NOT NULL,
    created_by   TEXT NOT NULL,
    created_at   TEXT NOT NULL
);
CREATE INDEX attachments_by_object ON attachments (object_type, object_id);
