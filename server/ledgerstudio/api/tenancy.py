"""/api/v1/account and /api/v1/admin: accounts on the install."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request
from pydantic import EmailStr, Field

from .. import audit, entities, mailer, signup, tenancy
from ..config import Settings
from ..db import transaction
from ..deps import MainDb, UserPrincipal
from ..errors import ProblemError
from ..schemas import Strict

router = APIRouter(tags=["Accounts"])


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def _current(main: MainDb, person: UserPrincipal) -> str:
    """The account of the books open, else the person's first."""
    account_id = tenancy.of_entity(main, person.entity_id) if person.entity_id else None
    if not account_id:
        mine = tenancy.for_user(main, person.id)
        account_id = mine[0]["id"] if mine else None
    if not account_id or not tenancy.role_in(main, person.id, account_id):
        raise ProblemError(404, "no-account", "No account", "You don't belong to an account yet.")
    return account_id


def _account(request: Request, main: MainDb, account_id: str, user_id: str) -> dict[str, Any]:
    row = tenancy.get(main, account_id)
    role = tenancy.role_in(main, user_id, account_id)
    people = [
        {"id": r["id"], "name": r["name"], "email": r["email"], "role": r["role"]}
        for r in main.execute(
            "SELECT u.id, u.name, u.email, m.role FROM account_members m JOIN users u ON u.id = m.user_id"
            " WHERE m.account_id = ? ORDER BY m.role = 'owner' DESC, u.name, u.email",
            (account_id,),
        )
    ]
    books = [
        entities.describe(_settings(request), main, r, entities.role_of(main, user_id, r["id"]))
        for r in main.execute(
            "SELECT * FROM entities WHERE account_id = ? ORDER BY created_at", (account_id,)
        )
    ]
    return {
        "id": row["id"],
        "name": row["name"],
        "status": row["status"],
        "created_at": row["created_at"],
        "role": role,
        "people": people if role == "owner" else [],
        "books": [b for b in books if role == "owner" or b["role"]],
    }


@router.get("/account", summary="Your account")
def get_account(request: Request, main: MainDb, person: UserPrincipal) -> dict[str, Any]:
    """The account of the books you have open: its name, its books and (for its owners) its
    people."""
    return _account(request, main, _current(main, person), person.id)


class AccountChange(Strict):
    name: Annotated[str, Field(min_length=1, max_length=120)]


@router.patch("/account", summary="Rename your account (owners only)")
def rename_account(
    body: AccountChange, request: Request, main: MainDb, person: UserPrincipal
) -> dict[str, Any]:
    account_id = _current(main, person)
    if tenancy.role_in(main, person.id, account_id) != "owner":
        raise ProblemError(403, "forbidden", "Owners only", "Only an owner of the account can rename it.")
    with transaction(main):
        before = tenancy.get(main, account_id)["name"]
        tenancy.rename(main, account_id, body.name)
        audit.record_main(
            main,
            person,
            "account.rename",
            "account",
            account_id,
            before={"name": before},
            after={"name": body.name},
        )
    return _account(request, main, account_id, person.id)


@router.get("/admin/accounts", summary="Every account on the install (administrator only)")
def all_accounts(request: Request, main: MainDb, person: UserPrincipal) -> dict[str, Any]:
    """For whoever runs the server: each account, its owners, how many people and books, and
    the space its folder takes."""
    if not tenancy.is_admin(main, person.id):
        raise ProblemError(
            403, "forbidden", "Administrators only", "Only the install's administrator can see this."
        )
    return {"data": tenancy.overview(_settings(request), main)}


def _admin(main: MainDb, person: UserPrincipal) -> None:
    if not tenancy.is_admin(main, person.id):
        raise ProblemError(
            403, "forbidden", "Administrators only", "Only the install's administrator can do this."
        )


class InstallEmailIn(Strict):
    host: Annotated[str | None, Field(max_length=200)] = None
    port: Annotated[int | None, Field(ge=1, le=65535)] = None
    username: Annotated[str | None, Field(max_length=200)] = None
    password: Annotated[str | None, Field(max_length=500)] = None
    security: Literal["starttls", "tls", "none"] | None = None
    from_email: EmailStr | None = None
    from_name: Annotated[str | None, Field(max_length=200)] = None


@router.get("/admin/email", summary="The install's email (administrator only)")
def install_email(main: MainDb, person: UserPrincipal) -> dict[str, Any]:
    """Sends sign-up confirmations, password resets, invitations and two-factor codes. Each
    set of books still sends its own invoices with its own settings."""
    _admin(main, person)
    return mailer.get(main).public()


@router.put("/admin/email", summary="Change the install's email (administrator only)")
def set_install_email(body: InstallEmailIn, main: MainDb, person: UserPrincipal) -> dict[str, Any]:
    _admin(main, person)
    with transaction(main):
        before = mailer.get(main).public()
        saved = mailer.save(
            main, {k: (str(v) if k == "from_email" and v else v) for k, v in body.model_dump().items()}
        )
        audit.record_main(
            main, person, "install.email", "settings", "email", before=before, after=saved.public()
        )
    return saved.public()


class TestTo(Strict):
    to: EmailStr


@router.post("/admin/email/test", summary="Send a test from the install's email")
def test_install_email(body: TestTo, main: MainDb, person: UserPrincipal) -> dict[str, Any]:
    _admin(main, person)
    mailer.send(
        mailer.get(main),
        to=str(body.to),
        subject="LedgerStudio test email",
        text="This is a test from your LedgerStudio install. Its email settings work.",
    )
    return {"ok": True}


class SignupIn(Strict):
    mode: Literal["closed", "invite", "open"]


@router.get("/admin/signup", summary="Who can sign up (administrator only)")
def get_signup(main: MainDb, person: UserPrincipal) -> dict[str, Any]:
    _admin(main, person)
    return {"mode": signup.mode(main), "email_ready": signup.email_ready(main)}


@router.put("/admin/signup", summary="Change who can sign up (administrator only)")
def put_signup(body: SignupIn, main: MainDb, person: UserPrincipal) -> dict[str, Any]:
    """closed: nobody new (the default). invite: people you invite to start an account.
    open: anyone, after confirming their email. Anything but closed needs the install's email."""
    _admin(main, person)
    with transaction(main):
        before = signup.mode(main)
        signup.set_mode(main, body.mode)
        audit.record_main(
            main,
            person,
            "install.signup",
            "settings",
            "registration",
            before={"mode": before},
            after={"mode": body.mode},
        )
    return get_signup(main, person)


class AccountInvite(Strict):
    email: EmailStr
    name: Annotated[str, Field(max_length=200)] = ""


@router.post("/admin/invitations", status_code=202, summary="Invite someone to start an account")
def invite_account(
    body: AccountInvite, request: Request, main: MainDb, person: UserPrincipal
) -> dict[str, Any]:
    from .auth import link_base

    _admin(main, person)
    email = str(body.email).strip().lower()
    signup.invite_account(main, link_base(request), person, email, body.name.strip())
    with transaction(main):
        audit.record_main(main, person, "account.invite", "user", email, after={"email": email})
    return {"sent": True}
