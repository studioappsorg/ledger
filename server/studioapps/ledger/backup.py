"""Backups and restore.

Two kinds of backup, each one zip file:

* **The whole install** (`ledger backup`, and the nightly job): the main database
  (logins and the list of entities) and every entity's books and attachments.

      manifest.json, main.db, books/<entity id>/ledgerstudio.db, books/<entity id>/attachments/...

* **One entity** (downloaded from Settings, or written before an entity is deleted):

      manifest.json, ledgerstudio.db, attachments/...

  A 0.7 backup has this layout too, so it restores as an entity.

Backups are made while the app runs (SQLite's online backup gives a consistent copy).
`restore` must run with the app stopped (the host `ledger restore` command stops
it); it checks the backup thoroughly, saves what's there now, then swaps the files in.
"""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
import tempfile
import zipfile
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from . import __version__
from .config import Settings
from .db import BOOK_MIGRATIONS, MAIN_MIGRATIONS, _migrations, connect, migrate, now

MANIFEST = "manifest.json"
DATABASE = "ledgerstudio.db"
MAIN = "main.db"
PREFIX = "ledger-"
ENTITY_PREFIX = "ledger-books-"
LEGACY_PREFIX = "ledgerstudio-"
"""Backups made before the rename to Ledger (0.10) are named ledgerstudio-<date>.zip. Inside,
every backup still says "ledgerstudio-backup" and holds ledgerstudio.db: those names are the
file format, kept so backups restore in either direction."""


class BackupError(Exception):
    """A backup that can't be read or restored. The message says why, for people."""


def _stamp() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d-%H%M%S")


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "books"


def _free(path: Path) -> Path:
    """`path`, or the same name with -2, -3 ... if two backups land in the same second."""
    candidate, number = path, 1
    while candidate.exists():
        number += 1
        candidate = path.with_name(f"{path.stem}-{number}{path.suffix}")
    return candidate


def _snapshot(source_path: Path, target: Path) -> None:
    source = connect(source_path)
    destination = sqlite3.connect(target)  # plain journal mode: one self-contained file
    try:
        source.backup(destination)
    finally:
        destination.close()
        source.close()


def _versions(path: Path) -> list[int]:
    conn = sqlite3.connect(path)
    try:
        return [row[0] for row in conn.execute("SELECT version FROM schema_migrations ORDER BY version")]
    finally:
        conn.close()


def _book_facts(path: Path) -> dict[str, Any]:
    conn = sqlite3.connect(path)
    try:
        organisation = conn.execute("SELECT name FROM organisation WHERE id = 1").fetchone()
        entries = conn.execute("SELECT COUNT(*) FROM journal_entries").fetchone()[0]
    finally:
        conn.close()
    return {"organisation": organisation[0] if organisation else "", "journal_entries": entries}


def _files(folder: Path) -> list[Path]:
    return sorted(p for p in folder.iterdir() if p.is_file()) if folder.is_dir() else []


def _finish(target: Path, manifest: dict[str, Any], members: list[tuple[Path, str]]) -> None:
    partial = target.with_name(target.name + ".part")
    with zipfile.ZipFile(partial, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(MANIFEST, json.dumps(manifest, indent=2))
        for path, name in members:
            archive.write(path, name)
    partial.replace(target)
    target.chmod(0o600)


def _owners(settings: Settings, entity_id: str) -> list[str]:
    main = connect(settings.database_path)
    try:
        return [
            row[0]
            for row in main.execute(
                "SELECT u.email FROM memberships m JOIN users u ON u.id = m.user_id"
                " WHERE m.entity_id = ? AND m.role = 'owner' ORDER BY u.email",
                (entity_id,),
            )
        ]
    finally:
        main.close()


def write_entity(settings: Settings, entity_id: str, target: Path) -> dict[str, Any]:
    """One entity's books and attachments, as a zip at `target`. Returns the manifest."""
    book = settings.book(entity_id)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as work:
        snapshot = Path(work) / DATABASE
        _snapshot(book.database_path, snapshot)
        files = _files(book.attachments_dir)
        manifest = {
            "format": "ledgerstudio-backup",
            "version": 2,
            "kind": "entity",
            "app_version": __version__,
            "created_at": now(),
            "entity_id": entity_id,
            "owners": _owners(settings, entity_id),
            "migrations": _versions(snapshot),
            "attachments": len(files),
            **_book_facts(snapshot),
        }
        _finish(target, manifest, [(snapshot, DATABASE), *((p, f"attachments/{p.name}") for p in files)])
    return manifest


def write_install(settings: Settings, target: Path) -> dict[str, Any]:
    """The main database and every entity's books, as one zip at `target`."""
    from .entities import entity_ids

    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as work:
        main_copy = Path(work) / MAIN
        _snapshot(settings.database_path, main_copy)
        check = sqlite3.connect(main_copy)
        try:
            ids = entity_ids(check)
            homes = dict(check.execute("SELECT id, account_id FROM entities").fetchall())
        finally:
            check.close()
        members: list[tuple[Path, str]] = [(main_copy, MAIN)]
        books: list[dict[str, Any]] = []
        for entity_id in ids:
            book = settings.book(entity_id)
            if not book.database_path.exists():
                continue
            snapshot = Path(work) / f"{entity_id}.db"
            _snapshot(book.database_path, snapshot)
            files = _files(book.attachments_dir)
            home = (
                f"accounts/{homes[entity_id]}/books/{entity_id}"
                if homes.get(entity_id)
                else f"books/{entity_id}"
            )
            members.append((snapshot, f"{home}/{DATABASE}"))
            members += [(p, f"{home}/attachments/{p.name}") for p in files]
            books.append(
                {
                    "id": entity_id,
                    "account_id": homes.get(entity_id),
                    "path": home,
                    "attachments": len(files),
                    **_book_facts(snapshot),
                }
            )
        manifest = {
            "format": "ledgerstudio-backup",
            "version": 3,
            "kind": "install",
            "app_version": __version__,
            "created_at": now(),
            "main_migrations": _versions(main_copy),
            "migrations": sorted({v for b in books for v in _versions(Path(work) / f"{b['id']}.db")}),
            "entities": books,
        }
        _finish(target, manifest, members)
    return manifest


def create(settings: Settings, target: Path | None = None, keep: int = 0) -> Path:
    """A backup of the whole install in the backups folder (or at `target`), recorded for
    the Settings screen. `keep` > 0 then deletes all but the newest `keep` such backups."""
    path = target or _free(settings.backup_dir / f"{PREFIX}{_stamp()}.zip")
    manifest = write_install(settings, path)
    record(
        settings,
        "last_backup",
        {"at": manifest["created_at"], "file": path.name, "size": path.stat().st_size},
    )
    if keep > 0 and path.parent == settings.backup_dir:
        prune(settings.backup_dir, keep)
    return path


def create_entity(settings: Settings, entity_id: str, label: str | None = None) -> Path:
    """A backup of one entity in the backups folder (never pruned)."""
    name = _book_facts(settings.book(entity_id).database_path)["organisation"]
    path = _free(settings.backup_dir / f"{ENTITY_PREFIX}{slug(name)}-{label or _stamp()}.zip")
    write_entity(settings, entity_id, path)
    return path


def prune(folder: Path, keep: int) -> list[Path]:
    """Keep the newest `keep` whole-install backups (ledger-<date>.zip, or ledgerstudio-<date>.zip
    from before the rename). Backups of single entities, and those made before a restore, are
    left alone."""
    found = [*folder.glob(f"{PREFIX}[0-9]*.zip"), *folder.glob(f"{LEGACY_PREFIX}[0-9]*.zip")]
    backups = sorted(
        (p for p in found if "before-restore" not in p.name),
        key=lambda p: (p.stat().st_mtime_ns, p.name),
        reverse=True,
    )
    removed = backups[keep:]
    for path in removed:
        path.unlink(missing_ok=True)
    return removed


def record(settings: Settings, name: str, value: dict[str, Any]) -> None:
    """Note when a backup or check last ran (in the main database's settings)."""
    conn = connect(settings.database_path)
    try:
        conn.execute(
            "INSERT INTO settings (name, value, updated_at) VALUES (?, ?, ?)"
            " ON CONFLICT (name) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
            (name, json.dumps(value), now()),
        )
    finally:
        conn.close()


def recorded(conn: sqlite3.Connection, name: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT value FROM settings WHERE name = ?", (name,)).fetchone()
    value: dict[str, Any] | None = json.loads(row["value"]) if row else None
    return value


# ---------------------------------------------------------------------------
# Checking and restoring

_ID = r"ent_[0-9A-Z]{26}"
_ENTITY_MEMBERS = re.compile(
    rf"^({re.escape(MANIFEST)}|{re.escape(DATABASE)}|attachments/[A-Za-z0-9_.-]+|attachments/)$"
)
_HOME = rf"(?:accounts/acn_[0-9A-Z]{{26}}/)?books/{_ID}"  # (before 0.9.14: no account folder)
_INSTALL_MEMBERS = re.compile(
    rf"^({re.escape(MANIFEST)}|{re.escape(MAIN)}|{_HOME}/{re.escape(DATABASE)}"
    rf"|{_HOME}/attachments/[A-Za-z0-9_.-]+|{_HOME}/(attachments/)?)$"
)


def _check_names(names: list[str], kind: str) -> None:
    pattern = _INSTALL_MEMBERS if kind == "install" else _ENTITY_MEMBERS
    for name in names:
        path = PurePosixPath(name)
        if path.is_absolute() or ".." in path.parts or not pattern.match(name):
            raise BackupError(f"The backup contains an unexpected file ({name}), so it won't be restored.")


def _check_database(path: Path, what: str, book: bool) -> None:
    from .ledger import integrity_problems

    conn = connect(path)
    try:
        if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise BackupError(f"The {what} in the backup is damaged.")
        problems = integrity_problems(conn) if book else []
    finally:
        conn.close()
    if problems:
        raise BackupError(f"The books in the backup ({what}) don't balance: " + "; ".join(problems))


def inspect(path: Path) -> dict[str, Any]:
    """Check a backup can be restored and return its manifest. Raises BackupError."""
    if not zipfile.is_zipfile(path):
        raise BackupError(f"{path} isn't a Ledger backup (it isn't a zip file).")
    with zipfile.ZipFile(path) as archive, tempfile.TemporaryDirectory() as work:
        names = archive.namelist()
        if MANIFEST not in names:
            raise BackupError(f"{path} isn't a Ledger backup (no manifest in it).")
        manifest: dict[str, Any] = json.loads(archive.read(MANIFEST))
        if manifest.get("format") != "ledgerstudio-backup":
            raise BackupError(f"{path} isn't a Ledger backup.")
        kind = manifest.setdefault("kind", "entity")  # 0.7 backups held one set of books
        _check_names(names, kind)
        newer = set(manifest.get("migrations", [])) - {v for v, _, _ in _migrations(BOOK_MIGRATIONS)}
        newer |= set(manifest.get("main_migrations", [])) - {v for v, _, _ in _migrations(MAIN_MIGRATIONS)}
        if newer:
            raise BackupError(
                f"The backup was made by a newer Ledger ({manifest.get('app_version')}). "
                "Update this install first, then restore it."
            )
        if archive.testzip() is not None:
            raise BackupError("The backup is damaged: a file in it fails its checksum.")
        if kind == "install":
            if MAIN not in names:
                raise BackupError("The backup has no main database in it.")
            archive.extract(MAIN, work)
            _check_database(Path(work) / MAIN, "main database", book=False)
            for entity in manifest.get("entities", []):
                member = f"{entity.get('path') or 'books/' + entity['id']}/{DATABASE}"
                archive.extract(member, work)
                _check_database(Path(work) / member, entity.get("organisation") or entity["id"], book=True)
        else:
            if DATABASE not in names:
                raise BackupError(f"{path} isn't a Ledger backup (no database in it).")
            archive.extract(DATABASE, work)
            _check_database(Path(work) / DATABASE, "database", book=True)
    return manifest


def restore(
    settings: Settings, path: Path, owner_email: str | None = None
) -> tuple[dict[str, Any], Path | None, str | None]:
    """Put a backup back. Run with the app stopped. Returns the manifest, the safety backup
    of what was there before (if anything), and for an entity backup the entity's id.

    A whole-install backup replaces everything. An entity backup replaces that entity if
    it's still here, or comes back as an entity of its own, owned by the owners it had
    (those who still have logins), else `owner_email`, else the install's first login."""
    manifest = inspect(path)
    if manifest["kind"] == "install":
        safety = (
            create(settings, _free(settings.backup_dir / f"{PREFIX}{_stamp()}-before-restore.zip"))
            if settings.database_path.exists()
            else None
        )
        _restore_install(settings, path)
        migrate(settings)
        return manifest, safety, None
    return _restore_entity(settings, path, manifest, owner_email)


def _restore_install(settings: Settings, path: Path) -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path) as archive, tempfile.TemporaryDirectory(dir=settings.data_dir) as work:
        archive.extractall(work)
        for suffix in ("", "-wal", "-shm"):
            Path(f"{settings.database_path}{suffix}").unlink(missing_ok=True)
        (Path(work) / MAIN).replace(settings.database_path)
        for folder in (settings.books_dir, settings.accounts_dir):
            if folder.exists():
                shutil.rmtree(folder)
        # 0.9.14 on: data/accounts/<account>/books/<entity>; before: data/books/<entity>
        # (moved into an account when the app next starts).
        for name, folder in (("accounts", settings.accounts_dir), ("books", settings.books_dir)):
            staged = Path(work) / name
            if staged.is_dir():
                staged.replace(folder)
        settings.forget_places()
        for folder in [*settings.accounts_dir.glob("*/books/*"), *settings.books_dir.glob("*")]:
            if folder.is_dir():
                (folder / "attachments").mkdir(exist_ok=True)


def _restore_entity(
    settings: Settings, path: Path, manifest: dict[str, Any], owner_email: str | None
) -> tuple[dict[str, Any], Path | None, str]:
    from . import tenancy
    from .db import migrate_book, transaction
    from .ids import new_id

    migrate(settings)  # the main database must exist to register the entity
    main = connect(settings.database_path)
    try:
        wanted = manifest.get("entity_id")
        exists = wanted and main.execute("SELECT 1 FROM entities WHERE id = ?", (wanted,)).fetchone()
        keep_id = wanted and (exists or re.fullmatch(_ID, str(wanted)))
        entity_id = str(wanted) if keep_id else new_id("entity")
        book = settings.book(entity_id) if exists else None
        safety = (
            create_entity(settings, entity_id, label=f"before-restore-{_stamp()}")
            if exists and book and book.database_path.exists()
            else None
        )

        owners: list[str] = []
        if not exists:
            emails = [e.lower() for e in manifest.get("owners", [])] or (
                [owner_email.lower()] if owner_email else []
            )
            owners = (
                [
                    row[0]
                    for row in main.execute(
                        f"SELECT id FROM users WHERE email IN ({','.join('?' * len(emails))})", emails
                    )
                ]
                if emails
                else []
            )
            if not owners:
                first = main.execute("SELECT id FROM users ORDER BY created_at LIMIT 1").fetchone()
                owners = [first[0]] if first else []
            # Into the account of its first owner who has one (a new account if none does).
            mine = [a for user_id in owners for a in tenancy.owned(main, user_id)]
            with transaction(main):
                account_id = mine[0] if mine else tenancy.create(main, "", owners[0] if owners else None)
                for user_id in owners:
                    tenancy.add_member(main, account_id, user_id, "owner")
                main.execute(
                    "INSERT INTO entities (id, name, created_at, account_id) VALUES (?, ?, ?, ?)",
                    (entity_id, manifest.get("organisation", ""), now(), account_id),
                )
                for user_id in owners:
                    main.execute(
                        "INSERT INTO memberships (user_id, entity_id, role, created_at)"
                        " VALUES (?, ?, 'owner', ?)",
                        (user_id, entity_id, now()),
                    )
            book = settings.book(entity_id, account_id)
        assert book is not None
        book.folder.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(path) as archive, tempfile.TemporaryDirectory(dir=book.folder) as work:
            archive.extractall(work)
            for suffix in ("-wal", "-shm"):
                Path(f"{book.database_path}{suffix}").unlink(missing_ok=True)
            (Path(work) / DATABASE).replace(book.database_path)
            if book.attachments_dir.exists():
                shutil.rmtree(book.attachments_dir)
            staged = Path(work) / "attachments"
            if staged.is_dir():
                staged.replace(book.attachments_dir)
            else:
                book.attachments_dir.mkdir()

    finally:
        main.close()
    migrate_book(settings, entity_id)  # a 0.7 backup still has its own logins: 006 drops them
    return manifest, safety, entity_id
