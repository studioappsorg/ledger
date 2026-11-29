"""Signing up, forgotten passwords and invitations: everything done by an emailed link.

Who can sign up is the administrator's choice (Settings → Install):
  closed   only the people already here, and those they give books to (the default);
  invite   people the administrator invites to start an account of their own;
  open     anyone, after confirming their email address.

Signing up makes a login, an account of the person's own and an empty set of books. Links go
out through the install's email settings, which the administrator sets (also used for
two-factor codes); without them nobody can sign up or reset a password by email, and people
are given books with a temporary password as before.

Links last: sign-up confirmation 24 hours, password reset 1 hour, invitations 7 days.
Asking for a link never says whether an address has a login.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Any

from . import accounts, mailer, tenancy
from .config import Settings
from .db import now, transaction
from .errors import ProblemError

MODES = ("closed", "invite", "open")
LIFETIMES = {"verify": timedelta(hours=24), "reset": timedelta(hours=1), "invite": timedelta(days=7)}


def mode(main: sqlite3.Connection) -> str:
    row = main.execute("SELECT value FROM settings WHERE name = 'registration'").fetchone()
    value = json.loads(row["value"]) if row else "closed"
    return value if value in MODES else "closed"


def set_mode(main: sqlite3.Connection, value: str) -> None:
    if value != "closed" and not email_ready(main):
        raise ProblemError(
            409, "email-not-set-up", "Set up email first", "Sign-up and invitations are confirmed by email."
        )
    main.execute(
        "INSERT INTO settings (name, value, updated_at) VALUES ('registration', ?, ?)"
        " ON CONFLICT (name) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
        (json.dumps(value), now()),
    )


def email_ready(main: sqlite3.Connection) -> bool:
    return mailer.get(main).configured


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _issue(
    main: sqlite3.Connection,
    purpose: str,
    email: str,
    *,
    user_id: str | None = None,
    data: dict[str, Any] | None = None,
    created_by: str | None = None,
) -> str:
    """Make a link token. Runs inside a write transaction. Earlier unused ones of the same kind
    for the same address stop working."""
    token = secrets.token_urlsafe(32)
    moment = datetime.now(UTC)
    main.execute("DELETE FROM email_tokens WHERE expires_at < ?", (_iso(moment),))
    main.execute(
        "UPDATE email_tokens SET used_at = ? WHERE email = ? AND purpose = ? AND used_at IS NULL",
        (_iso(moment), email, purpose),
    )
    main.execute(
        "INSERT INTO email_tokens (token_hash, purpose, email, user_id, data, created_by, created_at,"
        " expires_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            _hash(token),
            purpose,
            email,
            user_id,
            json.dumps(data or {}),
            created_by,
            _iso(moment),
            _iso(moment + LIFETIMES[purpose]),
        ),
    )
    return token


def peek(main: sqlite3.Connection, token: str, purpose: str) -> sqlite3.Row:
    """A link that's still good (not used, not expired), or a 410."""
    row = main.execute(
        "SELECT * FROM email_tokens WHERE token_hash = ? AND purpose = ?", (_hash(token), purpose)
    ).fetchone()
    if row is None or row["used_at"] or datetime.fromisoformat(row["expires_at"]) < datetime.now(UTC):
        raise ProblemError(
            410,
            "link-expired",
            "That link has expired or been used",
            "Ask for a new one." if purpose != "invite" else "Ask whoever invited you to send another.",
        )
    found: sqlite3.Row = row
    return found


def _use(main: sqlite3.Connection, token: str, purpose: str) -> sqlite3.Row:
    row = peek(main, token, purpose)
    main.execute("UPDATE email_tokens SET used_at = ? WHERE token_hash = ?", (now(), row["token_hash"]))
    return row


def _send(main: sqlite3.Connection, to: str, subject: str, text: str) -> None:
    settings = mailer.get(main)
    if not settings.configured:
        raise ProblemError(409, "email-not-set-up", "Email isn't set up on this install", None)
    mailer.send(settings, to=to, subject=subject, text=text)


def _new_account_and_books(
    settings: Settings, main: sqlite3.Connection, user_id: str, account_name: str, books_name: str = ""
) -> str:
    """Their own account, with one empty set of books (named for the business, if they gave
    one, so the welcome questions start with it filled in)."""
    from . import entities

    with transaction(main):
        account_id = tenancy.create(main, account_name, user_id)
    return entities.create(settings, main, user_id, books_name, account_id)


# ---------------------------------------------------------------------------
# Signing up


def register(
    main: sqlite3.Connection, base: str, *, name: str, email: str, password: str, account_name: str = ""
) -> None:
    """Email a link to confirm the address. Nothing is made until it's followed. Someone who
    already has a login is told so by email instead (so this never reveals who's here)."""
    if mode(main) != "open":
        raise ProblemError(
            403, "signup-closed", "Sign-up isn't open here", "Ask whoever runs it for an invitation."
        )
    problem = accounts.password_problem(password, email)
    if problem:
        raise ProblemError(422, "weak-password", "Choose a stronger password", problem)
    existing = main.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
    if existing:
        _send(
            main,
            email,
            "You already have a LedgerStudio login",
            f"Someone (hopefully you) tried to sign up with this address, but it already has a login.\n\n"
            f"Log in at {base}/ — or if you've forgotten the password, reset it there.",
        )
        return
    with transaction(main):
        token = _issue(
            main,
            "verify",
            email,
            data={
                "name": name,
                "password_hash": accounts.hash_password(password),
                "account_name": account_name,
            },
        )
    _send(
        main,
        email,
        "Confirm your email to finish signing up",
        f"Hi {name},\n\nFollow this link to confirm your email address and start using LedgerStudio:\n\n"
        f"{base}/verify?token={token}\n\nThe link works for 24 hours."
        " If you didn't sign up, ignore this email.",
    )


def verify(settings: Settings, main: sqlite3.Connection, token: str) -> str:
    """Follow a sign-up link: the login, their account and an empty set of books. Returns the
    user's id."""
    with transaction(main):
        row = _use(main, token, "verify")
        data = json.loads(row["data"])
        if main.execute("SELECT 1 FROM users WHERE email = ?", (row["email"],)).fetchone():
            raise ProblemError(409, "already-signed-up", "Already signed up", "Log in instead.")
        user_id = accounts.create_user(
            main, email=row["email"], name=data["name"], password=secrets.token_hex(8)
        )
        main.execute("UPDATE users SET password_hash = ? WHERE id = ?", (data["password_hash"], user_id))
    business = data.get("account_name") or ""
    _new_account_and_books(settings, main, user_id, business or data["name"], business)
    return user_id


# ---------------------------------------------------------------------------
# Forgotten passwords


def forgot(main: sqlite3.Connection, base: str, email: str) -> None:
    """Email a reset link if the address has a login (and say nothing either way)."""
    if not email_ready(main):
        raise ProblemError(
            409,
            "email-not-set-up",
            "Can't send reset links here",
            "Ask whoever runs this server to reset it: ledgerstudio reset-password.",
        )
    user = main.execute("SELECT id, name FROM users WHERE email = ?", (email,)).fetchone()
    if user is None:
        return
    with transaction(main):
        token = _issue(main, "reset", email, user_id=user["id"])
    _send(
        main,
        email,
        "Reset your LedgerStudio password",
        f"Hi {user['name']},\n\nFollow this link to choose a new password:\n\n{base}/reset?token={token}\n\n"
        "It works for an hour. If you didn't ask, ignore this email: your password hasn't changed.",
    )


def reset(main: sqlite3.Connection, token: str, password: str) -> str:
    """Set the new password; every session ends and remembered devices ask for a code again."""
    from . import twofactor

    with transaction(main):
        row = _use(main, token, "reset")
        problem = accounts.password_problem(password, row["email"])
        if problem:
            raise ProblemError(422, "weak-password", "Choose a stronger password", problem)
        main.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (accounts.hash_password(password), row["user_id"]),
        )
        main.execute("DELETE FROM sessions WHERE user_id = ?", (row["user_id"],))
        twofactor.forget_devices(main, row["user_id"])
    return str(row["user_id"])


# ---------------------------------------------------------------------------
# Invitations


def invite_to_books(
    main: sqlite3.Connection,
    base: str,
    inviter: Any,
    *,
    entity_id: str,
    books_name: str,
    email: str,
    name: str,
    role: str,
) -> dict[str, Any]:
    """Someone already here is simply given the books (and told by email). Anyone else gets a
    link to choose their name and password."""
    existing = main.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
    if existing:
        with transaction(main):
            accounts.add_membership(main, existing["id"], entity_id, role)
            account_id = tenancy.of_entity(main, entity_id)
            if account_id:
                tenancy.add_member(main, account_id, existing["id"], "member")
        _send(
            main,
            email,
            f"You've been given {books_name} in LedgerStudio",
            f"{inviter.name} has given you access to {books_name} as {role}.\n\nLog in at {base}/ and choose"
            " them from the books list.",
        )
        return {"user_id": existing["id"], "invited": False}
    with transaction(main):
        token = _issue(
            main,
            "invite",
            email,
            data={"kind": "books", "entity_id": entity_id, "role": role, "name": name, "books": books_name},
            created_by=inviter.id,
        )
    _send(
        main,
        email,
        f"{inviter.name} invited you to {books_name} in LedgerStudio",
        f"Hi {name or 'there'},\n\n{inviter.name} has invited you to work on {books_name} in LedgerStudio"
        f" (as {role}).\n\nChoose your password here:\n\n{base}/invite?token={token}"
        "\n\nThe link works for 7 days.",
    )
    return {"user_id": None, "invited": True}


def invite_account(main: sqlite3.Connection, base: str, inviter: Any, email: str, name: str) -> None:
    """The administrator invites someone to start an account of their own."""
    if main.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone():
        raise ProblemError(
            409, "already-here", "Already has a login", "They can start new books from Settings."
        )
    with transaction(main):
        token = _issue(main, "invite", email, data={"kind": "account", "name": name}, created_by=inviter.id)
    _send(
        main,
        email,
        "You're invited to LedgerStudio",
        f"Hi {name or 'there'},\n\n{inviter.name} has invited you to keep your books in LedgerStudio.\n\n"
        f"Set up your login here:\n\n{base}/invite?token={token}\n\nThe link works for 7 days.",
    )


def invitation(main: sqlite3.Connection, token: str) -> dict[str, Any]:
    """What an invitation is for, to show before it's accepted."""
    row = peek(main, token, "invite")
    data = json.loads(row["data"])
    inviter = main.execute("SELECT name FROM users WHERE id = ?", (row["created_by"],)).fetchone()
    return {
        "email": row["email"],
        "kind": data["kind"],
        "name": data.get("name", ""),
        "books": data.get("books"),
        "role": data.get("role"),
        "invited_by": inviter["name"] if inviter else "",
    }


def accept(settings: Settings, main: sqlite3.Connection, token: str, name: str, password: str) -> str:
    """Accept an invitation: the login, and the books (or an account of their own)."""
    with transaction(main):
        row = _use(main, token, "invite")
        data = json.loads(row["data"])
        problem = accounts.password_problem(password, row["email"])
        if problem:
            raise ProblemError(422, "weak-password", "Choose a stronger password", problem)
        if main.execute("SELECT 1 FROM users WHERE email = ?", (row["email"],)).fetchone():
            raise ProblemError(409, "already-here", "Already has a login", "Log in instead.")
        user_id = accounts.create_user(main, email=row["email"], name=name, password=password)
        if data["kind"] == "books":
            exists = main.execute("SELECT 1 FROM entities WHERE id = ?", (data["entity_id"],)).fetchone()
            if not exists:
                raise ProblemError(410, "gone", "Those books are no longer here", None)
            accounts.add_membership(main, user_id, data["entity_id"], data["role"])
            account_id = tenancy.of_entity(main, data["entity_id"])
            if account_id:
                tenancy.add_member(main, account_id, user_id, "member")
    if data["kind"] == "account":
        _new_account_and_books(settings, main, user_id, name)
    return user_id
