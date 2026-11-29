-- 002: taxes and country packs.
-- A tax code (GST, WET, TAX ...) is an ordered group of tax components; each component
-- has dated rates, a base (the net amount, or net plus the components before it), the
-- account its tax posts to, and whether it can be claimed back on purchases.

ALTER TABLE organisation ADD COLUMN pack TEXT;                         -- AU, NZ, US
ALTER TABLE organisation ADD COLUMN pack_version INTEGER;
ALTER TABLE organisation ADD COLUMN tax_registered INTEGER NOT NULL DEFAULT 0 CHECK (tax_registered IN (0, 1));
ALTER TABLE organisation ADD COLUMN tax_basis TEXT NOT NULL DEFAULT 'cash';
ALTER TABLE organisation ADD COLUMN tax_period TEXT NOT NULL DEFAULT 'quarterly';

ALTER TABLE accounts ADD COLUMN tax_code TEXT;                         -- suggested code for new lines
ALTER TABLE accounts ADD COLUMN report_line TEXT NOT NULL DEFAULT ''; -- e.g. "Schedule C line 18"

CREATE TABLE tax_components (
    code       TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    base       TEXT NOT NULL CHECK (base IN ('net', 'compound')),
    account_id TEXT NOT NULL REFERENCES accounts (id),
    claimable  INTEGER NOT NULL CHECK (claimable IN (0, 1)),
    user_rates INTEGER NOT NULL DEFAULT 0 CHECK (user_rates IN (0, 1)) -- the user sets the rate (US)
);

-- Percent as a decimal string ("10", "12.5", "9.975"); the rate on a date is the one with
-- the latest effective_from on or before it.
CREATE TABLE tax_rates (
    component_code TEXT NOT NULL REFERENCES tax_components (code) ON DELETE CASCADE,
    effective_from TEXT NOT NULL,
    rate           TEXT NOT NULL,
    PRIMARY KEY (component_code, effective_from)
);

CREATE TABLE tax_codes (
    code        TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    components  TEXT NOT NULL DEFAULT '[]',  -- JSON list of component codes, in calculation order
    boxes       TEXT NOT NULL DEFAULT '{}',  -- JSON: return boxes for sales and purchases
    archived_at TEXT
);

-- A taxed line posts as a net line (tax_code set) plus one line per tax component
-- (tax_component set, tax_base the amount it was charged on, net_line_no pointing back).
ALTER TABLE journal_lines ADD COLUMN tax_code TEXT;
ALTER TABLE journal_lines ADD COLUMN tax_component TEXT;
ALTER TABLE journal_lines ADD COLUMN tax_base INTEGER;
ALTER TABLE journal_lines ADD COLUMN net_line_no INTEGER;
CREATE INDEX journal_lines_by_tax_code ON journal_lines (tax_code);
