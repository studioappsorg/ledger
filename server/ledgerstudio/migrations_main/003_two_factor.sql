-- 0.9.8: two-factor login by a code sent by email.

ALTER TABLE users ADD COLUMN two_factor INTEGER NOT NULL DEFAULT 0;     -- 1: a code is needed to log in
ALTER TABLE entities ADD COLUMN require_two_factor INTEGER NOT NULL DEFAULT 0;  -- everyone using these books needs one

-- A login waiting for its code. The code itself is only kept hashed.
CREATE TABLE login_challenges (
    id_hash     TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    purpose     TEXT NOT NULL CHECK (purpose IN ('login', 'enable')),
    code_hash   TEXT NOT NULL,
    attempts    INTEGER NOT NULL DEFAULT 0,
    sends       INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT NOT NULL,
    sent_at     TEXT NOT NULL,
    expires_at  TEXT NOT NULL
);
CREATE INDEX login_challenges_user ON login_challenges (user_id);

-- "Don't ask again on this device" (30 days).
CREATE TABLE trusted_devices (
    token_hash   TEXT PRIMARY KEY,
    user_id      TEXT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    created_at   TEXT NOT NULL,
    expires_at   TEXT NOT NULL,
    last_used_at TEXT NOT NULL
);
CREATE INDEX trusted_devices_user ON trusted_devices (user_id);
