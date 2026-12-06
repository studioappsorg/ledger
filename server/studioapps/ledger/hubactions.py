"""StudioHub's automations calling this app (contract 2, design §6.2).

The hub calls `POST /_studio/accounts/{a}/actions/{action}`, signed, with an `Idempotency-Key`
of `<run>:<step>`. A repeat of a call that worked gets the same reply back without doing it
again, for 7 days, so the hub can retry after a timeout without, say, adding someone twice. A
call that failed isn't kept, so it can be tried again once whatever was wrong is fixed.

The signed token's `run` claim says which automation run is calling. Any event this action
leads to carries it back to the hub as `caused_by`, so the hub can stop loops (`caused_by()`).
Its `automation` claim names the automation, for "by automation: {name}".

Answers: 200 with the action's outputs; 404 for an action this app doesn't have; 422 when the
input won't do (the hub doesn't retry those); 409 while the same key is still being worked on.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Callable
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from typing import Any

from .db import now, transaction
from .errors import ProblemError

KEEP = timedelta(days=7)

RUN: ContextVar[str | None] = ContextVar("hub_run", default=None)
"""The automation run behind the current action, if any."""

AUTOMATION: ContextVar[str | None] = ContextVar("hub_automation", default=None)
"""Its name, for "by automation: {name}"."""


def caused_by() -> str | None:
    return RUN.get()


def author() -> str | None:
    """How to name who did it, when an automation did."""
    name = AUTOMATION.get()
    return f"by automation: {name}" if name else None


def _fingerprint(action: str, given: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps([action, given], sort_keys=True, default=str).encode()).hexdigest()


def _iso(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def perform(
    conn: sqlite3.Connection,
    key: str,
    action: str,
    given: dict[str, Any],
    do: Callable[[sqlite3.Connection, dict[str, Any]], dict[str, Any]],
    claims: dict[str, Any],
) -> dict[str, Any]:
    """Run `do(conn, given)` in one transaction, once per key. `do` raises ProblemError to refuse."""
    if not key or len(key) > 200:
        raise ProblemError(422, "idempotency-key", "Idempotency-Key is needed (at most 200 characters)", None)
    fingerprint = _fingerprint(action, given)
    run = RUN.set(str(claims["run"])[:100] if claims.get("run") else None)
    name = AUTOMATION.set(str(claims["automation"])[:100] if claims.get("automation") else None)
    try:
        with transaction(conn):
            stored = conn.execute(
                "SELECT fingerprint, reply FROM hub_actions WHERE key = ?", (key,)
            ).fetchone()
            if stored is not None:
                if stored["fingerprint"] != fingerprint:
                    raise ProblemError(
                        422, "idempotency-key-reused", "Idempotency key reused",
                        "This Idempotency-Key was already used for a different action or input.",
                    )  # fmt: skip
                reply: dict[str, Any] = json.loads(stored["reply"])
                return reply
            reply = do(conn, given)
            conn.execute("DELETE FROM hub_actions WHERE created_at < ?", (_iso(datetime.now(UTC) - KEEP),))
            conn.execute(
                "INSERT INTO hub_actions (key, action, fingerprint, reply, created_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (key, action, fingerprint, json.dumps(reply, default=str), now()),
            )
            return reply
    finally:
        RUN.reset(run)
        AUTOMATION.reset(name)


def missing(what: str, ident: str) -> ProblemError:
    """A record the input names isn't there: 422, so the hub stops rather than retrying."""
    return ProblemError(422, "not-found", f"No {what} {ident}", f"There's no {what} with id {ident}.")
