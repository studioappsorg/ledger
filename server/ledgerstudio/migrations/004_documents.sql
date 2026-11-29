-- 004: quotes, invoices, credit notes (and, from 0.6, bills), payments, and email settings.

-- Details printed on documents.
ALTER TABLE organisation ADD COLUMN business_number TEXT NOT NULL DEFAULT '';   -- ABN, NZBN, EIN
ALTER TABLE organisation ADD COLUMN address TEXT NOT NULL DEFAULT '';
ALTER TABLE organisation ADD COLUMN email TEXT NOT NULL DEFAULT '';
ALTER TABLE organisation ADD COLUMN phone TEXT NOT NULL DEFAULT '';
ALTER TABLE organisation ADD COLUMN payment_terms_days INTEGER NOT NULL DEFAULT 14;
ALTER TABLE organisation ADD COLUMN payment_details TEXT NOT NULL DEFAULT '';  -- how to pay: bank details
ALTER TABLE organisation ADD COLUMN quote_valid_days INTEGER NOT NULL DEFAULT 30;

-- Accounts the app posts to on its own: receivable, payable, retained earnings ...
ALTER TABLE accounts ADD COLUMN role TEXT;
CREATE UNIQUE INDEX accounts_by_role ON accounts (role) WHERE role IS NOT NULL;

-- One table for every document with lines. `kind` decides how it posts:
--   quote            never posts
--   invoice          debit receivable, credit the lines
--   credit_note      the reverse of an invoice
--   bill             debit the lines, credit payable            (0.6)
--   supplier_credit  the reverse of a bill                      (0.6)
CREATE TABLE documents (
    id            TEXT PRIMARY KEY,
    kind          TEXT NOT NULL CHECK (kind IN ('quote', 'invoice', 'credit_note', 'bill', 'supplier_credit')),
    number        INTEGER,                 -- given on approval (quotes: on creation), with no gaps per kind
    status        TEXT NOT NULL,           -- draft, sent, accepted, declined, invoiced (quotes); draft, approved, void
    contact_id    TEXT NOT NULL REFERENCES contacts (id),
    date          TEXT NOT NULL,
    due_date      TEXT,                    -- invoices and bills
    expiry_date   TEXT,                    -- quotes
    reference     TEXT NOT NULL DEFAULT '',  -- the customer's order number, or the supplier's invoice number
    amounts       TEXT NOT NULL DEFAULT 'exclusive' CHECK (amounts IN ('inclusive', 'exclusive')),
    subtotal      INTEGER NOT NULL DEFAULT 0,
    tax           INTEGER NOT NULL DEFAULT 0,
    total         INTEGER NOT NULL DEFAULT 0,
    notes         TEXT NOT NULL DEFAULT '',
    related_id    TEXT REFERENCES documents (id),  -- the quote an invoice came from; the invoice a credit note is for
    entry_id      TEXT REFERENCES journal_entries (id),
    approved_at   TEXT,
    sent_at       TEXT,
    voided_at     TEXT,
    void_entry_id TEXT REFERENCES journal_entries (id),
    created_by    TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    UNIQUE (kind, number)
);
CREATE INDEX documents_by_kind ON documents (kind, status, date);
CREATE INDEX documents_by_contact ON documents (contact_id, kind);

CREATE TABLE document_lines (
    document_id TEXT NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    line_no     INTEGER NOT NULL,
    item_id     TEXT REFERENCES items (id),
    description TEXT NOT NULL DEFAULT '',
    quantity    TEXT NOT NULL DEFAULT '1',  -- decimal, up to 4 places
    unit_price  INTEGER NOT NULL,           -- cents, as entered (inclusive or exclusive)
    account_id  TEXT NOT NULL REFERENCES accounts (id),
    tax_code    TEXT,
    amount      INTEGER NOT NULL,           -- quantity x unit price, rounded to the cent
    net         INTEGER NOT NULL,
    tax         INTEGER NOT NULL,
    PRIMARY KEY (document_id, line_no)
);

-- Money received from customers or paid to suppliers against documents.
CREATE TABLE payments (
    id              TEXT PRIMARY KEY,
    direction       TEXT NOT NULL CHECK (direction IN ('in', 'out')),
    date            TEXT NOT NULL,
    bank_account_id TEXT NOT NULL REFERENCES accounts (id),
    contact_id      TEXT NOT NULL REFERENCES contacts (id),
    amount          INTEGER NOT NULL CHECK (amount > 0),
    reference       TEXT NOT NULL DEFAULT '',
    entry_id        TEXT NOT NULL REFERENCES journal_entries (id),
    voided_at       TEXT,
    void_entry_id   TEXT REFERENCES journal_entries (id),
    created_by      TEXT NOT NULL,
    created_at      TEXT NOT NULL
);
CREATE INDEX payments_by_date ON payments (date, id);

-- What a payment or a credit paid off. Exactly one of payment_id and credit_id is set.
CREATE TABLE allocations (
    id          INTEGER PRIMARY KEY,
    document_id TEXT NOT NULL REFERENCES documents (id),
    payment_id  TEXT REFERENCES payments (id),
    credit_id   TEXT REFERENCES documents (id),
    amount      INTEGER NOT NULL CHECK (amount > 0),
    date        TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    CHECK ((payment_id IS NULL) != (credit_id IS NULL))
);
CREATE INDEX allocations_by_document ON allocations (document_id);
CREATE INDEX allocations_by_payment ON allocations (payment_id);
CREATE INDEX allocations_by_credit ON allocations (credit_id);

-- Settings kept as small JSON groups: email (SMTP) ... Secrets are write-only through the API.
CREATE TABLE settings (
    name       TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
