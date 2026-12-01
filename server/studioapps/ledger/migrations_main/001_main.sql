-- The main database: who can log in, and the entities (sets of books) on this install.
-- Each entity's books live in their own database under books/<entity id>/.

CREATE TABLE users (
    id             TEXT PRIMARY KEY,
    email          TEXT NOT NULL UNIQUE,  -- normalised to lower case
    name           TEXT NOT NULL DEFAULT '',
    password_hash  TEXT NOT NULL,         -- scrypt$<n>$<r>$<p>$<salt>$<hash>
    created_at     TEXT NOT NULL,
    last_login_at  TEXT,
    last_entity_id TEXT                   -- opened on the next login
);

CREATE TABLE entities (
    id         TEXT PRIMARY KEY,
    name       TEXT NOT NULL DEFAULT '',  -- as created; the books' own organisation name is what's shown
    created_at TEXT NOT NULL,
    created_by TEXT
);

CREATE TABLE memberships (
    user_id    TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    entity_id  TEXT NOT NULL REFERENCES entities (id) ON DELETE CASCADE,
    role       TEXT NOT NULL CHECK (role IN ('owner', 'bookkeeper', 'accountant')),
    created_at TEXT NOT NULL,
    PRIMARY KEY (user_id, entity_id)
);
CREATE INDEX memberships_entity ON memberships (entity_id);

CREATE TABLE sessions (
    token_hash   TEXT PRIMARY KEY,
    user_id      TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    entity_id    TEXT REFERENCES entities (id) ON DELETE SET NULL,  -- the books open in this session
    csrf_token   TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    expires_at   TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);

CREATE TABLE api_keys (
    id           TEXT PRIMARY KEY,
    entity_id    TEXT NOT NULL REFERENCES entities (id) ON DELETE CASCADE,  -- a key works on one entity
    name         TEXT NOT NULL,
    prefix       TEXT NOT NULL,
    key_hash     TEXT NOT NULL UNIQUE,
    scopes       TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    last_used_at TEXT,
    revoked_at   TEXT
);

CREATE TABLE settings (
    name       TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
