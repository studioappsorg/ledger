"""Finding things in Ledger: documents by number, reference or contact, contacts by name or email,
items by name or code. StudioHub's search everywhere asks through `/_studio/.../search` (contract
2, design §7.4) and Ledger's own API answers `GET /api/search` from the same code.

Across an account's books, only those the person belongs to; links open the right books.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import date as Date
from typing import Any

from . import documents
from .config import Settings
from .db import connect
from .home import _books, money_text

PATHS = {"quote": "quotes", "invoice": "invoices", "credit_note": "credit-notes", "bill": "bills",
         "supplier_credit": "supplier-credits"}  # fmt: skip
_NUMBER = re.compile(r"^(?:[a-z]{2,4}-?)?0*(\d{1,9})$", re.IGNORECASE)


def _like(q: str) -> str:
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


DOCUMENTS = (
    "SELECT d.*, c.name AS contact_name FROM documents d JOIN contacts c ON c.id = d.contact_id"
    " WHERE d.status != 'void' AND (lower(c.name) LIKE ? ESCAPE '\\' OR lower(d.reference) LIKE ? ESCAPE '\\'"
    " OR d.number = ?) ORDER BY (d.number = ?) DESC, d.date DESC LIMIT ?"
)
CONTACTS = (
    "SELECT id, name, email, kind FROM contacts"
    " WHERE lower(name) LIKE ? ESCAPE '\\' OR lower(email) LIKE ? ESCAPE '\\' ORDER BY name LIMIT ?"
)
ITEMS = (
    "SELECT code, name, sale_price FROM items"
    " WHERE lower(name) LIKE ? ESCAPE '\\' OR lower(code) LIKE ? ESCAPE '\\' ORDER BY name LIMIT ?"
)
CONTACT_KINDS = {"customer": "Customer", "supplier": "Supplier", "both": "Customer and supplier"}


def _joined(*parts: object) -> str:
    return " · ".join(str(p) for p in parts if p)


def find(conn: sqlite3.Connection, q: str, limit: int = 8, today: str | None = None) -> list[dict[str, Any]]:
    """What matches `q` in one set of books, best first: documents, then contacts, then items."""
    q = q.strip()
    if not q:
        return []
    like = _like(q.lower())
    org = conn.execute("SELECT currency FROM organisation WHERE id = 1").fetchone()
    currency = (org["currency"] if org else "") or "AUD"
    today = today or Date.today().isoformat()
    number = _NUMBER.match(q.replace(" ", ""))
    wanted = int(number.group(1)) if number else -1
    found: list[dict[str, Any]] = []
    for row in conn.execute(DOCUMENTS, (like, like, wanted, wanted, limit)).fetchall():
        kind = documents.KINDS[row["kind"]]
        status = documents.state(conn, kind, row, today)
        found.append(
            {
                "type": kind.label.lower(),
                "title": documents.number_of(row) or f"Draft {kind.label.lower()}",
                "subtitle": _joined(row["contact_name"], money_text(row["total"], currency), status),
                "link": f"/{PATHS[row['kind']]}/{row['id']}",
            }
        )
    for row in conn.execute(CONTACTS, (like, like, limit)).fetchall():
        what = CONTACT_KINDS.get(str(row["kind"]), "Contact")
        found.append(
            {"type": "contact", "title": row["name"], "subtitle": _joined(what, row["email"]),
             "link": f"/contacts/{row['id']}"}
        )  # fmt: skip
    for row in conn.execute(ITEMS, (like, like, limit)).fetchall():
        price = money_text(row["sale_price"], currency) if row["sale_price"] is not None else ""
        found.append(
            {"type": "item", "title": row["name"], "subtitle": _joined(row["code"], price), "link": "/items"}
        )
    return found[:limit]


def for_person(
    settings: Settings, main: sqlite3.Connection, account_id: str, user_id: str, q: str, limit: int = 8,
    base_path: str = "",
) -> list[dict[str, Any]]:  # fmt: skip
    """Across the books this person belongs to; with more than one set, each result names its books."""
    books = _books(settings, main, account_id, user_id)
    results: list[dict[str, Any]] = []
    for entity in books:
        conn = connect(settings.book(entity["id"], account_id).database_path)
        try:
            for item in find(conn, q, limit):
                if len(books) > 1:
                    item["subtitle"] = f"{entity['name']} · {item['subtitle']}"
                item["link"] = f"{base_path}{item['link']}?books={entity['id']}"
                results.append(item)
        finally:
            conn.close()
        if len(results) >= limit:
            break
    return results[:limit]
