"""Getting paid: reminders for overdue invoices, and customer statements.

A statement is either *outstanding* (every invoice still unpaid on a date, less unused credit,
with how late it is) or *activity* (an opening balance, then every invoice, credit, payment and
refund in a period, and the closing balance). Both are worked out from the documents and their
allocations, so they agree with the aged receivables.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from datetime import date as Date
from datetime import timedelta
from typing import Any

from fpdf import FPDF

from . import documents, money, packs, pdf, titles
from .errors import ProblemError, not_found

BUCKETS = (
    ("current", "Not yet due"),
    ("1_30", "1-30 days"),
    ("31_60", "31-60 days"),
    ("61_90", "61-90 days"),
    ("90_plus", "Over 90 days"),
)


def _contact(conn: sqlite3.Connection, contact_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM contacts WHERE id = ?", (contact_id,)).fetchone()
    if row is None:
        raise not_found("Contact", contact_id)
    found: sqlite3.Row = row
    return found


def _allocated(conn: sqlite3.Connection, document_id: str, as_at: str) -> int:
    """Paid or credited against a document, up to a date."""
    value = conn.execute(
        "SELECT COALESCE(SUM(a.amount), 0) FROM allocations a"
        " LEFT JOIN payments p ON p.id = a.payment_id LEFT JOIN documents c ON c.id = a.credit_id"
        " WHERE a.document_id = ? AND a.date <= ? AND (p.id IS NULL OR p.voided_at IS NULL)"
        " AND (c.id IS NULL OR c.status != 'void')",
        (document_id, as_at),
    ).fetchone()[0]
    return int(value)


def _credit_used(conn: sqlite3.Connection, credit_id: str, as_at: str) -> int:
    value = conn.execute(
        "SELECT COALESCE(SUM(amount), 0) FROM allocations WHERE credit_id = ? AND date <= ?",
        (credit_id, as_at),
    ).fetchone()[0]
    return int(value) + _allocated(conn, credit_id, as_at)  # used against invoices, plus refunds


def _bucket(due: str | None, as_at: str) -> str:
    late = (Date.fromisoformat(as_at) - Date.fromisoformat(due)).days if due else 0
    if late <= 0:
        return "current"
    if late <= 30:
        return "1_30"
    if late <= 60:
        return "31_60"
    if late <= 90:
        return "61_90"
    return "90_plus"


def _number(row: sqlite3.Row) -> str:
    return documents.number_of(row) or ""


def outstanding(conn: sqlite3.Connection, contact_id: str, as_at: str) -> dict[str, Any]:
    """Everything the customer owed on `as_at`, oldest first, and by how late."""
    contact = _contact(conn, contact_id)
    rows: list[dict[str, Any]] = []
    totals = dict.fromkeys((key for key, _ in BUCKETS), 0)
    for doc in conn.execute(
        "SELECT * FROM documents WHERE contact_id = ? AND kind IN ('invoice', 'credit_note')"
        " AND status = 'approved' AND date <= ? ORDER BY date, number",
        (contact_id, as_at),
    ):
        if doc["kind"] == "invoice":
            owing = int(doc["total"]) - _allocated(conn, doc["id"], as_at)
            if owing <= 0:
                continue
            bucket = _bucket(doc["due_date"], as_at)
        else:
            owing = -(int(doc["total"]) - _credit_used(conn, doc["id"], as_at))
            if owing >= 0:
                continue
            bucket = "current"
        totals[bucket] += owing
        late = (
            (Date.fromisoformat(as_at) - Date.fromisoformat(doc["due_date"])).days if doc["due_date"] else 0
        )
        rows.append(
            {
                "id": doc["id"],
                "kind": doc["kind"],
                "number": _number(doc),
                "date": doc["date"],
                "due_date": doc["due_date"],
                "days_late": max(late, 0) if doc["kind"] == "invoice" else 0,
                "total": money.format(int(doc["total"]) * (1 if doc["kind"] == "invoice" else -1)),
                "owing": money.format(owing),
            }
        )
    return {
        "kind": "outstanding",
        "contact": {
            "id": contact["id"],
            "name": contact["name"],
            "email": contact["email"],
            "address": contact["address"],
        },
        "as_at": as_at,
        "lines": rows,
        "aging": [
            {"key": key, "label": label, "amount": money.format(totals[key])} for key, label in BUCKETS
        ],
        "balance": money.format(sum(totals.values())),
    }


def _movements(conn: sqlite3.Connection, contact_id: str) -> list[dict[str, Any]]:
    """Every sale-side movement for the customer: invoices up, credits and payments down,
    refunds up. Void documents and payments are left out (they cancel themselves)."""
    out: list[dict[str, Any]] = []
    for doc in conn.execute(
        "SELECT * FROM documents WHERE contact_id = ? AND kind IN ('invoice', 'credit_note')"
        " AND status = 'approved'",
        (contact_id,),
    ):
        sign = 1 if doc["kind"] == "invoice" else -1
        label = f"{'Invoice' if sign > 0 else 'Credit note'} {_number(doc)}"
        if doc["opening"]:
            label = f"Invoice {_number(doc)} (brought forward)"
        out.append({"date": doc["date"], "what": label, "amount": sign * int(doc["total"]), "order": 0})
    for pay in conn.execute(
        "SELECT p.id, p.date, p.direction, p.reference, SUM(a.amount) AS amount FROM payments p"
        " JOIN allocations a ON a.payment_id = p.id JOIN documents d ON d.id = a.document_id"
        " WHERE p.contact_id = ? AND p.voided_at IS NULL AND d.kind IN ('invoice', 'credit_note')"
        " GROUP BY p.id",
        (contact_id,),
    ):
        incoming = pay["direction"] == "in"
        what = "Payment received" if incoming else "Refund"
        if pay["reference"]:
            what += f" ({pay['reference']})"
        out.append(
            {
                "date": pay["date"],
                "what": what,
                "amount": -int(pay["amount"]) if incoming else int(pay["amount"]),
                "order": 1,
            }
        )
    out.sort(key=lambda m: (m["date"], m["order"]))
    return out


def activity(conn: sqlite3.Connection, contact_id: str, date_from: str, date_to: str) -> dict[str, Any]:
    _contact(conn, contact_id)  # 404 if there's no such contact
    moves = _movements(conn, contact_id)
    opening = sum(m["amount"] for m in moves if m["date"] < date_from)
    running = opening
    rows = []
    for m in moves:
        if date_from <= m["date"] <= date_to:
            running += m["amount"]
            rows.append(
                {
                    "date": m["date"],
                    "what": m["what"],
                    "charges": money.format(m["amount"]) if m["amount"] > 0 else None,
                    "credits": money.format(-m["amount"]) if m["amount"] < 0 else None,
                    "balance": money.format(running),
                }
            )
    due = outstanding(conn, contact_id, date_to)
    return {
        "kind": "activity",
        "contact": due["contact"],
        "from": date_from,
        "to": date_to,
        "opening_balance": money.format(opening),
        "lines": rows,
        "aging": due["aging"],
        "balance": money.format(running),
    }


def statement(
    conn: sqlite3.Connection,
    contact_id: str,
    kind: str,
    as_at: str | None,
    date_from: str | None,
    date_to: str | None,
) -> dict[str, Any]:
    today = Date.today().isoformat()
    if kind == "activity":
        end = date_to or as_at or today
        start = date_from or (Date.fromisoformat(end).replace(day=1)).isoformat()
        if start > end:
            raise ProblemError(422, "bad-range", "The start is after the end", None)
        return activity(conn, contact_id, start, end)
    return outstanding(conn, contact_id, as_at or date_to or today)


# ---------------------------------------------------------------------------
# The statement as a PDF


def statement_pdf(conn: sqlite3.Connection, data: dict[str, Any]) -> bytes:
    org = conn.execute("SELECT * FROM organisation WHERE id = 1").fetchone()
    doc = FPDF(format="A4")
    doc.set_auto_page_break(True, 18)
    doc.set_margins(18, 18, 18)
    doc.add_page()
    t = pdf._text  # the shared cp1252 clean-up

    doc.set_font("Helvetica", "B", 16)
    doc.cell(0, 8, t(org["name"]), new_x="LMARGIN", new_y="NEXT")
    doc.set_font("Helvetica", "", 9)
    doc.set_text_color(90, 90, 90)
    details = [org["address"].replace("\n", ", ") if org["address"] else "", org["email"], org["phone"]]
    if org["business_number"]:
        label = packs.get(org["pack"]).get("documents", {}).get("number_label", "") if org["pack"] else ""
        details.append(f"{label} {org['business_number']}".strip())
    doc.multi_cell(
        0,
        4.5,
        t("  ·  ".join(d for d in details if d).replace("·", "-")),
        align="L",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    doc.ln(6)

    doc.set_text_color(30, 30, 30)
    doc.set_font("Helvetica", "B", 13)
    heading = titles.for_kind(conn, "statement", "Statement")
    doc.cell(0, 7, heading, new_x="LMARGIN", new_y="NEXT")
    doc.set_font("Helvetica", "", 10)
    when = (
        f"As at {pdf.day(data['as_at'])}"
        if data["kind"] == "outstanding"
        else f"{pdf.day(data['from'])} to {pdf.day(data['to'])}"
    )
    doc.cell(0, 5.5, when, new_x="LMARGIN", new_y="NEXT")
    doc.ln(3)
    doc.set_font("Helvetica", "B", 10)
    doc.cell(0, 5.5, t(data["contact"]["name"]), new_x="LMARGIN", new_y="NEXT")
    doc.set_font("Helvetica", "", 9.5)
    if data["contact"]["address"]:
        doc.multi_cell(90, 4.8, t(data["contact"]["address"]), align="L", new_x="LMARGIN", new_y="NEXT")
    doc.ln(5)

    def header(cols: Sequence[tuple[str, float, str]]) -> None:
        doc.set_font("Helvetica", "B", 8.5)
        doc.set_text_color(110, 110, 110)
        for label, width, align in cols:
            doc.cell(width, 6, label.upper(), border="B", align=align)
        doc.ln()
        doc.set_font("Helvetica", "", 9.5)
        doc.set_text_color(30, 30, 30)

    if data["kind"] == "outstanding":
        cols = [
            ("Date", 26, "L"),
            ("Document", 44, "L"),
            ("Due", 26, "L"),
            ("Days late", 22, "R"),
            ("Amount", 28, "R"),
            ("Owing", 28, "R"),
        ]
        header(cols)
        for row in data["lines"]:
            values = [
                pdf.day(row["date"]),
                row["number"] if row["kind"] == "invoice" else f"Credit {row['number']}",
                pdf.day(row["due_date"]),
                str(row["days_late"] or ""),
                pdf.amount(row["total"]),
                pdf.amount(row["owing"]),
            ]
            for (_, width, align), value in zip(cols, values, strict=True):
                doc.cell(width, 6.5, t(value), align=align)
            doc.ln()
        if not data["lines"]:
            doc.cell(0, 7, "Nothing owing. Thank you.", new_x="LMARGIN", new_y="NEXT")
    else:
        cols = [
            ("Date", 26, "L"),
            ("Details", 70, "L"),
            ("Charges", 26, "R"),
            ("Credits", 26, "R"),
            ("Balance", 26, "R"),
        ]
        header(cols)
        doc.cell(26, 6.5, t(pdf.day(data["from"])))
        doc.cell(70, 6.5, "Opening balance")
        doc.cell(52, 6.5, "")
        doc.cell(26, 6.5, pdf.amount(data["opening_balance"]), align="R")
        doc.ln()
        for row in data["lines"]:
            values = [
                pdf.day(row["date"]),
                row["what"],
                pdf.amount(row["charges"]),
                pdf.amount(row["credits"]),
                pdf.amount(row["balance"]),
            ]
            for (_, width, align), value in zip(cols, values, strict=True):
                doc.cell(width, 6.5, t(value), align=align)
            doc.ln()

    doc.ln(2)
    doc.set_draw_color(200, 200, 200)
    doc.line(doc.l_margin, doc.get_y(), doc.w - doc.r_margin, doc.get_y())
    doc.ln(3)
    doc.set_font("Helvetica", "B", 11)
    doc.cell(148, 7, "Balance owing", align="R")
    doc.cell(26, 7, t(f"{org['currency']} {pdf.amount(data['balance'])}"), align="R")
    doc.ln(10)

    # How late it is.
    doc.set_font("Helvetica", "B", 8.5)
    doc.set_text_color(110, 110, 110)
    bucket_width = (doc.w - doc.l_margin - doc.r_margin) / len(data["aging"])
    for bucket in data["aging"]:
        doc.cell(bucket_width, 5.5, bucket["label"].upper(), align="C")
    doc.ln()
    doc.set_font("Helvetica", "", 10)
    doc.set_text_color(30, 30, 30)
    for bucket in data["aging"]:
        doc.cell(bucket_width, 6.5, pdf.amount(bucket["amount"]), align="C", border="T")
    doc.ln(10)

    if org["payment_details"]:
        doc.set_font("Helvetica", "B", 9.5)
        doc.cell(0, 5.5, "How to pay", new_x="LMARGIN", new_y="NEXT")
        doc.set_font("Helvetica", "", 9.5)
        doc.multi_cell(0, 4.8, t(org["payment_details"]), align="L", new_x="LMARGIN", new_y="NEXT")
    return bytes(doc.output())


def statement_filename(data: dict[str, Any]) -> str:
    end = data["as_at"] if data["kind"] == "outstanding" else data["to"]
    safe = (
        "".join(ch if ch.isalnum() else "-" for ch in data["contact"]["name"]).strip("-")[:40] or "customer"
    )
    return f"Statement-{safe}-{end}.pdf"


# ---------------------------------------------------------------------------
# Reminders


def overdue(conn: sqlite3.Connection, today: str) -> list[dict[str, Any]]:
    """Customers with invoices past due, most owing first."""
    found: dict[str, dict[str, Any]] = {}
    for doc in conn.execute(
        "SELECT d.*, c.name AS contact_name, c.email AS contact_email FROM documents d"
        " JOIN contacts c ON c.id = d.contact_id"
        " WHERE d.kind = 'invoice' AND d.status = 'approved' AND d.due_date < ? ORDER BY d.due_date",
        (today,),
    ):
        owing = documents.balance(conn, doc)
        if owing <= 0:
            continue
        entry = found.setdefault(
            doc["contact_id"],
            {
                "contact": {
                    "id": doc["contact_id"],
                    "name": doc["contact_name"],
                    "email": doc["contact_email"],
                },
                "invoices": [],
                "owing": 0,
                "oldest_days": 0,
                "last_reminded": None,
            },
        )
        days = (Date.fromisoformat(today) - Date.fromisoformat(doc["due_date"])).days
        entry["invoices"].append(
            {
                "id": doc["id"],
                "number": _number(doc),
                "due_date": doc["due_date"],
                "days_late": days,
                "owing": money.format(owing),
                "reminders": doc["reminders"],
                "reminded_at": doc["reminded_at"],
            }
        )
        entry["owing"] += owing
        entry["oldest_days"] = max(entry["oldest_days"], days)
        if doc["reminded_at"] and (
            entry["last_reminded"] is None or doc["reminded_at"] > entry["last_reminded"]
        ):
            entry["last_reminded"] = doc["reminded_at"]
    rows = sorted(found.values(), key=lambda e: -e["owing"])
    for row in rows:
        row["owing"] = money.format(row["owing"])
    return rows


def money_text(conn: sqlite3.Connection, cents_text: str) -> str:
    currency = conn.execute("SELECT currency FROM organisation WHERE id = 1").fetchone()["currency"]
    return f"{currency} {pdf.amount(cents_text)}"


def reminder_draft(conn: sqlite3.Connection, invoice: dict[str, Any], today: str) -> dict[str, str]:
    """The suggested email for one overdue invoice."""
    org = conn.execute("SELECT name, payment_details FROM organisation WHERE id = 1").fetchone()
    days = (
        (Date.fromisoformat(today) - Date.fromisoformat(invoice["due_date"])).days
        if invoice["due_date"]
        else 0
    )
    when = "today" if days <= 0 else ("yesterday" if days == 1 else f"{days} days ago")
    pay = f"\n\nHow to pay:\n{org['payment_details']}" if org["payment_details"] else ""
    text = (
        f"Hi {invoice['contact']['name']},\n\n"
        f"A friendly reminder that invoice {invoice['number']} was due {when}"
        f" ({pdf.day(invoice['due_date'])}), and {money_text(conn, invoice['balance'])} is still owing."
        f" A copy is attached.{pay}\n\n"
        "If you've already paid, thank you, and please ignore this.\n\n"
        f"Kind regards,\n{org['name']}"
    )
    return {
        "to": invoice["contact"]["email"],
        "subject": f"Reminder: invoice {invoice['number']} is overdue",
        "text": text,
    }


def overdue_draft(conn: sqlite3.Connection, entry: dict[str, Any]) -> dict[str, str]:
    """One email for all of a customer's overdue invoices, with their statement attached."""
    org = conn.execute("SELECT name, payment_details FROM organisation WHERE id = 1").fetchone()
    listed = "\n".join(
        f"  {i['number']}  due {pdf.day(i['due_date'])}  {money_text(conn, i['owing'])}"
        for i in entry["invoices"]
    )
    pay = f"\n\nHow to pay:\n{org['payment_details']}" if org["payment_details"] else ""
    several = len(entry["invoices"]) > 1
    text = (
        f"Hi {entry['contact']['name']},\n\n"
        f"A friendly reminder that {'these invoices are' if several else 'this invoice is'} now overdue:\n\n"
        f"{listed}\n\nTotal overdue: {money_text(conn, entry['owing'])}."
        f" Your statement is attached.{pay}\n\n"
        "If you've already paid, thank you, and please ignore this.\n\n"
        f"Kind regards,\n{org['name']}"
    )
    return {
        "to": entry["contact"]["email"],
        "subject": f"Overdue invoice{'s' if several else ''} from {org['name']}",
        "text": text,
    }


def mark_reminded(conn: sqlite3.Connection, document_ids: list[str], moment: str) -> None:
    for document_id in document_ids:
        conn.execute(
            "UPDATE documents SET reminded_at = ?, reminders = reminders + 1 WHERE id = ?",
            (moment, document_id),
        )


def default_period(today: str) -> tuple[str, str]:
    """Last month, for activity statements."""
    first = Date.fromisoformat(today).replace(day=1)
    end = first - timedelta(days=1)
    return end.replace(day=1).isoformat(), end.isoformat()
