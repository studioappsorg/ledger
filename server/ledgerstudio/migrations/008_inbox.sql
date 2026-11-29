-- 0.9.2: the inbox. Things that have arrived but aren't in the books yet: receipts dropped in
-- now, and (after 1.0) bills and invoices emailed to the books' own address. Each item's
-- files are ordinary attachments (object_type 'inbox_item') that move to the record it becomes.

CREATE TABLE inbox_items (
    id           TEXT PRIMARY KEY,
    source       TEXT NOT NULL CHECK (source IN ('upload', 'email', 'api')),
    status       TEXT NOT NULL DEFAULT 'waiting' CHECK (status IN ('waiting', 'done', 'dismissed')),
    title        TEXT NOT NULL DEFAULT '',   -- the file name, or an email's subject
    sender       TEXT NOT NULL DEFAULT '',   -- an email's From
    received_at  TEXT NOT NULL,
    note         TEXT NOT NULL DEFAULT '',
    details      TEXT NOT NULL DEFAULT '{}', -- JSON: email headers, anything read from the files
    result_type  TEXT,                       -- what it became: transaction, document
    result_id    TEXT,
    done_at      TEXT,
    created_by   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);
CREATE INDEX inbox_by_status ON inbox_items (status, received_at);
