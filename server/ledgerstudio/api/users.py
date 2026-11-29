"""/api/v1/users and /api/v1/api-keys: who can log in, and keys for scripts. Owner only
for changes."""

from __future__ import annotations

import secrets
import sqlite3
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request, Response
from pydantic import EmailStr, Field

from .. import accounts, audit, mailer, signup, tenancy
from ..auth import SCOPES, Principal, create_key
from ..db import now, transaction
from ..deps import Db, MainDb, OwnerPrincipal, ReadKey
from ..errors import ProblemError, not_found
from ..schemas import Strict, normalise_email

router = APIRouter(tags=["Users and keys"])

Role = Literal["owner", "bookkeeper", "accountant"]


class UserIn(Strict):
    email: EmailStr
    name: Annotated[str, Field(min_length=1, max_length=200)]
    role: Role = "bookkeeper"
    invite: bool = False
    """Email them a link to choose their own password (needs the install's email set up),
    instead of making a temporary password to pass on."""


class UserUpdate(Strict):
    name: Annotated[str | None, Field(min_length=1, max_length=200)] = None
    role: Role | None = None


class KeyIn(Strict):
    name: Annotated[str, Field(min_length=1, max_length=200)]
    scopes: Annotated[
        list[Literal["read", "write"]], Field(min_length=1, default_factory=lambda: ["read", "write"])
    ]


def _member(main: sqlite3.Connection, user_id: str, entity_id: str) -> sqlite3.Row:
    row: sqlite3.Row | None = main.execute(
        "SELECT u.*, m.role FROM users u JOIN memberships m ON m.user_id = u.id"
        " WHERE u.id = ? AND m.entity_id = ?",
        (user_id, entity_id),
    ).fetchone()
    if row is None:
        raise not_found("User", user_id)
    return row


def _owners(main: sqlite3.Connection, entity_id: str) -> int:
    count: int = main.execute(
        "SELECT COUNT(*) FROM memberships WHERE entity_id = ? AND role = 'owner'", (entity_id,)
    ).fetchone()[0]
    return count


def _entity(who: Principal) -> str:
    assert who.entity_id is not None  # the Db dependency has checked
    return who.entity_id


@router.get("/users", summary="Who can use these books")
def list_users(main: MainDb, conn: Db, key: ReadKey) -> dict[str, Any]:
    rows = main.execute(
        "SELECT u.*, m.role FROM users u JOIN memberships m ON m.user_id = u.id"
        " WHERE m.entity_id = ? ORDER BY u.created_at",
        (_entity(key),),
    ).fetchall()
    return {"data": [accounts.public_user(row) for row in rows]}


@router.post("/users", status_code=201, summary="Give someone access to these books")
def add_user(body: UserIn, request: Request, main: MainDb, conn: Db, owner: OwnerPrincipal) -> dict[str, Any]:
    """Owner only. Someone new gets a login with a temporary password, returned once:
    pass it on, and they change it after logging in. Someone who already has a login on
    this install (for other books) just gets access, with their own password.
    Roles: owner (everything), bookkeeper (day-to-day entry, no lock date or logins),
    accountant (read only)."""
    entity_id = _entity(owner)
    if body.invite:
        return _invite(body, request, main, conn, owner, entity_id)
    email = normalise_email(body.email)
    password: str | None = None
    with transaction(main):
        existing = main.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
        if existing:
            if accounts.entities_role(main, existing["id"], entity_id):
                raise ProblemError(
                    409, "email-taken", "Already has access", f"{email} can already use these books."
                )
            user_id = existing["id"]
            accounts.add_membership(main, user_id, entity_id, body.role)
        else:
            password = secrets.token_urlsafe(12)
            user_id = accounts.create_user(
                main, email=email, name=body.name, password=password, role=body.role, entity_id=entity_id
            )
        account_id = tenancy.of_entity(main, entity_id)
        if account_id:
            tenancy.add_member(main, account_id, user_id, "member")
        created = accounts.public_user(_member(main, user_id, entity_id))
    with transaction(conn):
        audit.record(conn, owner, "user.create", "user", user_id, after=created)
    audit.record_main(
        main,
        owner,
        "access.grant",
        "user",
        user_id,
        entity_id=entity_id,
        after={"email": email, "role": body.role, "new_login": password is not None},
    )
    return {"user": created, "temporary_password": password}


@router.patch("/users/{user_id}", summary="Change someone's name or role in these books")
def update_user(
    user_id: str, body: UserUpdate, main: MainDb, conn: Db, owner: OwnerPrincipal
) -> dict[str, Any]:
    entity_id = _entity(owner)
    with transaction(main):
        row = _member(main, user_id, entity_id)
        before = accounts.public_user(row)
        if body.role and body.role != "owner" and row["role"] == "owner" and _owners(main, entity_id) == 1:
            raise ProblemError(
                409, "last-owner", "Someone must be the owner", "Make someone else the owner first."
            )
        if body.name is not None:
            main.execute("UPDATE users SET name = ? WHERE id = ?", (body.name, user_id))
        if body.role is not None and body.role != row["role"]:
            accounts.add_membership(main, user_id, entity_id, body.role)
        after = accounts.public_user(_member(main, user_id, entity_id))
    if after != before:
        with transaction(conn):
            audit.record(conn, owner, "user.update", "user", user_id, before, after)
        if after["role"] != before["role"]:
            audit.record_main(
                main,
                owner,
                "access.role",
                "user",
                user_id,
                entity_id=entity_id,
                before={"role": before["role"]},
                after={"role": after["role"]},
            )
    return after


@router.delete("/users/{user_id}", status_code=204, summary="Take away someone's access to these books")
def remove_user(user_id: str, main: MainDb, conn: Db, owner: OwnerPrincipal) -> Response:
    """Their login is removed altogether once they have no books left on this install."""
    if user_id == owner.id:
        raise ProblemError(409, "self", "You can't remove yourself", "Ask another owner to do it.")
    entity_id = _entity(owner)
    with transaction(main):
        row = _member(main, user_id, entity_id)
        main.execute("DELETE FROM memberships WHERE user_id = ? AND entity_id = ?", (user_id, entity_id))
        main.execute(
            "UPDATE sessions SET entity_id = NULL WHERE user_id = ? AND entity_id = ?", (user_id, entity_id)
        )
        # No books left in this account: no longer one of its members (its owners stay).
        account_id = tenancy.of_entity(main, entity_id)
        if (
            account_id
            and not main.execute(
                "SELECT 1 FROM memberships m JOIN entities e ON e.id = m.entity_id"
                " WHERE m.user_id = ? AND e.account_id = ?",
                (user_id, account_id),
            ).fetchone()
        ):
            main.execute(
                "DELETE FROM account_members WHERE account_id = ? AND user_id = ? AND role = 'member'",
                (account_id, user_id),
            )
        # A login with no books and no account of its own has nothing left to open.
        if not main.execute(
            "SELECT 1 FROM memberships WHERE user_id = ?"
            " UNION SELECT 1 FROM account_members WHERE user_id = ?",
            (user_id, user_id),
        ).fetchone():
            main.execute("DELETE FROM users WHERE id = ?", (user_id,))
    with transaction(conn):
        audit.record(conn, owner, "user.delete", "user", user_id, before=accounts.public_user(row))
    audit.record_main(
        main,
        owner,
        "access.revoke",
        "user",
        user_id,
        entity_id=entity_id,
        before={"email": row["email"], "role": row["role"]},
    )
    return Response(status_code=204)


class TwoFactorRule(Strict):
    required: bool


@router.get("/users/two-factor", summary="Is two-factor login required for these books?")
def two_factor_rule(main: MainDb, conn: Db, who: ReadKey) -> dict[str, Any]:
    """Also who has it on, so the owner can see who will be asked for a code."""
    entity_id = _entity(who)
    required = bool(
        main.execute("SELECT require_two_factor FROM entities WHERE id = ?", (entity_id,)).fetchone()[0]
    )
    people = main.execute(
        "SELECT u.id, u.two_factor FROM memberships m JOIN users u ON u.id = m.user_id WHERE m.entity_id = ?",
        (entity_id,),
    ).fetchall()
    return {
        "required": required,
        "email_ready": mailer.get(conn).configured,
        "on": [r["id"] for r in people if r["two_factor"] or required],
    }


@router.put("/users/two-factor", summary="Require two-factor login for these books (owner only)")
def set_two_factor_rule(body: TwoFactorRule, main: MainDb, conn: Db, owner: OwnerPrincipal) -> dict[str, Any]:
    """When required, everyone who can use these books gets a code by email at each login
    (unless they ticked "don't ask again on this device"). Needs email set up here first."""
    entity_id = _entity(owner)
    if body.required and not mailer.get(conn).configured:
        raise ProblemError(
            409,
            "email-not-set-up",
            "Email isn't set up",
            "Codes are sent by email. Set up email in Settings → Email first.",
        )
    with transaction(main):
        main.execute(
            "UPDATE entities SET require_two_factor = ? WHERE id = ?", (int(body.required), entity_id)
        )
        audit.record_main(
            main,
            owner,
            "access.two_factor_required" if body.required else "access.two_factor_optional",
            "entity",
            entity_id,
            entity_id=entity_id,
        )
    return two_factor_rule(main, conn, owner)


@router.get("/users/activity", summary="Sign-ins and access for these books (owner only)")
def activity(main: MainDb, conn: Db, owner: OwnerPrincipal, limit: int = 100) -> dict[str, Any]:
    """From the main audit trail: logins, failed logins, logouts and password changes by
    anyone who can use these books, and access given, changed or taken away."""
    entity_id = _entity(owner)
    members = [
        r[0] for r in main.execute("SELECT user_id FROM memberships WHERE entity_id = ?", (entity_id,))
    ]
    emails = (
        [
            r[0]
            for r in main.execute(
                f"SELECT email FROM users WHERE id IN ({', '.join('?' * len(members))})", members
            )
        ]
        if members
        else []
    )
    clauses = ["entity_id = ?"]
    params: list[Any] = [entity_id]
    if members:
        clauses.append(f"(object_type = 'user' AND object_id IN ({', '.join('?' * len(members))}))")
        params += members
    if emails:
        clauses.append(
            f"(action IN ('login.failed', 'login.blocked') AND object_id IN ({', '.join('?' * len(emails))}))"
        )
        params += emails
    rows = main.execute(
        f"SELECT * FROM audit_log WHERE {' OR '.join(clauses)} ORDER BY rowid DESC LIMIT ?",
        (*params, min(limit, 500)),
    ).fetchall()
    return {"data": [audit.public(r) for r in rows]}


@router.get("/api-keys", summary="API keys for these books")
def list_keys(main: MainDb, conn: Db, owner: OwnerPrincipal) -> dict[str, Any]:
    rows = main.execute(
        "SELECT * FROM api_keys WHERE entity_id = ? ORDER BY id", (_entity(owner),)
    ).fetchall()
    return {
        "data": [
            {
                "id": row["id"],
                "name": row["name"],
                "prefix": row["prefix"],
                "scopes": row["scopes"].split(),
                "created_at": row["created_at"],
                "last_used_at": row["last_used_at"],
                "revoked_at": row["revoked_at"],
            }
            for row in rows
        ]
    }


@router.post("/api-keys", status_code=201, summary="Create an API key for these books")
def add_key(body: KeyIn, main: MainDb, conn: Db, owner: OwnerPrincipal) -> dict[str, Any]:
    """The key is shown once, here, and never again. It works on these books only."""
    scopes = frozenset(body.scopes) & frozenset(SCOPES)
    with transaction(main):
        key = create_key(main, body.name, scopes, _entity(owner))
    with transaction(conn):
        audit.record(
            conn,
            owner,
            "api_key.create",
            "api_key",
            key.id,
            after={"name": body.name, "scopes": sorted(scopes)},
        )
    return {"id": key.id, "name": body.name, "scopes": sorted(scopes), "key": key.token}


@router.delete("/api-keys/{key_id}", status_code=204, summary="Revoke an API key")
def revoke_key(key_id: str, main: MainDb, conn: Db, owner: OwnerPrincipal) -> Response:
    with transaction(main):
        changed = main.execute(
            "UPDATE api_keys SET revoked_at = ? WHERE id = ? AND entity_id = ? AND revoked_at IS NULL",
            (now(), key_id, _entity(owner)),
        ).rowcount
        if not changed:
            raise not_found("API key", key_id)
    with transaction(conn):
        audit.record(conn, owner, "api_key.revoke", "api_key", key_id)
    return Response(status_code=204)


def _invite(
    body: UserIn, request: Request, main: MainDb, conn: Db, owner: Principal, entity_id: str
) -> dict[str, Any]:
    from .auth import link_base

    if not signup.email_ready(main):
        raise ProblemError(
            409,
            "email-not-set-up",
            "Email isn't set up on this install",
            "Invitations go by email. Without it, add them with a temporary password instead.",
        )
    email = normalise_email(body.email)
    books_name = conn.execute("SELECT name FROM organisation WHERE id = 1").fetchone()["name"]
    done = signup.invite_to_books(
        main,
        link_base(request),
        owner,
        entity_id=entity_id,
        books_name=books_name or "your books",
        email=email,
        name=body.name,
        role=body.role,
    )
    audit.record_main(
        main,
        owner,
        "access.invite" if done["invited"] else "access.grant",
        "user",
        done["user_id"] or email,
        entity_id=entity_id,
        after={"email": email, "role": body.role, "invited": done["invited"]},
    )
    user = accounts.public_user(_member(main, done["user_id"], entity_id)) if done["user_id"] else None
    return {"user": user, "temporary_password": None, "invited": done["invited"], "email": email}
