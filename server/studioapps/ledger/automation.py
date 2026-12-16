"""What StudioHub's automations can ask Ledger to do (contract 2, design §6).

Each action works in one set of books: `books` (its id) when given, otherwise the account's
first. Each goes through the same code as Ledger's API (drafts, approving, emailing the PDF,
payments), recorded in the audit log as "By automation: {name}". Called once per
Idempotency-Key (hubactions.py), so a retry never makes a second invoice or payment.

- `invoice.create`: an invoice for a customer found by email (or made), approved so it has
  its number, unless `approve` is false. With `paid: true` it's also paid in full.
- `invoice.send`: email the invoice's PDF to the customer (or `to`).
- `payment.record`: money in against an invoice, all that's owing unless `amount` is given.

An invoice paid off by an action is still told to the hub as `invoice.paid`, carrying the run
as `caused_by`, so a loop between automations stops.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date as Date
from datetime import timedelta
from typing import Any

from . import audit, documents, money, payments
from .auth import ALL_SCOPES, Principal
from .db import now
from .errors import ProblemError
from .hubactions import AUTOMATION, missing
from .ids import new_id

INVOICE = documents.KINDS["invoice"]
_BOOKS = {"type": "string", "maxLength": 40, "description": "Which books; the account's first if left out"}
_DATE = {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"}
_MONEY = {"type": ["string", "number"]}
WRITERS = ["owner", "bookkeeper"]

_PAGE: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "after": {"type": "string", "maxLength": 320},
        "limit": {"type": "integer", "minimum": 1, "maximum": 500},
    },
}
_LINKS: dict[str, Any] = {
    "type": "object",
    "required": ["links"],
    "additionalProperties": False,
    "properties": {
        "links": {
            "type": "array",
            "maxItems": 500,
            "items": {
                "type": "object",
                "required": ["email", "contact_id"],
                "properties": {
                    "email": {"type": "string", "maxLength": 320},
                    "contact_id": {"type": "string", "maxLength": 40},
                },
            },
        }
    },
}

MANIFEST_ACTIONS: list[dict[str, Any]] = [
    {
        "id": "invoice.create",
        "name": "Create an invoice",
        "input": {
            "type": "object",
            "required": ["lines"],
            "additionalProperties": False,
            "properties": {
                "books": _BOOKS,
                "contact_id": {"type": "string", "maxLength": 40},
                "customer": {
                    "type": "object",
                    "required": ["name"],
                    "properties": {
                        "name": {"type": "string", "minLength": 1, "maxLength": 200},
                        "email": {"type": "string", "maxLength": 320},
                        "phone": {"type": "string", "maxLength": 50},
                    },
                },
                "lines": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 100,
                    "items": {
                        "type": "object",
                        "required": ["unit_price"],
                        "properties": {
                            "description": {"type": "string", "maxLength": 1000},
                            "quantity": _MONEY,
                            "unit_price": _MONEY,
                            "item": {"type": "string", "maxLength": 40},
                            "account": {"type": "string", "maxLength": 40},
                            "tax_code": {"type": "string", "maxLength": 20},
                        },
                    },
                },
                "date": _DATE,
                "due_date": _DATE,
                "reference": {"type": "string", "maxLength": 100},
                "notes": {"type": "string", "maxLength": 2000},
                "amounts": {"type": "string", "enum": ["exclusive", "inclusive"]},
                "approve": {"type": "boolean"},
                "paid": {"type": "boolean"},
                "bank_account": {"type": "string", "maxLength": 40},
                "source": {
                    "type": "object",
                    "description": "What the invoice is for in another app (a booking, an order)",
                    "required": ["app", "id"],
                    "additionalProperties": False,
                    "properties": {
                        "app": {"type": "string", "minLength": 1, "maxLength": 40},
                        "id": {"type": "string", "minLength": 1, "maxLength": 100},
                        "name": {"type": "string", "maxLength": 200},
                    },
                },
            },
        },
        "returns": ["invoice_id", "number", "status", "total", "balance", "contact_id", "url", "books"],
        "roles": WRITERS,
    },
    {
        "id": "invoice.send",
        "name": "Email an invoice",
        "input": {
            "type": "object",
            "required": ["invoice_id"],
            "additionalProperties": False,
            "properties": {
                "books": _BOOKS,
                "invoice_id": {"type": "string", "minLength": 1, "maxLength": 40},
                "to": {"type": "string", "format": "email", "maxLength": 320},
                "subject": {"type": "string", "maxLength": 300},
                "message": {"type": "string", "maxLength": 5000},
            },
        },
        "returns": ["invoice_id", "number", "to", "sent_at"],
        "roles": WRITERS,
    },
    {
        "id": "payment.record",
        "name": "Record a payment",
        "input": {
            "type": "object",
            "required": ["invoice_id"],
            "additionalProperties": False,
            "properties": {
                "books": _BOOKS,
                "invoice_id": {"type": "string", "minLength": 1, "maxLength": 40},
                "amount": _MONEY,
                "date": _DATE,
                "bank_account": {"type": "string", "maxLength": 40},
                "reference": {"type": "string", "maxLength": 100},
            },
        },
        "returns": ["payment_id", "invoice_id", "number", "status", "balance", "paid"],
        "roles": WRITERS,
    },
    # StudioHub's "Bring in existing contacts" (F10): every set of books' contacts, merged by email.
    {
        "id": "people.list",
        "name": "List people",
        "input": _PAGE,
        "returns": ["people", "next"],
        "roles": WRITERS,
    },
    {
        "id": "people.link",
        "name": "Keep people's Contact ids",
        "input": _LINKS,
        "returns": ["linked"],
        "roles": WRITERS,
    },
]

PAID_EXAMPLE: dict[str, Any] = {
    "invoice_id": "doc_01JEXAMPLE0000000000000000",
    "number": "INV-0042",
    "customer": {"id": "con_01JEXAMPLE0000000000000000", "name": "Sam Lee", "email": "sam@example.com"},
    "contact": {"id": "con_01JEXAMPLE0000000000000000", "name": "Sam Lee", "email": "sam@example.com"},
    "email": "sam@example.com",
    "total": "120.00",
    "amount": 120.0,
    "currency": "AUD",
    "date": "2026-12-01",
    "paid_on": "2026-12-06",
    "reference": "Order 1001",
    "payment_id": "pay_01JEXAMPLE0000000000000000",
    "books": "ent_01JEXAMPLE0000000000000000",
    "source": {"app": "bookings", "id": "bkg_01JEXAMPLE0000000000000000", "name": "Massage, 60 minutes"},
}


@dataclass(frozen=True)
class Where:
    """The books an action works in."""

    entity_id: str
    attachments_dir: Any
    base_path: str


def actor(entity_id: str) -> Principal:
    name = AUTOMATION.get() or "an automation"
    return Principal(
        id="automation",
        name=f"By automation: {name}"[:200],
        scopes=ALL_SCOPES,
        kind="key",
        entity_id=entity_id,
    )


def _text(given: dict[str, Any], name: str, limit: int = 200) -> str:
    value = given.get(name)
    return str(value).strip()[:limit] if value is not None else ""


def _today() -> str:
    return Date.today().isoformat()


def _contact(conn: sqlite3.Connection, who: Principal, given: dict[str, Any]) -> str:
    contact_id = _text(given, "contact_id", 40)
    if contact_id:
        if conn.execute("SELECT 1 FROM contacts WHERE id = ?", (contact_id,)).fetchone() is None:
            raise missing("contact", contact_id)
        return contact_id
    raw = given.get("customer")
    customer: dict[str, Any] = raw if isinstance(raw, dict) else {}
    name = _text(customer, "name")
    email = _text(customer, "email", 320).lower()
    if not name:
        raise ProblemError(422, "bad-input", "Say who the invoice is for: customer.name, or contact_id")
    if email:
        found = conn.execute(
            "SELECT id FROM contacts WHERE lower(email) = ? AND archived_at IS NULL"
            " ORDER BY created_at LIMIT 1",
            (email,),
        ).fetchone()
        if found:
            return str(found["id"])
    contact_id = new_id("contact")
    moment = now()
    conn.execute(
        "INSERT INTO contacts (id, name, kind, email, phone, created_at, updated_at)"
        " VALUES (?, ?, 'customer', ?, ?, ?, ?)",
        (contact_id, name, email, _text(customer, "phone", 50), moment, moment),
    )
    row = conn.execute("SELECT id, name, email FROM contacts WHERE id = ?", (contact_id,)).fetchone()
    audit.record(conn, who, "contact.create", "contact", contact_id, after=dict(row))
    return contact_id


def _default_account(conn: sqlite3.Connection, where: str) -> str:
    row = conn.execute(
        f"SELECT id FROM accounts WHERE {where} AND archived_at IS NULL ORDER BY code LIMIT 1"
    ).fetchone()
    if row is None:
        raise ProblemError(422, "no-account", "These books have no account for that yet")
    return str(row["id"])


def _lines(conn: sqlite3.Connection, given: dict[str, Any]) -> list[documents.LineIn]:
    out = []
    income: str | None = None
    for number, line in enumerate(given.get("lines") or [], start=1):
        if not isinstance(line, dict):
            raise ProblemError(422, "bad-line", f"Line {number} isn't right")
        try:
            price = money.parse(str(line.get("unit_price", "")))
            quantity = str(line.get("quantity", "1"))
            documents.parse_quantity(quantity)
        except ValueError as exc:
            raise ProblemError(422, "bad-line", f"Line {number} isn't right", str(exc)) from None
        if price < 0:
            raise ProblemError(422, "bad-line", f"Line {number} isn't right", "Prices can't be negative.")
        account = _text(line, "account", 40) or None
        item = _text(line, "item", 40) or None
        if account is None and item is None:
            income = income or _default_account(conn, "type = 'income'")
            account = income
        out.append(
            documents.LineIn(
                description=_text(line, "description", 1000),
                quantity=quantity,
                unit_price=price,
                account=account,
                item=item,
                tax_code=line.get("tax_code") if "tax_code" in line else None,
            )
        )
    if not out:
        raise ProblemError(422, "bad-input", "An invoice needs at least one line")
    return out


def _load_invoice(conn: sqlite3.Connection, invoice_id: str) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM documents WHERE id = ? AND kind = 'invoice'", (invoice_id,)
    ).fetchone()
    if row is None:
        raise missing("invoice", invoice_id)
    return row


def _out(conn: sqlite3.Connection, where: Where, invoice_id: str) -> dict[str, Any]:
    data = documents.public(conn, _load_invoice(conn, invoice_id), _today())
    return {
        "invoice_id": invoice_id,
        "number": data["number"],
        "status": data["status"],
        "total": data["total"],
        "balance": data.get("balance"),
        "contact_id": data["contact"]["id"],
        "url": f"{where.base_path}/invoices/{invoice_id}?books={where.entity_id}",
        "books": where.entity_id,
    }


def _pay(
    conn: sqlite3.Connection, who: Principal, row: sqlite3.Row, cents: int, given: dict[str, Any]
) -> str:
    bank = _text(given, "bank_account", 40) or _default_account(conn, "bank = 1")
    return payments.record(
        conn, who, direction="in", date=_text(given, "date", 10) or _today(), bank_account=bank,
        contact_id=row["contact_id"], reference=_text(given, "reference", 100),
        allocations=[payments.Allocation(row["id"], cents)],
    )  # fmt: skip


def source_of(given: Any) -> dict[str, str] | None:
    """`{app, id, name}`: what an invoice is for in another app, or None."""
    if not isinstance(given, dict):
        return None
    app, id_ = str(given.get("app") or "").strip()[:40], str(given.get("id") or "").strip()[:100]
    if not app or not id_:
        return None
    return {"app": app, "id": id_, "name": str(given.get("name") or "").strip()[:200]}


def stored_source(value: str | None) -> dict[str, str] | None:
    """A document's `source` column, as `invoice.paid` reports it."""
    try:
        return source_of(json.loads(value)) if value else None
    except ValueError:
        return None


def invoice_create(conn: sqlite3.Connection, given: dict[str, Any], where: Where) -> dict[str, Any]:
    who = actor(where.entity_id)
    contact_id = _contact(conn, who, given)
    day = _text(given, "date", 10) or _today()
    terms = conn.execute("SELECT payment_terms_days FROM organisation WHERE id = 1").fetchone()
    due = (
        _text(given, "due_date", 10)
        or (
            Date.fromisoformat(day) + timedelta(days=terms["payment_terms_days"] if terms else 14)
        ).isoformat()
    )
    invoice_id = documents.save_draft(
        conn, who, INVOICE, document_id=None, contact_id=contact_id, date=day, due_date=due, expiry_date=None,
        reference=_text(given, "reference", 100), inclusive=given.get("amounts") == "inclusive",
        notes=_text(given, "notes", 2000), lines=_lines(conn, given),
    )  # fmt: skip
    source = source_of(given.get("source"))
    if given.get("source") is not None and source is None:
        raise ProblemError(422, "bad-input", "source needs the app and the id of what the invoice is for")
    if source:
        conn.execute("UPDATE documents SET source = ? WHERE id = ?", (json.dumps(source), invoice_id))
    if given.get("approve", True) or given.get("paid"):
        documents.approve(conn, who, INVOICE, invoice_id)
    if given.get("paid"):
        row = _load_invoice(conn, invoice_id)
        if documents.balance(conn, row) > 0:
            _pay(conn, who, row, documents.balance(conn, row), {"date": day, **given})
    return _out(conn, where, invoice_id)


def invoice_send(conn: sqlite3.Connection, given: dict[str, Any], where: Where) -> dict[str, Any]:
    from .api.documents import email_document, mark_sent

    who = actor(where.entity_id)
    invoice_id = _text(given, "invoice_id", 40)
    row = _load_invoice(conn, invoice_id)
    data = documents.public(conn, row, _today())
    to, message_id = email_document(
        conn, who, INVOICE, data, to=_text(given, "to", 320) or None,
        subject=_text(given, "subject", 300) or None, message=_text(given, "message", 5000) or None,
        files_dir=where.attachments_dir,
    )  # fmt: skip
    mark_sent(conn, who, INVOICE, invoice_id, to, message_id)
    return {"invoice_id": invoice_id, "number": data["number"], "to": to, "sent_at": now()}


def payment_record(conn: sqlite3.Connection, given: dict[str, Any], where: Where) -> dict[str, Any]:
    who = actor(where.entity_id)
    row = _load_invoice(conn, _text(given, "invoice_id", 40))
    if row["status"] != "approved":
        raise ProblemError(422, "not-approved", "Only an approved invoice can be paid")
    owing = documents.balance(conn, row)
    try:
        cents = money.parse(str(given["amount"])) if given.get("amount") not in (None, "") else owing
    except ValueError as exc:
        raise ProblemError(422, "bad-amount", "That amount isn't a number", str(exc)) from None
    if cents <= 0:
        raise ProblemError(422, "nothing-owing", "Nothing is owing on this invoice")
    payment_id = _pay(conn, who, row, cents, given)
    out = _out(conn, where, row["id"])
    left = documents.balance(conn, _load_invoice(conn, row["id"]))
    return {
        "payment_id": payment_id,
        "invoice_id": row["id"],
        "number": out["number"],
        "status": out["status"],
        "balance": out["balance"],
        "paid": left <= 0,
    }


ACTIONS: dict[str, Callable[[sqlite3.Connection, dict[str, Any], Where], dict[str, Any]]] = {
    "invoice.create": invoice_create,
    "invoice.send": invoice_send,
    "payment.record": payment_record,
}
