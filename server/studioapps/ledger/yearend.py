"""Year end: the closing stock entry (a year-end stocktake) and what the year-end screen shows.

Stock purchases are expensed to cost of sales as they happen. At year end the stock
account is brought to the counted value, and the difference goes to cost of sales:

    closing more than opening:  Dr Stock on hand,  Cr Cost of goods sold
    closing less than opening:  Dr Cost of goods sold,  Cr Stock on hand

so cost of sales for the year comes out as opening stock + purchases - closing stock.
Entering a new figure for the same date posts only the further difference, so it can be
corrected as often as needed until the year is locked.
"""

from __future__ import annotations

import sqlite3
from datetime import date as Date
from datetime import timedelta
from typing import Any

from . import audit, ledger, money, packs
from .auth import Principal
from .documents import role_account
from .errors import ProblemError
from .reports import year_start

SOURCE = "closing_stock"


def is_year_end(conn: sqlite3.Connection, day: str) -> bool:
    following = (Date.fromisoformat(day) + timedelta(days=1)).isoformat()
    return year_start(conn, following) == following


def latest_year_end(conn: sqlite3.Connection, today: str) -> str:
    """The most recent year end on or before today (the year to close)."""
    start = year_start(conn, today)
    return (Date.fromisoformat(start) - timedelta(days=1)).isoformat()


def recent_year_ends(conn: sqlite3.Connection, today: str, count: int = 4) -> list[str]:
    """The year ending this year (still open), then earlier ones, newest first."""
    start = year_start(conn, today)
    # A financial year is 365 or 366 days, so a year and a day on is always in the next one.
    next_start = year_start(conn, (Date.fromisoformat(start) + timedelta(days=366)).isoformat())
    ends = [(Date.fromisoformat(next_start) - timedelta(days=1)).isoformat()]
    day = start
    for _ in range(count - 1):
        end = (Date.fromisoformat(day) - timedelta(days=1)).isoformat()
        ends.append(end)
        day = year_start(conn, end)
    return ends


def _balance(conn: sqlite3.Connection, account_id: str, as_at: str) -> int:
    value: int = conn.execute(
        "SELECT COALESCE(SUM(l.debit - l.credit), 0) FROM journal_lines l"
        " JOIN journal_entries e ON e.id = l.entry_id WHERE l.account_id = ? AND e.date <= ?",
        (account_id, as_at),
    ).fetchone()[0]
    return value


def _stock_accounts(conn: sqlite3.Connection) -> tuple[sqlite3.Row, sqlite3.Row] | None:
    try:
        return role_account(conn, "stock"), role_account(conn, "cost_of_sales")
    except ProblemError:
        return None


def status(conn: sqlite3.Connection, year_end: str) -> dict[str, Any]:
    org = conn.execute("SELECT pack, locked_through FROM organisation WHERE id = 1").fetchone()
    start = year_start(conn, year_end)
    opening_date = (Date.fromisoformat(start) - timedelta(days=1)).isoformat()
    accounts = _stock_accounts(conn)
    stock: dict[str, Any] | None = None
    if accounts:
        stock_account, cost_account = accounts
        entries = conn.execute(
            "SELECT e.id, e.number, e.date, e.memo, e.created_at FROM journal_entries e"
            " WHERE e.source_type = ? AND e.date = ? ORDER BY e.number",
            (SOURCE, year_end),
        ).fetchall()
        stock = {
            "account": {
                "id": stock_account["id"],
                "code": stock_account["code"],
                "name": stock_account["name"],
            },
            "cost_of_sales_account": {
                "id": cost_account["id"],
                "code": cost_account["code"],
                "name": cost_account["name"],
            },
            "opening": money.format(_balance(conn, stock_account["id"], opening_date)),
            "closing": money.format(_balance(conn, stock_account["id"], year_end)),
            "entries": [dict(row) for row in entries],
        }
    lock = org["locked_through"]
    help_text = packs.get(org["pack"]).get("year_end_help", {}) if org["pack"] else {}
    return {
        "year_start": start,
        "year_end": year_end,
        "locked_through": lock,
        "locked": lock is not None and lock >= year_end,
        "stock": stock,
        "help": help_text,
    }


def closing_stock(
    conn: sqlite3.Connection, actor: Principal, *, year_end: str, value: int, memo: str = ""
) -> dict[str, Any]:
    """Bring the stock account to `value` (cents) at a year end. Returns the year's status
    and the entry posted (None when the value was already right)."""
    if not is_year_end(conn, year_end):
        raise ProblemError(
            422,
            "not-year-end",
            "That isn't a year end",
            f"{year_end} isn't the last day of a financial year. Closing stock is entered at a year end.",
        )
    if value < 0:
        raise ProblemError(422, "negative-stock", "Stock can't be negative", None)
    accounts = _stock_accounts(conn)
    if accounts is None:
        raise ProblemError(
            409,
            "no-stock-account",
            "No stock account",
            "Mark an asset account as the stock account and an expense account as cost of sales"
            " in the chart of accounts first (a country pack does this for a business).",
        )
    stock_account, cost_account = accounts
    current = _balance(conn, stock_account["id"], year_end)
    change = value - current
    entry_id: str | None = None
    if change:
        label = memo or f"Closing stock at {year_end}: {money.format(value)}"
        if change > 0:
            lines = [
                ledger.Line(stock_account["id"], change, 0, "Increase in stock"),
                ledger.Line(cost_account["id"], 0, change, "Increase in stock"),
            ]
        else:
            lines = [
                ledger.Line(cost_account["id"], -change, 0, "Decrease in stock"),
                ledger.Line(stock_account["id"], 0, -change, "Decrease in stock"),
            ]
        entry_id = ledger.post(conn, actor, date=year_end, lines=lines, memo=label, source_type=SOURCE)
        audit.record(
            conn,
            actor,
            "year_end.closing_stock",
            "journal_entry",
            entry_id,
            before={"stock": money.format(current)},
            after={"stock": money.format(value), "year_end": year_end},
        )
    return {
        "entry": ledger.get_entry(conn, entry_id) if entry_id else None,
        "change": money.format(change),
        **status(conn, year_end),
    }
