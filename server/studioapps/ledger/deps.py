"""Request-level plumbing shared by every endpoint: database connection,
authentication, write transactions with idempotency, and cursor pagination."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import sqlite3
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import Cookie, Depends, Header, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from .accounts import SESSION_COOKIE, load_session
from .auth import ALL_SCOPES, ApiKey, Principal, authenticate, check_scope
from .config import HUB_ACCOUNT, Book, Settings
from .db import connect, now, transaction
from .errors import ProblemError

IDEMPOTENCY_TTL = timedelta(hours=24)


def get_main(request: Request) -> Iterator[sqlite3.Connection]:
    """The main database: logins, sessions, API keys and the list of entities."""
    settings: Settings = request.app.state.settings
    conn = connect(settings.database_path)
    try:
        yield conn
    finally:
        conn.close()


MainDb = Annotated[sqlite3.Connection, Depends(get_main)]


_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def session_principal(
    request: Request, conn: sqlite3.Connection, token: str | None, csrf: str | None
) -> Principal | None:
    """The logged-in person, or None. Changes made with a session cookie must also
    carry the session's CSRF token, so other websites can't act on someone's behalf."""
    if not token:
        return None
    session = load_session(conn, token)
    if session is None:
        return None
    if request.method not in _SAFE_METHODS and not (csrf and hmac.compare_digest(csrf, session.csrf_token)):
        raise ProblemError(403, "csrf", "Missing security token", "Reload the page and try again.")
    scopes = frozenset({"read"}) if session.role == "accountant" else ALL_SCOPES
    return Principal(
        session.user_id,
        session.name or session.email,
        scopes,
        "user",
        session.csrf_token,
        session.role,
        session.entity_id,
    )


def identify(
    request: Request,
    main: MainDb,
    authorization: Annotated[str | None, Header()] = None,
    ls_session: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
    x_csrf_token: Annotated[str | None, Header()] = None,
) -> Principal | None:
    """Who is asking: an API key if one is sent, else the logged-in person, else None.
    FastAPI runs this once per request however many dependencies use it."""
    if authorization:
        key = authenticate(main, authorization)
        scoped = HUB_ACCOUNT.get()
        if scoped is not None and key.entity_id is not None:
            row = main.execute("SELECT account_id FROM entities WHERE id = ?", (key.entity_id,)).fetchone()
            if row is None or row[0] != scoped:
                raise ProblemError(401, "unauthorized", "Invalid API key", "That key is for another account.")
        return key
    return session_principal(request, main, ls_session, x_csrf_token)


Who = Annotated[Principal | None, Depends(identify)]


def _signed_in(who: Principal | None) -> Principal:
    if who is None:
        raise ProblemError(
            401,
            "unauthorized",
            "Authentication required",
            "Log in, or send an API key as `Authorization: Bearer <key>`.",
        )
    return who


def get_db(request: Request, who: Who) -> Iterator[sqlite3.Connection]:
    """The books of the entity this request works on: the API key's entity, or the one
    open in the person's session."""
    person = _signed_in(who)
    if person.entity_id is None:
        raise ProblemError(
            409,
            "no-entity",
            "No books open",
            "Open a set of books first, or create one (POST /api/v1/entities).",
        )
    settings: Settings = request.app.state.settings
    book = settings.book(person.entity_id)
    if not book.database_path.exists():
        raise ProblemError(404, "entity-missing", "Books not found", "These books' files are missing.")
    request.state.book = book
    conn = connect(book.database_path)
    try:
        yield conn
    finally:
        conn.close()


Db = Annotated[sqlite3.Connection, Depends(get_db)]


def current_book(request: Request) -> Book:
    """The open entity's folder (attachments live there). Use after a `Db` dependency."""
    book: Book = request.state.book
    return book


def require(scope: str) -> Callable[..., ApiKey]:
    def dependency(who: Who) -> ApiKey:
        person = _signed_in(who)
        check_scope(person, scope)  # an accountant's login is read-only
        return person

    return dependency


def require_user(who: Who) -> Principal:
    """For things only a logged-in person may do, such as managing logins."""
    if who is None or who.kind != "user":
        raise ProblemError(
            401, "unauthorized", "Please log in", "This needs a logged-in user, not an API key."
        )
    return who


UserPrincipal = Annotated[Principal, Depends(require_user)]


def require_owner(person: UserPrincipal) -> Principal:
    """For things only an owner of the open books may do, such as locking them."""
    if person.role != "owner":
        raise ProblemError(403, "forbidden", "Owners only", "Only the owner can do this.")
    return person


OwnerPrincipal = Annotated[Principal, Depends(require_owner)]


ReadKey = Annotated[ApiKey, Depends(require("read"))]
WriteKey = Annotated[ApiKey, Depends(require("write"))]
IdempotencyKey = Annotated[str | None, Header(alias="Idempotency-Key", max_length=200)]


def require_settings(key: WriteKey) -> ApiKey:
    """Settings (StudioHub design §3.5): people must own the books; scripts need a key that
    can write. Behind StudioHub and standalone alike."""
    if key.kind == "user" and key.role != "owner":
        raise ProblemError(
            403, "forbidden", "Only owners can change settings", "Ask the owner of these books."
        )
    return key


SettingsKey = Annotated[ApiKey, Depends(require_settings)]


# ---------------------------------------------------------------------------
# Writes


def fingerprint(request: Request, payload: Any) -> str:
    raw = json.dumps([request.method, request.url.path, jsonable_encoder(payload)], sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()


def run_write(
    conn: sqlite3.Connection,
    key: ApiKey,
    idempotency_key: str | None,
    request_fingerprint: str,
    action: Callable[[], tuple[int, Any]],
) -> JSONResponse:
    """Run `action` in one transaction and return its (status, body) as JSON.

    With an Idempotency-Key, a repeat of the same request within 24 hours returns
    the stored response instead of running again. Reusing the key for a different
    request is an error. Failed requests aren't stored, so they can be retried.
    """
    with transaction(conn):
        if idempotency_key:
            stored = conn.execute(
                "SELECT fingerprint, status_code, body FROM idempotency_keys"
                " WHERE principal_id = ? AND key = ?",
                (key.id, idempotency_key),
            ).fetchone()
            if stored is not None:
                if stored["fingerprint"] != request_fingerprint:
                    raise ProblemError(
                        422,
                        "idempotency-key-reused",
                        "Idempotency key reused",
                        "This Idempotency-Key was already used for a different request.",
                    )
                response = JSONResponse(json.loads(stored["body"]), status_code=stored["status_code"])
                response.headers["Idempotent-Replayed"] = "true"
                return response

        status, body = action()
        encoded = jsonable_encoder(body)

        if idempotency_key:
            cutoff = (datetime.now(UTC) - IDEMPOTENCY_TTL).isoformat().replace("+00:00", "Z")
            conn.execute("DELETE FROM idempotency_keys WHERE created_at < ?", (cutoff,))
            conn.execute(
                "INSERT INTO idempotency_keys (principal_id, key, fingerprint, status_code, body, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (key.id, idempotency_key, request_fingerprint, status, json.dumps(encoded), now()),
            )
    return JSONResponse(encoded, status_code=status)


# ---------------------------------------------------------------------------
# Pagination


class Page:
    """Cursor pagination over ID order. IDs are time-sortable, so pages are
    stable while new rows are being added.

    Or, with `offset`, a screen's numbered pages: in the order people read the list, with how many
    there are altogether (`total`)."""

    def __init__(
        self,
        cursor: Annotated[str | None, Query(description="`next_cursor` from the previous page")] = None,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Annotated[
            int | None, Query(ge=0, description="Instead of a cursor: skip this many, and get `total` too")
        ] = None,
    ) -> None:
        self.after = decode_cursor(cursor) if cursor else None
        self.limit = limit
        self.offset = offset
        self.total: int | None = None

    def fetch(
        self,
        conn: sqlite3.Connection,
        table: str,
        conditions: list[str],
        params: list[Any],
        *,
        order: str = "id DESC",
        after: str = "id < ?",
        reading: str | None = None,
    ) -> list[sqlite3.Row]:
        """The rows for this page. `reading` is the order for numbered pages, if it's different."""
        if self.offset is None and self.after:
            conditions, params = [*conditions, after], [*params, self.after]
        where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
        if self.offset is None:
            sql = f"SELECT * FROM {table}{where} ORDER BY {order} LIMIT ?"
            return conn.execute(sql, (*params, self.limit + 1)).fetchall()
        self.total = int(conn.execute(f"SELECT COUNT(*) FROM {table}{where}", params).fetchone()[0])
        sql = f"SELECT * FROM {table}{where} ORDER BY {reading or order} LIMIT ? OFFSET ?"
        return conn.execute(sql, (*params, self.limit, self.offset)).fetchall()

    def result(self, rows: list[dict[str, Any]]) -> dict[str, Any]:
        """Build the response from the rows `fetch` gave (up to limit + 1 of them)."""
        if self.total is not None:
            return {"data": rows, "next_cursor": None, "total": self.total}
        has_more = len(rows) > self.limit
        data = rows[: self.limit]
        return {"data": data, "next_cursor": encode_cursor(data[-1]["id"]) if has_more and data else None}


Paging = Annotated[Page, Depends()]


def encode_cursor(last_id: str) -> str:
    return base64.urlsafe_b64encode(last_id.encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> str:
    try:
        return base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
    except (binascii.Error, UnicodeDecodeError):
        raise ProblemError(
            400, "bad-cursor", "Invalid cursor", "Use the `next_cursor` value as given."
        ) from None
