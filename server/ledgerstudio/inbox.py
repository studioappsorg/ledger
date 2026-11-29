"""The inbox: things that have arrived but aren't in the books yet.

Anything can put an item here through `receive`: a file dropped in the app today, an email
to the books' own address after 1.0. Every item is dealt with the same way: recorded as
money out, entered as a bill, filed with a record that already exists, or dismissed. Its
files are attachments, and move to the record it becomes.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from . import audit
from .auth import Principal
from .db import now
from .errors import ProblemError, not_found
from .ids import new_id

SOURCES = ("upload", "email", "api")
TARGETS = {"transaction": "transactions", "document": "documents"}


def receive(
    conn: sqlite3.Connection,
    actor: Principal,
    *,
    source: str,
    title: str,
    sender: str = "",
    note: str = "",
    details: dict[str, Any] | None = None,
) -> str:
    """Add an item, waiting to be dealt with. Files are attached to it separately. Must run
    inside a write transaction."""
    if source not in SOURCES:
        raise ValueError(f"Unknown inbox source {source!r}")
    item_id = new_id("inbox_item")
    moment = now()
    conn.execute(
        "INSERT INTO inbox_items (id, source, title, sender, received_at, note, details, created_by,"
        " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            item_id,
            source,
            title[:200],
            sender[:200],
            moment,
            note,
            json.dumps(details or {}),
            actor.id,
            moment,
        ),
    )
    audit.record(
        conn, actor, "inbox.receive", "inbox_item", item_id, after={"source": source, "title": title}
    )
    return item_id


def load(conn: sqlite3.Connection, item_id: str) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute("SELECT * FROM inbox_items WHERE id = ?", (item_id,)).fetchone()
    if row is None:
        raise not_found("Inbox item", item_id)
    return row


def files(conn: sqlite3.Connection, object_type: str, object_id: str) -> list[dict[str, Any]]:
    return [
        {"id": r["id"], "filename": r["filename"], "content_type": r["content_type"], "size": r["size"]}
        for r in conn.execute(
            "SELECT * FROM attachments WHERE object_type = ? AND object_id = ? ORDER BY created_at, id",
            (object_type, object_id),
        )
    ]


def _result(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any] | None:
    if not row["result_id"]:
        return None
    result: dict[str, Any] = {"type": row["result_type"], "id": row["result_id"]}
    if row["result_type"] == "document":
        kind = conn.execute("SELECT kind FROM documents WHERE id = ?", (row["result_id"],)).fetchone()
        result["kind"] = kind[0] if kind else None
    return result


def public(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    result_files = (
        files(conn, row["result_type"], row["result_id"])
        if row["status"] == "done" and row["result_id"]
        else []
    )
    return {
        "id": row["id"],
        "source": row["source"],
        "status": row["status"],
        "title": row["title"],
        "sender": row["sender"],
        "received_at": row["received_at"],
        "note": row["note"],
        "details": json.loads(row["details"]),
        "files": files(conn, "inbox_item", row["id"]) or result_files,
        "result": _result(conn, row),
        "done_at": row["done_at"],
    }


def waiting_count(conn: sqlite3.Connection) -> int:
    count: int = conn.execute("SELECT COUNT(*) FROM inbox_items WHERE status = 'waiting'").fetchone()[0]
    return count


def file_to(
    conn: sqlite3.Connection, actor: Principal, item_id: str, target_type: str, target_id: str
) -> None:
    """The item has become (or belongs with) a record: move its files there and mark it done.
    Must run inside a write transaction."""
    row = load(conn, item_id)
    if row["status"] != "waiting":
        raise ProblemError(409, "not-waiting", "Already dealt with", "This item isn't waiting any more.")
    table = TARGETS.get(target_type)
    if table is None:
        raise ProblemError(
            422, "bad-target", "Can't file it there", f"File items with: {', '.join(TARGETS)}."
        )
    if conn.execute(f"SELECT 1 FROM {table} WHERE id = ?", (target_id,)).fetchone() is None:
        raise not_found(target_type.capitalize(), target_id)
    moved = conn.execute(
        "UPDATE attachments SET object_type = ?, object_id = ?"
        " WHERE object_type = 'inbox_item' AND object_id = ?",
        (target_type, target_id, item_id),
    ).rowcount
    moment = now()
    conn.execute(
        "UPDATE inbox_items SET status = 'done', result_type = ?, result_id = ?, done_at = ?, updated_at = ?"
        " WHERE id = ?",
        (target_type, target_id, moment, moment, item_id),
    )
    audit.record(
        conn,
        actor,
        "inbox.file",
        "inbox_item",
        item_id,
        after={"result_type": target_type, "result_id": target_id, "files_moved": moved},
    )


def set_status(conn: sqlite3.Connection, actor: Principal, item_id: str, status: str) -> None:
    """Dismiss a waiting item, or bring a dismissed one back. Must run in a write transaction."""
    row = load(conn, item_id)
    allowed = {"dismissed": "waiting", "waiting": "dismissed"}
    if row["status"] != allowed[status]:
        raise ProblemError(409, "wrong-status", "Can't do that now", f"The item is {row['status']}.")
    conn.execute("UPDATE inbox_items SET status = ?, updated_at = ? WHERE id = ?", (status, now(), item_id))
    audit.record(
        conn, actor, f"inbox.{'dismiss' if status == 'dismissed' else 'restore'}", "inbox_item", item_id
    )
