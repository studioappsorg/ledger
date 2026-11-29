"""Command line: `ledgerstudio serve | migrate | backup | check | create-api-key | ...`."""

from __future__ import annotations

import argparse
import sys

from . import audit
from .auth import SCOPES, create_key, parse_scopes
from .config import Settings
from .db import connect, migrate, now, transaction


def _serve(args: argparse.Namespace) -> int:
    import os

    import uvicorn

    # Behind the installer's Caddy, the app is only reachable through the proxy, so it
    # trusts the proxy's X-Forwarded-For (for login throttling).
    trusted = os.environ.get("LEDGERSTUDIO_TRUSTED_PROXIES", "127.0.0.1")
    from . import devweb

    watcher = devweb.start_watch() if devweb.wanted() else None
    if os.environ.get("LEDGERSTUDIO_EXIT_WITH_LAUNCHER") == "1":
        _exit_with_launcher()
    try:
        uvicorn.run(
            "ledgerstudio.app:create_app",
            factory=True,
            host=args.host,
            port=args.port,
            # Behind StudioHub the app checks the gateway's own address first, then believes its
            # X-Forwarded-For (STUDIO_GATEWAY_IPS), so uvicorn mustn't rewrite the address first.
            proxy_headers=not Settings.from_env().hub,
            forwarded_allow_ips=trusted,
        )
    finally:
        if watcher is not None:
            devweb.stop(watcher)
    return 0


def _exit_with_launcher() -> None:
    """Shut down when the launcher that started us goes (scripts/dev.mjs, used by VS Code's F5).

    The launcher holds our stdin open; when it stops, however it stops, stdin reaches its end
    and we shut down as if Ctrl+C had been pressed, so the port is free for the next F5.
    """
    import _thread
    import signal
    import threading

    def watch() -> None:
        while sys.stdin.read(4096):
            pass
        _thread.interrupt_main(signal.SIGINT)

    threading.Thread(target=watch, name="exit-with-launcher", daemon=True).start()


def _backup(args: argparse.Namespace) -> int:
    """A complete backup (database and attachments) while the app keeps running."""
    from pathlib import Path

    from . import backup

    settings = Settings.from_env()
    migrate(settings)
    path = backup.create(settings, Path(args.path) if args.path else None, keep=args.keep)
    main = connect(settings.database_path)
    audit.record_main(
        main, audit.SYSTEM, "backup.create", "backup", path.name, after={"size": path.stat().st_size}
    )
    main.close()
    if not args.quiet:
        print(path)
    return 0


def _restore(args: argparse.Namespace) -> int:
    """Put a backup back. The app must be stopped (the server's `ledgerstudio restore` does this)."""
    from pathlib import Path

    from . import backup

    settings = Settings.from_env()
    path = Path(args.file)
    try:
        manifest = backup.inspect(path)
    except backup.BackupError as exc:
        print(f"Can't restore: {exc}", file=sys.stderr)
        return 1
    if manifest["kind"] == "install":
        books = manifest.get("entities", [])
        print(
            f"Backup of the whole install made {manifest['created_at']} by LedgerStudio"
            f" {manifest['app_version']}: {len(books)} set(s) of books"
            + (": " + ", ".join(b.get("organisation") or b["id"] for b in books) if books else "")
            + "."
        )
        warning = "This replaces ALL current data: every set of books and every login."
    else:
        print(
            f"Backup of {manifest.get('organisation') or 'one set of books'} made {manifest['created_at']}"
            f" by LedgerStudio {manifest['app_version']}: {manifest['journal_entries']} entries,"
            f" {manifest['attachments']} attachments."
        )
        warning = (
            "These books replace the same books if they're still here, or are added alongside"
            " the others. Nothing else changes."
        )
    if not args.yes:
        answer = input(f'{warning} Type "restore" to continue: ')
        if answer.strip() != "restore":
            print("Cancelled.")
            return 1
    _, safety, entity_id = backup.restore(settings, path, owner_email=args.owner)
    main = connect(settings.database_path)
    audit.record_main(
        main,
        audit.SYSTEM,
        "backup.restore",
        "backup",
        path.name,
        entity_id=entity_id,
        after={
            "kind": manifest["kind"],
            "made": manifest["created_at"],
            "saved_first": safety.name if safety else None,
        },
    )
    main.close()
    if safety:
        print(f"What was there before is saved in {safety}")
    print(f"Restored{f' as entity {entity_id}' if entity_id else ''}.")
    return 0


def _migrate(_: argparse.Namespace) -> int:
    applied = migrate(Settings.from_env())
    print("Applied: " + ", ".join(applied) if applied else "Database is up to date.")
    return 0


def _create_key(args: argparse.Namespace) -> int:
    try:
        scopes = parse_scopes(args.scopes)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2
    settings = Settings.from_env()
    migrate(settings)
    entity_id = _choose_entity(settings, args.entity)
    if entity_id is None:
        return 2
    conn = connect(settings.database_path)
    with transaction(conn):
        key = create_key(conn, args.name, scopes, entity_id)
        audit.record_main(
            conn,
            audit.SYSTEM,
            "api_key.create",
            "api_key",
            key.id,
            entity_id=entity_id,
            after={"name": args.name, "scopes": sorted(scopes), "from": "command line"},
        )
    conn.close()
    print(f"Created API key {key.id} ({' '.join(sorted(scopes))})\n")
    print(f"    {key.token}\n")
    print("Copy it now: it won't be shown again.")
    return 0


def _reset_password(args: argparse.Namespace) -> int:
    import secrets

    from .accounts import end_other_sessions, hash_password
    from .schemas import normalise_email

    settings = Settings.from_env()
    migrate(settings)
    conn = connect(settings.database_path)
    password = secrets.token_urlsafe(12)
    with transaction(conn):
        row = conn.execute("SELECT id FROM users WHERE email = ?", (normalise_email(args.email),)).fetchone()
        if row:
            conn.execute(
                "UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(password), row["id"])
            )
            end_other_sessions(conn, row["id"], None)
            audit.record_main(
                conn,
                audit.SYSTEM,
                "password.reset",
                "user",
                row["id"],
                who="command line",
                after={"email": args.email},
            )
    conn.close()
    if not row:
        print("No user with that email address.", file=sys.stderr)
        return 1
    print(
        f"New password for {args.email}:\n\n    {password}\n\nThey've been logged out everywhere. "
        "Ask them to change it after logging in."
    )
    return 0


def _two_factor_off(args: argparse.Namespace) -> int:
    """For someone locked out by two-factor login (lost mailbox, email not working). Books that
    require it will still ask for a code; the owner can relax that in Settings → Logins."""
    from . import twofactor
    from .schemas import normalise_email

    settings = Settings.from_env()
    migrate(settings)
    conn = connect(settings.database_path)
    with transaction(conn):
        row = conn.execute("SELECT id FROM users WHERE email = ?", (normalise_email(args.email),)).fetchone()
        if row:
            conn.execute("UPDATE users SET two_factor = 0 WHERE id = ?", (row["id"],))
            twofactor.forget_devices(conn, row["id"])
            audit.record_main(
                conn,
                audit.SYSTEM,
                "two_factor.off",
                "user",
                row["id"],
                who="command line",
                after={"email": args.email},
            )
            required = twofactor.required_by_books(conn, row["id"])
    conn.close()
    if not row:
        print("No user with that email address.", file=sys.stderr)
        return 1
    print(f"Two-factor login is off for {args.email}.")
    if required and not args.books:
        print(
            "Books they use still require it, so they'll still be asked for a code. To stop that, run"
            " this again with --books."
        )
    if args.books and required:
        conn = connect(settings.database_path)
        with transaction(conn):
            for entity_id in required:
                conn.execute("UPDATE entities SET require_two_factor = 0 WHERE id = ?", (entity_id,))
                audit.record_main(
                    conn,
                    audit.SYSTEM,
                    "access.two_factor_optional",
                    "entity",
                    entity_id,
                    entity_id=entity_id,
                    who="command line",
                )
        conn.close()
        print(
            f"No longer required by {len(required)} set{'s' if len(required) != 1 else ''} of books they use."
        )
    return 0


def _sample(args: argparse.Namespace) -> int:
    """A sample company to explore, owned by the given login."""
    from . import sample
    from .app import create_app
    from .schemas import normalise_email

    settings = Settings.from_env()
    migrate(settings)
    main = connect(settings.database_path)
    try:
        user = main.execute("SELECT id FROM users WHERE email = ?", (normalise_email(args.email),)).fetchone()
        if user is None:
            print("No user with that email address.", file=sys.stderr)
            return 1
        entity_id = sample.make(create_app(settings), settings, main, user["id"], args.country.upper())
    finally:
        main.close()
    print(f"Made the sample company ({entity_id}). It's in the books list for {args.email}.")
    return 0


def _run_repeats(_: argparse.Namespace) -> int:
    """Make the repeating invoices and bills that have come due (the server also does this hourly)."""
    from .app import run_schedules

    settings = Settings.from_env()
    migrate(settings)
    made = run_schedules(settings)
    print(f"Made {made} repeating document{'s' if made != 1 else ''}.")
    return 0


def _list_keys(_: argparse.Namespace) -> int:
    settings = Settings.from_env()
    migrate(settings)
    conn = connect(settings.database_path)
    rows = conn.execute("SELECT * FROM api_keys ORDER BY id").fetchall()
    conn.close()
    for r in rows:
        state = (
            f"revoked {r['revoked_at']}" if r["revoked_at"] else f"last used {r['last_used_at'] or 'never'}"
        )
        print(f"{r['id']}  {r['prefix']}…  {r['scopes']:<16}  {r['entity_id']}  {r['name']}  ({state})")
    if not rows:
        print("No API keys yet. Create one with: ledgerstudio create-api-key --name <name>")
    return 0


def _revoke_key(args: argparse.Namespace) -> int:
    settings = Settings.from_env()
    conn = connect(settings.database_path)
    with transaction(conn):
        changed = conn.execute(
            "UPDATE api_keys SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL", (now(), args.key_id)
        ).rowcount
    conn.close()
    print("Revoked." if changed else "No active key with that ID.")
    return 0 if changed else 1


def _check(_: argparse.Namespace) -> int:
    """Re-check every entity's journal and every audit trail; exit 1 if anything is wrong (nightly)."""
    import json

    from . import backup, entities
    from .ledger import integrity_problems

    settings = Settings.from_env()
    migrate(settings)
    main = connect(settings.database_path)
    ids = entities.entity_ids(main)
    seen = backup.recorded(main, "audit_heads") or {}
    problems, main_head = audit.verify(main)
    if not audit.still_has(main, seen.get("main")):
        problems.append("Audit trail (logins and books): entries recorded before the last check are missing.")
    heads: dict[str, object] = {"main": main_head}
    for entity_id in ids:
        name = entities.summary(settings, entity_id)["name"] or entity_id
        conn = connect(settings.book(entity_id).database_path)
        found = integrity_problems(conn)
        trail, head = audit.verify(conn)
        found += trail
        if not audit.still_has(conn, seen.get(entity_id)):
            found.append("Audit trail: entries recorded before the last check are missing.")
        heads[entity_id] = head
        problems += [f"{name}: {problem}" for problem in found]
        conn.close()
    main.execute(
        "INSERT INTO settings (name, value, updated_at) VALUES ('audit_heads', ?, ?)"
        " ON CONFLICT (name) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
        (json.dumps(heads), now()),
    )
    audit.record_main(
        main,
        audit.SYSTEM,
        "check.run",
        "install",
        "check",
        after={"ok": not problems, "problems": len(problems)},
    )
    main.close()
    backup.record(settings, "last_check", {"at": now(), "ok": not problems, "problems": problems[:20]})
    for problem in problems:
        print(problem)
    if not problems:
        count = f"{len(ids)} set{'s' if len(ids) != 1 else ''} of books"
        print(
            f"The books are sound ({count}): every entry balances, every trial balance totals zero,"
            " and the audit trails are intact."
        )
    return 1 if problems else 0


def _choose_entity(settings: Settings, given: str | None) -> str | None:
    from . import entities

    main = connect(settings.database_path)
    ids = entities.entity_ids(main)
    main.close()
    if given:
        matches = [
            i
            for i in ids
            if i == given or entities.summary(settings, i)["name"].casefold() == given.casefold()
        ]
        if len(matches) == 1:
            return matches[0]
        print(
            f"No single set of books called {given!r}. Run `ledgerstudio entities` to see them.",
            file=sys.stderr,
        )
        return None
    if len(ids) == 1:
        return ids[0]
    print(
        "Say which books with --entity (an id or name). Run `ledgerstudio entities` to see them.",
        file=sys.stderr,
    )
    return None


def _entities(_: argparse.Namespace) -> int:
    from . import entities

    settings = Settings.from_env()
    migrate(settings)
    main = connect(settings.database_path)
    rows = main.execute("SELECT * FROM entities ORDER BY created_at").fetchall()
    for row in rows:
        info = entities.describe(settings, main, row, None)
        where = info["country"] or "not set up"
        owners = ", ".join(info["owners"]) or "-"
        print(f"{row['id']}  {info['name']:<30}  {where:<11}  {info['entries']:>6} entries  owners: {owners}")
    main.close()
    if not rows:
        print("No books yet. Open LedgerStudio in a browser to set up the first.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ledgerstudio", description="LedgerStudio server")
    commands = parser.add_subparsers(dest="command", required=True)

    serve = commands.add_parser("serve", help="Run the web server (applies migrations)")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8080)
    serve.set_defaults(run=_serve)

    commands.add_parser("migrate", help="Apply database migrations").set_defaults(run=_migrate)
    commands.add_parser("entities", help="List the sets of books on this install").set_defaults(run=_entities)
    backup = commands.add_parser(
        "backup", help="Back up every set of books, attachments and logins to one zip while the app runs"
    )
    backup.add_argument("path", nargs="?", help="Where to write it (default: the backups folder)")
    backup.add_argument("--keep", type=int, default=0, help="Then keep only the newest N backups")
    backup.add_argument("--quiet", action="store_true", help="Print nothing (for cron)")
    backup.set_defaults(run=_backup)
    restore = commands.add_parser("restore", help="Replace all data with a backup (stop the app first)")
    restore.add_argument("file")
    restore.add_argument("--yes", action="store_true", help="Don't ask")
    restore.add_argument(
        "--owner", help="For one set of books coming back: who owns them, if their owners have no login here"
    )
    restore.set_defaults(run=_restore)
    commands.add_parser(
        "check", help="Check every entry balances and the trial balance totals zero"
    ).set_defaults(run=_check)

    create = commands.add_parser("create-api-key", help="Create an API key and print it once")
    create.add_argument("--name", required=True, help="What the key is for, e.g. 'bank import script'")
    create.add_argument(
        "--scopes", default="read write", help=f"Any of: {' '.join(SCOPES)} (default: read write)"
    )
    create.add_argument("--entity", help="Which books (id or name); needed when there's more than one")
    create.set_defaults(run=_create_key)

    commands.add_parser("list-api-keys", help="List API keys").set_defaults(run=_list_keys)

    reset = commands.add_parser(
        "reset-password", help="Set a new random password for a user who is locked out"
    )
    reset.add_argument("--email", required=True)
    reset.set_defaults(run=_reset_password)

    made = commands.add_parser("sample", help="Make a sample company to explore")
    made.add_argument("--email", required=True, help="The login who will own it")
    made.add_argument(
        "--country", default="AU", choices=["AU", "NZ", "GB", "US", "CA", "au", "nz", "gb", "us", "ca"]
    )
    made.set_defaults(run=_sample)

    commands.add_parser(
        "run-repeats", help="Make repeating invoices and bills that have come due"
    ).set_defaults(run=_run_repeats)

    off = commands.add_parser("two-factor-off", help="Turn off two-factor login for someone locked out")
    off.add_argument("--email", required=True)
    off.add_argument("--books", action="store_true", help="Also stop their books requiring it")
    off.set_defaults(run=_two_factor_off)

    revoke = commands.add_parser("revoke-api-key", help="Revoke an API key")
    revoke.add_argument("key_id")
    revoke.set_defaults(run=_revoke_key)

    args = parser.parse_args(argv)
    result: int = args.run(args)
    return result


if __name__ == "__main__":
    sys.exit(main())
