"""/api/v1/accounts: the chart of accounts."""

from __future__ import annotations

import sqlite3
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request, Response
from pydantic import Field

from .. import audit, ledger, money, tax
from ..db import now, transaction
from ..deps import Db, IdempotencyKey, ReadKey, WriteKey, fingerprint, run_write
from ..errors import ProblemError, not_found
from ..ids import new_id
from ..schemas import AccountCode, IsoDate, Strict

router = APIRouter(prefix="/accounts", tags=["Accounts"])

AccountType = Literal["asset", "liability", "equity", "income", "expense"]
Name = Annotated[str, Field(min_length=1, max_length=200)]
Description = Annotated[str, Field(max_length=1000)]
TaxCode = Annotated[str, Field(min_length=1, max_length=20)]
ReportLine = Annotated[str, Field(max_length=100)]


class AccountCreate(Strict):
    code: AccountCode
    name: Name
    type: AccountType
    description: Description = ""
    tax_code: TaxCode | None = None
    report_line: ReportLine = ""
    bank: bool = False
    """Money moves through it (a bank account, cash, a card): it can be used for money in
    and out and for bank statement imports. Only asset or liability accounts."""


class AccountUpdate(Strict):
    """The type can't change once an account has postings: it would move history
    between the profit and loss and the balance sheet."""

    code: AccountCode | None = None
    name: Name | None = None
    type: AccountType | None = None
    description: Description | None = None
    tax_code: TaxCode | None = None
    report_line: ReportLine | None = None
    bank: bool | None = None
    archived: bool | None = None


def public(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "type": row["type"],
        "description": row["description"],
        "tax_code": row["tax_code"],
        "report_line": row["report_line"],
        "bank": bool(row["bank"]),
        "role": row["role"],  # what the app posts to it on its own: receivable, payable, stock ...
        "archived": row["archived_at"] is not None,
        "archived_at": row["archived_at"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _load(conn: sqlite3.Connection, account_id: str) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
    if row is None:
        raise not_found("Account", account_id)
    return row


def _used(conn: sqlite3.Connection, account_id: str) -> bool:
    found = conn.execute("SELECT 1 FROM journal_lines WHERE account_id = ? LIMIT 1", (account_id,)).fetchone()
    return found is not None


def _bank_type(bank: bool, type_: str) -> None:
    if bank and type_ not in ("asset", "liability"):
        raise ProblemError(
            422,
            "bad-bank-account",
            "Not a bank account",
            "Bank accounts must be assets (or liabilities for cards).",
        )


def _code_taken(conn: sqlite3.Connection, code: str, except_id: str = "") -> None:
    if conn.execute("SELECT 1 FROM accounts WHERE code = ? AND id != ?", (code, except_id)).fetchone():
        raise ProblemError(
            409, "code-taken", "Code already used", f"Another account already has code {code}."
        )


@router.get("", summary="List accounts")
def list_accounts(
    conn: Db,
    _: ReadKey,
    include_archived: Annotated[bool, Query()] = False,
) -> dict[str, Any]:
    """In code order. The chart of accounts is small, so it isn't paged."""
    sql = "SELECT * FROM accounts" + ("" if include_archived else " WHERE archived_at IS NULL")
    rows = conn.execute(sql + " ORDER BY code").fetchall()
    return {"data": [public(row) for row in rows]}


@router.post("", status_code=201, summary="Create an account")
def create(
    body: AccountCreate, request: Request, conn: Db, key: WriteKey, idempotency_key: IdempotencyKey = None
) -> Any:
    def action() -> tuple[int, Any]:
        _code_taken(conn, body.code)
        _bank_type(body.bank, body.type)
        if body.tax_code:
            tax.tax_code(conn, body.tax_code)
        account_id = new_id("account")
        moment = now()
        conn.execute(
            "INSERT INTO accounts (id, code, name, type, description, tax_code, report_line, bank,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                account_id,
                body.code,
                body.name,
                body.type,
                body.description,
                body.tax_code,
                body.report_line,
                int(body.bank),
                moment,
                moment,
            ),
        )
        created = public(_load(conn, account_id))
        audit.record(conn, key, "account.create", "account", account_id, after=created)
        return 201, created

    return run_write(conn, key, idempotency_key, fingerprint(request, body), action)


@router.get("/{account_id}", summary="Get an account")
def get(account_id: str, conn: Db, _: ReadKey) -> dict[str, Any]:
    return public(_load(conn, account_id))


@router.patch("/{account_id}", summary="Change, archive or restore an account")
def update(
    account_id: str,
    body: AccountUpdate,
    request: Request,
    conn: Db,
    key: WriteKey,
    idempotency_key: IdempotencyKey = None,
) -> Any:
    def action() -> tuple[int, Any]:
        row = _load(conn, account_id)
        before = public(row)
        changes: dict[str, Any] = {}
        if body.code is not None and body.code != row["code"]:
            _code_taken(conn, body.code, account_id)
            changes["code"] = body.code
        if body.name is not None:
            changes["name"] = body.name
        if body.description is not None:
            changes["description"] = body.description
        if body.tax_code is not None:
            tax.tax_code(conn, body.tax_code)
            changes["tax_code"] = body.tax_code
        if body.report_line is not None:
            changes["report_line"] = body.report_line
        if body.bank is not None:
            _bank_type(body.bank, changes.get("type", row["type"]))
            changes["bank"] = int(body.bank)
        if body.type is not None and body.type != row["type"]:
            if _used(conn, account_id):
                raise ProblemError(
                    409,
                    "account-in-use",
                    "Type can't change",
                    "This account has postings, so its type is fixed. Create a new account instead.",
                )
            changes["type"] = body.type
        if body.archived is not None and body.archived != (row["archived_at"] is not None):
            changes["archived_at"] = now() if body.archived else None
        if changes:
            assignments = ", ".join(f"{column} = ?" for column in changes)
            conn.execute(
                f"UPDATE accounts SET {assignments}, updated_at = ? WHERE id = ?",
                (*changes.values(), now(), account_id),
            )
            audit.record(
                conn, key, "account.update", "account", account_id, before, public(_load(conn, account_id))
            )
        return 200, public(_load(conn, account_id))

    return run_write(conn, key, idempotency_key, fingerprint(request, body), action)


@router.delete("/{account_id}", status_code=204, summary="Delete an unused account")
def delete(account_id: str, conn: Db, key: WriteKey) -> Response:
    """Only accounts that have never been posted to. Archive used accounts instead."""
    with transaction(conn):
        row = _load(conn, account_id)
        if _used(conn, account_id):
            raise ProblemError(
                409,
                "account-in-use",
                "Account has postings",
                "Accounts with postings keep their history. Archive it instead.",
            )
        conn.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
        audit.record(conn, key, "account.delete", "account", account_id, before=public(row))
    return Response(status_code=204)


@router.get("/{account_id}/lines", summary="An account's postings, with a running balance")
def lines(
    account_id: str,
    conn: Db,
    _: ReadKey,
    date_from: Annotated[IsoDate | None, Query(alias="from")] = None,
    date_to: Annotated[IsoDate | None, Query(alias="to")] = None,
) -> dict[str, Any]:
    """Postings in date order. `opening_balance` is everything before `from`. Amounts and
    balances are signed: debits positive, credits negative."""
    account = ledger.find_account(conn, account_id)
    conditions, params = ["l.account_id = ?"], [account["id"]]
    if date_from:
        conditions.append("e.date >= ?")
        params.append(date_from)
    if date_to:
        conditions.append("e.date <= ?")
        params.append(date_to)
    opening = 0
    if date_from:
        opening = conn.execute(
            "SELECT COALESCE(SUM(l.debit - l.credit), 0) FROM journal_lines l"
            " JOIN journal_entries e ON e.id = l.entry_id WHERE l.account_id = ? AND e.date < ?",
            (account["id"], date_from),
        ).fetchone()[0]
    rows = conn.execute(
        "SELECT l.id, l.debit, l.credit, l.description, e.id AS entry_id, e.number, e.date, e.memo"
        " FROM journal_lines l JOIN journal_entries e ON e.id = l.entry_id"
        f" WHERE {' AND '.join(conditions)} ORDER BY e.date, e.number, l.line_no",
        params,
    ).fetchall()
    balance = opening
    data = []
    for row in rows:
        amount = row["debit"] - row["credit"]
        balance += amount
        data.append(
            {
                "id": row["id"],
                "entry": {"id": row["entry_id"], "number": row["number"]},
                "date": row["date"],
                "memo": row["memo"],
                "description": row["description"],
                "amount": money.format(amount),
                "balance": money.format(balance),
            }
        )
    return {
        "account": public(account),
        "opening_balance": money.format(opening),
        "closing_balance": money.format(balance),
        "data": data,
    }
