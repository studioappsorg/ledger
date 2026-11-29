"""/api/v1/reports and /api/v1/audit-log"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Query

from .. import audit, ledger, reports
from ..deps import Db, Paging, ReadKey
from ..schemas import IsoDate

router = APIRouter(tags=["Reports"])


@router.get("/reports/trial-balance", summary="Trial balance")
def trial_balance(
    conn: Db, _: ReadKey, as_at: Annotated[IsoDate | None, Query(description="Defaults to today")] = None
) -> dict[str, Any]:
    """Every account's debit or credit balance at a date. The two totals always match."""
    return ledger.trial_balance(conn, as_at or date.today().isoformat())


def _default_range(conn: Db, date_from: str | None, date_to: str | None) -> tuple[str, str]:
    end = date_to or date.today().isoformat()
    return date_from or reports.year_start(conn, end), end


@router.get("/reports/profit-loss", summary="Profit and loss")
def profit_loss(
    conn: Db,
    _: ReadKey,
    date_from: Annotated[
        IsoDate | None, Query(alias="from", description="Defaults to the start of the year")
    ] = None,
    date_to: Annotated[IsoDate | None, Query(alias="to", description="Defaults to today")] = None,
) -> dict[str, Any]:
    """Income less expenses for a period (for a club: income and expenditure)."""
    start, end = _default_range(conn, date_from, date_to)
    return reports.profit_loss(conn, start, end)


@router.get("/reports/balance-sheet", summary="Balance sheet")
def balance_sheet(conn: Db, _: ReadKey, as_at: Annotated[IsoDate | None, Query()] = None) -> dict[str, Any]:
    return reports.balance_sheet(conn, as_at or date.today().isoformat())


@router.get("/reports/tax", summary="GST or sales tax worksheet")
def tax_worksheet(
    conn: Db,
    _: ReadKey,
    date_from: Annotated[IsoDate, Query(alias="from")],
    date_to: Annotated[IsoDate, Query(alias="to")],
    basis: Annotated[str | None, Query(description="Defaults to the organisation's basis")] = None,
) -> dict[str, Any]:
    """The figures for the return's boxes (the BAS labels, the NZ GST return boxes, or a US
    state's sales tax lines), each tax collected and paid, and the net to pay. Enter them in
    ATO Online, myIR or the state's website: LedgerStudio doesn't lodge returns."""
    return reports.tax_worksheet(conn, date_from, date_to, basis)


@router.get("/reports/tax/details", summary="The entries behind a tax code's figures")
def tax_details(
    conn: Db,
    _: ReadKey,
    date_from: Annotated[IsoDate, Query(alias="from")],
    date_to: Annotated[IsoDate, Query(alias="to")],
    tax_code: Annotated[str, Query()],
    side: Annotated[str, Query(pattern="^(sale|purchase)$")],
) -> dict[str, Any]:
    return {"data": reports.tax_details(conn, date_from, date_to, tax_code, side)}


@router.get("/reports/1099", summary="US: contractors who may need a 1099-NEC")
def form_1099(conn: Db, _: ReadKey, year: Annotated[int, Query(ge=2000, le=2100)]) -> dict[str, Any]:
    return reports.form_1099(conn, year)


@router.get("/reports/schedule-c", summary="US: income and expenses by Schedule C line")
def schedule_c(conn: Db, _: ReadKey, year: Annotated[int, Query(ge=2000, le=2100)]) -> dict[str, Any]:
    return reports.schedule_c(conn, year)


AREAS = {
    "money": ("transaction.", "journal.", "year_end.", "period.", "opening."),
    "sales": ("quote.", "invoice.", "credit_note."),
    "purchases": ("bill.", "supplier_credit."),
    "payments": ("payment.",),
    "bank": ("bank", "bank_line.", "bank_rule."),
    "inbox": ("inbox.",),
    "records": ("contact.", "item.", "account.", "attachment."),
    "settings": ("organisation.", "pack.", "tax.", "settings.", "layout.", "user.", "api_key."),
    "exports": ("export.", "backup."),
}
"""Kinds of change, for filtering the audit trail."""


@router.get("/audit-log", summary="The audit trail")
def audit_log(
    conn: Db,
    _: ReadKey,
    page: Paging,
    object_id: Annotated[str | None, Query(description="Only changes to this object")] = None,
    date_from: Annotated[IsoDate | None, Query(alias="from")] = None,
    date_to: Annotated[IsoDate | None, Query(alias="to")] = None,
    actor_id: Annotated[str | None, Query(description="Only what this login or key did")] = None,
    area: Annotated[str | None, Query(description=f"One of: {', '.join(AREAS)}")] = None,
) -> dict[str, Any]:
    """Every change, newest first: who (and from where), what, and the record before and after."""
    conditions: list[str] = []
    params: list[Any] = []
    for clause, value in (
        ("object_id = ?", object_id),
        ("at >= ?", date_from),
        ("at < date(?, '+1 day')", date_to),
        ("actor_id = ?", actor_id),
    ):
        if value:
            conditions.append(clause)
            params.append(value)
    if area:
        prefixes = AREAS.get(area, (f"{area}.",))
        conditions.append("(" + " OR ".join("action LIKE ?" for _ in prefixes) + ")")
        params += [f"{p}%" for p in prefixes]
    if page.after:
        conditions.append("id < ?")
        params.append(page.after)
    where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
    rows = conn.execute(
        f"SELECT * FROM audit_log{where} ORDER BY id DESC LIMIT ?", (*params, page.limit + 1)
    ).fetchall()
    return page.result([audit.public(row) for row in rows])


@router.get("/audit-log/people", summary="Everyone in the audit trail")
def audit_people(conn: Db, _: ReadKey) -> dict[str, Any]:
    rows = conn.execute(
        "SELECT actor_id, actor_name, MAX(actor_kind) AS kind, COUNT(*) AS entries FROM audit_log"
        " GROUP BY actor_id ORDER BY actor_name"
    ).fetchall()
    return {
        "data": [
            {"id": r["actor_id"], "name": r["actor_name"], "kind": r["kind"], "entries": r["entries"]}
            for r in rows
        ],
        "areas": list(AREAS),
    }


@router.get("/history/{object_type}/{object_id}", summary="Everything that happened to one record")
def history(object_type: str, object_id: str, conn: Db, _: ReadKey) -> dict[str, Any]:
    """Oldest first: the record's own changes, and those of what belongs to it (its journal
    entries, payments and attachments)."""
    return {"data": audit.history(conn, object_type, object_id)}
