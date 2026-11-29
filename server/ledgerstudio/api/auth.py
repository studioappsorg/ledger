"""/api/v1/auth: first-run setup, login, logout, and the current user."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Cookie, Request, Response
from pydantic import EmailStr, Field

from .. import accounts, audit, entities, signup, tenancy, twofactor
from ..auth import Principal
from ..config import Settings
from ..db import transaction
from ..deps import MainDb, UserPrincipal
from ..errors import ProblemError
from ..schemas import Strict, normalise_email

router = APIRouter(prefix="/auth", tags=["Login"])
Password = Annotated[str, Field(min_length=1, max_length=200)]
SessionCookie = Annotated[str | None, Cookie(alias=accounts.SESSION_COOKIE)]
TrustCookie = Annotated[str | None, Cookie(alias=twofactor.TRUST_COOKIE)]
Code = Annotated[str, Field(min_length=1, max_length=20)]
Challenge = Annotated[str, Field(min_length=10, max_length=100)]


class Setup(Strict):
    name: Annotated[str, Field(min_length=1, max_length=200)]
    email: EmailStr
    password: Password


class Login(Strict):
    email: EmailStr
    password: Password


Token = Annotated[str, Field(min_length=20, max_length=100)]
Name = Annotated[str, Field(min_length=1, max_length=200)]


class RegisterIn(Strict):
    name: Name
    email: EmailStr
    password: Password
    account_name: Annotated[str, Field(max_length=120)] = ""
    """What to call their account (a business or practice name). Default: their name."""


class TokenIn(Strict):
    token: Token


class ForgotIn(Strict):
    email: EmailStr


class ResetIn(Strict):
    token: Token
    password: Password


class AcceptIn(Strict):
    token: Token
    name: Name
    password: Password


def link_base(request: Request) -> str:
    """The address links in emails point at: the install's public address if it's been set,
    else the one this request came to."""
    app: Settings = request.app.state.settings
    if app.base_url and app.base_url != "http://localhost:8080":
        return app.base_url.rstrip("/")
    return str(request.base_url).rstrip("/")


def _throttled(request: Request, what: str) -> None:
    throttle: accounts.LoginThrottle = request.app.state.login_throttle
    key = f"{what}:{request.client.host if request.client else '-'}"
    if throttle.blocked(key):
        raise ProblemError(429, "too-many-attempts", "Too many attempts", "Wait 15 minutes and try again.")
    throttle.failed(key)  # every request counts towards the limit


class CodeIn(Strict):
    challenge: Challenge
    code: Code
    remember: bool = False
    """Don't ask for a code on this device for 30 days."""


class ChallengeIn(Strict):
    challenge: Challenge


class TwoFactorOff(Strict):
    password: Password


class PasswordChange(Strict):
    current_password: Password
    new_password: Password


def _set_cookie(response: Response, request: Request, token: str) -> None:
    app: Settings = request.app.state.settings
    response.set_cookie(
        accounts.SESSION_COOKIE,
        token,
        max_age=int(accounts.SESSION_LIFETIME.total_seconds()),
        httponly=True,
        secure=app.secure_cookies,
        samesite="lax",
        path="/",
    )


def _set_trust(response: Response, request: Request, token: str) -> None:
    app: Settings = request.app.state.settings
    response.set_cookie(
        twofactor.TRUST_COOKIE,
        token,
        max_age=int(twofactor.TRUST_LIFETIME.total_seconds()),
        httponly=True,
        secure=app.secure_cookies,
        samesite="lax",
        path="/api/v1/auth",
    )


def _person(user: Any) -> Principal:
    return Principal(user["id"], user["name"] or user["email"], frozenset(), kind="user")


def me_for(request: Request, conn: MainDb, token: str) -> dict[str, Any]:
    """The logged-in person, their role in the open entity, and every entity they can open."""
    session = accounts.load_session(conn, token)
    assert session is not None
    settings: Settings = request.app.state.settings
    row = conn.execute("SELECT * FROM users WHERE id = ?", (session.user_id,)).fetchone()
    return {
        "user": {
            **accounts.public_user(row, session.role),
            "two_factor": twofactor.summary(conn, session.user_id),
        },
        "csrf_token": session.csrf_token,
        "entity_id": session.entity_id,
        "entities": entities.for_user(settings, conn, session.user_id),
        "can_create_entities": entities.can_create(conn, session.user_id),
        "accounts": tenancy.for_user(conn, session.user_id),
        "is_admin": bool(row["is_admin"]),
    }


@router.get("/status", summary="Is setup needed, and who is logged in?")
def status(conn: MainDb, request: Request, ls_session: SessionCookie = None) -> dict[str, Any]:
    """Public. The web app calls this first to choose between the setup, login and main screens."""
    session = accounts.load_session(conn, ls_session) if ls_session else None
    settings: Settings = request.app.state.settings
    if settings.hub:
        return {
            "setup_required": False,
            "hub": True,
            "user": me_for(request, conn, ls_session) if session and ls_session else None,
            "signup": "closed",
            "can_reset_password": False,
        }
    return {
        "setup_required": accounts.user_count(conn) == 0,
        "hub": False,
        "user": me_for(request, conn, ls_session) if session and ls_session else None,
        "signup": signup.mode(conn),
        "can_reset_password": signup.email_ready(conn),
    }


@router.post("/setup", summary="Create the first account")
def setup(body: Setup, request: Request, response: Response, conn: MainDb) -> dict[str, Any]:
    """Only works while the install has no accounts at all. Also creates the first, empty
    set of books, which the setup questions then fill in."""
    email = normalise_email(body.email)
    problem = accounts.password_problem(body.password, email)
    if problem:
        raise ProblemError(422, "weak-password", "Choose a stronger password", problem)
    with transaction(conn):
        if accounts.user_count(conn):
            raise ProblemError(
                409, "already-set-up", "Already set up", "This install already has an account."
            )
        user_id = accounts.create_user(conn, email=email, name=body.name, password=body.password)
        audit.record_main(
            conn,
            Principal(user_id, body.name, frozenset(), kind="user"),
            "user.first",
            "user",
            user_id,
            after={"email": email, "name": body.name},
        )
        # Books already here with nobody to own them (restored, or made from the command
        # line) become the first login's.
        ownerless = [
            row[0]
            for row in conn.execute(
                "SELECT id FROM entities"
                " WHERE id NOT IN (SELECT entity_id FROM memberships WHERE role = 'owner')"
            )
        ]
        for entity_id in ownerless:
            accounts.add_membership(conn, user_id, entity_id, "owner")
            account_id = tenancy.of_entity(conn, entity_id)
            if account_id:
                tenancy.add_member(conn, account_id, user_id, "owner")
        # Whoever sets up the install runs it.
        conn.execute("UPDATE users SET is_admin = 1 WHERE id = ?", (user_id,))
    if not ownerless:
        entities.create(request.app.state.settings, conn, user_id)
    with transaction(conn):
        token = accounts.start_session(conn, user_id)
    _set_cookie(response, request, token)
    return me_for(request, conn, token)


@router.post("/login", summary="Log in")
def login(
    body: Login, request: Request, response: Response, conn: MainDb, ls_trusted: TrustCookie = None
) -> dict[str, Any]:
    """With two-factor login on (or required by the person's books), a right password gets
    `{"two_factor": {"challenge", "sent_to"}}` and a code by email instead of a session: send
    both to /auth/login/code."""
    throttle: accounts.LoginThrottle = request.app.state.login_throttle
    email = normalise_email(body.email)
    keys = (f"email:{email}", f"ip:{request.client.host if request.client else '-'}")
    if throttle.blocked(*keys):
        audit.record_main(conn, None, "login.blocked", "user", email, who=email)
        raise ProblemError(429, "too-many-attempts", "Too many attempts", "Wait 15 minutes and try again.")
    user = accounts.authenticate_password(conn, email, body.password)
    if user is None:
        throttle.failed(*keys)
        audit.record_main(conn, None, "login.failed", "user", email, who=email)
        raise ProblemError(401, "bad-login", "Wrong email or password", None)
    if twofactor.required_for(conn, user["id"]):
        with transaction(conn):
            skip = twofactor.trusted(conn, user["id"], ls_trusted)
        if not skip:
            settings: Settings = request.app.state.settings
            try:
                challenge = twofactor.start(settings, conn, user)
            except ProblemError as problem:
                audit.record_main(
                    conn,
                    _person(user),
                    "login.code_unsent",
                    "user",
                    user["id"],
                    after={"reason": problem.title},
                )
                raise ProblemError(
                    503,
                    "code-not-sent",
                    "Your login code couldn't be sent",
                    "Two-factor login is on, but the email didn't go. Try again shortly, or ask whoever runs"
                    " the server to check the email settings (or run ledgerstudio two-factor-off).",
                ) from None
            audit.record_main(conn, _person(user), "login.code_sent", "user", user["id"])
            return {"two_factor": {"challenge": challenge, "sent_to": twofactor.mask(user["email"])}}
    throttle.succeeded(keys[0])
    with transaction(conn):
        token = accounts.start_session(conn, user["id"])
        audit.record_main(conn, _person(user), "login.success", "user", user["id"])
    _set_cookie(response, request, token)
    return me_for(request, conn, token)


@router.post("/login/code", summary="Log in: the emailed code")
def login_code(body: CodeIn, request: Request, response: Response, conn: MainDb) -> dict[str, Any]:
    throttle: accounts.LoginThrottle = request.app.state.login_throttle
    ip_key = f"ip:{request.client.host if request.client else '-'}"
    if throttle.blocked(ip_key):
        raise ProblemError(429, "too-many-attempts", "Too many attempts", "Wait 15 minutes and try again.")
    with transaction(conn):
        user_id = twofactor.check(conn, body.challenge, body.code)
    if user_id is None:
        throttle.failed(ip_key)
        row = conn.execute(
            "SELECT user_id FROM login_challenges WHERE id_hash = ?", (twofactor._hash(body.challenge),)
        ).fetchone()
        audit.record_main(
            conn, None, "login.code_failed", "user", row["user_id"] if row else "", who="unknown"
        )
        raise ProblemError(
            401, "wrong-code", "That code isn't right", "Check the latest email and try again."
        )
    user = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    throttle.succeeded(f"email:{user['email']}")
    with transaction(conn):
        token = accounts.start_session(conn, user_id)
        trust = twofactor.trust(conn, user_id) if body.remember else None
        audit.record_main(
            conn,
            _person(user),
            "login.success",
            "user",
            user_id,
            after={"two_factor": True, "remember_device": body.remember},
        )
    _set_cookie(response, request, token)
    if trust:
        _set_trust(response, request, trust)
    return me_for(request, conn, token)


@router.post("/login/resend", status_code=204, summary="Log in: send another code")
def login_resend(body: ChallengeIn, request: Request, conn: MainDb) -> None:
    twofactor.resend(request.app.state.settings, conn, body.challenge)


@router.get("/two-factor", summary="Your two-factor login")
def two_factor(request: Request, conn: MainDb, person: UserPrincipal) -> dict[str, Any]:
    """Whether it's on, which books require it, how many devices skip the code, and whether
    a code can be sent (some books of yours need email set up)."""
    can_send = twofactor.sender(request.app.state.settings, conn, person.id) is not None
    return {**twofactor.summary(conn, person.id), "can_send": can_send}


@router.post("/two-factor/start", summary="Turn on two-factor login: send a code")
def two_factor_start(request: Request, conn: MainDb, person: UserPrincipal) -> dict[str, Any]:
    user = conn.execute("SELECT * FROM users WHERE id = ?", (person.id,)).fetchone()
    challenge = twofactor.start(request.app.state.settings, conn, user, "enable")
    return {"challenge": challenge, "sent_to": twofactor.mask(user["email"])}


@router.post("/two-factor/confirm", summary="Turn on two-factor login: the code")
def two_factor_confirm(body: CodeIn, request: Request, conn: MainDb, person: UserPrincipal) -> dict[str, Any]:
    with transaction(conn):
        user_id = twofactor.check(conn, body.challenge, body.code, "enable")
        if user_id != person.id:
            raise ProblemError(
                422, "wrong-code", "That code isn't right", "Check the latest email and try again."
            )
        conn.execute("UPDATE users SET two_factor = 1 WHERE id = ?", (person.id,))
        audit.record_main(conn, person, "two_factor.on", "user", person.id)
    return two_factor(request, conn, person)


@router.post("/two-factor/off", summary="Turn off two-factor login")
def two_factor_off(
    body: TwoFactorOff, request: Request, conn: MainDb, person: UserPrincipal
) -> dict[str, Any]:
    row = conn.execute("SELECT password_hash FROM users WHERE id = ?", (person.id,)).fetchone()
    if not accounts.check_password(body.password, row["password_hash"]):
        raise ProblemError(422, "bad-password", "That password is wrong", None)
    if twofactor.required_by_books(conn, person.id):
        raise ProblemError(
            409,
            "required",
            "Required by your books",
            "The owner of books you use requires two-factor login, so it stays on.",
        )
    with transaction(conn):
        conn.execute("UPDATE users SET two_factor = 0 WHERE id = ?", (person.id,))
        twofactor.forget_devices(conn, person.id)
        audit.record_main(conn, person, "two_factor.off", "user", person.id)
    return two_factor(request, conn, person)


@router.delete("/trusted-devices", status_code=204, summary="Ask for a code again on every device")
def forget_devices(request: Request, response: Response, conn: MainDb, person: UserPrincipal) -> None:
    with transaction(conn):
        count = twofactor.forget_devices(conn, person.id)
        audit.record_main(
            conn, person, "two_factor.forget_devices", "user", person.id, after={"devices": count}
        )
    response.delete_cookie(twofactor.TRUST_COOKIE, path="/api/v1/auth")


@router.post("/logout", status_code=204, summary="Log out")
def logout(
    request: Request,
    response: Response,
    conn: MainDb,
    person: UserPrincipal,
    ls_session: SessionCookie = None,
) -> None:
    if ls_session:
        with transaction(conn):
            accounts.end_session(conn, ls_session)
            audit.record_main(conn, person, "logout", "user", person.id)
    response.delete_cookie(accounts.SESSION_COOKIE, path="/")


@router.get("/me", summary="The logged-in user")
def me(request: Request, conn: MainDb, _: UserPrincipal, ls_session: SessionCookie = None) -> dict[str, Any]:
    assert ls_session is not None
    return me_for(request, conn, ls_session)


@router.post("/password", status_code=204, summary="Change your password")
def change_password(
    body: PasswordChange, conn: MainDb, person: UserPrincipal, ls_session: SessionCookie = None
) -> None:
    """Also logs out every other session of this account, and asks for a code again on every
    device that was skipping it."""
    row = conn.execute("SELECT email, password_hash FROM users WHERE id = ?", (person.id,)).fetchone()
    if not accounts.check_password(body.current_password, row["password_hash"]):
        raise ProblemError(422, "bad-password", "Current password is wrong", None)
    problem = accounts.password_problem(body.new_password, row["email"])
    if problem:
        raise ProblemError(422, "weak-password", "Choose a stronger password", problem)
    with transaction(conn):
        conn.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (accounts.hash_password(body.new_password), person.id),
        )
        accounts.end_other_sessions(conn, person.id, ls_session)
        twofactor.forget_devices(conn, person.id)
        audit.record_main(conn, person, "password.change", "user", person.id)


# ---------------------------------------------------------------------------
# Signing up, forgotten passwords and invitations (see signup.py)


@router.post("/register", status_code=202, summary="Sign up (when sign-up is open)")
def register(body: RegisterIn, request: Request, conn: MainDb) -> dict[str, Any]:
    """Emails a link to confirm the address; following it makes the login, an account of
    their own and an empty set of books. The reply is the same whether or not the address
    already has a login."""
    _throttled(request, "register")
    signup.register(
        conn,
        link_base(request),
        name=body.name.strip(),
        email=normalise_email(body.email),
        password=body.password,
        account_name=body.account_name,
    )
    return {"sent": True}


@router.post("/verify", summary="Confirm the email address and finish signing up")
def verify(body: TokenIn, request: Request, response: Response, conn: MainDb) -> dict[str, Any]:
    user_id = signup.verify(request.app.state.settings, conn, body.token)
    user = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    with transaction(conn):
        audit.record_main(conn, _person(user), "signup", "user", user_id, after={"email": user["email"]})
        token = accounts.start_session(conn, user_id)
    _set_cookie(response, request, token)
    return me_for(request, conn, token)


@router.post("/forgot", status_code=202, summary="Email a link to reset a forgotten password")
def forgot(body: ForgotIn, request: Request, conn: MainDb) -> dict[str, Any]:
    _throttled(request, "forgot")
    signup.forgot(conn, link_base(request), normalise_email(body.email))
    return {"sent": True}


@router.post("/reset", status_code=204, summary="Choose a new password from a reset link")
def reset(body: ResetIn, conn: MainDb) -> None:
    """Every session of the login ends; log in with the new password."""
    user_id = signup.reset(conn, body.token, body.password)
    with transaction(conn):
        audit.record_main(conn, audit.SYSTEM, "password.reset", "user", user_id, who="emailed link")


@router.get("/invitation", summary="What an invitation is for")
def invitation(token: str, conn: MainDb) -> dict[str, Any]:
    return signup.invitation(conn, token)


@router.post("/accept", summary="Accept an invitation: choose a name and password")
def accept(body: AcceptIn, request: Request, response: Response, conn: MainDb) -> dict[str, Any]:
    user_id = signup.accept(request.app.state.settings, conn, body.token, body.name.strip(), body.password)
    user = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    with transaction(conn):
        audit.record_main(
            conn, _person(user), "invite.accept", "user", user_id, after={"email": user["email"]}
        )
        token = accounts.start_session(conn, user_id)
    _set_cookie(response, request, token)
    return me_for(request, conn, token)
