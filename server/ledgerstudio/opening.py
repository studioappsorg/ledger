"""Opening balances, for books switching from another system (or a spreadsheet).

On the switch date the old system's trial balance comes across as one journal entry, dated the
day before. Customers' and suppliers' unpaid invoices and bills come across one by one, so they
can be paid, chased and aged as usual; receivable and payable on the trial balance are their
totals. Each posts against an "Opening balances" equity account, which nets to zero.

Tax: these entries carry no tax codes, so nothing here lands on a tax return. Whatever the old
system reported stays reported; on the cash basis, tax on invoices and bills still unpaid at the
switch is not picked up when they're paid (the screen says so).

While nothing has been paid or credited against them, the whole lot can be undone and entered
again.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date as Date
from datetime import timedelta
from typing import Any

from . import audit, documents, ledger, money
from .auth import Principal
from .db import now
from .errors import ProblemError
from .ids import new_id

SETTING = "opening_balances"
SOURCE = "opening_balances"
ROLE = "opening_balance"


def get(conn: sqlite3.Connection) -> dict[str, Any] | None:
    row = conn.execute("SELECT value FROM settings WHERE name = ?", (SETTING,)).fetchone()
    return json.loads(row["value"]) if row else None


def _save(conn: sqlite3.Connection, value: dict[str, Any] | None) -> None:
    if value is None:
        conn.execute("DELETE FROM settings WHERE name = ?", (SETTING,))
        return
    conn.execute(
        "INSERT INTO settings (name, value, updated_at) VALUES (?, ?, ?)"
        " ON CONFLICT (name) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
        (SETTING, json.dumps(value), now()),
    )


def balances_date(switch_date: str) -> str:
    """Opening balances are as at the end of the day before the switch."""
    return (Date.fromisoformat(switch_date) - timedelta(days=1)).isoformat()


def clearing_account(conn: sqlite3.Connection) -> sqlite3.Row:
    """The "Opening balances" equity account, made the first time it's needed."""
    row = conn.execute("SELECT * FROM accounts WHERE role = ?", (ROLE,)).fetchone()
    if row:
        found: sqlite3.Row = row
        return found
    code = next(
        c
        for c in ("3900", "3990", "3999", "39000", "OB")
        if not conn.execute("SELECT 1 FROM accounts WHERE code = ?", (c,)).fetchone()
    )
    moment = now()
    account_id = new_id("account")
    conn.execute(
        "INSERT INTO accounts (id, code, name, type, description, role, created_at, updated_at)"
        " VALUES (?, ?, 'Opening balances', 'equity', ?, ?, ?, ?)",
        (
            account_id,
            code,
            "Where opening balances meet when switching to LedgerStudio. It should always total zero.",
            ROLE,
            moment,
            moment,
        ),
    )
    created: sqlite3.Row = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
    return created


def _contact(conn: sqlite3.Connection, ref: str, kind: str) -> str:
    """A contact id from an id or a name; a new name becomes a new contact."""
    row = conn.execute(
        "SELECT id, kind FROM contacts WHERE id = ? OR (name = ? COLLATE NOCASE AND archived_at IS NULL)"
        " ORDER BY id = ? DESC LIMIT 1",
        (ref, ref, ref),
    ).fetchone()
    if row:
        if row["kind"] not in (kind, "both"):
            conn.execute("UPDATE contacts SET kind = 'both', updated_at = ? WHERE id = ?", (now(), row["id"]))
        return str(row["id"])
    contact_id = new_id("contact")
    moment = now()
    conn.execute(
        "INSERT INTO contacts (id, name, kind, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
        (contact_id, ref.strip(), kind, moment, moment),
    )
    return contact_id


def post(
    conn: sqlite3.Connection,
    actor: Principal,
    *,
    switch_date: str,
    lines: list[dict[str, Any]],
    invoices: list[dict[str, Any]],
    bills: list[dict[str, Any]],
    lock: bool,
) -> dict[str, Any]:
    """Bring in the opening balances. Runs inside a write transaction.

    `lines`: [{account, debit, credit}] (money strings) for every account except receivable and
    payable. `invoices` / `bills`: [{contact, number, date, due_date, amount}].
    """
    if get(conn):
        raise ProblemError(
            409, "already-entered", "Opening balances are already in", "Undo them first to enter them again."
        )
    as_at = balances_date(switch_date)
    # Ignoring opening balances entered before and undone (they and their reversals stay).
    earlier = conn.execute(
        "SELECT COUNT(*) FROM journal_entries e WHERE e.date <= ? AND e.source_type != ?"
        " AND NOT EXISTS (SELECT 1 FROM journal_entries o WHERE o.id = e.reverses_id AND o.source_type = ?)",
        (as_at, SOURCE, SOURCE),
    ).fetchone()[0]
    if earlier:
        raise ProblemError(
            409,
            "entries-before",
            "There are entries before the switch date",
            f"{earlier} entr{'y is' if earlier == 1 else 'ies are'} dated on or before {as_at}. Opening"
            " balances must come first: choose an earlier switch date, or void those entries.",
        )
    receivable = documents.role_account(conn, "receivable")
    payable = documents.role_account(conn, "payable")
    clearing = clearing_account(conn)

    journal: list[ledger.Line] = []
    for line in lines:
        account = ledger.find_account(conn, str(line["account"]))
        if account["id"] in (receivable["id"], payable["id"], clearing["id"]):
            raise ProblemError(
                422,
                "control-account",
                f"{account['name']} comes from the invoices and bills",
                "List what customers and suppliers still owe instead; their totals are used.",
            )
        debit = money.parse(str(line.get("debit") or "0"))
        credit = money.parse(str(line.get("credit") or "0"))
        if debit and credit:
            debit, credit = max(debit - credit, 0), max(credit - debit, 0)
        if debit or credit:
            journal.append(ledger.Line(account["id"], debit, credit, "Opening balance"))

    owed_to_us = sum(money.parse(str(d["amount"])) for d in invoices)
    we_owe = sum(money.parse(str(d["amount"])) for d in bills)
    debits = sum(line.debit for line in journal) + owed_to_us
    credits = sum(line.credit for line in journal) + we_owe
    if debits != credits:
        raise ProblemError(
            422,
            "out-of-balance",
            "The opening balances don't balance",
            f"Debits come to {money.format(debits)} and credits to {money.format(credits)}: a difference of"
            f" {money.format(abs(debits - credits))}. Check them against the old system's trial balance.",
        )
    if not journal and not invoices and not bills:
        raise ProblemError(422, "nothing", "Nothing to bring in", None)

    entry_ids: list[str] = []
    net = owed_to_us - we_owe  # the documents' side of the trial balance, through the clearing account
    if journal:
        if net:
            journal.append(
                ledger.Line(
                    clearing["id"], net if net > 0 else 0, -net if net < 0 else 0, "Receivable and payable"
                )
            )
        entry_ids.append(
            ledger.post(conn, actor, date=as_at, lines=journal, memo="Opening balances", source_type=SOURCE)
        )

    made: list[str] = []
    for kind_name, items in (("invoice", invoices), ("bill", bills)):
        kind = documents.KINDS[kind_name]
        control = receivable if kind_name == "invoice" else payable
        for item in items:
            amount = money.parse(str(item["amount"]))
            if amount <= 0:
                raise ProblemError(422, "bad-amount", "Amounts owing must be more than zero", None)
            contact_id = _contact(
                conn, str(item["contact"]), "customer" if kind_name == "invoice" else "supplier"
            )
            name = conn.execute("SELECT name FROM contacts WHERE id = ?", (contact_id,)).fetchone()["name"]
            number = str(item.get("number") or "").strip()
            label = f"Opening {kind.label.lower()} {number}".strip() + f" · {name}"
            sale = kind_name == "invoice"
            entry_id = ledger.post(
                conn,
                actor,
                date=as_at,
                lines=[
                    ledger.Line(control["id"], amount if sale else 0, 0 if sale else amount, label),
                    ledger.Line(clearing["id"], 0 if sale else amount, amount if sale else 0, label),
                ],
                memo=label,
                source_type=SOURCE,
            )
            entry_ids.append(entry_id)
            document_id = new_id("document")
            moment = now()
            when = str(item.get("date") or as_at)
            conn.execute(
                "INSERT INTO documents (id, kind, status, contact_id, date, due_date, reference, subtotal,"
                " tax, total, notes, entry_id, approved_at, opening, created_by, created_at, updated_at)"
                " VALUES (?, ?, 'approved', ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, 1, ?, ?, ?)",
                (
                    document_id,
                    kind_name,
                    contact_id,
                    when,
                    item.get("due_date") or when,
                    number,
                    amount,
                    amount,
                    "Brought across from the old system: the amount still owing on the switch date.",
                    entry_id,
                    moment,
                    actor.id,
                    moment,
                    moment,
                ),
            )
            conn.execute(
                "INSERT INTO document_lines (document_id, line_no, description, quantity, unit_price,"
                " account_id, tax_code, amount, net, tax) VALUES (?, 1, ?, '1', ?, ?, NULL, ?, ?, 0)",
                (
                    document_id,
                    "Still owing when switching to LedgerStudio",
                    amount,
                    clearing["id"],
                    amount,
                    amount,
                ),
            )
            made.append(document_id)

    record: dict[str, Any] = {
        "switch_date": switch_date,
        "as_at": as_at,
        "entry_ids": entry_ids,
        "document_ids": made,
        "entered_at": now(),
        "entered_by": actor.name,
    }
    _save(conn, record)
    locked_before = ledger.locked_through(conn)
    if lock and (locked_before is None or locked_before < as_at):
        conn.execute("UPDATE organisation SET locked_through = ? WHERE id = 1", (as_at,))
        record["locked"] = True
        _save(conn, record)
    audit.record(
        conn,
        actor,
        "opening.enter",
        "opening_balances",
        "opening",
        after={
            "switch_date": switch_date,
            "accounts": len([line for line in journal if line.account != clearing["id"]]),
            "invoices": len(invoices),
            "owed_to_us": money.format(owed_to_us),
            "bills": len(bills),
            "we_owe": money.format(we_owe),
            "locked": bool(record.get("locked")),
        },
    )
    return record


def undo(conn: sqlite3.Connection, actor: Principal) -> None:
    """Take the opening balances back out (reversed, never deleted). Only while nothing has
    been paid or credited against the invoices and bills brought in. Runs inside a write
    transaction."""
    record = get(conn)
    if not record:
        raise ProblemError(404, "nothing-to-undo", "No opening balances to undo", None)
    used = (
        conn.execute(
            "SELECT COUNT(*) FROM allocations WHERE document_id IN"
            f" ({', '.join('?' * len(record['document_ids']))})",
            record["document_ids"],
        ).fetchone()[0]
        if record["document_ids"]
        else 0
    )
    if used:
        raise ProblemError(
            409,
            "in-use",
            "Already in use",
            "Payments or credits have been recorded against invoices or bills brought in. Correct them"
            " with a journal entry instead.",
        )
    if record.get("locked") and ledger.locked_through(conn) == record["as_at"]:
        conn.execute("UPDATE organisation SET locked_through = NULL WHERE id = 1")
    ledger.check_open(conn, record["as_at"])
    moment = now()
    for document_id in record["document_ids"]:
        conn.execute(
            "UPDATE documents SET status = 'void', voided_at = ?, updated_at = ? WHERE id = ?",
            (moment, moment, document_id),
        )
    for entry_id in record["entry_ids"]:
        ledger.reverse(conn, actor, entry_id, date=record["as_at"], memo="Undo opening balances")
    _save(conn, None)
    audit.record(conn, actor, "opening.undo", "opening_balances", "opening", before=record)


def summary(conn: sqlite3.Connection) -> dict[str, Any]:
    """What's been brought in, for the screen."""
    record = get(conn)
    if not record:
        return {"entered": False}
    docs = (
        conn.execute(
            f"SELECT * FROM documents WHERE id IN ({', '.join('?' * len(record['document_ids']))})",
            record["document_ids"],
        ).fetchall()
        if record["document_ids"]
        else []
    )
    used = any(documents.balance(conn, d) != d["total"] for d in docs)
    return {
        "entered": True,
        "switch_date": record["switch_date"],
        "as_at": record["as_at"],
        "entered_at": record["entered_at"],
        "entered_by": record["entered_by"],
        "invoices": sum(1 for d in docs if d["kind"] == "invoice"),
        "bills": sum(1 for d in docs if d["kind"] == "bill"),
        "can_undo": not used,
    }
