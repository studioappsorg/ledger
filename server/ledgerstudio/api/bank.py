"""/api/v1/bank-accounts, /bank-lines and /bank-rules: importing statements and matching
each line to what's in the books.

A statement line is matched to money in or out, or to a payment, that's already recorded;
or it's turned into one (by hand, or by a rule); or it's ignored. When every line is
matched, the bank account is reconciled: the books agree with the bank.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date as Date
from datetime import timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, File, Form, Query, Request, Response, UploadFile
from pydantic import Field

from .. import audit, documents, ledger, money, payments, statements
from ..db import now, transaction
from ..deps import Db, ReadKey, WriteKey, fingerprint, run_write
from ..errors import ProblemError, not_found
from ..ids import new_id
from ..schemas import Strict
from . import transactions

router = APIRouter(tags=["Bank"])

MATCH_WINDOW_DAYS = 14


class MatchIn(Strict):
    type: Literal["transaction", "payment"]
    id: Annotated[str, Field(max_length=40)]


class CreateIn(Strict):
    account: Annotated[str, Field(max_length=40)]
    tax_code: Annotated[str | None, Field(max_length=20)] = None
    contact_id: Annotated[str | None, Field(max_length=40)] = None
    description: Annotated[str | None, Field(max_length=500)] = None


class PayIn(Strict):
    document_id: Annotated[str, Field(max_length=40)]


class RuleIn(Strict):
    contains: Annotated[str, Field(min_length=2, max_length=100)]
    direction: Literal["any", "in", "out"] = "any"
    account: Annotated[str, Field(max_length=40)]
    tax_code: Annotated[str | None, Field(max_length=20)] = None
    contact_id: Annotated[str | None, Field(max_length=40)] = None
    description: Annotated[str, Field(max_length=500)] = ""


def _bank(conn: sqlite3.Connection, ref: str) -> sqlite3.Row:
    account = ledger.find_account(conn, ref)
    if not account["bank"]:
        raise ProblemError(
            422, "not-a-bank-account", "Not a bank account", f"{account['code']} isn't a bank account."
        )
    return account


def _line(conn: sqlite3.Connection, line_id: str) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute("SELECT * FROM bank_lines WHERE id = ?", (line_id,)).fetchone()
    if row is None:
        raise not_found("Bank line", line_id)
    return row


def _unmatched(row: sqlite3.Row) -> None:
    if row["status"] != "unmatched":
        raise ProblemError(409, "already-matched", "Already dealt with", "Unmatch it first to change it.")


def _rule(conn: sqlite3.Connection, row: sqlite3.Row) -> sqlite3.Row | None:
    direction = "in" if row["amount"] > 0 else "out"
    found: sqlite3.Row | None = conn.execute(
        "SELECT * FROM bank_rules WHERE instr(lower(?), lower(contains)) > 0 AND direction IN ('any', ?)"
        " ORDER BY length(contains) DESC LIMIT 1",
        (row["description"], direction),
    ).fetchone()
    return found


def suggestions(conn: sqlite3.Connection, row: sqlite3.Row) -> list[dict[str, Any]]:
    """What this line probably is: something recorded with the same amount near the date,
    an open invoice or bill for exactly that amount, or a rule."""
    amount = abs(row["amount"])
    direction = "in" if row["amount"] > 0 else "out"
    day = Date.fromisoformat(row["date"])
    low = (day - timedelta(days=MATCH_WINDOW_DAYS)).isoformat()
    high = (day + timedelta(days=MATCH_WINDOW_DAYS)).isoformat()
    out: list[dict[str, Any]] = []
    for t in conn.execute(
        "SELECT t.* FROM transactions t WHERE t.bank_account_id = ? AND t.direction = ? AND t.total = ?"
        " AND t.voided_at IS NULL AND t.date BETWEEN ? AND ? AND NOT EXISTS"
        " (SELECT 1 FROM bank_lines b WHERE b.matched_type = 'transaction' AND b.matched_id = t.id)"
        " ORDER BY abs(julianday(t.date) - julianday(?)) LIMIT 3",
        (row["bank_account_id"], direction, amount, low, high, row["date"]),
    ):
        out.append(
            {
                "action": "match",
                "type": "transaction",
                "id": t["id"],
                "date": t["date"],
                "label": t["description"] or "Money " + direction,
            }
        )
    for p in conn.execute(
        "SELECT p.*, c.name FROM payments p JOIN contacts c ON c.id = p.contact_id WHERE p.bank_account_id = ?"
        " AND p.direction = ? AND p.amount = ? AND p.voided_at IS NULL AND p.date BETWEEN ? AND ? AND NOT EXISTS"
        " (SELECT 1 FROM bank_lines b WHERE b.matched_type = 'payment' AND b.matched_id = p.id)"
        " ORDER BY abs(julianday(p.date) - julianday(?)) LIMIT 3",
        (row["bank_account_id"], direction, amount, low, high, row["date"]),
    ):
        out.append(
            {
                "action": "match",
                "type": "payment",
                "id": p["id"],
                "date": p["date"],
                "label": f"Payment {'from' if direction == 'in' else 'to'} {p['name']}",
            }
        )
    kind = "invoice" if direction == "in" else "bill"
    for d in conn.execute(
        "SELECT d.*, c.name FROM documents d JOIN contacts c ON c.id = d.contact_id WHERE d.kind = ?"
        " AND d.status = 'approved' ORDER BY d.date LIMIT 200",
        (kind,),
    ):
        if documents.balance(conn, d) == amount:
            out.append(
                {
                    "action": "pay",
                    "document_id": d["id"],
                    "label": f"{documents.number_of(d)} · {d['name']}",
                }
            )
            if len(out) >= 8:
                break
    rule = _rule(conn, row)
    if rule is not None:
        account = conn.execute(
            "SELECT code, name FROM accounts WHERE id = ?", (rule["account_id"],)
        ).fetchone()
        out.append(
            {
                "action": "create",
                "rule_id": rule["id"],
                "account": rule["account_id"],
                "tax_code": rule["tax_code"],
                "contact_id": rule["contact_id"],
                "label": f"{account['code']} {account['name']} (rule: “{rule['contains']}”)",
            }
        )
    return out


def public(conn: sqlite3.Connection, row: sqlite3.Row, with_suggestions: bool = False) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": row["id"],
        "bank_account_id": row["bank_account_id"],
        "date": row["date"],
        "description": row["description"],
        "amount": money.format(row["amount"]),
        "status": row["status"],
        "matched": {"type": row["matched_type"], "id": row["matched_id"]} if row["matched_id"] else None,
    }
    if with_suggestions and row["status"] == "unmatched":
        data["suggestions"] = suggestions(conn, row)
    return data


def _set_match(conn: sqlite3.Connection, key: Any, row: sqlite3.Row, kind: str, target: str) -> None:
    conn.execute(
        "UPDATE bank_lines SET status = 'matched', matched_type = ?, matched_id = ? WHERE id = ?",
        (kind, target, row["id"]),
    )
    audit.record(conn, key, "bank_line.match", "bank_line", row["id"], after={"type": kind, "id": target})


def _create_from(conn: sqlite3.Connection, key: Any, row: sqlite3.Row, body: CreateIn) -> str:
    _unmatched(row)
    direction: Literal["in", "out"] = "in" if row["amount"] > 0 else "out"
    transaction_id = transactions.record(
        conn,
        key,
        transactions.TransactionIn(
            direction=direction,
            date=row["date"],
            bank_account=row["bank_account_id"],
            contact_id=body.contact_id,
            description=body.description or row["description"],
            amounts="inclusive",
            lines=[
                transactions.LineIn(
                    account=body.account,
                    amount=money.format(abs(row["amount"])),
                    tax_code=body.tax_code,
                    description=body.description or row["description"],
                )
            ],
        ),
    )
    _set_match(conn, key, row, "transaction", transaction_id)
    return transaction_id


# ---------------------------------------------------------------------------
# Bank accounts and imports


@router.get("/bank-accounts", summary="Bank accounts and how reconciled they are")
def bank_accounts(conn: Db, _: ReadKey) -> dict[str, Any]:
    today = Date.today().isoformat()
    out = []
    for account in conn.execute(
        "SELECT * FROM accounts WHERE bank = 1 AND archived_at IS NULL ORDER BY code"
    ):
        balance = conn.execute(
            "SELECT COALESCE(SUM(l.debit - l.credit), 0) FROM journal_lines l JOIN journal_entries e ON e.id = l.entry_id"
            " WHERE l.account_id = ? AND e.date <= ?",
            (account["id"], today),
        ).fetchone()[0]
        counts = dict(
            conn.execute(
                "SELECT status, COUNT(*) FROM bank_lines WHERE bank_account_id = ? GROUP BY status",
                (account["id"],),
            ).fetchall()
        )
        statement = conn.execute(
            "SELECT COALESCE(SUM(amount), 0), MAX(date) FROM bank_lines WHERE bank_account_id = ? AND status != 'ignored'",
            (account["id"],),
        ).fetchone()
        last = conn.execute(
            "SELECT created_at, filename FROM bank_imports WHERE bank_account_id = ? ORDER BY created_at DESC LIMIT 1",
            (account["id"],),
        ).fetchone()
        out.append(
            {
                "account": {"id": account["id"], "code": account["code"], "name": account["name"]},
                "balance": money.format(balance),
                "unmatched": counts.get("unmatched", 0),
                "matched": counts.get("matched", 0),
                "ignored": counts.get("ignored", 0),
                "statement_total": money.format(statement[0]),
                "statement_to": statement[1],
                "last_import": {"at": last["created_at"], "filename": last["filename"]} if last else None,
            }
        )
    return {"data": out}


@router.post("/bank-accounts/{account}/import", status_code=201, summary="Import a bank statement")
async def import_statement(
    account: str,
    conn: Db,
    key: WriteKey,
    file: Annotated[UploadFile, File(description="CSV, OFX/QFX or QIF from your bank")],
    date_column: Annotated[str | None, Form()] = None,
    description_column: Annotated[str | None, Form()] = None,
    amount_column: Annotated[str | None, Form()] = None,
    debit_column: Annotated[str | None, Form()] = None,
    credit_column: Annotated[str | None, Form()] = None,
    date_format: Annotated[str | None, Form()] = None,
    negate: Annotated[bool, Form()] = False,
) -> dict[str, Any]:
    """Lines already imported are skipped, so importing an overlapping statement is safe. For a
    CSV the columns are recognised from the header row when possible; otherwise name them."""
    bank = _bank(conn, account)
    content = await file.read(5 * 1024 * 1024 + 1)
    if len(content) > 5 * 1024 * 1024:
        raise ProblemError(413, "too-large", "File too large", "Statements can be up to 5 MB.")
    mapping = None
    if date_column and description_column and (amount_column or (debit_column and credit_column)):
        mapping = statements.CsvMapping(
            date_column,
            description_column,
            amount_column or "",
            debit_column or "",
            credit_column or "",
            date_format or "",
            negate,
        )
    try:
        fmt, lines = statements.read(file.filename or "statement.csv", content, mapping, date_format or "")
    except statements.StatementError as exc:
        raise ProblemError(422, "bad-statement", "That statement couldn't be read", str(exc)) from None
    if not lines:
        raise ProblemError(422, "bad-statement", "No lines found in that file", None)
    prints = statements.fingerprints(bank["id"], lines)
    import_id = new_id("bank_import")
    added = 0
    with transaction(conn):
        conn.execute(
            "INSERT INTO bank_imports (id, bank_account_id, filename, format, lines_added, lines_skipped,"
            " created_by, created_at) VALUES (?, ?, ?, ?, 0, 0, ?, ?)",
            (import_id, bank["id"], (file.filename or "statement")[:200], fmt, key.id, now()),
        )
        for line, print_ in zip(lines, prints, strict=True):
            inserted = conn.execute(
                "INSERT OR IGNORE INTO bank_lines (id, bank_account_id, import_id, date, description, amount,"
                " fingerprint, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    new_id("bank_line"),
                    bank["id"],
                    import_id,
                    line.date,
                    line.description[:500],
                    line.amount,
                    print_,
                    now(),
                ),
            ).rowcount
            added += inserted
        conn.execute(
            "UPDATE bank_imports SET lines_added = ?, lines_skipped = ? WHERE id = ?",
            (added, len(lines) - added, import_id),
        )
        audit.record(
            conn, key, "bank.import", "bank_import", import_id, after={"format": fmt, "added": added}
        )
    return {"id": import_id, "format": fmt, "added": added, "skipped": len(lines) - added}


# ---------------------------------------------------------------------------
# Lines


@router.get("/bank-lines", summary="Statement lines")
def list_lines(
    conn: Db,
    _: ReadKey,
    bank_account: Annotated[str, Query()],
    status: Literal["unmatched", "matched", "ignored", "all"] = "unmatched",
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> dict[str, Any]:
    """Oldest first, so lines are dealt with in order. Unmatched lines come with suggestions."""
    bank = _bank(conn, bank_account)
    sql = "SELECT * FROM bank_lines WHERE bank_account_id = ?"
    params: list[Any] = [bank["id"]]
    if status != "all":
        sql += " AND status = ?"
        params.append(status)
    rows = conn.execute(sql + " ORDER BY date, id LIMIT ?", (*params, limit)).fetchall()
    return {"data": [public(conn, row, with_suggestions=True) for row in rows]}


@router.post("/bank-lines/{line_id}/match", summary="Match a line to something already recorded")
def match(line_id: str, body: MatchIn, request: Request, conn: Db, key: WriteKey) -> Any:
    def action() -> tuple[int, Any]:
        row = _line(conn, line_id)
        _unmatched(row)
        table = "transactions" if body.type == "transaction" else "payments"
        target = conn.execute(f"SELECT * FROM {table} WHERE id = ?", (body.id,)).fetchone()
        if target is None:
            raise not_found(body.type.capitalize(), body.id)
        amount = target["total"] if body.type == "transaction" else target["amount"]
        signed = amount if target["direction"] == "in" else -amount
        if (
            target["bank_account_id"] != row["bank_account_id"]
            or signed != row["amount"]
            or target["voided_at"]
        ):
            raise ProblemError(
                422,
                "doesnt-match",
                "That doesn't match",
                "It must be for the same bank account and amount, and not void.",
            )
        if conn.execute(
            "SELECT 1 FROM bank_lines WHERE matched_type = ? AND matched_id = ?", (body.type, body.id)
        ).fetchone():
            raise ProblemError(409, "already-matched", "Already matched to another line", None)
        _set_match(conn, key, row, body.type, body.id)
        return 200, public(conn, _line(conn, line_id))

    return run_write(conn, key, None, fingerprint(request, body), action)


@router.post("/bank-lines/{line_id}/create", status_code=201, summary="Record a line as money in or out")
def create(line_id: str, body: CreateIn, request: Request, conn: Db, key: WriteKey) -> Any:
    def action() -> tuple[int, Any]:
        _create_from(conn, key, _line(conn, line_id), body)
        return 201, public(conn, _line(conn, line_id))

    return run_write(conn, key, None, fingerprint(request, body), action)


@router.post(
    "/bank-lines/{line_id}/pay", status_code=201, summary="Record a line as payment of an invoice or bill"
)
def pay(line_id: str, body: PayIn, request: Request, conn: Db, key: WriteKey) -> Any:
    def action() -> tuple[int, Any]:
        row = _line(conn, line_id)
        _unmatched(row)
        document = conn.execute("SELECT * FROM documents WHERE id = ?", (body.document_id,)).fetchone()
        if document is None:
            raise not_found("Document", body.document_id)
        payment_id = payments.record(
            conn,
            key,
            direction="in" if row["amount"] > 0 else "out",
            date=row["date"],
            bank_account=row["bank_account_id"],
            contact_id=document["contact_id"],
            reference=row["description"][:100],
            allocations=[payments.Allocation(document["id"], abs(row["amount"]))],
        )
        _set_match(conn, key, row, "payment", payment_id)
        return 201, public(conn, _line(conn, line_id))

    return run_write(conn, key, None, fingerprint(request, body), action)


@router.post("/bank-lines/{line_id}/ignore", summary="Ignore a line")
def ignore(line_id: str, conn: Db, key: WriteKey) -> dict[str, Any]:
    """For lines that aren't the business's, or that are already covered another way."""
    with transaction(conn):
        row = _line(conn, line_id)
        _unmatched(row)
        conn.execute("UPDATE bank_lines SET status = 'ignored' WHERE id = ?", (line_id,))
        audit.record(conn, key, "bank_line.ignore", "bank_line", line_id)
    return public(conn, _line(conn, line_id))


@router.post("/bank-lines/{line_id}/unmatch", summary="Undo a match or an ignore")
def unmatch(line_id: str, conn: Db, key: WriteKey) -> dict[str, Any]:
    """The line goes back to unmatched. Anything recorded from it stays recorded; void it separately."""
    with transaction(conn):
        row = _line(conn, line_id)
        conn.execute(
            "UPDATE bank_lines SET status = 'unmatched', matched_type = NULL, matched_id = NULL WHERE id = ?",
            (line_id,),
        )
        audit.record(conn, key, "bank_line.unmatch", "bank_line", line_id, before=public(conn, row))
    return public(conn, _line(conn, line_id))


@router.post("/bank-accounts/{account}/apply-rules", summary="Record every unmatched line a rule covers")
def apply_rules(account: str, request: Request, conn: Db, key: WriteKey) -> Any:
    def action() -> tuple[int, Any]:
        bank = _bank(conn, account)
        created = 0
        for row in conn.execute(
            "SELECT * FROM bank_lines WHERE bank_account_id = ? AND status = 'unmatched' ORDER BY date",
            (bank["id"],),
        ).fetchall():
            rule = _rule(conn, row)
            if rule is None:
                continue
            if any(s["action"] != "create" for s in suggestions(conn, row)):
                continue  # something already recorded may be this line: leave it for a person to decide
            _create_from(
                conn,
                key,
                row,
                CreateIn(
                    account=rule["account_id"],
                    tax_code=rule["tax_code"],
                    contact_id=rule["contact_id"],
                    description=rule["description"] or None,
                ),
            )
            created += 1
        if created:
            audit.record(
                conn, key, "bank.apply_rules", "account", bank["id"], after={"lines_recorded": created}
            )
        return 200, {"created": created}

    return run_write(conn, key, None, fingerprint(request, None), action)


# ---------------------------------------------------------------------------
# Rules


def _rule_public(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    account = conn.execute(
        "SELECT id, code, name FROM accounts WHERE id = ?", (row["account_id"],)
    ).fetchone()
    return {
        "id": row["id"],
        "contains": row["contains"],
        "direction": row["direction"],
        "account": dict(account),
        "tax_code": row["tax_code"],
        "contact_id": row["contact_id"],
        "description": row["description"],
    }


@router.get("/bank-rules", summary="Bank rules")
def list_rules(conn: Db, _: ReadKey) -> dict[str, Any]:
    return {
        "data": [_rule_public(conn, r) for r in conn.execute("SELECT * FROM bank_rules ORDER BY contains")]
    }


@router.post("/bank-rules", status_code=201, summary="Add a bank rule")
def add_rule(body: RuleIn, conn: Db, key: WriteKey) -> dict[str, Any]:
    with transaction(conn):
        account = ledger.find_account(conn, body.account)
        rule_id = new_id("bank_rule")
        conn.execute(
            "INSERT INTO bank_rules (id, contains, direction, account_id, tax_code, contact_id, description, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                rule_id,
                body.contains,
                body.direction,
                account["id"],
                body.tax_code,
                body.contact_id,
                body.description,
                now(),
            ),
        )
        created = _rule_public(
            conn, conn.execute("SELECT * FROM bank_rules WHERE id = ?", (rule_id,)).fetchone()
        )
        audit.record(
            conn, key, "bank_rule.create", "bank_rule", rule_id, after=json.loads(json.dumps(created))
        )
    return created


@router.delete("/bank-rules/{rule_id}", status_code=204, summary="Remove a bank rule")
def delete_rule(rule_id: str, conn: Db, key: WriteKey) -> Response:
    with transaction(conn):
        if not conn.execute("DELETE FROM bank_rules WHERE id = ?", (rule_id,)).rowcount:
            raise not_found("Bank rule", rule_id)
        audit.record(conn, key, "bank_rule.delete", "bank_rule", rule_id)
    return Response(status_code=204)
