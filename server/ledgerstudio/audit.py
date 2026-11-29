"""The audit trail: an append-only record of who did what, when, from where, with the
record before and after.

Each set of books has its own trail (changes to its records, always written in the same
transaction as the change, so the trail and the books can't disagree). The main database
has one too, for things that aren't in any one set of books: logins, passwords, sets of
books created and deleted, restores.

Database triggers stop entries being changed or deleted through SQLite. As well, each entry
carries a SHA-256 over its contents and the previous entry's hash, a chain: an entry edited
or removed directly in the file breaks it, and `verify` says where.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from .auth import Principal
from .db import now, transaction
from .ids import new_id


@dataclass(frozen=True, slots=True)
class Origin:
    """Where a request came from, noted on every entry it makes."""

    ip: str = ""
    user_agent: str = ""


_NOWHERE = Origin()
origin: ContextVar[Origin] = ContextVar("ledgerstudio_audit_origin", default=_NOWHERE)

SYSTEM = Principal("system", "LedgerStudio", frozenset({"read", "write"}), kind="system")
"""For entries made by the server itself: nightly backups and checks, upgrades."""

_FIELDS = (
    "id",
    "at",
    "actor_id",
    "actor_name",
    "actor_kind",
    "ip",
    "user_agent",
    "action",
    "object_type",
    "object_id",
    "before",
    "after",
)


def _digest(previous: str, values: dict[str, Any]) -> str:
    payload = json.dumps(
        [previous, *[values.get(f) for f in _FIELDS]], ensure_ascii=False, separators=(",", ":")
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def _write(
    conn: sqlite3.Connection,
    actor: Principal,
    action: str,
    object_type: str,
    object_id: str,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
    extra: dict[str, Any],
) -> None:
    where = origin.get()
    last = conn.execute(
        "SELECT hash FROM audit_log WHERE hash IS NOT NULL ORDER BY rowid DESC LIMIT 1"
    ).fetchone()
    previous = last[0] if last else ""
    values: dict[str, Any] = {
        "id": new_id("audit"),
        "at": now(),
        "actor_id": actor.id,
        "actor_name": actor.name,
        "actor_kind": actor.kind,
        "ip": where.ip,
        "user_agent": where.user_agent[:300],
        "action": action,
        "object_type": object_type,
        "object_id": object_id,
        "before": json.dumps(before, sort_keys=True, default=str) if before is not None else None,
        "after": json.dumps(after, sort_keys=True, default=str) if after is not None else None,
        **extra,
    }
    values["prev_hash"] = previous
    values["hash"] = _digest(previous, values)
    columns = ", ".join(values)
    conn.execute(
        f"INSERT INTO audit_log ({columns}) VALUES ({', '.join('?' * len(values))})", tuple(values.values())
    )


def record(
    conn: sqlite3.Connection,
    actor: Principal,
    action: str,
    object_type: str,
    object_id: str,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
) -> None:
    """Note a change to these books. Call inside the change's own transaction."""
    _write(conn, actor, action, object_type, object_id, before, after, {})


def record_main(
    conn: sqlite3.Connection,
    actor: Principal | None,
    action: str,
    object_type: str,
    object_id: str,
    *,
    entity_id: str | None = None,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    who: str = "",
) -> None:
    """Note something on the main database (logins, sets of books). `who` names the person
    when there's no actor yet, e.g. the email address a failed login tried."""
    person = actor or Principal("", who or "Unknown", frozenset(), kind="anonymous")
    extra = {"entity_id": entity_id}
    if conn.in_transaction:
        _write(conn, person, action, object_type, object_id, before, after, extra)
    else:
        with transaction(conn):
            _write(conn, person, action, object_type, object_id, before, after, extra)


def public(row: sqlite3.Row) -> dict[str, Any]:
    keys = row.keys()
    return {
        "id": row["id"],
        "at": row["at"],
        "actor": {
            "id": row["actor_id"],
            "name": row["actor_name"],
            "kind": row["actor_kind"] if "actor_kind" in keys else None,
        },
        "ip": row["ip"] if "ip" in keys else None,
        "user_agent": row["user_agent"] if "user_agent" in keys else None,
        "action": row["action"],
        "object": {"type": row["object_type"], "id": row["object_id"]},
        "entity_id": row["entity_id"] if "entity_id" in keys else None,
        "before": json.loads(row["before"]) if row["before"] else None,
        "after": json.loads(row["after"]) if row["after"] else None,
    }


def verify(conn: sqlite3.Connection) -> tuple[list[str], dict[str, Any] | None]:
    """Recompute the chain. Returns problems, and the newest entry (to check next time that
    nothing was cut off the end)."""
    problems: list[str] = []
    previous = ""
    head: dict[str, Any] | None = None
    for row in conn.execute("SELECT rowid AS seq, * FROM audit_log WHERE hash IS NOT NULL ORDER BY rowid"):
        values = {f: row[f] for f in _FIELDS}
        if "entity_id" in row.keys():  # noqa: SIM118 - sqlite3.Row has no __contains__ for names
            values["entity_id"] = row["entity_id"]
        if row["prev_hash"] != previous:
            problems.append(
                f"Audit trail: the entry before {row['id']} ({row['at']}) is missing or was changed."
            )
        if _digest(row["prev_hash"], values) != row["hash"]:
            problems.append(f"Audit trail: entry {row['id']} ({row['at']}, {row['action']}) was changed.")
        previous = row["hash"]
        head = {"seq": row["seq"], "id": row["id"], "hash": row["hash"]}
    return problems, head


def still_has(conn: sqlite3.Connection, head: dict[str, Any] | None) -> bool:
    """Whether an entry seen at the last check is still there, unchanged."""
    if not head:
        return True
    row = conn.execute("SELECT hash FROM audit_log WHERE id = ?", (head["id"],)).fetchone()
    return row is not None and row[0] == head["hash"]


# ---------------------------------------------------------------------------
# Reading


def history(conn: sqlite3.Connection, object_type: str, object_id: str) -> list[dict[str, Any]]:
    """Everything that happened to a record, oldest first: its own entries, and those of the
    things that belong to it (its journal entries, payments, attachments, inbox filing)."""
    related: list[tuple[str, str]] = [(object_type, object_id)]
    if object_type == "transaction":
        row = conn.execute(
            "SELECT entry_id, void_entry_id FROM transactions WHERE id = ?", (object_id,)
        ).fetchone()
        if row:
            related += [("journal_entry", e) for e in (row["entry_id"], row["void_entry_id"]) if e]
    elif object_type == "document":
        row = conn.execute(
            "SELECT kind, entry_id, void_entry_id FROM documents WHERE id = ?", (object_id,)
        ).fetchone()
        if row:
            related.append((row["kind"], object_id))  # its own entries are filed under its kind
            related += [("journal_entry", e) for e in (row["entry_id"], row["void_entry_id"]) if e]
        for payment in conn.execute(
            "SELECT DISTINCT p.id, p.entry_id, p.void_entry_id"
            " FROM allocations a JOIN payments p ON p.id = a.payment_id WHERE a.document_id = ?",
            (object_id,),
        ):
            related.append(("payment", payment["id"]))
            related += [("journal_entry", e) for e in (payment["entry_id"], payment["void_entry_id"]) if e]
    elif object_type == "payment":
        row = conn.execute(
            "SELECT entry_id, void_entry_id FROM payments WHERE id = ?", (object_id,)
        ).fetchone()
        if row:
            related += [("journal_entry", e) for e in (row["entry_id"], row["void_entry_id"]) if e]
    attachments = [
        r[0]
        for r in conn.execute(
            "SELECT id FROM attachments WHERE object_type = ? AND object_id = ?", (object_type, object_id)
        )
    ]
    clauses = " OR ".join("(object_type = ? AND object_id = ?)" for _ in related)
    params: list[Any] = [v for pair in related for v in pair]
    if attachments:
        clauses += f" OR (object_type = 'attachment' AND object_id IN ({', '.join('?' * len(attachments))}))"
        params += attachments
    # Moving an inbox item's files here is noted against the item.
    clauses += " OR (action = 'inbox.file' AND json_extract(after, '$.result_id') = ?)"
    params.append(object_id)
    rows = conn.execute(f"SELECT * FROM audit_log WHERE {clauses} ORDER BY rowid", params).fetchall()
    return [public(r) for r in rows]
