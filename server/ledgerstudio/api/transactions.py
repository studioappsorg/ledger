"""/api/v1/transactions: money in and money out of a bank account with no invoice or bill.

Cash sales, bank fees, donations, owner contributions, a coffee on the card. Each one
posts one journal entry through the posting engine; voiding posts the reversal.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date as Date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request
from pydantic import Field

from .. import audit, ledger, money, tax
from ..auth import Principal
from ..db import now
from ..deps import Db, IdempotencyKey, Paging, ReadKey, WriteKey, fingerprint, run_write
from ..errors import ProblemError, not_found
from ..ids import new_id
from ..schemas import IsoDate, PositiveAmount, Strict
from . import contacts, items

router = APIRouter(prefix="/transactions", tags=["Money in and out"])

Text = Annotated[str, Field(max_length=500)]


class LineIn(Strict):
    account: Annotated[str | None, Field(max_length=40)] = None
    """Account id or code. Optional when an item is given: the item's account is used."""
    item: Annotated[str | None, Field(max_length=40)] = None
    """Item id or code."""
    amount: PositiveAmount
    tax_code: Annotated[str | None, Field(max_length=20)] = None
    """Defaults to the item's or the account's tax code."""
    description: Text = ""


class TransactionIn(Strict):
    direction: Literal["in", "out"]
    date: IsoDate
    bank_account: Annotated[str, Field(min_length=1, max_length=40)]
    contact_id: Annotated[str | None, Field(max_length=40)] = None
    reference: Annotated[str, Field(max_length=100)] = ""
    description: Text = ""
    amounts: Literal["inclusive", "exclusive"] = "inclusive"
    """Bank amounts usually include tax, so inclusive is the default."""
    lines: Annotated[list[LineIn], Field(min_length=1, max_length=200)]


class VoidIn(Strict):
    date: IsoDate | None = None
    """Defaults to the transaction's own date if it's still open, otherwise today."""


def _default_tax_code(conn: sqlite3.Connection, explicit: str | None, fallback: str | None) -> str | None:
    """An explicit code is used as given. A default from the item or account is dropped when
    the organisation isn't registered and the code would charge tax."""
    if explicit:
        return explicit
    if not fallback:
        return None
    if not tax.registered(conn) and json.loads(tax.tax_code(conn, fallback)["components"]):
        return None
    return fallback


def public(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    bank = conn.execute(
        "SELECT id, code, name FROM accounts WHERE id = ?", (row["bank_account_id"],)
    ).fetchone()
    contact = (
        conn.execute("SELECT id, name FROM contacts WHERE id = ?", (row["contact_id"],)).fetchone()
        if row["contact_id"]
        else None
    )
    lines = conn.execute(
        "SELECT t.*, a.code, a.name FROM transaction_lines t JOIN accounts a ON a.id = t.account_id"
        " WHERE t.transaction_id = ? ORDER BY t.line_no",
        (row["id"],),
    ).fetchall()
    return {
        "id": row["id"],
        "direction": row["direction"],
        "date": row["date"],
        "bank_account": {"id": bank["id"], "code": bank["code"], "name": bank["name"]},
        "contact": {"id": contact["id"], "name": contact["name"]} if contact else None,
        "reference": row["reference"],
        "description": row["description"],
        "amounts": row["amounts"],
        "total": money.format(row["total"]),
        "lines": [
            {
                "line_no": line["line_no"],
                "account": {"id": line["account_id"], "code": line["code"], "name": line["name"]},
                "item_id": line["item_id"],
                "description": line["description"],
                "amount": money.format(line["amount"]),
                "tax_code": line["tax_code"],
            }
            for line in lines
        ],
        "entry_id": row["entry_id"],
        "voided": row["voided_at"] is not None,
        "void_entry_id": row["void_entry_id"],
        "created_at": row["created_at"],
    }


def load(conn: sqlite3.Connection, transaction_id: str) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM transactions WHERE id = ?", (transaction_id,)
    ).fetchone()
    if row is None:
        raise not_found("Transaction", transaction_id)
    return row


def record(conn: sqlite3.Connection, key: Principal, body: TransactionIn) -> str:
    """Record money in or out and post it. Returns the transaction's id. Runs inside a write
    transaction; also used when a bank statement line is turned into a transaction."""
    money_in = body.direction == "in"
    bank = ledger.find_account(conn, body.bank_account)
    if not bank["bank"] or bank["archived_at"] is not None:
        raise ProblemError(
            422,
            "not-a-bank-account",
            "Not a bank account",
            f"{bank['code']} {bank['name']} isn't a bank account.",
        )
    if body.contact_id:
        contacts.load(conn, body.contact_id)

    stored: list[tuple[str, str | None, str, int, str | None]] = []
    taxed: list[tax.TaxedLine] = []
    for number, line in enumerate(body.lines, start=1):
        item = items.load(conn, line.item) if line.item else None
        account_id = None
        if line.account:
            account_id = ledger.find_account(conn, line.account)["id"]
        elif item is not None:
            account_id = item["sale_account_id"] if money_in else item["purchase_account_id"]
        if account_id is None:
            raise ProblemError(422, "no-account", "Choose an account", f"Line {number} needs an account.")
        account = ledger.find_account(conn, account_id)
        fallback = (item["sale_tax_code"] if money_in else item["purchase_tax_code"]) if item else None
        code = _default_tax_code(conn, line.tax_code, fallback or account["tax_code"])
        cents = money.parse(line.amount)
        description = line.description or (item["name"] if item else "")
        stored.append((account_id, item["id"] if item else None, description, cents, code))
        taxed.append(
            tax.TaxedLine(
                account_id,
                debit=0 if money_in else cents,
                credit=cents if money_in else 0,
                description=description,
                tax_code=code,
            )
        )

    lines = tax.expand(conn, date=body.date, lines=taxed, inclusive=body.amounts == "inclusive")
    total = sum(line.credit if money_in else line.debit for line in lines)
    bank_line = ledger.Line(
        bank["id"], total if money_in else 0, 0 if money_in else total, body.description or body.reference
    )
    transaction_id = new_id("transaction")
    entry_id = ledger.post(
        conn,
        key,
        date=body.date,
        lines=[*lines, bank_line],  # bank last, so tax lines' net_line_no stays right
        memo=body.description or ("Money in" if money_in else "Money out"),
        source_type="transaction",
        source_id=transaction_id,
    )
    conn.execute(
        "INSERT INTO transactions (id, direction, date, bank_account_id, contact_id, reference,"
        " description, amounts, total, entry_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            transaction_id,
            body.direction,
            body.date,
            bank["id"],
            body.contact_id,
            body.reference,
            body.description,
            body.amounts,
            total,
            entry_id,
            now(),
        ),
    )
    conn.executemany(
        "INSERT INTO transaction_lines (transaction_id, line_no, account_id, item_id, description,"
        " amount, tax_code) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [(transaction_id, n, *values) for n, values in enumerate(stored, start=1)],
    )
    audit.record(
        conn,
        key,
        f"transaction.{body.direction}",
        "transaction",
        transaction_id,
        after=public(conn, load(conn, transaction_id)),
    )
    return transaction_id


@router.get("", summary="List money in and out")
def list_transactions(
    conn: Db,
    _: ReadKey,
    page: Paging,
    date_from: Annotated[IsoDate | None, Query(alias="from")] = None,
    date_to: Annotated[IsoDate | None, Query(alias="to")] = None,
    direction: Literal["in", "out"] | None = None,
) -> dict[str, Any]:
    """Newest first."""
    conditions: list[str] = []
    params: list[Any] = []
    for clause, value in (("date >= ?", date_from), ("date <= ?", date_to), ("direction = ?", direction)):
        if value:
            conditions.append(clause)
            params.append(value)
    if page.after:
        conditions.append("id < ?")
        params.append(page.after)
    where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
    rows = conn.execute(
        f"SELECT * FROM transactions{where} ORDER BY id DESC LIMIT ?", (*params, page.limit + 1)
    ).fetchall()
    return page.result([public(conn, row) for row in rows])


@router.post("", status_code=201, summary="Record money in or out")
def create(
    body: TransactionIn, request: Request, conn: Db, key: WriteKey, idempotency_key: IdempotencyKey = None
) -> Any:
    def action() -> tuple[int, Any]:
        return 201, public(conn, load(conn, record(conn, key, body)))

    return run_write(conn, key, idempotency_key, fingerprint(request, body), action)


@router.get("/{transaction_id}", summary="Get money in or out")
def get(transaction_id: str, conn: Db, _: ReadKey) -> dict[str, Any]:
    return public(conn, load(conn, transaction_id))


@router.post("/{transaction_id}/void", summary="Void money in or out")
def void(transaction_id: str, body: VoidIn, request: Request, conn: Db, key: WriteKey) -> Any:
    """Posts the reversal and marks the transaction void. It stays on record."""

    def action() -> tuple[int, Any]:
        row = load(conn, transaction_id)
        before = public(conn, row)
        if row["voided_at"] is not None:
            raise ProblemError(409, "already-void", "Already void", "This transaction was already voided.")
        when = body.date
        if when is None:
            lock = ledger.locked_through(conn)
            when = row["date"] if lock is None or row["date"] > lock else Date.today().isoformat()
        reversal_id = ledger.reverse(
            conn, key, row["entry_id"], date=when, memo=f"Void: {row['description']}".strip()
        )
        conn.execute(
            "UPDATE transactions SET voided_at = ?, void_entry_id = ? WHERE id = ?",
            (now(), reversal_id, transaction_id),
        )
        after = public(conn, load(conn, transaction_id))
        audit.record(conn, key, "transaction.void", "transaction", transaction_id, before, after)
        return 200, after

    return run_write(conn, key, None, fingerprint(request, body), action)
