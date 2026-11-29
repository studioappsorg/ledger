-- 0.9.14: accounts. An account is one customer of the install (a person, a business, a
-- bookkeeping practice): it owns its sets of books, which live together in its own folder,
-- data/accounts/<account id>/books/<entity id>/.

CREATE TABLE accounts (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'suspended')),
    created_at  TEXT NOT NULL,
    created_by  TEXT
);

-- Who belongs to an account. Owners run it: start and delete its books, and bring people in.
-- Members are people its owners have given books to (their role is per set of books).
CREATE TABLE account_members (
    account_id  TEXT NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
    user_id     TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    role        TEXT NOT NULL CHECK (role IN ('owner', 'member')),
    created_at  TEXT NOT NULL,
    PRIMARY KEY (account_id, user_id)
);
CREATE INDEX account_members_user ON account_members (user_id);

ALTER TABLE entities ADD COLUMN account_id TEXT REFERENCES accounts (id);
CREATE INDEX entities_account ON entities (account_id);

-- Whoever runs the server: sees every account (the first login on an install).
ALTER TABLE users ADD COLUMN is_admin INTEGER NOT NULL DEFAULT 0;
