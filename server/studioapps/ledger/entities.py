"""Entities: the separate sets of books on one install (a business, a club, a test company).

The main database lists them and says who can use each, with what role. Each entity's
books are a folder of their own in its account's folder, `<account>/books/<entity id>/`
(database and attachments), so the accounting code never sees more than one entity at a time.
That folder is the list of the account's books: `reconcile` adds back any the main database
doesn't know, so an account restored from a backup, or moved, has all its books.
"""

from __future__ import annotations

import logging
import shutil
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .config import HUB_ACCOUNT, Settings
from .db import MAIN_MIGRATIONS, connect, migrate_book, migrate_database, now, transaction
from .errors import ProblemError, not_found
from .ids import new_id

log = logging.getLogger("studioapps.ledger")


def entity_ids(main: sqlite3.Connection) -> list[str]:
    exists = main.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'entities'").fetchone()
    if not exists:
        return []
    return [row[0] for row in main.execute("SELECT id FROM entities ORDER BY created_at, id")]


def role_of(main: sqlite3.Connection, user_id: str, entity_id: str) -> str | None:
    scoped = HUB_ACCOUNT.get()
    if scoped is not None:  # behind StudioHub: only books in the account in hand
        row = main.execute(
            "SELECT m.role FROM memberships m JOIN entities e ON e.id = m.entity_id"
            " WHERE m.user_id = ? AND m.entity_id = ? AND e.account_id = ?",
            (user_id, entity_id, scoped),
        ).fetchone()
        return row["role"] if row else None
    row = main.execute(
        "SELECT role FROM memberships WHERE user_id = ? AND entity_id = ?", (user_id, entity_id)
    ).fetchone()
    return row["role"] if row else None


def can_create(main: sqlite3.Connection, user_id: str) -> bool:
    """Owners of an account can start books in it."""
    scoped = HUB_ACCOUNT.get()
    if scoped is not None:
        return (
            main.execute(
                "SELECT 1 FROM account_members WHERE user_id = ? AND role = 'owner' AND account_id = ?",
                (user_id, scoped),
            ).fetchone()
            is not None
        )
    row = main.execute(
        "SELECT 1 FROM account_members WHERE user_id = ? AND role = 'owner' LIMIT 1", (user_id,)
    ).fetchone()
    return row is not None


def summary(settings: Settings, entity_id: str) -> dict[str, Any]:
    """What the books say about themselves: name, country, business or club, set up yet."""
    book = settings.book(entity_id)
    if not book.database_path.exists():
        return {"name": "", "country": None, "entity_type": None, "setup_complete": False, "missing": True}
    conn = connect(book.database_path)
    try:
        org = conn.execute(
            "SELECT name, country, entity_type, pack FROM organisation WHERE id = 1"
        ).fetchone()
        entries: int = conn.execute("SELECT COUNT(*) FROM journal_entries").fetchone()[0]
    finally:
        conn.close()
    return {
        "name": org["name"],
        "country": org["country"] if org["pack"] else None,
        "entity_type": org["entity_type"],
        "setup_complete": org["pack"] is not None,
        "entries": entries,
        "missing": False,
    }


def describe(
    settings: Settings, main: sqlite3.Connection, row: sqlite3.Row, role: str | None
) -> dict[str, Any]:
    info = summary(settings, row["id"])
    return {
        "id": row["id"],
        "name": info["name"] or row["name"] or "New books",
        "country": info["country"],
        "entity_type": info["entity_type"],
        "setup_complete": info["setup_complete"],
        "entries": info.get("entries", 0),
        "role": role,
        "created_at": row["created_at"],
        "sample": bool(row["sample"]) if "sample" in row.keys() else False,  # noqa: SIM118 - sqlite3.Row
        "account": _account(main, row["account_id"] if "account_id" in row.keys() else None),  # noqa: SIM118
        "owners": [
            r["email"]
            for r in main.execute(
                "SELECT u.email FROM memberships m JOIN users u ON u.id = m.user_id"
                " WHERE m.entity_id = ? AND m.role = 'owner' ORDER BY u.email",
                (row["id"],),
            )
        ],
    }


def _account(main: sqlite3.Connection, account_id: str | None) -> dict[str, Any] | None:
    if not account_id:
        return None
    row = main.execute("SELECT id, name FROM accounts WHERE id = ?", (account_id,)).fetchone()
    return {"id": row["id"], "name": row["name"]} if row else None


def for_user(settings: Settings, main: sqlite3.Connection, user_id: str) -> list[dict[str, Any]]:
    scoped = HUB_ACCOUNT.get()
    rows = main.execute(
        "SELECT e.*, m.role FROM entities e JOIN memberships m ON m.entity_id = e.id"
        " WHERE m.user_id = ? AND (? IS NULL OR e.account_id = ?) ORDER BY e.created_at, e.id",
        (user_id, scoped, scoped),
    ).fetchall()
    found = [describe(settings, main, row, row["role"]) for row in rows]
    return sorted(found, key=lambda e: e["name"].lower())


def create(
    settings: Settings,
    main: sqlite3.Connection,
    user_id: str | None,
    name: str = "",
    account_id: str | None = None,
) -> str:
    """A new, empty set of books in an account, owned by `user_id`. The setup questions come
    next. With no account given: the person's own (made for them if they have none)."""
    from . import tenancy

    entity_id = new_id("entity")
    with transaction(main):
        if account_id is None:
            mine = tenancy.owned(main, user_id) if user_id else []
            account_id = mine[0] if mine else tenancy.create(main, "", user_id)
        main.execute(
            "INSERT INTO entities (id, name, created_at, created_by, account_id) VALUES (?, ?, ?, ?, ?)",
            (entity_id, name, now(), user_id, account_id),
        )
        if user_id:
            main.execute(
                "INSERT INTO memberships (user_id, entity_id, role, created_at) VALUES (?, ?, 'owner', ?)",
                (user_id, entity_id, now()),
            )
    settings.book(entity_id, account_id)  # its folder is in the account's
    try:
        migrate_book(settings, entity_id)
        book = connect(settings.book(entity_id).database_path)
        try:
            from .shared import start_new_book

            start_new_book(settings, account_id, book)  # behind StudioHub: the hub's details
            if name:
                book.execute("UPDATE organisation SET name = ?, updated_at = ? WHERE id = 1", (name, now()))
        finally:
            book.close()
    except Exception:
        with transaction(main):
            main.execute("DELETE FROM entities WHERE id = ?", (entity_id,))
        shutil.rmtree(settings.book(entity_id).folder, ignore_errors=True)
        raise
    return entity_id


def reconcile(settings: Settings, main: sqlite3.Connection, account_id: str) -> list[str]:
    """The account's folder is the list of its books (StudioHub F3): every `books/<entity>/`
    with a database is a set of books in this account. Books found there that the main database
    doesn't list (an account restored from a backup, or moved to a new server) are added back,
    with the account's owners as their owners; behind the hub, the hub's next sync gives
    everyone else their role. Returns the books added."""
    try:
        folder = settings.account_folder(account_id) / "books"
    except KeyError:
        return []  # behind the hub, an account whose name isn't known yet
    if not folder.is_dir():
        return []
    added = []
    for book_dir in sorted(p for p in folder.iterdir() if p.is_dir()):
        entity_id = book_dir.name
        if not entity_id.startswith("ent_") or not entity_id.replace("_", "").isalnum():
            continue
        if not (book_dir / "ledgerstudio.db").is_file():
            continue
        row = main.execute("SELECT account_id FROM entities WHERE id = ?", (entity_id,)).fetchone()
        if row is not None:
            if row["account_id"] != account_id:
                log.warning("Books %s are in %s's folder but belong to %s here", entity_id, account_id,
                            row["account_id"])  # fmt: skip
            continue
        book = connect(book_dir / "ledgerstudio.db")
        try:
            named = book.execute("SELECT name FROM organisation WHERE id = 1").fetchone()
        except sqlite3.Error:
            named = None
        finally:
            book.close()
        with transaction(main):
            main.execute(
                "INSERT INTO entities (id, name, created_at, account_id) VALUES (?, ?, ?, ?)",
                (entity_id, named[0] if named else "", now(), account_id),
            )
            main.execute(
                "INSERT OR IGNORE INTO memberships (user_id, entity_id, role, created_at)"
                " SELECT user_id, ?, 'owner', ? FROM account_members WHERE account_id = ? AND role = 'owner'",
                (entity_id, now(), account_id),
            )
        settings.book(entity_id, account_id)
        added.append(entity_id)
        log.info("Found books %s in account %s's folder and listed them again", entity_id, account_id)
    return added


def reconcile_all(settings: Settings) -> int:
    main = connect(settings.database_path)
    try:
        if not main.execute("SELECT 1 FROM sqlite_master WHERE name = 'accounts'").fetchone():
            return 0
        ids = [r["id"] for r in main.execute("SELECT id FROM accounts")]
        return sum(len(reconcile(settings, main, account_id)) for account_id in ids)
    finally:
        main.close()


def get(main: sqlite3.Connection, entity_id: str) -> sqlite3.Row:
    row: sqlite3.Row | None = main.execute("SELECT * FROM entities WHERE id = ?", (entity_id,)).fetchone()
    if row is None:
        raise not_found("Entity", entity_id)
    return row


def delete(settings: Settings, main: sqlite3.Connection, entity_id: str) -> Path | None:
    """Remove an entity and its books for good. A final backup is written to the backups
    folder first (for the server's administrator; the app can't bring it back)."""
    from . import backup

    get(main, entity_id)
    book = settings.book(entity_id)
    final: Path | None = None
    if book.database_path.exists():
        name = summary(settings, entity_id)["name"]
        final = backup.create_entity(settings, entity_id, label=f"deleted-{backup.slug(name)}")
    with transaction(main):
        main.execute("UPDATE users SET last_entity_id = NULL WHERE last_entity_id = ?", (entity_id,))
        main.execute("DELETE FROM entities WHERE id = ?", (entity_id,))  # memberships and keys go too
    shutil.rmtree(book.folder, ignore_errors=True)
    settings.forget_places()
    log.info("Deleted entity %s (final backup %s)", entity_id, final)
    return final


# ---------------------------------------------------------------------------
# Upgrading a 0.7 install


def upgrade_single_book(settings: Settings) -> list[str]:
    """0.7 kept one set of books, with the logins, in data/ledgerstudio.db. Move those books
    to data/books/<new entity id>/ and copy the logins, sessions and API keys into a new
    main database, so everyone carries on as before (now as owners, bookkeepers or
    accountants of that one entity)."""
    path = settings.database_path
    if not path.exists():
        return []
    conn = connect(path)
    try:
        old = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'organisation'"
        ).fetchone()
        if not old:
            return []
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        name = conn.execute("SELECT name FROM organisation WHERE id = 1").fetchone()[0]
        settings.backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        copy = sqlite3.connect(settings.backup_dir / f"before-upgrade-to-0.8-{stamp}.db")
        try:
            conn.backup(copy)
        finally:
            copy.close()
    finally:
        conn.close()

    entity_id = new_id("entity")
    book = settings.book(entity_id)
    book.folder.mkdir(parents=True)
    path.replace(book.database_path)
    for suffix in ("-wal", "-shm"):
        Path(f"{path}{suffix}").unlink(missing_ok=True)
    old_attachments = settings.data_dir / "attachments"
    if old_attachments.is_dir():
        old_attachments.replace(book.attachments_dir)

    migrate_database(path, MAIN_MIGRATIONS, settings.backup_dir, "main")
    main = connect(path)
    try:
        main.execute("ATTACH DATABASE ? AS old", (str(book.database_path),))
        with transaction(main):
            main.execute(
                "INSERT INTO entities (id, name, created_at) VALUES (?, ?, ?)", (entity_id, name, now())
            )
            main.execute(
                "INSERT INTO users (id, email, name, password_hash, created_at, last_login_at,"
                " last_entity_id)"
                " SELECT id, email, name, password_hash, created_at, last_login_at, ? FROM old.users",
                (entity_id,),
            )
            main.execute(
                "INSERT INTO memberships (user_id, entity_id, role, created_at)"
                " SELECT id, ?, role, created_at FROM old.users",
                (entity_id,),
            )
            main.execute(
                "INSERT INTO api_keys (id, entity_id, name, prefix, key_hash, scopes, created_at,"
                " last_used_at, revoked_at) SELECT id, ?, name, prefix, key_hash, scopes, created_at,"
                " last_used_at, revoked_at FROM old.api_keys",
                (entity_id,),
            )
            main.execute(
                "INSERT INTO sessions (token_hash, user_id, entity_id, csrf_token, created_at, expires_at,"
                " last_seen_at) SELECT token_hash, user_id, ?, csrf_token, created_at, expires_at,"
                " last_seen_at FROM old.sessions",
                (entity_id,),
            )
        main.execute("DETACH DATABASE old")
        from . import audit

        audit.record_main(
            main,
            audit.SYSTEM,
            "upgrade",
            "entity",
            entity_id,
            entity_id=entity_id,
            after={"to": "0.8", "books": name},
        )
    finally:
        main.close()
    log.info("Upgraded to multi-entity: the books are now entity %s", entity_id)
    return [f"upgrade: books moved to entity {entity_id}"]


def require_entity_owner(main: sqlite3.Connection, user_id: str, entity_id: str) -> None:
    if role_of(main, user_id, entity_id) != "owner":
        raise ProblemError(403, "forbidden", "Owners only", "Only an owner of these books can do this.")
