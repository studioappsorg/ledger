"""What each printed document is called: "Tax Invoice", "Adjustment Note", "Estimate" ...

The country pack gives the usual name for each (and for a tax-registered business, the words the
law expects, such as "Tax Invoice" in Australia). The business can choose its own in Settings →
Designs, and a design's title block can use its own words too. A name that leaves out the words
the law expects is allowed (the law sometimes accepts them elsewhere on the document) but is
warned about wherever it's set.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from . import packs
from .db import now

SETTING = "document_titles"
TITLED = ("invoice", "credit_note", "quote", "statement")
LABELS = {"invoice": "Invoice", "credit_note": "Credit note", "quote": "Quote", "statement": "Statement"}


def _org(conn: sqlite3.Connection) -> sqlite3.Row:
    row: sqlite3.Row = conn.execute("SELECT pack, tax_registered FROM organisation WHERE id = 1").fetchone()
    return row


def _names(org: sqlite3.Row) -> dict[str, Any]:
    return packs.get(org["pack"]).get("documents", {}) if org["pack"] else {}


def defaults(conn: sqlite3.Connection) -> dict[str, str]:
    org = _org(conn)
    names = _names(org)
    registered = bool(org["tax_registered"])
    return {
        "invoice": str(names.get("registered" if registered else "unregistered", "Invoice")),
        "credit_note": str(
            names.get("credit", "Credit Note")
            if registered
            else names.get("unregistered_credit", names.get("credit", "Credit Note"))
        ),
        "quote": str(names.get("quote", "Quote")),
        "statement": str(names.get("statement", "Statement")),
    }


def custom(conn: sqlite3.Connection) -> dict[str, str]:
    row = conn.execute("SELECT value FROM settings WHERE name = ?", (SETTING,)).fetchone()
    stored = json.loads(row["value"]) if row else {}
    return {k: v for k, v in stored.items() if k in TITLED and v}


def effective(conn: sqlite3.Connection) -> dict[str, str]:
    return {**defaults(conn), **custom(conn)}


def for_kind(conn: sqlite3.Connection, kind: str, fallback: str) -> str:
    return effective(conn).get(kind, fallback)


def required(conn: sqlite3.Connection) -> dict[str, list[str]]:
    """Words the law expects in each title, for a tax-registered business (any one will do)."""
    org = _org(conn)
    if not org["tax_registered"]:
        return {}
    rules = _names(org).get("required", {})
    return {k: [str(w) for w in v] for k, v in rules.items()}


def required_note(conn: sqlite3.Connection) -> str | None:
    org = _org(conn)
    return _names(org).get("required_note") if org["tax_registered"] else None


def problem(conn: sqlite3.Connection, kind: str, title: str) -> str | None:
    """A warning if this title leaves out the words the law expects for this kind."""
    words = required(conn).get(kind)
    if not words or any(w.lower() in title.lower() for w in words):
        return None
    wanted = " or ".join(f'"{w}"' for w in words)
    return (
        f"{LABELS[kind]}s here are expected to say {wanted}."
        " Unless the document says so elsewhere, it may not count."
    )


def warnings(conn: sqlite3.Connection, titles: dict[str, str] | None = None) -> dict[str, str]:
    current = titles or effective(conn)
    found = {kind: problem(conn, kind, title) for kind, title in current.items()}
    return {kind: text for kind, text in found.items() if text}


def save(conn: sqlite3.Connection, changes: dict[str, str | None]) -> dict[str, str]:
    """Set (or, with an empty value, reset) names. Runs inside a write transaction."""
    stored = custom(conn)
    for kind, value in changes.items():
        if kind not in TITLED:
            continue
        cleaned = (value or "").strip()
        if cleaned and cleaned != defaults(conn)[kind]:
            stored[kind] = cleaned
        else:
            stored.pop(kind, None)
    conn.execute(
        "INSERT INTO settings (name, value, updated_at) VALUES (?, ?, ?)"
        " ON CONFLICT (name) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
        (SETTING, json.dumps(stored), now()),
    )
    return stored


def public(conn: sqlite3.Connection) -> dict[str, Any]:
    return {
        "titles": effective(conn),
        "defaults": defaults(conn),
        "custom": custom(conn),
        "required": required(conn),
        "required_note": required_note(conn),
        "warnings": warnings(conn),
    }
