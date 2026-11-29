-- 0.9.4: the main database's audit trail: logins, passwords, access, sets of books created
-- and deleted, restores. Append-only, with the same hash chain as each set of books' trail.

CREATE TABLE audit_log (
    id          TEXT PRIMARY KEY,
    at          TEXT NOT NULL,
    actor_id    TEXT NOT NULL,
    actor_name  TEXT NOT NULL,
    actor_kind  TEXT NOT NULL DEFAULT '',
    ip          TEXT NOT NULL DEFAULT '',
    user_agent  TEXT NOT NULL DEFAULT '',
    action      TEXT NOT NULL,           -- e.g. login.success, login.failed, entity.delete
    object_type TEXT NOT NULL,
    object_id   TEXT NOT NULL,
    entity_id   TEXT,                    -- the set of books it concerns, if any (kept after deletion)
    before      TEXT,
    after       TEXT,
    prev_hash   TEXT,
    hash        TEXT
);
CREATE INDEX audit_log_by_time ON audit_log (at);
CREATE INDEX audit_log_by_actor ON audit_log (actor_id, at);
CREATE INDEX audit_log_by_entity ON audit_log (entity_id, at);

CREATE TRIGGER audit_log_no_update BEFORE UPDATE ON audit_log
BEGIN
    SELECT RAISE(ABORT, 'the audit log is append-only');
END;

CREATE TRIGGER audit_log_no_delete BEFORE DELETE ON audit_log
BEGIN
    SELECT RAISE(ABORT, 'the audit log is append-only');
END;
