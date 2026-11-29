-- 0.9.11: repeating invoices and bills.

CREATE TABLE repeats (
    id           TEXT PRIMARY KEY,
    kind         TEXT NOT NULL CHECK (kind IN ('invoice', 'bill')),
    name         TEXT NOT NULL DEFAULT '',
    contact_id   TEXT NOT NULL REFERENCES contacts (id),
    template     TEXT NOT NULL,             -- JSON: reference, amounts, notes, lines
    every        INTEGER NOT NULL DEFAULT 1 CHECK (every BETWEEN 1 AND 52),
    unit         TEXT NOT NULL CHECK (unit IN ('week', 'month', 'year')),
    start_date   TEXT NOT NULL,             -- the first one; later ones keep its day of the month
    made         INTEGER NOT NULL DEFAULT 0,  -- how many have been made so far, in all
    step         INTEGER NOT NULL DEFAULT 0,  -- how many since start_date (the schedule restarts when moved)
    next_date    TEXT,                      -- null once it has ended
    end_date     TEXT,                      -- none after this date
    times        INTEGER,                   -- or: stop after this many
    due_days     INTEGER,                   -- due this many days after each date; null: the usual terms
    action       TEXT NOT NULL DEFAULT 'draft' CHECK (action IN ('draft', 'approve', 'send')),
    status       TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'paused', 'ended')),
    last_error   TEXT,
    created_by   TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);
CREATE INDEX repeats_due ON repeats (status, next_date);

-- What each repeat has made.
CREATE TABLE repeat_runs (
    id          INTEGER PRIMARY KEY,
    repeat_id   TEXT NOT NULL REFERENCES repeats (id),
    date        TEXT NOT NULL,              -- the occurrence
    document_id TEXT REFERENCES documents (id),
    error       TEXT,
    created_at  TEXT NOT NULL
);
CREATE INDEX repeat_runs_by_repeat ON repeat_runs (repeat_id, date);
