"""CSV exports for an accountant: journal, general ledger, trial balance, profit and loss,
balance sheet, the tax worksheet and its detail, and contacts, alone or together in a zip.

Amounts are plain decimals (1234.50) so spreadsheets read them as numbers. Text that a
spreadsheet would run as a formula (starting with = + - @) is prefixed with an apostrophe.
"""

from __future__ import annotations

import csv
import io
import re
import sqlite3
import zipfile
from collections.abc import Callable, Iterable
from typing import Any

from . import ledger, money, reports

_NUMBER = re.compile(r"-?\d+(\.\d+)?")


def _text(value: Any) -> Any:
    if (
        isinstance(value, str)
        and value[:1] in ("=", "+", "-", "@", "\t", "\r")
        and not _NUMBER.fullmatch(value)
    ):
        return "'" + value
    return value


def _csv(header: list[str], rows: Iterable[Iterable[Any]]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow([_text(value) for value in row])
    return out.getvalue()


def _amount(cents: int) -> str:
    return money.format(cents) if cents else ""


_LINES = (
    "SELECT e.date, e.number, e.memo, e.source_type, e.source_id, e.reverses_id, l.line_no,"
    " a.code, a.name, a.type, l.description, l.debit, l.credit, l.tax_code, l.tax_component"
    " FROM journal_lines l JOIN journal_entries e ON e.id = l.entry_id JOIN accounts a ON a.id = l.account_id"
)


def journal(conn: sqlite3.Connection, date_from: str, date_to: str) -> str:
    """Every line of every entry in the period, in entry order."""
    rows = conn.execute(
        _LINES + " WHERE e.date BETWEEN ? AND ? ORDER BY e.number, l.line_no", (date_from, date_to)
    ).fetchall()
    return _csv(
        [
            "Date",
            "Entry",
            "Memo",
            "Source",
            "Account code",
            "Account",
            "Description",
            "Debit",
            "Credit",
            "Tax code",
            "Tax",
        ],
        (
            [
                r["date"],
                r["number"],
                r["memo"],
                r["source_type"].replace("_", " "),
                r["code"],
                r["name"],
                r["description"],
                _amount(r["debit"]),
                _amount(r["credit"]),
                r["tax_code"] or "",
                r["tax_component"] or "",
            ]
            for r in rows
        ),
    )


def general_ledger(conn: sqlite3.Connection, date_from: str, date_to: str) -> str:
    """Account by account: the opening balance, each line in the period, and a running
    balance (debits positive). Income and expense accounts open at zero each year."""
    start = reports.year_start(conn, date_from)
    out: list[list[Any]] = []
    for account in conn.execute("SELECT * FROM accounts ORDER BY code").fetchall():
        since = start if account["type"] in ("income", "expense") else None
        opening_sql = (
            "SELECT COALESCE(SUM(l.debit - l.credit), 0) FROM journal_lines l"
            " JOIN journal_entries e ON e.id = l.entry_id WHERE l.account_id = ? AND e.date < ?"
        )
        params: list[Any] = [account["id"], date_from]
        if since:
            opening_sql += " AND e.date >= ?"
            params.append(since)
        balance: int = conn.execute(opening_sql, params).fetchone()[0]
        lines = conn.execute(
            _LINES
            + " WHERE l.account_id = ? AND e.date BETWEEN ? AND ? ORDER BY e.date, e.number, l.line_no",
            (account["id"], date_from, date_to),
        ).fetchall()
        if not lines and not balance:
            continue
        out.append(
            [
                account["code"],
                account["name"],
                date_from,
                "",
                "Opening balance",
                "",
                "",
                "",
                money.format(balance),
            ]
        )
        for r in lines:
            balance += r["debit"] - r["credit"]
            out.append(
                [
                    account["code"],
                    account["name"],
                    r["date"],
                    r["number"],
                    r["description"] or r["memo"],
                    _amount(r["debit"]),
                    _amount(r["credit"]),
                    r["tax_code"] or "",
                    money.format(balance),
                ]
            )
        out.append(
            [
                account["code"],
                account["name"],
                date_to,
                "",
                "Closing balance",
                "",
                "",
                "",
                money.format(balance),
            ]
        )
    return _csv(
        ["Account code", "Account", "Date", "Entry", "Description", "Debit", "Credit", "Tax code", "Balance"],
        out,
    )


def trial_balance(conn: sqlite3.Connection, as_at: str) -> str:
    tb = ledger.trial_balance(conn, as_at)
    rows: list[list[Any]] = [
        [
            a["account"]["code"],
            a["account"]["name"],
            a["account"]["type"],
            a["debit"] or "",
            a["credit"] or "",
        ]
        for a in tb["accounts"]
    ]
    rows.append(["", "Total", "", tb["total_debit"], tb["total_credit"]])
    return _csv(["Account code", "Account", "Type", "Debit", "Credit"], rows)


def profit_loss(conn: sqlite3.Connection, date_from: str, date_to: str) -> str:
    pl = reports.profit_loss(conn, date_from, date_to)
    rows: list[list[Any]] = []
    for section, key, total in (
        ("Income", "income", "total_income"),
        ("Expenses", "expenses", "total_expenses"),
    ):
        rows += [[section, r["account"]["code"], r["account"]["name"], r["amount"]] for r in pl[key]]
        rows.append([section, "", f"Total {section.lower()}", pl[total]])
    rows.append(["", "", "Net profit", pl["net_profit"]])
    return _csv(["Section", "Account code", "Account", "Amount"], rows)


def balance_sheet(conn: sqlite3.Connection, as_at: str) -> str:
    bs = reports.balance_sheet(conn, as_at)
    rows: list[list[Any]] = []
    for section, key, total in (
        ("Assets", "assets", "total_assets"),
        ("Liabilities", "liabilities", "total_liabilities"),
        ("Equity", "equity", "total_equity"),
    ):
        for r in bs[key]:
            account = r.get("account")
            rows.append(
                [
                    section,
                    account["code"] if account else "",
                    account["name"] if account else r["label"],
                    r["amount"],
                ]
            )
        rows.append([section, "", f"Total {section.lower()}", bs[total]])
    return _csv(["Section", "Account code", "Account", "Amount"], rows)


def tax(conn: sqlite3.Connection, date_from: str, date_to: str, basis: str | None = None) -> str:
    ws = reports.tax_worksheet(conn, date_from, date_to, basis)
    rows: list[list[Any]] = [["Box", r["box"], r["label"], r["amount"]] for r in ws["boxes"]]
    rows += [["Tax collected", c["component"], "On sales", c["sales"]] for c in ws["components"]]
    rows += [["Tax paid", c["component"], "On purchases", c["purchases"]] for c in ws["components"]]
    rows += [["By tax code", f"{r['side']} {r['tax_code']}", "Net", r["net"]] for r in ws["by_code"]]
    rows += [["By tax code", f"{r['side']} {r['tax_code']}", "Tax", r["tax"]] for r in ws["by_code"]]
    rows.append(["Net", "", f"To pay (or refund if negative), {ws['basis']} basis", ws["net_payable"]])
    return _csv(["Part", "Code", "Description", "Amount"], rows)


def tax_detail(conn: sqlite3.Connection, date_from: str, date_to: str) -> str:
    """Each taxed line dated in the period (the accrual view), for checking a return."""
    out: list[list[Any]] = []
    for entry in conn.execute(
        "SELECT * FROM journal_entries WHERE date BETWEEN ? AND ? ORDER BY date, number", (date_from, date_to)
    ).fetchall():
        for line in reports._taxed_lines(conn, entry["id"]):
            for component, amount in sorted(line["taxes"].items()) or [("", 0)]:
                out.append(
                    [
                        entry["date"],
                        entry["number"],
                        entry["memo"],
                        line["side"],
                        line["code"],
                        money.format(line["net"]),
                        component,
                        money.format(amount),
                    ]
                )
    return _csv(["Date", "Entry", "Memo", "Sale or purchase", "Tax code", "Net", "Tax", "Tax amount"], out)


def contacts(conn: sqlite3.Connection) -> str:
    rows = conn.execute("SELECT * FROM contacts ORDER BY name").fetchall()
    return _csv(
        ["Name", "Kind", "Email", "Phone", "Address", "Business number", "1099", "Archived"],
        (
            [
                r["name"],
                r["kind"],
                r["email"],
                r["phone"],
                r["address"],
                r["business_number"],
                "yes" if r["is_1099"] else "",
                "yes" if r["archived_at"] else "",
            ]
            for r in rows
        ),
    )


def audit_trail(conn: sqlite3.Connection, date_from: str, date_to: str) -> str:
    """Every change in the period: who, how, from where, what, and the record before and after."""
    rows = conn.execute(
        "SELECT * FROM audit_log WHERE at >= ? AND at < date(?, '+1 day') ORDER BY rowid",
        (date_from, date_to),
    ).fetchall()
    return _csv(
        ["When (UTC)", "Who", "How", "From", "What", "Record", "Record id", "Before", "After"],
        (
            [
                r["at"],
                r["actor_name"],
                {"user": "login", "key": "API key", "system": "LedgerStudio"}.get(
                    r["actor_kind"], r["actor_kind"]
                ),
                r["ip"],
                r["action"],
                r["object_type"],
                r["object_id"],
                r["before"] or "",
                r["after"] or "",
            ]
            for r in rows
        ),
    )


def accountant_pack(conn: sqlite3.Connection, date_from: str, date_to: str) -> bytes:
    """Everything above for one period, in a zip with a short README."""
    org = conn.execute("SELECT name, tax_basis, currency FROM organisation WHERE id = 1").fetchone()
    parts: dict[str, Callable[[], str]] = {
        "profit-and-loss.csv": lambda: profit_loss(conn, date_from, date_to),
        "balance-sheet.csv": lambda: balance_sheet(conn, date_to),
        "trial-balance.csv": lambda: trial_balance(conn, date_to),
        "general-ledger.csv": lambda: general_ledger(conn, date_from, date_to),
        "journal.csv": lambda: journal(conn, date_from, date_to),
        "tax-summary.csv": lambda: tax(conn, date_from, date_to),
        "tax-detail.csv": lambda: tax_detail(conn, date_from, date_to),
        "contacts.csv": lambda: contacts(conn),
        "audit-trail.csv": lambda: audit_trail(conn, date_from, date_to),
    }
    readme = (
        f"{org['name']}: books from {date_from} to {date_to}, exported from LedgerStudio.\n\n"
        f"Amounts are in {org['currency']}. The tax summary uses the {org['tax_basis']} basis;\n"
        "tax-detail.csv lists every taxed line dated in the period.\n\n"
        "profit-and-loss.csv   income and expenses for the period\n"
        "balance-sheet.csv     at the end of the period\n"
        "trial-balance.csv     at the end of the period\n"
        "general-ledger.csv    each account: opening balance, lines, running balance\n"
        "journal.csv           every entry, line by line\n"
        "tax-summary.csv       the return's boxes, tax by component and by tax code\n"
        "tax-detail.csv        the lines behind the tax summary\n"
        "contacts.csv          customers and suppliers\n"
        "audit-trail.csv       every change in the period: who, when, from where, before and after\n"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("README.txt", readme)
        for name, build in parts.items():
            archive.writestr(name, "﻿" + build())  # the BOM tells Excel the file is UTF-8
    return buffer.getvalue()
