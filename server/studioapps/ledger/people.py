"""Ledger's people for StudioHub's "Bring in existing contacts" (F10, design §12.1).

An account can have several sets of books, each with its own contacts, so `people.list` reads
them all and merges by email; `people.link` stores each person's Contact id in every set of books
that has them. Both are read-mostly and safe to repeat, so they don't go through the
once-per-Idempotency-Key store.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from .db import connect, transaction


def _open(paths: Iterable[Path]) -> Iterable[sqlite3.Connection]:
    for path in paths:
        if path.exists():
            conn = connect(path)
            try:
                yield conn
            finally:
                conn.close()


def people_list(paths: list[Path], given: dict[str, Any]) -> dict[str, Any]:
    after = str(given.get("after") or "")[:320]
    limit = max(1, min(int(given.get("limit") or 200), 500))
    found: dict[str, dict[str, Any]] = {}
    for conn in _open(paths):
        for r in conn.execute(
            "SELECT name, email, phone, address, hub_contact_id FROM contacts"
            " WHERE email != '' AND archived_at IS NULL ORDER BY created_at"
        ):
            email = r["email"].strip().lower()
            if "@" not in email:
                continue
            person = found.setdefault(email, {"email": email})
            for key, value in (
                ("name", r["name"]),
                ("phone", r["phone"]),
                ("contact_id", r["hub_contact_id"]),
            ):
                if value and not person.get(key):
                    person[key] = value
            if r["address"] and "address" not in person:
                lines = [x.strip() for x in r["address"].splitlines() if x.strip()]
                person["address"] = {"line1": lines[0][:200]} | (
                    {"line2": lines[1][:200]} if len(lines) > 1 else {}
                )
    emails = sorted(e for e in found if e > after)
    page = emails[:limit]
    return {"people": [found[e] for e in page], "next": page[-1] if len(emails) > limit else None}


def people_link(paths: list[Path], given: dict[str, Any]) -> dict[str, Any]:
    links = [
        (str(x.get("email") or "").strip().lower(), str(x.get("contact_id") or "")[:40])
        for x in given.get("links") or []
        if isinstance(x, dict)
    ]
    linked = 0
    for conn in _open(paths):
        with transaction(conn):
            for email, contact_id in links:
                if email and contact_id:
                    linked += conn.execute(
                        "UPDATE contacts SET hub_contact_id = ? WHERE lower(email) = ?", (contact_id, email)
                    ).rowcount
    return {"linked": linked}
