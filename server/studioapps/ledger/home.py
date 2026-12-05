"""What StudioHub's Home shows from Ledger (StudioHub design §7, contract 2): figures for an
account's books, and what needs a person's attention. Built on the same queries as Ledger's own
"Needs doing" panel (overview.py), so the two always agree.

An account can keep more than one set of books. Figures add up the books in the first set's
currency; attention items name the books when there's more than one, and their links open them.
"""

from __future__ import annotations

import sqlite3
from datetime import date as Date
from datetime import timedelta
from typing import Any

from . import money, overview
from .config import Settings
from .db import connect

SYMBOLS = {"AUD": "$", "NZD": "$", "USD": "$", "CAD": "$", "SGD": "$", "GBP": "£", "EUR": "€", "JPY": "¥"}

STATS: list[dict[str, Any]] = [
    {"id": "owed_to_you", "label": "Owed to you", "format": "money", "link": "/invoices",
     "roles": ["owner", "bookkeeper"]},
    {"id": "cash_in_month", "label": "Cash in this month", "format": "money", "link": "/bank",
     "roles": ["owner", "bookkeeper", "accountant"]},
    {"id": "overdue_invoices", "label": "Overdue invoices", "format": "number", "link": "/overdue",
     "roles": ["owner", "bookkeeper"]},
    {"id": "bills_due", "label": "Bills due this week", "format": "number", "link": "/bills",
     "roles": ["owner", "bookkeeper"]},
]  # fmt: skip
"""Declared in the manifest. Accountants (read only) see the cash, not the chasing."""


def money_text(cents: int, currency: str) -> str:
    symbol = SYMBOLS.get(currency.upper())
    sign = "-" if cents < 0 else ""
    whole, part = divmod(abs(cents), 100)
    amount = f"{whole:,}.{part:02d}"
    return f"{sign}{symbol}{amount}" if symbol else f"{sign}{amount} {currency.upper()}"


def _books(
    settings: Settings, main: sqlite3.Connection, account_id: str, user_id: str | None = None
) -> list[sqlite3.Row]:
    if user_id is None:
        sql, args = "SELECT * FROM entities WHERE account_id = ? ORDER BY created_at, id", (account_id,)
    else:
        sql = (
            "SELECT e.*, m.role FROM entities e JOIN memberships m ON m.entity_id = e.id"
            " WHERE e.account_id = ? AND m.user_id = ? ORDER BY e.created_at, e.id"
        )
        args = (account_id, user_id)  # type: ignore[assignment]
    return [
        e
        for e in main.execute(sql, args).fetchall()
        if settings.book(e["id"], account_id).database_path.exists()
    ]


def _cents(text: str) -> int:
    return money.parse(text)


def stats(
    settings: Settings, main: sqlite3.Connection, account_id: str, today: Date | None = None
) -> dict[str, Any]:
    today = today or Date.today()
    totals = {"owed_to_you": 0, "cash_in_month": 0, "overdue_invoices": 0, "bills_due": 0}
    currency = None
    for entity in _books(settings, main, account_id):
        conn = connect(settings.book(entity["id"], account_id).database_path)
        try:
            org = conn.execute("SELECT currency FROM organisation WHERE id = 1").fetchone()
            here = (org["currency"] if org else "AUD") or "AUD"
            if currency is None:
                currency = here
            counts_only = here != currency  # another currency: counts add up, amounts don't
            owed = overview._owing(conn, "invoice", "9999-12-31", limit=0)
            overdue = overview._owing(conn, "invoice", (today - timedelta(days=1)).isoformat(), limit=0)
            bills = overview._owing(conn, "bill", (today + timedelta(days=7)).isoformat(), limit=0)
            totals["overdue_invoices"] += overdue["count"]
            totals["bills_due"] += bills["count"]
            if not counts_only:
                totals["owed_to_you"] += _cents(owed["total"])
                totals["cash_in_month"] += _cents(overview.cash(conn, today)["month"]["in"])
        finally:
            conn.close()
    if currency is None:
        return {}
    return {
        "owed_to_you": {
            "value": totals["owed_to_you"] / 100,
            "text": money_text(totals["owed_to_you"], currency),
        },
        "cash_in_month": {
            "value": totals["cash_in_month"] / 100,
            "text": money_text(totals["cash_in_month"], currency),
        },
        "overdue_invoices": totals["overdue_invoices"],
        "bills_due": totals["bills_due"],
    }


# What each role is asked to deal with, from the "Needs doing" panel's items.
FOR_ROLE = {
    "owner": ("inbox", "overdue-invoices", "bills-due", "bank-", "tax-return", "year-end"),
    "bookkeeper": ("inbox", "overdue-invoices", "bills-due", "bank-", "tax-return"),
    "accountant": ("tax-return", "year-end"),
}
LEVEL = {"danger": "urgent", "warning": "normal", "accent": "normal"}


def attention(
    settings: Settings, main: sqlite3.Connection, account_id: str, user_id: str, role: str,
    base_path: str = "", today: Date | None = None,
) -> list[dict[str, Any]]:  # fmt: skip
    """Items for one person: only in books they belong to, and only what their role does there."""
    books = _books(settings, main, account_id, user_id)
    many = len(books) > 1
    items = []
    for entity in books:
        wanted = FOR_ROLE.get(entity["role"] or role, ())
        conn = connect(settings.book(entity["id"], account_id).database_path)
        try:
            found = overview.needs_doing(conn, today)["items"]
            org = conn.execute("SELECT currency FROM organisation WHERE id = 1").fetchone()
            currency = (org["currency"] if org else "") or "AUD"
        finally:
            conn.close()
        for item in found:
            if not item["key"].startswith(wanted) or item.get("tone") == "muted":
                continue
            count = _count(item)
            items.append(
                {
                    "key": f"{entity['id']}:{item['key']}" if many else item["key"],
                    "text": f"{entity['name']}: {item['title']}" if many else item["title"],
                    "detail": f"{money_text(money.parse(item['amount']), currency)} owing"
                    if item.get("amount")
                    else item.get("detail", ""),
                    "count": count,
                    "level": LEVEL.get(item.get("tone", ""), "info"),
                    "link": f"{base_path}{item['href']}?books={entity['id']}",
                }
            )
    return items


def _count(item: dict[str, Any]) -> int:
    first = str(item["title"]).split(" ", 1)[0]
    return int(first) if first.isdigit() else 1
