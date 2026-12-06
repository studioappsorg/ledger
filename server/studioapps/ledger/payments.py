"""Payments against invoices and bills, and refunds of credits.

Money in from a customer:   debit bank, credit receivable.
Money out to a supplier:    debit payable, credit bank.
A payment is allocated in full to one or more documents for the same contact, so the
receivable and payable accounts always equal what's owing on open documents.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import audit, documents, ledger, money
from .auth import Principal
from .db import now
from .errors import ProblemError, not_found
from .ids import new_id


@dataclass(frozen=True, slots=True)
class Allocation:
    document_id: str
    amount: int


# Which documents a payment in or out can pay off.
_ALLOWED = {"in": ("invoice", "supplier_credit"), "out": ("bill", "credit_note")}


def record(
    conn: sqlite3.Connection,
    actor: Principal,
    *,
    direction: str,
    date: str,
    bank_account: str,
    contact_id: str,
    reference: str,
    allocations: list[Allocation],
) -> str:
    bank = ledger.find_account(conn, bank_account)
    if not bank["bank"] or bank["archived_at"] is not None:
        raise ProblemError(
            422, "not-a-bank-account", "Not a bank account", f"{bank['code']} isn't a bank account."
        )
    if conn.execute("SELECT 1 FROM contacts WHERE id = ?", (contact_id,)).fetchone() is None:
        raise ProblemError(422, "unknown-contact", "Unknown contact", None)
    if not allocations:
        raise ProblemError(
            422, "no-allocations", "Say what it pays", "Allocate the payment to at least one document."
        )

    sides = set()
    for allocation in allocations:
        row = conn.execute("SELECT * FROM documents WHERE id = ?", (allocation.document_id,)).fetchone()
        if row is None:
            raise not_found("Document", allocation.document_id)
        kind = documents.KINDS[row["kind"]]
        if row["kind"] not in _ALLOWED[direction]:
            raise ProblemError(
                422,
                "wrong-direction",
                "That doesn't match",
                f"A payment {direction} can't pay a {kind.label.lower()}.",
            )
        if row["contact_id"] != contact_id:
            raise ProblemError(
                422, "wrong-contact", "Different contact", "Every document must be for the same contact."
            )
        owing = documents.balance(conn, row) if kind.sign > 0 else documents.unused_credit(conn, row)
        if allocation.amount <= 0 or allocation.amount > owing:
            raise ProblemError(
                422,
                "over-allocated",
                "More than is owing",
                f"{kind.label} {documents.number_of(row)} has {money.format(owing)} owing.",
            )
        sides.add(kind.side)
    if len(sides) != 1:
        raise ProblemError(422, "mixed", "Pay sales and purchases separately", None)
    control = documents.role_account(conn, "receivable" if sides.pop() == "sale" else "payable")
    total = sum(a.amount for a in allocations)
    contact = conn.execute("SELECT name FROM contacts WHERE id = ?", (contact_id,)).fetchone()
    memo = f"Payment {'from' if direction == 'in' else 'to'} {contact['name']}"
    money_in = direction == "in"
    payment_id = new_id("payment")
    entry_id = ledger.post(
        conn,
        actor,
        date=date,
        lines=[
            ledger.Line(bank["id"], total if money_in else 0, 0 if money_in else total, reference or memo),
            ledger.Line(control["id"], 0 if money_in else total, total if money_in else 0, memo),
        ],
        memo=memo,
        source_type="payment",
        source_id=payment_id,
    )
    conn.execute(
        "INSERT INTO payments (id, direction, date, bank_account_id, contact_id, amount, reference, entry_id,"
        " created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (payment_id, direction, date, bank["id"], contact_id, total, reference, entry_id, actor.id, now()),
    )
    conn.executemany(
        "INSERT INTO allocations (document_id, payment_id, amount, date, created_at) VALUES (?, ?, ?, ?, ?)",
        [(a.document_id, payment_id, a.amount, date, now()) for a in allocations],
    )
    audit.record(
        conn, actor, "payment.create", "payment", payment_id, after=public(conn, load(conn, payment_id))
    )
    if money_in:
        _report_paid(conn, payment_id, [a.document_id for a in allocations])
    return payment_id


def _report_paid(conn: sqlite3.Connection, payment_id: str, document_ids: list[str]) -> None:
    """Invoices this payment paid off, for StudioHub's activity feed (behind the hub only)."""
    from . import hubevents

    database = Path(conn.execute("PRAGMA database_list").fetchone()[2])
    for document_id in document_ids:
        row = conn.execute(
            "SELECT d.*, c.name AS contact_name, c.email AS contact_email FROM documents d"
            " JOIN contacts c ON c.id = d.contact_id WHERE d.id = ? AND d.kind = 'invoice'",
            (document_id,),
        ).fetchone()
        if row is None or documents.balance(conn, row) > 0:
            continue
        org = conn.execute("SELECT currency FROM organisation WHERE id = 1").fetchone()
        paid_on = conn.execute("SELECT date FROM payments WHERE id = ?", (payment_id,)).fetchone()
        who = {"id": row["contact_id"], "name": row["contact_name"], "email": row["contact_email"] or ""}
        hubevents.emit(
            "invoice.paid",
            f"{payment_id}:{document_id}",
            {
                # For automations (contract 2): {{event.email}}, {{event.customer.name}}, {{event.amount}}…
                "invoice_id": document_id,
                "number": documents.number_of(row),
                "customer": who,
                "contact": who,
                "email": who["email"],
                "total": money.format(row["total"]),
                "amount": row["total"] / 100,
                "currency": org["currency"] if org else None,
                "date": row["date"],
                "paid_on": paid_on["date"] if paid_on else None,
                "reference": row["reference"],
                "payment_id": payment_id,
                "books": database.parent.name if database.parent.name.startswith("ent_") else None,
                # What was sold, when another app made the invoice: "booking paid" is source.app
                # "timekeeper" (Ledger keeps every payment).
                "source": json.loads(row["source"] or "{}"),
            },
            link=f"/invoices/{document_id}",
            saved=(database, "SELECT 1 FROM payments WHERE id = ? AND voided_at IS NULL", (payment_id,)),
        )


def void(conn: sqlite3.Connection, actor: Principal, payment_id: str, date: str) -> None:
    row = load(conn, payment_id)
    if row["voided_at"] is not None:
        raise ProblemError(409, "already-void", "Already void", None)
    before = public(conn, row)
    reversal = ledger.reverse(conn, actor, row["entry_id"], date=date, memo="Void payment")
    conn.execute(
        "UPDATE payments SET voided_at = ?, void_entry_id = ? WHERE id = ?", (now(), reversal, payment_id)
    )
    audit.record(
        conn, actor, "payment.void", "payment", payment_id, before, public(conn, load(conn, payment_id))
    )


def load(conn: sqlite3.Connection, payment_id: str) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute("SELECT * FROM payments WHERE id = ?", (payment_id,)).fetchone()
    if row is None:
        raise not_found("Payment", payment_id)
    return row


def public(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    bank = conn.execute(
        "SELECT id, code, name FROM accounts WHERE id = ?", (row["bank_account_id"],)
    ).fetchone()
    contact = conn.execute("SELECT id, name FROM contacts WHERE id = ?", (row["contact_id"],)).fetchone()
    allocated = conn.execute(
        "SELECT a.amount, d.id, d.kind, d.number, d.opening, d.reference FROM allocations a"
        " JOIN documents d ON d.id = a.document_id"
        " WHERE a.payment_id = ? ORDER BY a.id",
        (row["id"],),
    ).fetchall()
    return {
        "id": row["id"],
        "direction": row["direction"],
        "date": row["date"],
        "bank_account": {"id": bank["id"], "code": bank["code"], "name": bank["name"]},
        "contact": {"id": contact["id"], "name": contact["name"]},
        "amount": money.format(row["amount"]),
        "reference": row["reference"],
        "allocations": [
            {
                "document": {
                    "id": a["id"],
                    "kind": a["kind"],
                    "number": documents.number_of(a),
                },
                "amount": money.format(a["amount"]),
            }
            for a in allocated
        ],
        "entry_id": row["entry_id"],
        "voided": row["voided_at"] is not None,
        "created_at": row["created_at"],
    }


def for_document(conn: sqlite3.Connection, document_id: str) -> list[dict[str, Any]]:
    """Payments and credits applied to a document, oldest first."""
    rows = conn.execute(
        "SELECT a.*, p.voided_at AS payment_void, c.status AS credit_status, c.kind AS credit_kind,"
        " c.number AS credit_number FROM allocations a"
        " LEFT JOIN payments p ON p.id = a.payment_id LEFT JOIN documents c ON c.id = a.credit_id"
        " WHERE a.document_id = ? ORDER BY a.id",
        (document_id,),
    ).fetchall()
    out = []
    for row in rows:
        if row["payment_id"]:
            out.append(
                {
                    "type": "payment",
                    "id": row["payment_id"],
                    "date": row["date"],
                    "amount": money.format(row["amount"]),
                    "void": row["payment_void"] is not None,
                }
            )
        else:
            kind = documents.KINDS[row["credit_kind"]]
            out.append(
                {
                    "type": kind.name,
                    "id": row["credit_id"],
                    "number": documents.display_number(kind, row["credit_number"]),
                    "date": row["date"],
                    "amount": money.format(row["amount"]),
                    "void": row["credit_status"] == "void",
                }
            )
    return out
