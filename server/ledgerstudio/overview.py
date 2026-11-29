"""What the side panels show: what needs doing in the open books, and a contact at a glance."""

from __future__ import annotations

import sqlite3
from datetime import date as Date
from datetime import timedelta
from typing import Any

from . import documents, money, packs, yearend
from .documents import KINDS

_PERIOD_MONTHS = {"monthly": 1, "two-monthly": 2, "quarterly": 3, "six-monthly": 6, "annual": 12}


def last_tax_period(period: str, today: Date) -> tuple[str, str]:
    """The last complete filing period before today (periods start in January)."""
    months = _PERIOD_MONTHS.get(period, 3)
    month = today.month - 1 - ((today.month - 1) % months) - months  # zero-based
    year = today.year
    while month < 0:
        month += 12
        year -= 1
    start = Date(year, month + 1, 1)
    end_month = month + months  # zero-based month after the period
    end = Date(year + end_month // 12, end_month % 12 + 1, 1) - timedelta(days=1)
    return start.isoformat(), end.isoformat()


def nice(day: str) -> str:
    """2026-07-01 -> 1 Jul 2026 (the panels' titles are read, not sorted)."""
    when = Date.fromisoformat(day)
    return f"{when.day} {when.strftime('%b')} {when.year}"


def _owing(conn: sqlite3.Connection, kind_name: str, until: str, limit: int = 5) -> dict[str, Any]:
    """Approved invoices or bills with money owing, due on or before `until`."""
    rows = conn.execute(
        "SELECT d.*, c.name AS contact_name FROM documents d JOIN contacts c ON c.id = d.contact_id"
        " WHERE d.kind = ? AND d.status = 'approved' AND d.due_date IS NOT NULL AND d.due_date <= ?"
        " ORDER BY d.due_date, d.number",
        (kind_name, until),
    ).fetchall()
    found = []
    total = 0
    for row in rows:
        owing = documents.balance(conn, row)
        if owing <= 0:
            continue
        total += owing
        found.append(
            {
                "id": row["id"],
                "number": documents.number_of(row),
                "contact": row["contact_name"],
                "due_date": row["due_date"],
                "amount": money.format(owing),
            }
        )
    return {"count": len(found), "total": money.format(total), "items": found[:limit]}


def needs_doing(conn: sqlite3.Connection, today: Date | None = None) -> dict[str, Any]:
    """The jobs waiting in these books, most pressing first, each with where to do it."""
    today = today or Date.today()
    day = today.isoformat()
    org = conn.execute("SELECT * FROM organisation WHERE id = 1").fetchone()
    tax_name = packs.tax_name(org)
    items: list[dict[str, Any]] = []

    waiting = conn.execute("SELECT COUNT(*) FROM inbox_items WHERE status = 'waiting'").fetchone()[0]
    if waiting:
        items.append(
            {
                "key": "inbox",
                "tone": "accent",
                "title": f"{waiting} item{'s' if waiting != 1 else ''} in the inbox",
                "detail": "Receipts and bills to record",
                "href": "/inbox",
            }
        )

    overdue = _owing(conn, "invoice", (today - timedelta(days=1)).isoformat())
    if overdue["count"]:
        items.append(
            {
                "key": "overdue-invoices",
                "tone": "danger",
                "title": f"{overdue['count']} overdue invoice{'s' if overdue['count'] != 1 else ''}",
                "amount": overdue["total"],
                "href": "/overdue",
                "items": [
                    {**i, "href": f"/invoices/{i['id']}", "label": f"{i['number']} · {i['contact']}"}
                    for i in overdue["items"]
                ],
            }
        )

    bills = _owing(conn, "bill", (today + timedelta(days=7)).isoformat())
    if bills["count"]:
        items.append(
            {
                "key": "bills-due",
                "tone": "warning",
                "title": f"{bills['count']} bill{'s' if bills['count'] != 1 else ''} to pay this week",
                "amount": bills["total"],
                "href": "/bills",
                "items": [
                    {**i, "href": f"/bills/{i['id']}", "label": f"{i['contact']} · due {i['due_date']}"}
                    for i in bills["items"]
                ],
            }
        )

    for row in conn.execute(
        "SELECT a.id, a.code, a.name, COUNT(*) AS lines"
        " FROM bank_lines l JOIN accounts a ON a.id = l.bank_account_id"
        " WHERE l.status = 'unmatched' GROUP BY a.id ORDER BY a.code"
    ).fetchall():
        items.append(
            {
                "key": f"bank-{row['code']}",
                "tone": "accent",
                "title": f"{row['lines']} bank line{'s' if row['lines'] != 1 else ''} to match",
                "detail": row["name"],
                "href": "/bank",
            }
        )

    drafts = {
        row["kind"]: row["n"]
        for row in conn.execute(
            "SELECT kind, COUNT(*) AS n FROM documents WHERE status = 'draft' GROUP BY kind"
        ).fetchall()
    }
    for kind_name, count in sorted(drafts.items()):
        kind = KINDS[kind_name]
        items.append(
            {
                "key": f"drafts-{kind_name}",
                "tone": "muted",
                "title": f"{count} draft {kind.label.lower()}{'s' if count != 1 else ''}",
                "detail": "Not approved yet",
                "href": "/" + kind_name.replace("_", "-") + "s",
            }
        )

    expiring = conn.execute(
        "SELECT COUNT(*) FROM documents WHERE kind = 'quote' AND status = 'sent'"
        " AND expiry_date BETWEEN ? AND ?",
        (day, (today + timedelta(days=7)).isoformat()),
    ).fetchone()[0]
    if expiring:
        items.append(
            {
                "key": "quotes-expiring",
                "tone": "muted",
                "title": f"{expiring} quote{'s' if expiring != 1 else ''} expiring this week",
                "href": "/quotes",
            }
        )

    if org["tax_registered"] and org["pack"]:
        start, end = last_tax_period(org["tax_period"], today)
        if not (org["locked_through"] and org["locked_through"] >= end):
            return_name = packs.fill(packs.get(org["pack"])["tax"].get("return", "Tax return"), tax_name)
            items.append(
                {
                    "key": "tax-return",
                    "tone": "accent",
                    "title": f"{return_name}: {nice(start)} to {nice(end)}",
                    "detail": "Figures ready. Lock the period once it's filed.",
                    "href": "/reports/tax",
                }
            )

    if org["pack"]:
        closed = yearend.latest_year_end(conn, day)
        current = yearend.recent_year_ends(conn, day, count=1)[0]
        days_to_end = (Date.fromisoformat(current) - today).days
        if (
            not (org["locked_through"] and org["locked_through"] >= closed)
            and (today - Date.fromisoformat(closed)).days <= 150
            and conn.execute("SELECT 1 FROM journal_entries WHERE date <= ? LIMIT 1", (closed,)).fetchone()
        ):
            items.append(
                {
                    "key": "year-end",
                    "tone": "accent",
                    "title": f"Finish the year ended {nice(closed)}",
                    "detail": "Closing stock, your accountant, then lock the year.",
                    "href": "/reports/year-end",
                }
            )
        elif 0 <= days_to_end <= 30:
            items.append(
                {
                    "key": "year-end-coming",
                    "tone": "muted",
                    "title": f"The financial year ends on {nice(current)}",
                    "detail": "Plan a stocktake if you hold stock.",
                    "href": "/reports/year-end",
                }
            )

    return {"items": items, "cash": cash(conn, today)}


def cash(conn: sqlite3.Connection, today: Date) -> dict[str, Any]:
    """Bank balances now, and money in and out of the bank accounts this month."""
    month_start = today.replace(day=1).isoformat()
    day = today.isoformat()
    accounts = [
        {
            "code": row["code"],
            "name": row["name"],
            "balance": money.format(row["balance"]),
        }
        for row in conn.execute(
            "SELECT a.code, a.name, COALESCE(SUM(l.debit - l.credit), 0) AS balance FROM accounts a"
            " LEFT JOIN journal_lines l ON l.account_id = a.id"
            " LEFT JOIN journal_entries e ON e.id = l.entry_id"
            " WHERE a.bank = 1 AND a.archived_at IS NULL AND (e.date IS NULL OR e.date <= ?)"
            " GROUP BY a.id ORDER BY a.code",
            (day,),
        ).fetchall()
    ]
    month = conn.execute(
        "SELECT COALESCE(SUM(l.debit), 0), COALESCE(SUM(l.credit), 0) FROM journal_lines l"
        " JOIN journal_entries e ON e.id = l.entry_id JOIN accounts a ON a.id = l.account_id"
        " WHERE a.bank = 1 AND e.date BETWEEN ? AND ?"
        # Moving money between your own bank accounts isn't money in or out.
        " AND e.id NOT IN (SELECT entry_id FROM journal_lines jl JOIN accounts x ON x.id = jl.account_id"
        "   GROUP BY entry_id HAVING SUM(x.bank = 0) = 0)",
        (month_start, day),
    ).fetchone()
    return {
        "accounts": accounts,
        "month": {"from": month_start, "in": money.format(month[0]), "out": money.format(month[1])},
    }


def contact_summary(conn: sqlite3.Connection, contact_id: str, today: Date | None = None) -> dict[str, Any]:
    """What a customer owes you and what you owe a supplier, their open documents and recent payments."""
    day = (today or Date.today()).isoformat()
    owed_to_you = owed_by_you = 0
    open_documents = []
    for row in conn.execute(
        "SELECT * FROM documents WHERE contact_id = ? AND status = 'approved' ORDER BY date DESC",
        (contact_id,),
    ).fetchall():
        kind = KINDS[row["kind"]]
        if kind.name == "quote":
            continue
        if kind.sign < 0:
            unused = documents.unused_credit(conn, row)
            amount = -unused
        else:
            amount = documents.balance(conn, row)
        if not amount:
            continue
        if kind.side == "sale":
            owed_to_you += amount
        else:
            owed_by_you += amount
        open_documents.append(
            {
                "id": row["id"],
                "kind": kind.name,
                "number": documents.number_of(row),
                "date": row["date"],
                "due_date": row["due_date"],
                "status": documents.state(conn, kind, row, day),
                "amount": money.format(amount),
            }
        )
    payments = [
        {
            "id": row["id"],
            "direction": row["direction"],
            "date": row["date"],
            "amount": money.format(row["amount"]),
        }
        for row in conn.execute(
            "SELECT * FROM payments WHERE contact_id = ? AND voided_at IS NULL"
            " ORDER BY date DESC, id DESC LIMIT 5",
            (contact_id,),
        ).fetchall()
    ]
    sales = conn.execute(
        "SELECT COALESCE(SUM(subtotal), 0) FROM documents WHERE contact_id = ? AND kind = 'invoice'"
        " AND status = 'approved' AND date >= ?",
        (contact_id, (Date.fromisoformat(day) - timedelta(days=365)).isoformat()),
    ).fetchone()[0]
    return {
        "owes_you": money.format(owed_to_you),
        "you_owe": money.format(owed_by_you),
        "invoiced_last_12_months": money.format(sales),
        "open_documents": open_documents[:8],
        "recent_payments": payments,
    }
