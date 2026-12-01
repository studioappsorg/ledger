"""/api/v1/journal: manual journal entries and reversals.

Later features (invoices, bills, payments, bank matching) post through the same
engine, so this is also where every entry can be looked up.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request
from pydantic import Field, model_validator

from .. import audit, ledger, money, tax
from ..deps import Db, IdempotencyKey, Paging, ReadKey, WriteKey, fingerprint, run_write
from ..schemas import IsoDate, PositiveAmount, Strict

router = APIRouter(prefix="/journal", tags=["Journal"])

Text = Annotated[str, Field(max_length=500)]


class LineIn(Strict):
    account: Annotated[str, Field(min_length=1, max_length=40)]
    """Account id (acc_...) or code."""
    debit: PositiveAmount | None = None
    credit: PositiveAmount | None = None
    description: Text = ""
    tax_code: Annotated[str | None, Field(max_length=20)] = None
    """Adds the code's tax as extra lines (e.g. GST to the GST account)."""

    @model_validator(mode="after")
    def _one_side(self) -> LineIn:
        if (self.debit is None) == (self.credit is None):
            raise ValueError("Give either a debit or a credit")
        return self


class EntryIn(Strict):
    date: IsoDate
    memo: Text = ""
    lines: Annotated[list[LineIn], Field(min_length=2, max_length=500)]
    amounts: Literal["exclusive", "inclusive"] = "exclusive"
    """Whether taxed lines' amounts exclude tax (tax is added) or include it."""


class ReversalIn(Strict):
    date: IsoDate | None = None
    """Defaults to today. Must be after the lock date."""
    memo: Text = ""


@router.get("", summary="List journal entries")
def list_entries(
    conn: Db,
    _: ReadKey,
    page: Paging,
    date_from: Annotated[IsoDate | None, Query(alias="from")] = None,
    date_to: Annotated[IsoDate | None, Query(alias="to")] = None,
) -> dict[str, Any]:
    """Newest first by entry number."""
    conditions: list[str] = []
    params: list[Any] = []
    if date_from:
        conditions.append("date >= ?")
        params.append(date_from)
    if date_to:
        conditions.append("date <= ?")
        params.append(date_to)
    if page.after:
        conditions.append("number < (SELECT number FROM journal_entries WHERE id = ?)")
        params.append(page.after)
    where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
    rows = conn.execute(
        f"SELECT * FROM journal_entries{where} ORDER BY number DESC LIMIT ?", (*params, page.limit + 1)
    ).fetchall()
    return page.result([ledger.entry_dict(conn, row) for row in rows])


@router.post("", status_code=201, summary="Post a journal entry")
def post(
    body: EntryIn, request: Request, conn: Db, key: WriteKey, idempotency_key: IdempotencyKey = None
) -> Any:
    """Debits must equal credits. Send an Idempotency-Key so a retry can never post twice."""

    def action() -> tuple[int, Any]:
        taxed = [
            tax.TaxedLine(
                account=line.account,
                debit=money.parse(line.debit) if line.debit else 0,
                credit=money.parse(line.credit) if line.credit else 0,
                description=line.description,
                tax_code=line.tax_code,
            )
            for line in body.lines
        ]
        lines = tax.expand(conn, date=body.date, lines=taxed, inclusive=body.amounts == "inclusive")
        entry_id = ledger.post(conn, key, date=body.date, lines=lines, memo=body.memo)
        return 201, ledger.get_entry(conn, entry_id)

    return run_write(conn, key, idempotency_key, fingerprint(request, body), action)


@router.get("/{entry_id}", summary="Get a journal entry")
def get(entry_id: str, conn: Db, _: ReadKey) -> dict[str, Any]:
    return ledger.get_entry(conn, entry_id)


@router.post("/{entry_id}/reverse", status_code=201, summary="Reverse a journal entry")
def reverse(
    entry_id: str,
    body: ReversalIn,
    request: Request,
    conn: Db,
    key: WriteKey,
    idempotency_key: IdempotencyKey = None,
) -> Any:
    """Posts the mirror image of the entry. The original stays in the journal, marked as reversed."""

    def action() -> tuple[int, Any]:
        when = body.date or date.today().isoformat()
        reversal_id = ledger.reverse(conn, key, entry_id, date=when, memo=body.memo)
        audit.record(
            conn,
            key,
            "journal.reverse",
            "journal_entry",
            entry_id,
            after={"reversal": reversal_id, "date": when},
        )
        return 201, ledger.get_entry(conn, reversal_id)

    return run_write(conn, key, idempotency_key, fingerprint(request, body), action)
