"""Accounts: the customers of an install.

An account owns sets of books (entities), which sit together in its own folder,
data/accounts/<account id>/books/<entity id>/, so one customer can be backed up, exported,
moved or deleted as a whole. Its owners start and delete its books and bring people in;
everyone else is a member, with a role on each set of books they've been given.

A person can belong to several accounts (their own, and a client's who invited them). The
person who runs the server is the install's administrator (`users.is_admin`): the first
login, who can see every account.

(The module is called tenancy because `accounts.py` was already logins and sessions.)
"""

from __future__ import annotations

import logging
import shutil
import sqlite3
from typing import Any

from .config import HUB_ACCOUNT, Settings
from .db import now, transaction
from .errors import ProblemError, not_found
from .ids import new_id

log = logging.getLogger("studioapps.ledger")


def create(main: sqlite3.Connection, name: str, owner_id: str | None) -> str:
    """A new account, owned by `owner_id`. Runs inside a write transaction."""
    account_id = new_id("tenant")
    main.execute(
        "INSERT INTO accounts (id, name, created_at, created_by) VALUES (?, ?, ?, ?)",
        (account_id, name.strip(), now(), owner_id),
    )
    if owner_id:
        add_member(main, account_id, owner_id, "owner")
    return account_id


def add_member(main: sqlite3.Connection, account_id: str, user_id: str, role: str) -> None:
    """Join an account (an owner stays an owner if added again as a member)."""
    main.execute(
        "INSERT INTO account_members (account_id, user_id, role, created_at) VALUES (?, ?, ?, ?)"
        " ON CONFLICT (account_id, user_id) DO UPDATE SET role ="
        " CASE WHEN account_members.role = 'owner' THEN 'owner' ELSE excluded.role END",
        (account_id, user_id, role, now()),
    )


def get(main: sqlite3.Connection, account_id: str) -> sqlite3.Row:
    row: sqlite3.Row | None = main.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
    if row is None:
        raise not_found("Account", account_id)
    return row


def of_entity(main: sqlite3.Connection, entity_id: str) -> str | None:
    row = main.execute("SELECT account_id FROM entities WHERE id = ?", (entity_id,)).fetchone()
    return row[0] if row else None


def role_in(main: sqlite3.Connection, user_id: str, account_id: str | None) -> str | None:
    if not account_id:
        return None
    scoped = HUB_ACCOUNT.get()
    if scoped is not None and account_id != scoped:
        return None
    row = main.execute(
        "SELECT role FROM account_members WHERE user_id = ? AND account_id = ?", (user_id, account_id)
    ).fetchone()
    return row[0] if row else None


def owned(main: sqlite3.Connection, user_id: str) -> list[str]:
    return [
        r[0]
        for r in main.execute(
            "SELECT m.account_id FROM account_members m JOIN accounts a ON a.id = m.account_id"
            " WHERE m.user_id = ? AND m.role = 'owner' AND (? IS NULL OR a.id = ?)"
            " ORDER BY a.created_at, a.id",
            (user_id, HUB_ACCOUNT.get(), HUB_ACCOUNT.get()),
        )
    ]


def for_user(main: sqlite3.Connection, user_id: str) -> list[dict[str, Any]]:
    return [
        {"id": r["id"], "name": r["name"], "role": r["role"], "status": r["status"]}
        for r in main.execute(
            "SELECT a.id, a.name, a.status, m.role FROM account_members m"
            " JOIN accounts a ON a.id = m.account_id WHERE m.user_id = ? AND (? IS NULL OR a.id = ?)"
            " ORDER BY a.created_at, a.id",
            (user_id, HUB_ACCOUNT.get(), HUB_ACCOUNT.get()),
        )
    ]


def for_new_books(
    main: sqlite3.Connection, user_id: str, open_entity: str | None, wanted: str | None = None
) -> str:
    """The account new books go into: the one asked for (if they own it), else the account
    of the books they have open (if they own it), else their first."""
    mine = owned(main, user_id)
    if wanted:
        if wanted not in mine:
            raise ProblemError(
                403, "forbidden", "Not your account", "Only its owners can add books to an account."
            )
        return wanted
    current = of_entity(main, open_entity) if open_entity else None
    if current in mine:
        return str(current)
    if mine:
        return mine[0]
    raise ProblemError(
        403, "forbidden", "Owners only", "Only the owner of an account can start new books in it."
    )


def rename(main: sqlite3.Connection, account_id: str, name: str) -> None:
    main.execute("UPDATE accounts SET name = ? WHERE id = ?", (name.strip(), account_id))


def size_on_disk(settings: Settings, account_id: str) -> int:
    folder = settings.account_folder(account_id)
    if not folder.is_dir():
        return 0
    return sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())


def overview(settings: Settings, main: sqlite3.Connection) -> list[dict[str, Any]]:
    """Every account on the install, for its administrator."""
    rows = main.execute("SELECT * FROM accounts ORDER BY created_at, id").fetchall()
    out = []
    for row in rows:
        out.append(
            {
                "id": row["id"],
                "name": row["name"],
                "status": row["status"],
                "created_at": row["created_at"],
                "owners": [
                    r[0]
                    for r in main.execute(
                        "SELECT u.email FROM account_members m JOIN users u ON u.id = m.user_id"
                        " WHERE m.account_id = ? AND m.role = 'owner' ORDER BY u.email",
                        (row["id"],),
                    )
                ],
                "people": main.execute(
                    "SELECT COUNT(*) FROM account_members WHERE account_id = ?", (row["id"],)
                ).fetchone()[0],
                "books": main.execute(
                    "SELECT COUNT(*) FROM entities WHERE account_id = ?", (row["id"],)
                ).fetchone()[0],
                "bytes": size_on_disk(settings, row["id"]),
            }
        )
    return out


def is_admin(main: sqlite3.Connection, user_id: str) -> bool:
    row = main.execute("SELECT is_admin FROM users WHERE id = ?", (user_id,)).fetchone()
    return bool(row and row[0])


# ---------------------------------------------------------------------------
# Upgrading an install from before accounts (0.8 to 0.9.13)


def upgrade(settings: Settings, main: sqlite3.Connection) -> list[str]:
    """Books with no account become one account's: the install's owners own it, everyone else
    with books is a member. Their folders move from data/books/ into the account's folder.
    The first login becomes the install's administrator."""
    done: list[str] = []
    if not main.execute("SELECT 1 FROM users WHERE is_admin = 1").fetchone():
        first = main.execute("SELECT id FROM users ORDER BY created_at, id LIMIT 1").fetchone()
        if first:
            with transaction(main):
                main.execute("UPDATE users SET is_admin = 1 WHERE id = ?", (first[0],))
    loose = [
        r[0] for r in main.execute("SELECT id FROM entities WHERE account_id IS NULL ORDER BY created_at")
    ]
    if not loose:
        return done
    with transaction(main):
        existing = main.execute("SELECT id FROM accounts ORDER BY created_at LIMIT 1").fetchone()
        if existing:
            account_id = existing[0]
        else:
            first_owner = main.execute(
                "SELECT u.id, u.name FROM memberships m JOIN users u ON u.id = m.user_id"
                " WHERE m.role = 'owner' ORDER BY u.created_at LIMIT 1"
            ).fetchone()
            account_id = create(main, first_owner["name"] if first_owner else "", None)
        for row in main.execute(
            "SELECT DISTINCT m.user_id, MAX(m.role = 'owner') AS owns FROM memberships m"
            f" WHERE m.entity_id IN ({', '.join('?' * len(loose))}) GROUP BY m.user_id",
            loose,
        ).fetchall():
            add_member(main, account_id, row["user_id"], "owner" if row["owns"] else "member")
        main.execute(
            f"UPDATE entities SET account_id = ? WHERE id IN ({', '.join('?' * len(loose))})",
            (account_id, *loose),
        )
    for entity_id in loose:
        old = settings.books_dir / entity_id
        new = settings.book(entity_id, account_id).folder
        if old.is_dir() and not new.exists():
            new.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(old), str(new))
        done.append(f"accounts: {entity_id} moved into account {account_id}")
    if settings.books_dir.is_dir() and not any(settings.books_dir.iterdir()):
        settings.books_dir.rmdir()
    log.info("Upgraded to accounts: %d set(s) of books now in account %s", len(loose), account_id)
    return done
