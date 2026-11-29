"""Reports: profit and loss, balance sheet, the GST / sales tax worksheet, and the US
1099-NEC and Schedule C summaries. Every figure is a query over the journal.
"""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from datetime import date as Date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from . import money, packs

# ---------------------------------------------------------------------------
# Years


def year_start(conn: sqlite3.Connection, as_at: str) -> str:
    """The first day of the financial year that `as_at` falls in."""
    org = conn.execute("SELECT year_end_month, year_end_day FROM organisation WHERE id = 1").fetchone()
    day = Date.fromisoformat(as_at)

    def end_in(year: int) -> Date:
        month, dom = org["year_end_month"], org["year_end_day"]
        while True:
            try:
                return Date(year, month, dom)
            except ValueError:  # 29 February in a non-leap year
                dom -= 1

    end = end_in(day.year)
    if day > end:
        end = end_in(day.year + 1)
    previous = end_in(end.year - 1)
    return Date.fromordinal(previous.toordinal() + 1).isoformat()


# ---------------------------------------------------------------------------
# Profit and loss, balance sheet


def _balances(
    conn: sqlite3.Connection, types: tuple[str, ...], date_from: str | None, date_to: str
) -> list[sqlite3.Row]:
    params: list[Any] = [*types, date_to]
    since = ""
    if date_from:
        since = " AND e.date >= ?"
        params.append(date_from)
    return conn.execute(
        "SELECT a.id, a.code, a.name, a.type, a.report_line, SUM(l.debit - l.credit) AS net"
        " FROM journal_lines l JOIN journal_entries e ON e.id = l.entry_id JOIN accounts a ON a.id = l.account_id"
        f" WHERE a.type IN ({','.join('?' for _ in types)}) AND e.date <= ?{since}"
        " GROUP BY a.id HAVING net != 0 ORDER BY a.code",
        params,
    ).fetchall()


def _row(row: sqlite3.Row, amount: int) -> dict[str, Any]:
    return {
        "account": {"id": row["id"], "code": row["code"], "name": row["name"]},
        "amount": money.format(amount),
    }


def profit_loss(conn: sqlite3.Connection, date_from: str, date_to: str) -> dict[str, Any]:
    rows = _balances(conn, ("income", "expense"), date_from, date_to)
    income = [(row, -row["net"]) for row in rows if row["type"] == "income"]
    expenses = [(row, row["net"]) for row in rows if row["type"] == "expense"]
    total_income = sum(amount for _, amount in income)
    total_expenses = sum(amount for _, amount in expenses)
    return {
        "from": date_from,
        "to": date_to,
        "income": [_row(row, amount) for row, amount in income],
        "expenses": [_row(row, amount) for row, amount in expenses],
        "total_income": money.format(total_income),
        "total_expenses": money.format(total_expenses),
        "net_profit": money.format(total_income - total_expenses),
    }


def balance_sheet(conn: sqlite3.Connection, as_at: str) -> dict[str, Any]:
    """Assets = liabilities + equity. Profit from earlier years shows as retained earnings,
    this year's as current year earnings; neither needs a closing entry."""
    start = year_start(conn, as_at)
    rows = _balances(conn, ("asset", "liability", "equity"), None, as_at)
    before = conn.execute(
        "SELECT COALESCE(SUM(l.credit - l.debit), 0) FROM journal_lines l JOIN journal_entries e ON e.id = l.entry_id"
        " JOIN accounts a ON a.id = l.account_id WHERE a.type IN ('income', 'expense') AND e.date < ?",
        (start,),
    ).fetchone()[0]
    this_year = conn.execute(
        "SELECT COALESCE(SUM(l.credit - l.debit), 0) FROM journal_lines l JOIN journal_entries e ON e.id = l.entry_id"
        " JOIN accounts a ON a.id = l.account_id WHERE a.type IN ('income', 'expense') AND e.date >= ? AND e.date <= ?",
        (start, as_at),
    ).fetchone()[0]
    assets = [(row, row["net"]) for row in rows if row["type"] == "asset"]
    liabilities = [(row, -row["net"]) for row in rows if row["type"] == "liability"]
    equity_rows = [(row, -row["net"]) for row in rows if row["type"] == "equity"]
    equity = [_row(row, amount) for row, amount in equity_rows]
    if before:
        equity.append(
            {"account": None, "label": "Retained earnings from earlier years", "amount": money.format(before)}
        )
    if this_year:
        equity.append({"account": None, "label": "Current year earnings", "amount": money.format(this_year)})
    total_assets = sum(a for _, a in assets)
    total_liabilities = sum(a for _, a in liabilities)
    total_equity = sum(a for _, a in equity_rows) + before + this_year
    return {
        "as_at": as_at,
        "year_start": start,
        "assets": [_row(row, amount) for row, amount in assets],
        "liabilities": [_row(row, amount) for row, amount in liabilities],
        "equity": equity,
        "total_assets": money.format(total_assets),
        "total_liabilities": money.format(total_liabilities),
        "total_equity": money.format(total_equity),
        "net_assets": money.format(total_assets - total_liabilities),
        "balanced": total_assets == total_liabilities + total_equity,
    }


# ---------------------------------------------------------------------------
# Tax worksheet

_SALE_SOURCES = {"invoice": "sale", "credit_note": "sale", "bill": "purchase", "supplier_credit": "purchase"}
_DOCUMENT_SOURCES = tuple(_SALE_SOURCES)


def _entry_side(conn: sqlite3.Connection, entry: sqlite3.Row, line: sqlite3.Row) -> str:
    source = entry["source_type"]
    if source in _SALE_SOURCES:
        return _SALE_SOURCES[source]
    if source == "transaction":
        direction = conn.execute(
            "SELECT direction FROM transactions WHERE id = ?", (entry["source_id"],)
        ).fetchone()
        if direction is not None:
            return "sale" if direction[0] == "in" else "purchase"
    account_type = conn.execute("SELECT type FROM accounts WHERE id = ?", (line["account_id"],)).fetchone()[0]
    return "sale" if account_type == "income" else "purchase"


def _taxed_lines(conn: sqlite3.Connection, entry_id: str) -> list[dict[str, Any]]:
    """Each taxed net line of an entry, with its tax lines, as signed amounts: positive in the
    entry's normal direction (a sale's credit, a purchase's debit)."""
    entry = conn.execute("SELECT * FROM journal_entries WHERE id = ?", (entry_id,)).fetchone()
    lines = conn.execute(
        "SELECT * FROM journal_lines WHERE entry_id = ? ORDER BY line_no", (entry_id,)
    ).fetchall()
    out = []
    for line in lines:
        if not line["tax_code"]:
            continue
        side = _entry_side(conn, entry, line)
        sign = 1 if side == "sale" else -1
        net = sign * (line["credit"] - line["debit"])
        taxes: dict[str, int] = {}
        for tax_line in lines:
            if tax_line["net_line_no"] == line["line_no"] and tax_line["tax_component"]:
                taxes[tax_line["tax_component"]] = taxes.get(tax_line["tax_component"], 0) + sign * (
                    tax_line["credit"] - tax_line["debit"]
                )
        out.append({"side": side, "code": line["tax_code"], "net": net, "taxes": taxes, "entry_id": entry_id})
    return out


def _cash_weights(conn: sqlite3.Connection, date_from: str, date_to: str) -> list[tuple[str, Decimal]]:
    """On the cash (payments) basis, a document counts in the period its money moves:
    the share of it paid or credited in the period."""
    weights: list[tuple[str, Decimal]] = []
    allocations = conn.execute(
        "SELECT a.*, d.entry_id, d.total, d.kind FROM allocations a JOIN documents d ON d.id = a.document_id"
        " LEFT JOIN payments p ON p.id = a.payment_id LEFT JOIN documents c ON c.id = a.credit_id"
        " WHERE a.date BETWEEN ? AND ? AND (p.id IS NULL OR p.voided_at IS NULL) AND (c.id IS NULL OR c.status != 'void')",
        (date_from, date_to),
    ).fetchall()
    for row in allocations:
        if row["total"]:
            weights.append((row["entry_id"], Decimal(row["amount"]) / Decimal(row["total"])))
        if row["credit_id"]:
            credit = conn.execute(
                "SELECT entry_id, total FROM documents WHERE id = ?", (row["credit_id"],)
            ).fetchone()
            if credit["total"]:
                weights.append((credit["entry_id"], Decimal(row["amount"]) / Decimal(credit["total"])))
    return weights


def tax_worksheet(
    conn: sqlite3.Connection, date_from: str, date_to: str, basis: str | None = None
) -> dict[str, Any]:
    org = conn.execute("SELECT * FROM organisation WHERE id = 1").fetchone()
    basis = basis or org["tax_basis"]
    cash = basis in ("cash", "payments")
    codes = {
        row["code"]: json.loads(row["boxes"]) for row in conn.execute("SELECT code, boxes FROM tax_codes")
    }
    pack_tax = packs.get(org["pack"])["tax"] if org["pack"] else {}
    labels = {
        box: packs.fill(label, packs.tax_name(org)) for box, label in pack_tax.get("box_labels", {}).items()
    }
    # Taxes filed on another return (Canada's PST and QST) are shown in their own boxes,
    # but not added into this return's totals.
    on_return = set(pack_tax.get("return_components", [])) or None
    regions: list[dict[str, Any]] = packs.get(org["pack"]).get("regions", []) if org["pack"] else []
    region: dict[str, Any] = next((r for r in regions if r["code"] == org["region"]), {})
    regional = set(pack_tax.get("regional_boxes", [])) - set(region.get("boxes", []))

    # (entry, weight) pairs to count
    counted: list[tuple[str, Decimal]] = []
    for entry in conn.execute(
        "SELECT id, source_type FROM journal_entries WHERE date BETWEEN ? AND ?", (date_from, date_to)
    ).fetchall():
        if cash and entry["source_type"] in _DOCUMENT_SOURCES:
            continue  # counted when paid
        counted.append((entry["id"], Decimal(1)))
    if cash:
        counted += _cash_weights(conn, date_from, date_to)

    boxes: dict[str, Decimal] = defaultdict(Decimal)
    components: dict[str, dict[str, Decimal]] = defaultdict(
        lambda: {"sales": Decimal(0), "purchases": Decimal(0)}
    )
    by_code: dict[tuple[str, str], dict[str, Decimal]] = defaultdict(
        lambda: {"net": Decimal(0), "tax": Decimal(0)}
    )
    for entry_id, weight in counted:
        for line in _taxed_lines(conn, entry_id):
            side_key = "sales" if line["side"] == "sale" else "purchases"
            net = Decimal(line["net"]) * weight
            tax_total = Decimal(sum(line["taxes"].values())) * weight
            by_code[(side_key, line["code"])]["net"] += net
            by_code[(side_key, line["code"])]["tax"] += tax_total
            for component, amount in line["taxes"].items():
                components[component][side_key] += Decimal(amount) * weight
            for box, what in codes.get(line["code"], {}).get(side_key, {}).items():
                if what == "gross":
                    boxes[box] += net + tax_total
                elif what == "net":
                    boxes[box] += net
                elif what == "tax":
                    boxes[box] += tax_total
                elif what.startswith("tax:"):
                    boxes[box] += Decimal(line["taxes"].get(what[4:], 0)) * weight

    def cents(value: Decimal) -> str:
        return money.format(int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP)))

    counted_components = [c for code, c in components.items() if on_return is None or code in on_return]
    collected = sum((c["sales"] for c in counted_components), Decimal(0))
    paid = sum((c["purchases"] for c in counted_components), Decimal(0))
    ordered = [
        box
        for box in list(labels) + sorted(set(boxes) - set(labels))
        if box not in regional or boxes.get(box)  # another province's box, unless it has figures
    ]
    return {
        "from": date_from,
        "to": date_to,
        "basis": basis,
        "boxes": [
            {"box": box, "label": labels.get(box, box), "amount": cents(boxes.get(box, Decimal(0)))}
            for box in ordered
        ],
        "components": [
            {"component": code, "sales": cents(values["sales"]), "purchases": cents(values["purchases"])}
            for code, values in sorted(components.items())
        ],
        "by_code": [
            {"side": side, "tax_code": code, "net": cents(values["net"]), "tax": cents(values["tax"])}
            for (side, code), values in sorted(by_code.items())
        ],
        "tax_collected": cents(collected),
        "tax_paid": cents(paid),
        "net_payable": cents(collected - paid),
    }


def tax_details(
    conn: sqlite3.Connection, date_from: str, date_to: str, tax_code: str, side: str
) -> list[dict[str, Any]]:
    """The entries behind one tax code's figures in a period (accrual view), for drill-down."""
    out = []
    for entry in conn.execute(
        "SELECT * FROM journal_entries WHERE date BETWEEN ? AND ? ORDER BY date, number", (date_from, date_to)
    ).fetchall():
        for line in _taxed_lines(conn, entry["id"]):
            if line["code"] == tax_code and line["side"] == side:
                out.append(
                    {
                        "entry": {
                            "id": entry["id"],
                            "number": entry["number"],
                            "date": entry["date"],
                            "memo": entry["memo"],
                        },
                        "source": {"type": entry["source_type"], "id": entry["source_id"]},
                        "net": money.format(line["net"]),
                        "tax": money.format(sum(line["taxes"].values())),
                    }
                )
    return out


# ---------------------------------------------------------------------------
# US: 1099-NEC and Schedule C


def threshold_1099(conn: sqlite3.Connection, year: int) -> int:
    org = conn.execute("SELECT pack FROM organisation WHERE id = 1").fetchone()
    rules = packs.get(org["pack"]).get("form_1099", {}) if org["pack"] else {}
    amount = "600.00"
    for rule in sorted(rules.get("thresholds", []), key=lambda r: r["from_year"]):
        if rule["from_year"] <= year:
            amount = rule["amount"]
    return money.parse(amount)


def form_1099(conn: sqlite3.Connection, year: int) -> dict[str, Any]:
    """What was paid in the calendar year to each contractor marked for 1099s: payments of
    their bills plus money out recorded against them. Payments by card or payment app are
    reported by the card company instead and shouldn't be counted; check before filing."""
    start, end = f"{year}-01-01", f"{year}-12-31"
    threshold = threshold_1099(conn, year)
    rows = []
    for contact in conn.execute("SELECT * FROM contacts WHERE is_1099 = 1 ORDER BY name").fetchall():
        paid = conn.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM payments WHERE contact_id = ? AND direction = 'out'"
            " AND voided_at IS NULL AND date BETWEEN ? AND ?",
            (contact["id"], start, end),
        ).fetchone()[0]
        paid += conn.execute(
            "SELECT COALESCE(SUM(total), 0) FROM transactions WHERE contact_id = ? AND direction = 'out'"
            " AND voided_at IS NULL AND date BETWEEN ? AND ?",
            (contact["id"], start, end),
        ).fetchone()[0]
        rows.append(
            {
                "contact": {
                    "id": contact["id"],
                    "name": contact["name"],
                    "tax_id": contact["tax_id"],
                    "address": contact["address"],
                },
                "paid": money.format(paid),
                "needs_1099": paid >= threshold,
                "missing_tax_id": paid >= threshold and not contact["tax_id"],
            }
        )
    return {"year": year, "threshold": money.format(threshold), "contractors": rows}


def schedule_c(conn: sqlite3.Connection, year: int) -> dict[str, Any]:
    """The year's income and expenses grouped by the Schedule C line each account maps to."""
    rows = _balances(conn, ("income", "expense"), f"{year}-01-01", f"{year}-12-31")
    lines: dict[str, dict[str, Any]] = {}
    for row in rows:
        key = row["report_line"] or "Not mapped"
        amount = -row["net"] if row["type"] == "income" else row["net"]
        entry = lines.setdefault(key, {"line": key, "amount": 0, "accounts": []})
        entry["amount"] += amount
        entry["accounts"].append(_row(row, amount))

    def order(key: str) -> tuple[int, str]:
        number = key.replace("Schedule C line ", "")
        digits = "".join(ch for ch in number if ch.isdigit())
        return (int(digits) if digits else 999, number)

    income = sum(-r["net"] for r in rows if r["type"] == "income")
    expenses = sum(r["net"] for r in rows if r["type"] == "expense")
    return {
        "year": year,
        "lines": [
            {**v, "amount": money.format(v["amount"])}
            for k, v in sorted(lines.items(), key=lambda kv: order(kv[0]))
        ],
        "gross_income": money.format(income),
        "total_expenses": money.format(expenses),
        "net_profit": money.format(income - expenses),
    }
