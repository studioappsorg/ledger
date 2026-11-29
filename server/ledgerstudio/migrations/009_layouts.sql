-- 0.9.3: designs for quotes, invoices and credit notes. Images in a design (a logo) are
-- attachments with object_type 'layout'.

CREATE TABLE layouts (
    id         TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    definition TEXT NOT NULL,   -- JSON: the page and its blocks (see ledgerstudio/layouts.py)
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE layout_use (
    kind      TEXT PRIMARY KEY CHECK (kind IN ('quote', 'invoice', 'credit_note')),
    layout_id TEXT NOT NULL REFERENCES layouts (id) ON DELETE CASCADE
);
