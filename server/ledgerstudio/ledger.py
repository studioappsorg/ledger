"""The posting engine: the only code that writes to the journal.

Every rule that keeps the books trustworthy lives here, so no later feature
(invoices, bills, bank matching) can bypass it:

* an entry has at least two lines and its debits equal its credits;
* amounts are whole cents, each line either a debit or a credit;
* every account exists and is not archived;
* nothing is dated on or before the lock date;
* entries are numbered 1, 2, 3 ... with no gaps;
* posted entries never change: a mistake is fixed with a reversing entry.

Callers run these functions inside a write transaction (`db.transaction`), so an
entry, its lines and its audit record are saved together or not at all.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any

from . import audit, money
from .auth import Principal
from .db import now
from .errors import ProblemError, not_found
from .ids import new_id


@dataclass(frozen=True, slots=True)
class Line:
    account: str
    """Account id (acc_...) or code."""
    debit: int = 0
    """Cents."""
    credit: int = 0
    """Cents."""
    description: str = ""
    tax_code: str | None = None
    """On a net line: the tax code it was charged under."""
    tax_component: str | None = None
    """On a tax line: the component (GST, WET, STATE ...) it records."""
    tax_base: int | None = None
    """On a tax line: the cents the tax was charged on."""
    net_line_no: int | None = None
    """On a tax line: the net line it belongs to."""


# ---------------------------------------------------------------------------
# Lock date


def locked_through(conn: sqlite3.Connection) -> str | None:
    value: str | None = conn.execute("SELECT locked_through FROM organisation WHERE id = 1").fetchone()[0]
    return value


def check_open(conn: sqlite3.Connection, date: str) -> None:
    lock = locked_through(conn)
    if lock is not None and date <= lock:
        raise ProblemError(
            409,
            "period-locked",
            "That date is locked",
            f"The books are locked up to and including {lock}. Use a later date, "
            "or ask the owner to move the lock date.",
            locked_through=lock,
        )


# ---------------------------------------------------------------------------
# Accounts


def find_account(conn: sqlite3.Connection, ref: str) -> sqlite3.Row:
    """An account by id or by code."""
    column = "id" if ref.startswith("acc_") else "code"
    row: sqlite3.Row | None = conn.execute(f"SELECT * FROM accounts WHERE {column} = ?", (ref,)).fetchone()
    if row is None:
        raise ProblemError(422, "unknown-account", "Unknown account", f"No account with id or code {ref}.")
    return row


# ---------------------------------------------------------------------------
# Posting


def _validate(lines: list[Line]) -> None:
    if len(lines) < 2:
        raise ProblemError(422, "unbalanced", "An entry needs at least two lines", None)
    for number, line in enumerate(lines, start=1):
        if line.debit < 0 or line.credit < 0 or (line.debit > 0) == (line.credit > 0):
            raise ProblemError(
                422,
                "bad-line",
                "Each line needs a debit or a credit",
                f"Line {number} must have either a debit or a credit greater than zero, not both.",
            )
    debits = sum(line.debit for line in lines)
    credits = sum(line.credit for line in lines)
    if debits != credits:
        raise ProblemError(
            422,
            "unbalanced",
            "Debits and credits don't match",
            f"Debits total {money.format(debits)} and credits total {money.format(credits)}.",
            difference=money.format(debits - credits),
        )


def post(
    conn: sqlite3.Connection,
    actor: Principal,
    *,
    date: str,
    lines: list[Line],
    memo: str = "",
    source_type: str = "manual",
    source_id: str | None = None,
    reverses_id: str | None = None,
    allow_archived: bool = False,
) -> str:
    """Record a balanced entry and return its id. Must run inside a write transaction.

    `allow_archived` is only for reversals: undoing an old entry must work even if one
    of its accounts has since been archived.
    """
    _validate(lines)
    check_open(conn, date)

    resolved = []
    for number, line in enumerate(lines, start=1):
        account = find_account(conn, line.account)
        if account["archived_at"] is not None and not allow_archived:
            raise ProblemError(
                422,
                "archived-account",
                "Account is archived",
                f"Line {number} uses {account['code']} {account['name']}, which is archived.",
            )
        resolved.append((account["id"], line))

    entry_id = new_id("entry")
    number = conn.execute("SELECT COALESCE(MAX(number), 0) + 1 FROM journal_entries").fetchone()[0]
    conn.execute(
        "INSERT INTO journal_entries"
        " (id, number, date, memo, source_type, source_id, reverses_id, created_by, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (entry_id, number, date, memo, source_type, source_id, reverses_id, actor.id, now()),
    )
    conn.executemany(
        "INSERT INTO journal_lines (id, entry_id, line_no, account_id, debit, credit, description,"
        " tax_code, tax_component, tax_base, net_line_no) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                new_id("line"),
                entry_id,
                line_no,
                account_id,
                line.debit,
                line.credit,
                line.description,
                line.tax_code,
                line.tax_component,
                line.tax_base,
                line.net_line_no,
            )
            for line_no, (account_id, line) in enumerate(resolved, start=1)
        ],
    )
    audit.record(conn, actor, "journal.post", "journal_entry", entry_id, after=get_entry(conn, entry_id))
    return entry_id


def reverse(conn: sqlite3.Connection, actor: Principal, entry_id: str, *, date: str, memo: str = "") -> str:
    """Post the mirror image of an entry (debits become credits) and link the two."""
    original = conn.execute("SELECT * FROM journal_entries WHERE id = ?", (entry_id,)).fetchone()
    if original is None:
        raise not_found("Journal entry", entry_id)
    if original["reversed_by_id"] is not None:
        raise ProblemError(
            409, "already-reversed", "Already reversed", f"Entry {original['number']} was already reversed."
        )
    if original["reverses_id"] is not None:
        raise ProblemError(
            409,
            "is-reversal",
            "This entry is a reversal",
            "Post a new entry instead of reversing a reversal.",
        )
    if date < original["date"]:
        raise ProblemError(
            422,
            "bad-date",
            "Reversal dated too early",
            "A reversal can't be dated before the entry it reverses.",
        )
    lines = [
        Line(
            account=row["account_id"],
            debit=row["credit"],
            credit=row["debit"],
            description=row["description"],
            tax_code=row["tax_code"],
            tax_component=row["tax_component"],
            tax_base=row["tax_base"],
            net_line_no=row["net_line_no"],
        )
        for row in conn.execute(
            "SELECT * FROM journal_lines WHERE entry_id = ? ORDER BY line_no", (entry_id,)
        ).fetchall()
    ]
    reversal_id = post(
        conn,
        actor,
        date=date,
        lines=lines,
        memo=memo or f"Reversal of entry {original['number']}",
        source_type=original["source_type"],
        source_id=original["source_id"],
        reverses_id=entry_id,
        allow_archived=True,
    )
    conn.execute("UPDATE journal_entries SET reversed_by_id = ? WHERE id = ?", (reversal_id, entry_id))
    return reversal_id


# ---------------------------------------------------------------------------
# Reading


def _line(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "line_no": row["line_no"],
        "account": {"id": row["account_id"], "code": row["code"], "name": row["name"]},
        "debit": money.format(row["debit"]) if row["debit"] else None,
        "credit": money.format(row["credit"]) if row["credit"] else None,
        "description": row["description"],
        "tax_code": row["tax_code"],
        "tax": (
            {
                "component": row["tax_component"],
                "base": money.format(row["tax_base"]),
                "net_line_no": row["net_line_no"],
            }
            if row["tax_component"]
            else None
        ),
    }


def entry_dict(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    lines = conn.execute(
        "SELECT l.*, a.code, a.name FROM journal_lines l JOIN accounts a ON a.id = l.account_id"
        " WHERE l.entry_id = ? ORDER BY l.line_no",
        (row["id"],),
    ).fetchall()
    total = sum(line["debit"] for line in lines)
    return {
        "id": row["id"],
        "number": row["number"],
        "date": row["date"],
        "memo": row["memo"],
        "source": {"type": row["source_type"], "id": row["source_id"]},
        "reverses_id": row["reverses_id"],
        "reversed_by_id": row["reversed_by_id"],
        "total": money.format(total),
        "lines": [_line(line) for line in lines],
        "created_by": row["created_by"],
        "created_at": row["created_at"],
    }


def get_entry(conn: sqlite3.Connection, entry_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM journal_entries WHERE id = ?", (entry_id,)).fetchone()
    if row is None:
        raise not_found("Journal entry", entry_id)
    return entry_dict(conn, row)


# ---------------------------------------------------------------------------
# Reports and checks

NORMAL_DEBIT = frozenset({"asset", "expense"})
"""Account types whose balance is normally a debit; the rest are normally credits."""


def trial_balance(conn: sqlite3.Connection, as_at: str) -> dict[str, Any]:
    """Every account with postings up to `as_at`, its debit or credit balance, and the totals."""
    rows = conn.execute(
        "SELECT a.id, a.code, a.name, a.type, SUM(l.debit) AS debits, SUM(l.credit) AS credits"
        " FROM journal_lines l"
        " JOIN journal_entries e ON e.id = l.entry_id"
        " JOIN accounts a ON a.id = l.account_id"
        " WHERE e.date <= ?"
        " GROUP BY a.id ORDER BY a.code",
        (as_at,),
    ).fetchall()
    accounts = []
    total_debit = total_credit = 0
    for row in rows:
        net = row["debits"] - row["credits"]
        if net == 0:
            continue
        debit, credit = (net, 0) if net > 0 else (0, -net)
        total_debit += debit
        total_credit += credit
        accounts.append(
            {
                "account": {"id": row["id"], "code": row["code"], "name": row["name"], "type": row["type"]},
                "debit": money.format(debit) if debit else None,
                "credit": money.format(credit) if credit else None,
            }
        )
    return {
        "as_at": as_at,
        "accounts": accounts,
        "total_debit": money.format(total_debit),
        "total_credit": money.format(total_credit),
        "balanced": total_debit == total_credit,
    }


def integrity_problems(conn: sqlite3.Connection) -> list[str]:
    """Checks the whole journal from scratch. An empty list means the books are sound."""
    problems = []
    for row in conn.execute(
        "SELECT e.number, SUM(l.debit) AS d, SUM(l.credit) AS c, COUNT(l.id) AS n"
        " FROM journal_entries e LEFT JOIN journal_lines l ON l.entry_id = e.id"
        " GROUP BY e.id HAVING d IS NULL OR d != c OR n < 2"
    ):
        problems.append(f"Entry {row['number']} does not balance or has fewer than two lines.")
    total = conn.execute(
        "SELECT COALESCE(SUM(debit), 0) - COALESCE(SUM(credit), 0) FROM journal_lines"
    ).fetchone()[0]
    if total != 0:
        problems.append(f"The trial balance is out by {money.format(total)}.")
    count, highest = conn.execute("SELECT COUNT(*), COALESCE(MAX(number), 0) FROM journal_entries").fetchone()
    if count != highest:
        problems.append(f"Entry numbers have gaps: {count} entries but the highest number is {highest}.")
    for row in conn.execute(
        "SELECT e.number FROM journal_entries e JOIN journal_entries r ON r.id = e.reversed_by_id"
        " WHERE r.reverses_id IS NOT e.id"
    ):
        problems.append(f"Entry {row['number']} points to a reversal that doesn't point back.")
    return problems
