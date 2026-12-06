"""Documents with lines: quotes, invoices and credit notes (and bills from 0.6).

A document is a draft until it's approved. Approving gives it its number and posts it
through the tax engine and the posting engine in one transaction; from then on it can't
be edited, only paid, credited or voided. Quotes never post.

How each kind posts:

    invoice          debit receivable (total)   credit each line (+ tax lines)
    credit_note      the reverse of an invoice
    bill             debit each line (+ claimable tax)   credit payable (total)
    supplier_credit  the reverse of a bill
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from . import audit, ledger, money, tax
from .auth import Principal
from .db import now
from .errors import ProblemError, not_found
from .ids import new_id


@dataclass(frozen=True, slots=True)
class Kind:
    name: str
    label: str
    prefix: str
    side: str  # "sale" or "purchase"
    sign: int  # +1 raises what's owed, -1 reduces it (credits)
    posts: bool

    @property
    def lines_credit(self) -> bool:
        """Whether the document's lines are posted as credits."""
        return (self.side == "sale") == (self.sign > 0)

    @property
    def control_role(self) -> str:
        return "receivable" if self.side == "sale" else "payable"


KINDS = {
    "quote": Kind("quote", "Quote", "Q", "sale", 1, False),
    "invoice": Kind("invoice", "Invoice", "INV", "sale", 1, True),
    "credit_note": Kind("credit_note", "Credit note", "CN", "sale", -1, True),
    "bill": Kind("bill", "Bill", "BILL", "purchase", 1, True),
    "supplier_credit": Kind("supplier_credit", "Supplier credit", "SC", "purchase", -1, True),
}

_Q4 = Decimal("0.0001")


@dataclass(frozen=True, slots=True)
class LineIn:
    description: str
    quantity: str
    unit_price: int  # cents
    account: str | None = None
    item: str | None = None
    tax_code: str | None = None


def parse_quantity(value: str) -> Decimal:
    try:
        quantity = Decimal(value.strip())
    except InvalidOperation:
        raise ValueError(f"{value!r} is not a quantity") from None
    if not quantity.is_finite() or quantity <= 0 or quantity != quantity.quantize(_Q4):
        raise ValueError("Use a quantity greater than zero, with up to 4 decimal places")
    return quantity


def display_number(kind: Kind, number: int | None) -> str | None:
    return f"{kind.prefix}-{number:04d}" if number is not None else None


def role_account(conn: sqlite3.Connection, role: str) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute("SELECT * FROM accounts WHERE role = ?", (role,)).fetchone()
    if row is None:
        raise ProblemError(
            422,
            "no-control-account",
            f"No {role} account",
            f"Mark an account as the {role} account in the chart of accounts (a country pack does this).",
        )
    return row


# ---------------------------------------------------------------------------
# Building and saving drafts


def _priced_lines(
    conn: sqlite3.Connection, kind: Kind, date: str, lines: list[LineIn], inclusive: bool
) -> list[dict[str, Any]]:
    """Resolve items, accounts and tax codes, and work out each line's net and tax."""
    is_registered = tax.registered(conn)
    out = []
    for number, line in enumerate(lines, start=1):
        item = None
        if line.item:
            item = conn.execute(
                "SELECT * FROM items WHERE id = ? OR code = ?", (line.item, line.item)
            ).fetchone()
            if item is None:
                raise ProblemError(
                    422, "unknown-item", "Unknown item", f"Line {number}: no item {line.item}."
                )
        sale = kind.side == "sale"
        account_ref = line.account or (
            (item["sale_account_id"] if sale else item["purchase_account_id"]) if item else None
        )
        if not account_ref:
            raise ProblemError(422, "no-account", "Choose an account", f"Line {number} needs an account.")
        account = ledger.find_account(conn, account_ref)
        code = line.tax_code
        if code is None:
            fallback = (item["sale_tax_code"] if sale else item["purchase_tax_code"]) if item else None
            code = fallback or account["tax_code"]
            if code and not is_registered and json.loads(tax.tax_code(conn, code)["components"]):
                code = None  # a default that would charge tax, for an organisation that doesn't
        elif code == "":
            code = None
        quantity = parse_quantity(line.quantity)
        amount = int((quantity * line.unit_price).quantize(Decimal(1), rounding=ROUND_HALF_UP))
        parts = tax.components(conn, code, date) if code else []
        if parts and not is_registered:
            raise ProblemError(
                422,
                "not-registered",
                "Not registered for tax",
                f"Line {number}: tax code {code} charges tax, but the organisation isn't registered.",
            )
        result = tax.calculate_with(parts, amount, inclusive=inclusive)
        purchase = kind.side == "purchase"
        # A purchase's non-claimable tax (US sales tax) is part of the cost, not separate tax.
        kept = sum(t.amount for t in result.taxes if not (purchase and not t.component.claimable))
        out.append(
            {
                "item_id": item["id"] if item else None,
                "description": line.description or (item["name"] if item else ""),
                "quantity": str(quantity.normalize())
                if quantity != quantity.to_integral()
                else str(int(quantity)),
                "unit_price": line.unit_price,
                "account_id": account["id"],
                "tax_code": code,
                "amount": amount,
                "net": result.total - kept,
                "tax": kept,
            }
        )
    return out


def save_draft(
    conn: sqlite3.Connection,
    actor: Principal,
    kind: Kind,
    *,
    document_id: str | None,
    contact_id: str,
    date: str,
    due_date: str | None,
    expiry_date: str | None,
    reference: str,
    inclusive: bool,
    notes: str,
    lines: list[LineIn],
    related_id: str | None = None,
) -> str:
    """Create a draft, or replace an existing draft's contents. Returns its id."""
    contact = conn.execute("SELECT * FROM contacts WHERE id = ?", (contact_id,)).fetchone()
    if contact is None:
        raise ProblemError(422, "unknown-contact", "Unknown contact", f"No contact with id {contact_id}.")
    if not lines:
        raise ProblemError(422, "no-lines", "Add at least one line", None)
    priced = _priced_lines(conn, kind, date, lines, inclusive)
    subtotal = sum(line["net"] for line in priced)
    tax_total = sum(line["tax"] for line in priced)
    moment = now()

    if document_id is None:
        document_id = new_id("document")
        number = None
        status = "draft"
        if kind.name == "quote":  # quotes are numbered straight away: they're sent as drafts
            number = next_number(conn, kind)
        conn.execute(
            "INSERT INTO documents (id, kind, number, status, contact_id, date, due_date, expiry_date,"
            " reference,"
            " amounts, subtotal, tax, total, notes, related_id, created_by, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                document_id,
                kind.name,
                number,
                status,
                contact_id,
                date,
                due_date,
                expiry_date,
                reference,
                "inclusive" if inclusive else "exclusive",
                subtotal,
                tax_total,
                subtotal + tax_total,
                notes,
                related_id,
                actor.id,
                moment,
                moment,
            ),
        )
        action = "create"
        before = None
    else:
        row = load(conn, kind, document_id)
        if not editable(kind, row):
            raise ProblemError(
                409,
                "not-a-draft",
                "Can't be changed",
                f"This {kind.label.lower()} has been approved or closed.",
            )
        before = public(conn, row)
        conn.execute(
            "UPDATE documents SET contact_id = ?, date = ?, due_date = ?, expiry_date = ?, reference = ?,"
            " amounts = ?, subtotal = ?, tax = ?, total = ?, notes = ?, updated_at = ? WHERE id = ?",
            (
                contact_id,
                date,
                due_date,
                expiry_date,
                reference,
                "inclusive" if inclusive else "exclusive",
                subtotal,
                tax_total,
                subtotal + tax_total,
                notes,
                moment,
                document_id,
            ),
        )
        conn.execute("DELETE FROM document_lines WHERE document_id = ?", (document_id,))
        action = "update"
    conn.executemany(
        "INSERT INTO document_lines (document_id, line_no, item_id, description, quantity, unit_price,"
        " account_id, tax_code, amount, net, tax) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                document_id,
                n,
                line["item_id"],
                line["description"],
                line["quantity"],
                line["unit_price"],
                line["account_id"],
                line["tax_code"],
                line["amount"],
                line["net"],
                line["tax"],
            )
            for n, line in enumerate(priced, start=1)
        ],
    )
    audit.record(
        conn,
        actor,
        f"{kind.name}.{action}",
        kind.name,
        document_id,
        before,
        public(conn, load(conn, kind, document_id)),
    )
    return document_id


def editable(kind: Kind, row: sqlite3.Row) -> bool:
    status: str = row["status"]
    if kind.name == "quote":
        return status in ("draft", "sent")
    return status == "draft"


def next_number(conn: sqlite3.Connection, kind: Kind) -> int:
    value: int = conn.execute(
        "SELECT COALESCE(MAX(number), 0) + 1 FROM documents WHERE kind = ?", (kind.name,)
    ).fetchone()[0]
    return value


# ---------------------------------------------------------------------------
# Approving, voiding, crediting


def approve(conn: sqlite3.Connection, actor: Principal, kind: Kind, document_id: str) -> None:
    """Give the document its number and post it. Must run inside a write transaction."""
    if not kind.posts:
        raise ProblemError(
            409, "not-postable", "Nothing to approve", "Quotes are sent, accepted or declined."
        )
    row = load(conn, kind, document_id)
    if row["status"] != "draft":
        raise ProblemError(
            409, "not-a-draft", "Already approved", f"This {kind.label.lower()} is already approved."
        )
    before = public(conn, row)
    inclusive = row["amounts"] == "inclusive"
    lines = conn.execute(
        "SELECT * FROM document_lines WHERE document_id = ? ORDER BY line_no", (document_id,)
    ).fetchall()
    if not lines:
        raise ProblemError(422, "no-lines", "Add at least one line", None)
    credit = kind.lines_credit
    taxed = [
        tax.TaxedLine(
            line["account_id"],
            debit=0 if credit else line["amount"],
            credit=line["amount"] if credit else 0,
            description=line["description"],
            tax_code=line["tax_code"],
        )
        for line in lines
    ]
    journal = tax.expand(conn, date=row["date"], lines=taxed, inclusive=inclusive)
    total = sum(line.credit if credit else line.debit for line in journal)
    if total != row["total"]:
        # Rates can change between saving a draft and approving it. Re-save the totals so the
        # document always matches what was posted.
        conn.execute("UPDATE documents SET total = ? WHERE id = ?", (total, document_id))
    control = role_account(conn, kind.control_role)
    number = next_number(conn, kind)
    contact = conn.execute("SELECT name FROM contacts WHERE id = ?", (row["contact_id"],)).fetchone()
    label = f"{kind.label} {display_number(kind, number)}"
    journal.append(
        ledger.Line(
            control["id"], total if credit else 0, 0 if credit else total, f"{label} · {contact['name']}"
        )
    )
    entry_id = ledger.post(
        conn, actor, date=row["date"], lines=journal, memo=label, source_type=kind.name, source_id=document_id
    )
    conn.execute(
        "UPDATE documents SET status = 'approved', number = ?, entry_id = ?, approved_at = ?, updated_at = ?"
        " WHERE id = ?",
        (number, entry_id, now(), now(), document_id),
    )
    if kind.sign < 0 and row["related_id"]:
        apply_credit(conn, kind, document_id, row["related_id"], row["date"])
    audit.record(
        conn,
        actor,
        f"{kind.name}.approve",
        kind.name,
        document_id,
        before,
        public(conn, load(conn, kind, document_id)),
    )


def void(conn: sqlite3.Connection, actor: Principal, kind: Kind, document_id: str, date: str) -> None:
    row = load(conn, kind, document_id)
    if _opening(row):
        raise ProblemError(
            409,
            "opening",
            "Brought in with the opening balances",
            "To change it, undo the opening balances (Settings → Opening balances) while nothing has been"
            " paid against them, or correct it with a credit note or journal entry.",
        )
    before = public(conn, row)
    if row["status"] == "void":
        raise ProblemError(409, "already-void", "Already void", None)
    if row["status"] == "draft" or not kind.posts:
        conn.execute(
            "UPDATE documents SET status = 'void', voided_at = ?, updated_at = ? WHERE id = ?",
            (now(), now(), document_id),
        )
    else:
        if paid(conn, document_id) or credited(conn, document_id) or credits_given(conn, document_id):
            raise ProblemError(
                409,
                "has-payments",
                "Remove the payments first",
                "Void the payments and credits applied to it, then void it.",
            )
        reversal = ledger.reverse(conn, actor, row["entry_id"], date=date, memo=f"Void {kind.label.lower()}")
        conn.execute(
            "UPDATE documents SET status = 'void', voided_at = ?, void_entry_id = ?, updated_at = ?"
            " WHERE id = ?",
            (now(), reversal, now(), document_id),
        )
    audit.record(
        conn,
        actor,
        f"{kind.name}.void",
        kind.name,
        document_id,
        before,
        public(conn, load(conn, kind, document_id)),
    )


def apply_credit(conn: sqlite3.Connection, kind: Kind, credit_id: str, target_id: str, date: str) -> None:
    """Use a credit note against an invoice (or a supplier credit against a bill), up to
    what's still owing on both."""
    target = conn.execute("SELECT * FROM documents WHERE id = ?", (target_id,)).fetchone()
    credit = conn.execute("SELECT * FROM documents WHERE id = ?", (credit_id,)).fetchone()
    if target is None or target["status"] != "approved" or target["contact_id"] != credit["contact_id"]:
        raise ProblemError(
            422,
            "bad-credit-target",
            "Can't apply the credit there",
            "It must be an approved document for the same contact.",
        )
    if KINDS[target["kind"]].side != kind.side or KINDS[target["kind"]].sign < 0:
        raise ProblemError(422, "bad-credit-target", "Can't apply the credit there", None)
    amount = min(balance(conn, target), unused_credit(conn, credit))
    if amount <= 0:
        return
    conn.execute(
        "INSERT INTO allocations (document_id, credit_id, amount, date, created_at) VALUES (?, ?, ?, ?, ?)",
        (target_id, credit_id, amount, date, now()),
    )


def paid(conn: sqlite3.Connection, document_id: str) -> int:
    value: int = conn.execute(
        "SELECT COALESCE(SUM(a.amount), 0) FROM allocations a JOIN payments p ON p.id = a.payment_id"
        " WHERE a.document_id = ? AND p.voided_at IS NULL",
        (document_id,),
    ).fetchone()[0]
    return value


def credited(conn: sqlite3.Connection, document_id: str) -> int:
    value: int = conn.execute(
        "SELECT COALESCE(SUM(a.amount), 0) FROM allocations a JOIN documents c ON c.id = a.credit_id"
        " WHERE a.document_id = ? AND c.status != 'void'",
        (document_id,),
    ).fetchone()[0]
    return value


def credits_given(conn: sqlite3.Connection, credit_id: str) -> int:
    """For a credit: how much of it has been used, against documents or refunded."""
    value: int = conn.execute(
        "SELECT COALESCE(SUM(amount), 0) FROM allocations WHERE credit_id = ?", (credit_id,)
    ).fetchone()[0]
    refunds: int = conn.execute(
        "SELECT COALESCE(SUM(a.amount), 0) FROM allocations a JOIN payments p ON p.id = a.payment_id"
        " WHERE a.document_id = ? AND p.voided_at IS NULL",
        (credit_id,),
    ).fetchone()[0]
    return value + refunds


def balance(conn: sqlite3.Connection, row: sqlite3.Row) -> int:
    """What's still owing on an approved invoice or bill."""
    if row["status"] != "approved":
        return 0
    return int(row["total"]) - paid(conn, row["id"]) - credited(conn, row["id"])


def unused_credit(conn: sqlite3.Connection, row: sqlite3.Row) -> int:
    if row["status"] != "approved":
        return 0
    return int(row["total"]) - credits_given(conn, row["id"])


# ---------------------------------------------------------------------------
# Reading


def load(conn: sqlite3.Connection, kind: Kind, document_id: str) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM documents WHERE id = ? AND kind = ?", (document_id, kind.name)
    ).fetchone()
    if row is None:
        raise not_found(kind.label, document_id)
    return row


def state(conn: sqlite3.Connection, kind: Kind, row: sqlite3.Row, today: str | None = None) -> str:
    """The status people see: draft, sent, accepted, declined, invoiced, expired (quotes);
    draft, awaiting payment, overdue, paid, void (invoices and bills); draft, open, used, void (credits)."""
    status: str = row["status"]
    if kind.name == "quote":
        if status in ("draft", "sent") and today and row["expiry_date"] and row["expiry_date"] < today:
            return "expired"
        return status
    if status != "approved":
        return status
    if kind.sign < 0:
        return "open" if unused_credit(conn, row) > 0 else "used"
    owing = balance(conn, row)
    if owing <= 0:
        return "paid"
    if today and row["due_date"] and row["due_date"] < today:
        return "overdue"
    return "awaiting payment"


def number_of(row: sqlite3.Row) -> str | None:
    """A document's number as shown: INV-0042, or for one brought in with the opening balances
    its number in the old system."""
    if _opening(row):
        return str(row["reference"] or "Opening")
    return display_number(KINDS[row["kind"]], row["number"])


def _opening(row: sqlite3.Row) -> bool:
    """Brought in with the opening balances (see opening.py)."""
    return "opening" in row.keys() and bool(row["opening"])  # noqa: SIM118 - sqlite3.Row


def public(conn: sqlite3.Connection, row: sqlite3.Row, today: str | None = None) -> dict[str, Any]:
    kind = KINDS[row["kind"]]
    contact = conn.execute(
        "SELECT id, name, email FROM contacts WHERE id = ?", (row["contact_id"],)
    ).fetchone()
    lines = conn.execute(
        "SELECT l.*, a.code, a.name FROM document_lines l JOIN accounts a ON a.id = l.account_id"
        " WHERE l.document_id = ? ORDER BY l.line_no",
        (row["id"],),
    ).fetchall()
    data: dict[str, Any] = {
        "id": row["id"],
        "kind": kind.name,
        "number": number_of(row),
        "opening": _opening(row),
        "status": state(conn, kind, row, today),
        "contact": {"id": contact["id"], "name": contact["name"], "email": contact["email"]},
        "date": row["date"],
        "reference": row["reference"],
        "amounts": row["amounts"],
        "subtotal": money.format(row["subtotal"]),
        "tax": money.format(row["tax"]),
        "total": money.format(row["total"]),
        "notes": row["notes"],
        "related_id": row["related_id"],
        "source": json.loads(row["source"] or "{}"),
        "entry_id": row["entry_id"],
        "approved_at": row["approved_at"],
        "sent_at": row["sent_at"],
        "voided_at": row["voided_at"],
        "lines": [
            {
                "line_no": line["line_no"],
                "item_id": line["item_id"],
                "description": line["description"],
                "quantity": line["quantity"],
                "unit_price": money.format(line["unit_price"]),
                "account": {"id": line["account_id"], "code": line["code"], "name": line["name"]},
                "tax_code": line["tax_code"],
                "amount": money.format(line["amount"]),
                "net": money.format(line["net"]),
                "tax": money.format(line["tax"]),
            }
            for line in lines
        ],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    if kind.name == "quote":
        data["expiry_date"] = row["expiry_date"]
    elif kind.sign > 0:
        data["due_date"] = row["due_date"]
        data["paid"] = money.format(paid(conn, row["id"]))
        data["credited"] = money.format(credited(conn, row["id"]))
        data["balance"] = money.format(balance(conn, row))
    else:
        data["used"] = money.format(credits_given(conn, row["id"]))
        data["remaining"] = money.format(unused_credit(conn, row))
    return data
