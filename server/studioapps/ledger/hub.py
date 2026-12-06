"""Running behind StudioHub (STUDIO_HUB=on).

StudioHub signs people in, says which apps they may open and with what role, and sends
every request for Ledger through its gateway (Caddy) at STUDIO_BASE_PATH, e.g. /ledger.
The gateway adds X-Studio-* headers saying which account and person a request is for.

StudioHub's accounts are Ledger's accounts, with the same ids. Its roles are
Ledger's (owner, bookkeeper, accountant), and a person's role applies to every set of
books in the account: an owner owns the account and all its books, a bookkeeper keeps them
and an accountant can read them. Here Ledger:

- believes the headers, and X-Forwarded-For, only from the gateway (STUDIO_GATEWAY_IPS);
- keeps each account's books in the hub's account folder,
  `<hub data>/<username>/ledger/books/<entity>/`, and its main database (people, accounts,
  the list of books, API keys) in `<hub data>/_apps/ledger/`;
- knows people by the hub's id, adding anyone it hasn't met yet as they arrive;
- gives each person one Ledger session per account, kept by the server and never sent
  to the browser, so the rest of the app (which books are open, the security token) works
  as it does on its own;
- shows each request only the account the gateway names: its books, its people;
- leaves signing in, two-factor login, passwords, invitations and managing people to the hub;
- answers the hub's own calls at /_studio/..., which the gateway never lets a browser reach,
  checking the hub's signed token (EdDSA, keys from the hub's /.well-known/jwks.json).

Without STUDIO_HUB nothing here is used, and Ledger runs exactly as before.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import sqlite3
import threading
import time
import urllib.request
from collections.abc import Awaitable, Callable, MutableMapping
from datetime import UTC, datetime
from http.cookies import SimpleCookie
from typing import Annotated, Any
from urllib.parse import quote, unquote

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import APIRouter, Depends, Header, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from . import __version__
from .accounts import ROLES as BOOK_ROLES
from .accounts import SESSION_COOKIE, SESSION_LIFETIME
from .automation import MANIFEST_ACTIONS, PAID_EXAMPLE
from .config import ACCOUNT_NAME, HUB_ACCOUNT, HUB_ACCOUNT_NAMES, HUB_SLUG, Settings
from .db import connect, now, transaction
from .errors import PROBLEM_BASE, ProblemError, not_found
from .home import STATS as HOME_STATS
from .ids import new_id
from .twofactor import TRUST_COOKIE

log = logging.getLogger("studioapps.ledger")

NO_LOCAL_PASSWORD = "!"
"""The password hash of someone who can't log in to Ledger itself: they come from the hub."""

ROLES = [
    {"id": "owner", "name": "Owner"},
    {"id": "bookkeeper", "name": "Bookkeeper"},
    {"id": "accountant", "name": "Accountant (read only)"},
]

MANIFEST: dict[str, Any] = {
    "slug": HUB_SLUG,
    "name": "Ledger",
    "version": __version__,
    "contract": 2,
    "roles": ROLES,
    "default_role": "bookkeeper",
    "port": 8080,
    # Nothing in Ledger is public: every page needs someone signed in.
    "public_paths": [],
    # Scripts may call the API with an API key for one of the account's sets of books.
    "api_paths": ["/api/v1/"],
    # Contract 2: the shared business settings it uses (StudioHub-Functional-Design.md §5).
    "uses_settings": ["profile", "branding", "regional", "tax", "sending", "roles"],
    # Contract 2: StudioHub's Home (design §7): figures, things needing attention, activity.
    "stats": [{**s, "link": f"/{HUB_SLUG}{s['link']}"} for s in HOME_STATS],
    "attention": True,
    "search": True,
    "events": [
        {
            "type": "invoice.paid",
            "summary": "Invoice {number} paid by {customer.name}",
            "feed": True,
            "roles": ["owner", "bookkeeper", "accountant"],
            "example": PAID_EXAMPLE,
        },
    ],
    # Contract 2: what StudioHub's automations can ask Ledger to do (automation.py).
    "actions": MANIFEST_ACTIONS,
}

ASGIApp = Callable[[MutableMapping[str, Any], Any, Any], Awaitable[None]]


def _role(value: str) -> str:
    return value if value in BOOK_ROLES else "bookkeeper"


def _iso(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


# ---------------------------------------------------------------------------
# Accounts: the hub's, with their folders


def load_names(settings: Settings) -> None:
    """At startup: every hub account Ledger has, so their folders can be found."""
    main = connect(settings.database_path)
    try:
        for row in main.execute("SELECT id, hub_username FROM accounts WHERE hub_username IS NOT NULL"):
            HUB_ACCOUNT_NAMES[row["id"]] = row["hub_username"]
    finally:
        main.close()


def valid_account_id(value: str) -> str:
    if not (value.startswith("acc_") and value[4:].isalnum() and len(value) <= 40):
        raise ValueError(f"Not an account id: {value!r}")
    return value


_ready: set[tuple[str, str]] = set()
"""(main database, account id) pairs set up in this process."""
_ready_lock = threading.Lock()


def ensure_account(settings: Settings, account_id: str, username: str) -> None:
    """The hub's account, as a Ledger account with the same id and its folder ready."""
    done = (str(settings.database_path), account_id)
    if done in _ready:
        return
    valid_account_id(account_id)
    if not ACCOUNT_NAME.match(username):
        raise ProblemError(404, "no-account", "No such account")
    with _ready_lock:
        if done in _ready:
            return
        main = connect(settings.database_path)
        try:
            with transaction(main):
                row = main.execute("SELECT hub_username FROM accounts WHERE id = ?", (account_id,)).fetchone()
                if row is None:
                    main.execute(
                        "INSERT INTO accounts (id, name, created_at, hub_username) VALUES (?, ?, ?, ?)",
                        (account_id, username, now(), username),
                    )
                elif row["hub_username"] != username:
                    # Usernames don't change in the hub; if one ever did, the folder stays put.
                    if row["hub_username"]:
                        log.warning(
                            "Account %s is %s in the hub, %s here", account_id, username, row["hub_username"]
                        )
                        username = row["hub_username"]
                    else:
                        main.execute(
                            "UPDATE accounts SET hub_username = ? WHERE id = ?", (username, account_id)
                        )
        finally:
            main.close()
        HUB_ACCOUNT_NAMES[account_id] = username
        settings.account_folder(account_id).mkdir(parents=True, exist_ok=True)
        from .entities import reconcile

        main = connect(settings.database_path)
        try:
            reconcile(settings, main, account_id)  # books in its folder are its books
        finally:
            main.close()
        _ready.add(done)


def account_by_name(main: sqlite3.Connection, username: str) -> str:
    row = main.execute("SELECT id FROM accounts WHERE hub_username = ?", (username,)).fetchone()
    if row is None:
        raise not_found("Account", username)
    return str(row["id"])


# ---------------------------------------------------------------------------
# People and their access


def upsert_user(main: sqlite3.Connection, hub_id: str, email: str, name: str) -> str:
    """Call inside a transaction. The person's row, created or brought up to date. Someone
    who already has a Ledger login with the same email is linked to it."""
    email = email.strip().lower()
    row = main.execute("SELECT id FROM users WHERE hub_user_id = ?", (hub_id,)).fetchone()
    if row is None:
        row = main.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
    if row is not None:
        main.execute(
            "UPDATE users SET hub_user_id = ?, email = ?, name = ? WHERE id = ?",
            (hub_id, email, name, row["id"]),
        )
        found: str = row["id"]
        return found
    user_id = new_id("user")
    main.execute(
        "INSERT INTO users (id, email, name, password_hash, created_at, hub_user_id)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (user_id, email, name, NO_LOCAL_PASSWORD, now(), hub_id),
    )
    return user_id


def set_access(main: sqlite3.Connection, account_id: str, user_id: str, role: str) -> None:
    """Call inside a transaction. The hub's role for this person, in the account and on every
    set of books in it. The hub decides: an owner it makes a bookkeeper is one here too."""
    main.execute(
        "INSERT INTO account_members (account_id, user_id, role, created_at) VALUES (?, ?, ?, ?)"
        " ON CONFLICT (account_id, user_id) DO UPDATE SET role = excluded.role",
        (account_id, user_id, "owner" if role == "owner" else "member", now()),
    )
    main.execute(
        "INSERT INTO memberships (user_id, entity_id, role, created_at)"
        " SELECT ?, id, ?, ? FROM entities WHERE account_id = ?"
        " ON CONFLICT (user_id, entity_id) DO UPDATE SET role = excluded.role",
        (user_id, role, now(), account_id),
    )


def remove_access(main: sqlite3.Connection, account_id: str, user_id: str) -> None:
    """Call inside a transaction. Their access to the account and its books goes; their row
    stays, so what they recorded still says who recorded it."""
    main.execute("DELETE FROM account_members WHERE account_id = ? AND user_id = ?", (account_id, user_id))
    main.execute(
        "DELETE FROM memberships WHERE user_id = ? AND entity_id IN"
        " (SELECT id FROM entities WHERE account_id = ?)",
        (user_id, account_id),
    )
    main.execute(
        "DELETE FROM sessions WHERE user_id = ?"
        " AND entity_id IN (SELECT id FROM entities WHERE account_id = ?)",
        (user_id, account_id),
    )


def _access_matches(main: sqlite3.Connection, account_id: str, user_id: str, role: str) -> bool:
    """Whether the person already has exactly the hub's role in the account and all its books."""
    member = main.execute(
        "SELECT role FROM account_members WHERE account_id = ? AND user_id = ?", (account_id, user_id)
    ).fetchone()
    if member is None or member["role"] != ("owner" if role == "owner" else "member"):
        return False
    off: int = main.execute(
        "SELECT COUNT(*) FROM entities e LEFT JOIN memberships m ON m.entity_id = e.id AND m.user_id = ?"
        " WHERE e.account_id = ? AND (m.role IS NULL OR m.role != ?)",
        (user_id, account_id, role),
    ).fetchone()[0]
    return off == 0


def _first_books(main: sqlite3.Connection, account_id: str, user_id: str) -> str | None:
    """The books to open: the ones they used last, if they're in this account, else its first."""
    row = main.execute(
        "SELECT m.entity_id FROM memberships m JOIN entities e ON e.id = m.entity_id"
        " JOIN users u ON u.id = m.user_id WHERE m.user_id = ? AND e.account_id = ?"
        " ORDER BY m.entity_id = u.last_entity_id DESC, e.created_at, e.id LIMIT 1",
        (user_id, account_id),
    ).fetchone()
    return row[0] if row else None


def _secret(main: sqlite3.Connection) -> bytes:
    """This install's key for the server-side sessions (made once)."""
    row = main.execute("SELECT value FROM settings WHERE name = 'hub_session_key'").fetchone()
    if row is not None:
        return bytes.fromhex(row[0])
    key = secrets.token_hex(32)
    main.execute(
        "INSERT INTO settings (name, value, updated_at) VALUES ('hub_session_key', ?, ?)"
        " ON CONFLICT (name) DO NOTHING",
        (key, now()),
    )
    found = main.execute("SELECT value FROM settings WHERE name = 'hub_session_key'").fetchone()
    return bytes.fromhex(found[0])


def session_for(settings: Settings, account_id: str, headers: dict[str, str]) -> str | None:
    """The Ledger session for the person the gateway names, in its account: their row,
    access and session made or brought up to date. Returns the session's cookie value (which
    only ever travels inside the server), or None when nobody is signed in."""
    hub_id = headers.get("x-studio-user", "")
    if not hub_id:
        return None
    email = headers.get("x-studio-email", "").strip().lower()
    name = unquote(headers.get("x-studio-name", ""))
    role = _role(headers.get("x-studio-role", "bookkeeper"))
    csrf = headers.get("x-studio-csrf", "") or secrets.token_urlsafe(24)
    main = connect(settings.database_path)
    try:
        with transaction(main):
            row = main.execute(
                "SELECT id, email, name FROM users WHERE hub_user_id = ?", (hub_id,)
            ).fetchone()
            if row is None or (row["email"], row["name"]) != (email, name):
                user_id = upsert_user(main, hub_id, email, name)
            else:
                user_id = row["id"]
            if not _access_matches(main, account_id, user_id, role):
                set_access(main, account_id, user_id, role)
            mac = hmac.new(_secret(main), f"{account_id}:{hub_id}".encode(), hashlib.sha256)
            token = "hub." + mac.hexdigest()
            token_hash = hashlib.sha256(token.encode()).hexdigest()
            moment = datetime.now(UTC)
            session = main.execute(
                "SELECT s.entity_id, s.csrf_token, e.account_id FROM sessions s"
                " LEFT JOIN entities e ON e.id = s.entity_id WHERE s.token_hash = ?",
                (token_hash,),
            ).fetchone()
            if session is None:
                main.execute(
                    "INSERT INTO sessions (token_hash, user_id, entity_id, csrf_token, created_at,"
                    " expires_at, last_seen_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        token_hash,
                        user_id,
                        _first_books(main, account_id, user_id),
                        csrf,
                        _iso(moment),
                        _iso(moment + SESSION_LIFETIME),
                        _iso(moment),
                    ),
                )
                main.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (_iso(moment), user_id))
            else:
                entity_id = session["entity_id"]
                if entity_id is None or session["account_id"] != account_id:
                    entity_id = _first_books(main, account_id, user_id)
                if (entity_id, csrf) != (session["entity_id"], session["csrf_token"]):
                    main.execute(
                        "UPDATE sessions SET entity_id = ?, csrf_token = ?, expires_at = ?"
                        " WHERE token_hash = ?",
                        (entity_id, csrf, _iso(moment + SESSION_LIFETIME), token_hash),
                    )
    finally:
        main.close()
    return token


# ---------------------------------------------------------------------------
# The gateway: only it may say who someone is


async def _send_problem(send: Any, status: int, kind: str, title: str, detail: str) -> None:
    """A problem response (RFC 9457) from the ASGI layers below, before FastAPI's handlers."""
    body = {"type": f"{PROBLEM_BASE}{kind}", "title": title, "status": status, "detail": detail}
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [(b"content-type", b"application/problem+json")],
        }
    )
    await send({"type": "http.response.body", "body": json.dumps(body).encode()})


class GatewayOnly:
    """Outermost layer. Requests under the base path must come from the gateway; only then is
    X-Forwarded-For used for the visitor's address (the next layer trusts the gateway alone).
    /_studio/ (the hub's own calls, on the internal network) has its signed token instead."""

    def __init__(self, app: ASGIApp, gateway_ips: tuple[str, ...]) -> None:
        self.app = app
        self.gateway_ips = gateway_ips

    async def __call__(self, scope: MutableMapping[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        path: str = scope.get("path", "")
        peer = (scope.get("client") or ("", 0))[0]
        if path == "/_studio" or path.startswith("/_studio/") or peer in self.gateway_ips:
            return await self.app(scope, receive, send)
        await _send_problem(
            send,
            403,
            "not-through-gateway",
            "Open Ledger from StudioHub",
            "Ledger is behind StudioHub here.",
        )
        return None


# What the hub does instead, behind it: signing in and out, two-factor login, passwords,
# signing up, invitations, managing people, and the install's administration.
_HUB_DOES = [
    (
        frozenset({"POST", "DELETE"}),
        re.compile(
            r"^/api/v1/auth/(setup|login|login/code|login/resend|logout|password|register|verify|forgot"
            r"|reset|accept|two-factor/start|two-factor/confirm|two-factor/off|trusted-devices)$"
        ),
    ),
    (frozenset({"GET"}), re.compile(r"^/api/v1/auth/invitation$")),
    (frozenset({"POST", "PUT", "PATCH", "DELETE"}), re.compile(r"^/api/v1/users(/.*)?$")),
    (frozenset({"GET", "POST", "PUT", "PATCH", "DELETE"}), re.compile(r"^/api/v1/admin(/.*)?$")),
]


def _strip_sign_in_cookies(raw: str) -> str:
    """The browser's cookies without Ledger's own sign-in ones (the hub signs people in)."""
    jar: SimpleCookie = SimpleCookie()
    try:
        jar.load(raw)
    except Exception:
        return ""
    ours = (SESSION_COOKIE, TRUST_COOKIE)
    return "; ".join(f"{k}={m.coded_value}" for k, m in jar.items() if k not in ours)


class HubScope:
    """Inside the base path: every request is for the account the gateway names, as the
    person it names (their server-side session is put in place of any cookie of ours)."""

    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        self.app = app
        self.settings = settings

    async def __call__(self, scope: MutableMapping[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        here: str = scope.get("path", "")
        root: str = scope.get("root_path", "")
        if root and here.startswith(root):
            here = here[len(root) :] or "/"
        method: str = scope.get("method", "GET")
        for methods, pattern in _HUB_DOES:
            if method in methods and pattern.match(here):
                await _send_problem(
                    send,
                    409,
                    "managed-by-studiohub",
                    "Managed in StudioHub",
                    "Signing in, passwords and people are looked after in StudioHub.",
                )
                return None
        username = headers.get("x-studio-account", "")
        account_id = headers.get("x-studio-account-id", "")
        try:
            valid_account_id(account_id)
        except ValueError:
            account_id = ""
        if not ACCOUNT_NAME.match(username) or not account_id:
            await _send_problem(send, 404, "no-account", "No account", "Open Ledger from StudioHub.")
            return None
        await run_in_threadpool(ensure_account, self.settings, account_id, username)
        token = None
        if not headers.get("authorization"):
            token = await run_in_threadpool(session_for, self.settings, account_id, headers)
        cookies = _strip_sign_in_cookies(headers.get("cookie", ""))
        if token:
            cookies = f"{cookies}; {SESSION_COOKIE}={token}" if cookies else f"{SESSION_COOKIE}={token}"
        raw = [(k, v) for k, v in scope.get("headers", []) if k.lower() != b"cookie"]
        if cookies:
            raw.append((b"cookie", cookies.encode("latin-1")))
        scope = dict(scope, headers=raw)
        reset = HUB_ACCOUNT.set(account_id)
        try:
            await self.app(scope, receive, send)
        finally:
            HUB_ACCOUNT.reset(reset)
        return None


# ---------------------------------------------------------------------------
# The hub's signed calls


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _get_json(url: str, credential: str = "") -> dict[str, Any]:
    headers = {"Accept": "application/json"}
    if credential:
        headers["Authorization"] = f"Bearer {credential}"
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=10) as response:  # the hub's internal address
        data: dict[str, Any] = json.loads(response.read())
        return data


class HubKeys:
    """The hub's public keys, fetched from its /.well-known/jwks.json and refreshed when a
    token names a key not seen yet (at most once a minute)."""

    def __init__(self, hub_url: str) -> None:
        self.hub_url = hub_url
        self.keys: dict[str, Ed25519PublicKey] = {}
        self._fetched_at: float | None = None  # never yet: monotonic() counts from boot

    def key(self, kid: str) -> Ed25519PublicKey | None:
        if kid not in self.keys and (self._fetched_at is None or time.monotonic() - self._fetched_at > 60):
            self._fetched_at = time.monotonic()
            try:
                document = _get_json(f"{self.hub_url}/.well-known/jwks.json")
                self.keys = {
                    k["kid"]: Ed25519PublicKey.from_public_bytes(_unb64(k["x"]))
                    for k in document.get("keys", [])
                    if k.get("kty") == "OKP" and k.get("crv") == "Ed25519"
                }
            except Exception:
                log.warning("Couldn't fetch StudioHub's keys from %s", self.hub_url, exc_info=True)
        return self.keys.get(kid)

    def verify(self, token: str) -> dict[str, Any]:
        try:
            head, body, signature = token.split(".")
            header = json.loads(_unb64(head))
            claims: dict[str, Any] = json.loads(_unb64(body))
        except ValueError as exc:
            raise ProblemError(401, "bad-token", "Not a StudioHub token") from exc
        key = self.key(str(header.get("kid", ""))) if header.get("alg") == "EdDSA" else None
        if key is None:
            raise ProblemError(401, "bad-token", "Unknown signing key")
        try:
            key.verify(_unb64(signature), f"{head}.{body}".encode())
        except InvalidSignature as exc:
            raise ProblemError(401, "bad-token", "Bad signature") from exc
        if not isinstance(claims.get("exp"), int) or claims["exp"] < time.time() - 5:
            raise ProblemError(401, "bad-token", "Expired token")
        if claims.get("aud") != HUB_SLUG:
            raise ProblemError(401, "bad-token", "Token for another app")
        return claims


def report_started(settings: Settings, attempts: int = 12, wait: float = 5.0) -> None:
    """Tell the hub which version is running (best effort). Freshly installed, the app starts
    before the hub has stored its credential, so it tries for a minute."""
    if not settings.hub_url or not settings.app_credential:
        return
    body = json.dumps({"type": "started", "payload": {"version": __version__}}).encode()
    for attempt in range(attempts):
        request = urllib.request.Request(
            f"{settings.hub_url}/_hub/api/apps/{HUB_SLUG}/events",
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {settings.app_credential}",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:  # the hub's internal address
                response.read()
            return
        except (OSError, ValueError):
            if attempt + 1 < attempts:
                time.sleep(wait)
    log.info("Couldn't tell StudioHub this version started; carrying on")


class UserDocument(BaseModel):
    """What the hub sends for a person (SCIM-style names)."""

    model_config = ConfigDict(extra="ignore")
    id: Annotated[str, Field(min_length=1, max_length=100)]
    userName: Annotated[str, Field(min_length=3, max_length=320)]
    name: dict[str, str] = Field(default_factory=dict)
    active: bool = True
    role: str = "bookkeeper"


class Provision(BaseModel):
    model_config = ConfigDict(extra="ignore")
    account_id: Annotated[str, Field(min_length=5, max_length=40)]


LOW_DISK = 500 * 1024 * 1024


def health_checks(settings: Settings) -> list[dict[str, str]]:
    """The database answers, there's room on the disk, and email has a way out."""
    import shutil

    checks = []
    try:
        main = connect(settings.database_path)
        try:
            main.execute("SELECT COUNT(*) FROM entities").fetchone()
        finally:
            main.close()
        checks.append({"id": "database", "status": "ok", "detail": "The database answers"})
    except Exception as exc:  # the point is to report it
        checks.append({"id": "database", "status": "error", "detail": f"The database didn't answer: {exc}"})
    folder = settings.hub_root or settings.data_dir
    free = shutil.disk_usage(folder).free if folder.exists() else 0
    checks.append(
        {"id": "disk", "status": "ok", "detail": f"{free // (1024 * 1024)} MB free"}
        if free >= LOW_DISK
        else {"id": "disk", "status": "warning", "detail": f"Only {free // (1024 * 1024)} MB free"}
    )
    hub_mail = bool(settings.hub_url and settings.app_credential)
    checks.append(
        {"id": "sending", "status": "ok", "detail": "Email goes through StudioHub"}
        if hub_mail
        else {"id": "sending", "status": "warning", "detail": "StudioHub's address or credential isn't set"}
    )
    return checks


class SharedSettings(BaseModel):
    """What `PUT /_studio/accounts/{a}/settings` carries (StudioHub's business.document)."""

    model_config = ConfigDict(extra="ignore")
    version: int
    settings: dict[str, dict[str, Any]] = Field(default_factory=dict)
    mail_through_hub: bool = True


def _hub_user(main: sqlite3.Connection, hub_id: str) -> str | None:
    row = main.execute("SELECT id FROM users WHERE hub_user_id = ?", (hub_id,)).fetchone()
    return str(row["id"]) if row else None


def studio_router(settings: Settings, keys: HubKeys) -> APIRouter:
    """/_studio/...: called by the hub on the internal network, never through the gateway."""
    router = APIRouter(prefix="/_studio", include_in_schema=False)

    def hub_call(authorization: Annotated[str | None, Header()] = None) -> dict[str, Any]:
        token = (authorization or "").removeprefix("Bearer ").strip()
        if not token:
            raise ProblemError(401, "bad-token", "StudioHub's signed token is missing")
        return keys.verify(token)

    signed = [Depends(hub_call)]

    def main_db() -> sqlite3.Connection:
        return connect(settings.database_path)

    @router.get("/manifest")
    def manifest() -> dict[str, Any]:
        return MANIFEST

    @router.get("/health")
    def health() -> dict[str, Any]:
        """Contract 2 (StudioHub design §8.1): `checks` say what's wrong in plain words."""
        return {"status": "ok", "version": __version__, "checks": health_checks(settings)}

    @router.post("/accounts/{account}/provision", dependencies=signed)
    def provision(account: str, body: Provision) -> dict[str, Any]:
        try:
            valid_account_id(body.account_id)
        except ValueError as exc:
            raise ProblemError(422, "bad-account", "Not an account id") from exc
        ensure_account(settings, body.account_id, account)
        return {"account": account, "provisioned": True}

    @router.post("/accounts/{account}/deprovision", status_code=204, dependencies=signed)
    def deprovision(account: str) -> Response:
        # The hub stops sending anyone; the books stay until the account is deleted.
        return Response(status_code=204)

    @router.put("/accounts/{account}/users/{user_id}", dependencies=signed)
    def put_user(account: str, user_id: str, body: UserDocument) -> dict[str, Any]:
        main = main_db()
        try:
            account_id = account_by_name(main, account)
            with transaction(main):
                local_id = upsert_user(main, user_id, body.userName, body.name.get("formatted", ""))
                if body.active:
                    set_access(main, account_id, local_id, _role(body.role))
                else:
                    remove_access(main, account_id, local_id)
        finally:
            main.close()
        return {"id": local_id}

    @router.delete("/accounts/{account}/users/{user_id}", status_code=204, dependencies=signed)
    def delete_user(account: str, user_id: str) -> Response:
        """Their access is gone; their row stays, so what they recorded still says who did it."""
        main = main_db()
        try:
            account_id = account_by_name(main, account)
            with transaction(main):
                local_id = _hub_user(main, user_id)
                if local_id:
                    remove_access(main, account_id, local_id)
        finally:
            main.close()
        return Response(status_code=204)

    @router.post("/accounts/{account}/sessions/revoke", status_code=204, dependencies=signed)
    def revoke(account: str) -> Response:
        # The gateway checks every request with the hub, so nothing here outlives a sign-out.
        return Response(status_code=204)

    @router.post("/accounts/{account}/sync", dependencies=signed)
    def sync(account: str) -> dict[str, Any]:
        """Bring the account's people in line with the hub's list."""
        if not settings.hub_url or not settings.app_credential:
            raise ProblemError(409, "no-hub", "STUDIO_HUB_URL and STUDIO_APP_CREDENTIAL aren't set")
        listed = _get_json(
            f"{settings.hub_url}/_hub/api/apps/{HUB_SLUG}/accounts/{quote(account)}/users",
            settings.app_credential,
        )
        people = [UserDocument.model_validate(u) for u in listed.get("users", [])]
        main = main_db()
        try:
            account_id = account_by_name(main, account)
            from .entities import reconcile

            reconcile(settings, main, account_id)  # after a restore: books back in the folder
            with transaction(main):
                keep = []
                for person in people:
                    local_id = upsert_user(main, person.id, person.userName, person.name.get("formatted", ""))
                    set_access(main, account_id, local_id, _role(person.role))
                    keep.append(local_id)
                gone = main.execute(
                    "SELECT m.user_id FROM account_members m JOIN users u ON u.id = m.user_id"
                    f" WHERE m.account_id = ? AND u.hub_user_id IS NOT NULL"
                    f" AND m.user_id NOT IN ({','.join('?' * len(keep)) or "''"})",
                    [account_id, *keep],
                ).fetchall()
                for row in gone:
                    remove_access(main, account_id, row["user_id"])
        finally:
            main.close()
        return {"users": len(people)}

    @router.get("/accounts/{account}/stats", dependencies=signed)
    def get_stats(account: str) -> dict[str, Any]:
        """Figures for StudioHub's Home: the account's books added up."""
        from . import home

        main = main_db()
        try:
            return {"stats": home.stats(settings, main, account_by_name(main, account))}
        finally:
            main.close()

    @router.get("/accounts/{account}/attention")
    def get_attention(
        account: str,
        user: str = "",
        claims: dict[str, Any] = Depends(hub_call),  # noqa: B008  (a closure: Annotated can't name it)
    ) -> dict[str, Any]:
        """What needs this person's attention, only in books they belong to. The token carries
        who's asking and their role, so it's the hub's word for both."""
        from . import home

        hub_id = str(claims.get("user") or "")
        if not hub_id or (user and user != hub_id):
            raise ProblemError(400, "no-user", "Whose attention?", "The token names no person.")
        main = main_db()
        try:
            account_id = account_by_name(main, account)
            local_id = _hub_user(main, hub_id)
            if local_id is None:
                return {"items": []}
            role = _role(str(claims.get("role") or "bookkeeper"))
            return {"items": home.attention(settings, main, account_id, local_id, role, settings.base_path)}
        finally:
            main.close()

    @router.get("/accounts/{account}/search")
    def get_search(
        account: str,
        q: str = "",
        user: str = "",
        limit: int = 8,
        claims: dict[str, Any] = Depends(hub_call),  # noqa: B008  (a closure: Annotated can't name it)
    ) -> dict[str, Any]:
        """StudioHub's search everywhere: only in books this person belongs to."""
        from . import search

        hub_id = str(claims.get("user") or "")
        if not hub_id or (user and user != hub_id):
            raise ProblemError(400, "no-user", "Whose search?", "The token names no person.")
        main = main_db()
        try:
            account_id = account_by_name(main, account)
            local_id = _hub_user(main, hub_id)
            if local_id is None or not q.strip():
                return {"results": []}
            found = search.for_person(settings, main, account_id, local_id, q[:100], max(1, min(limit, 20)),
                                      settings.base_path)  # fmt: skip
            return {"results": found}
        finally:
            main.close()

    @router.get("/accounts/{account}/settings", dependencies=signed)
    def get_settings(account: str) -> dict[str, Any]:
        """The first set of books' details, for the hub to offer when Ledger joins (§5.4)."""
        from . import shared

        main = connect(settings.database_path)
        try:
            account_id = account_by_name(main, account)
            return {"settings": shared.offered(settings, main, account_id)}
        finally:
            main.close()

    @router.put("/accounts/{account}/settings", dependencies=signed)
    def put_settings(account: str, body: SharedSettings) -> dict[str, Any]:
        """The hub's values: the starting point for new books, and how email is sent."""
        from . import shared

        main = connect(settings.database_path)
        try:
            account_id = account_by_name(main, account)
        finally:
            main.close()
        ensure_account(settings, account_id, account)
        return {"changed": shared.apply(settings, account_id, body.model_dump())}

    @router.post("/accounts/{account}/actions/{action}")
    def do_action(
        account: str,
        action: str,
        body: dict[str, Any],
        idempotency_key: Annotated[str, Header()] = "",
        claims: dict[str, Any] = Depends(hub_call),  # noqa: B008  (a closure: Annotated can't name it)
    ) -> dict[str, Any]:
        """An automation step (design §6.2): automation.py, in one set of books, once per
        Idempotency-Key. `books` in the input picks them; otherwise the account's first."""
        from . import home, hubactions
        from .automation import ACTIONS, Where

        do = ACTIONS.get(action)
        if do is None:
            raise ProblemError(404, "no-action", f"Ledger has no action {action!r}", None)
        main = main_db()
        try:
            account_id = account_by_name(main, account)
            books = home._books(settings, main, account_id)
        finally:
            main.close()
        wanted = str(body.get("books") or "")
        entity = (
            next((b for b in books if b["id"] == wanted), None) if wanted else (books[0] if books else None)
        )
        if entity is None:
            raise (
                hubactions.missing("set of books", wanted)
                if wanted
                else ProblemError(422, "no-books", "This account has no books yet", None)
            )
        book = settings.book(entity["id"], account_id)
        where = Where(entity["id"], book.attachments_dir, settings.base_path)
        reset = HUB_ACCOUNT.set(account_id)
        conn = connect(book.database_path)
        try:
            return hubactions.perform(
                conn, idempotency_key, action, body, lambda c, given: do(c, given, where), claims
            )
        finally:
            conn.close()
            HUB_ACCOUNT.reset(reset)

    @router.get("/accounts/{account}/local-users", dependencies=signed)
    def local_users(account: str) -> dict[str, Any]:
        """The account's people who log in with a Ledger password, for the hub to move
        over. Never their password hashes."""
        main = main_db()
        try:
            account_id = account_by_name(main, account)
            rows = main.execute(
                "SELECT u.id, u.email, u.name, m.role FROM users u"
                " JOIN account_members m ON m.user_id = u.id"
                " WHERE m.account_id = ? AND u.password_hash != ? ORDER BY u.created_at",
                (account_id, NO_LOCAL_PASSWORD),
            ).fetchall()
        finally:
            main.close()
        return {
            "data": [{"id": r["id"], "email": r["email"], "name": r["name"], "role": r["role"]} for r in rows]
        }

    @router.delete("/accounts/{account}/local-users/{local_id}", status_code=204, dependencies=signed)
    def delete_local(account: str, local_id: str) -> Response:
        """They've chosen a StudioHub password: their Ledger login goes, their row stays."""
        main = main_db()
        try:
            account_id = account_by_name(main, account)
            with transaction(main):
                changed = main.execute(
                    "UPDATE users SET password_hash = ? WHERE id = ?"
                    " AND id IN (SELECT user_id FROM account_members WHERE account_id = ?)",
                    (NO_LOCAL_PASSWORD, local_id, account_id),
                ).rowcount
                if changed:
                    main.execute("DELETE FROM sessions WHERE user_id = ?", (local_id,))
                    main.execute("DELETE FROM trusted_devices WHERE user_id = ?", (local_id,))
        finally:
            main.close()
        return Response(status_code=204 if changed else 404)

    return router
