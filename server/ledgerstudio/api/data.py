"""/api/v1/export and /api/v1/backups: getting the books out, for an accountant or for safe keeping."""

from __future__ import annotations

import re
import tempfile
from datetime import date
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse, Response
from starlette.background import BackgroundTask

from .. import audit, backup, export
from ..auth import Principal
from ..config import Settings
from ..db import transaction
from ..deps import Db, MainDb, OwnerPrincipal, ReadKey
from ..schemas import IsoDate
from .reports import _default_range

router = APIRouter(tags=["Export and backups"])

From = Annotated[IsoDate | None, Query(alias="from", description="Defaults to the start of the year")]
To = Annotated[IsoDate | None, Query(alias="to", description="Defaults to today")]
AsAt = Annotated[IsoDate | None, Query(description="Defaults to today")]


def _slug(conn: Db) -> str:
    name: str = conn.execute("SELECT name FROM organisation WHERE id = 1").fetchone()[0] or "books"
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "books"


def _noted(conn: Db, who: Principal, what: str, **details: str) -> None:
    """Data leaving the books is part of the audit trail."""
    with transaction(conn):
        audit.record(conn, who, f"export.{what}", "organisation", "1", after=details)


def _csv(conn: Db, what: str, label: str, body: str) -> Response:
    filename = f"{_slug(conn)}-{what}-{label}.csv"
    return Response(
        "﻿" + body,  # the BOM tells Excel the file is UTF-8
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/export/journal.csv", summary="Every journal line in a period (CSV)")
def journal(conn: Db, who: ReadKey, date_from: From = None, date_to: To = None) -> Response:
    start, end = _default_range(conn, date_from, date_to)
    _noted(conn, who, "journal", period=f"{start} to {end}")
    return _csv(conn, "journal", f"{start}-to-{end}", export.journal(conn, start, end))


@router.get("/export/general-ledger.csv", summary="General ledger with running balances (CSV)")
def general_ledger(conn: Db, who: ReadKey, date_from: From = None, date_to: To = None) -> Response:
    start, end = _default_range(conn, date_from, date_to)
    _noted(conn, who, "general_ledger", period=f"{start} to {end}")
    return _csv(conn, "general-ledger", f"{start}-to-{end}", export.general_ledger(conn, start, end))


@router.get("/export/trial-balance.csv", summary="Trial balance (CSV)")
def trial_balance(conn: Db, who: ReadKey, as_at: AsAt = None) -> Response:
    day = as_at or date.today().isoformat()
    _noted(conn, who, "trial_balance", as_at=day)
    return _csv(conn, "trial-balance", day, export.trial_balance(conn, day))


@router.get("/export/profit-loss.csv", summary="Profit and loss (CSV)")
def profit_loss(conn: Db, who: ReadKey, date_from: From = None, date_to: To = None) -> Response:
    start, end = _default_range(conn, date_from, date_to)
    _noted(conn, who, "profit_loss", period=f"{start} to {end}")
    return _csv(conn, "profit-and-loss", f"{start}-to-{end}", export.profit_loss(conn, start, end))


@router.get("/export/balance-sheet.csv", summary="Balance sheet (CSV)")
def balance_sheet(conn: Db, who: ReadKey, as_at: AsAt = None) -> Response:
    day = as_at or date.today().isoformat()
    _noted(conn, who, "balance_sheet", as_at=day)
    return _csv(conn, "balance-sheet", day, export.balance_sheet(conn, day))


@router.get("/export/tax.csv", summary="GST / sales tax worksheet (CSV)")
def tax(
    conn: Db,
    who: ReadKey,
    date_from: From = None,
    date_to: To = None,
    basis: Annotated[Literal["cash", "payments", "accrual", "invoice"] | None, Query()] = None,
) -> Response:
    start, end = _default_range(conn, date_from, date_to)
    _noted(conn, who, "tax", period=f"{start} to {end}")
    return _csv(conn, "tax", f"{start}-to-{end}", export.tax(conn, start, end, basis))


@router.get("/export/tax-detail.csv", summary="Every taxed line in a period (CSV)")
def tax_detail(conn: Db, who: ReadKey, date_from: From = None, date_to: To = None) -> Response:
    start, end = _default_range(conn, date_from, date_to)
    _noted(conn, who, "tax_detail", period=f"{start} to {end}")
    return _csv(conn, "tax-detail", f"{start}-to-{end}", export.tax_detail(conn, start, end))


@router.get("/export/contacts.csv", summary="Customers and suppliers (CSV)")
def contacts(conn: Db, who: ReadKey) -> Response:
    _noted(conn, who, "contacts")
    return _csv(conn, "contacts", date.today().isoformat(), export.contacts(conn))


@router.get("/export/audit-trail.csv", summary="The audit trail for a period (CSV)")
def audit_trail(conn: Db, who: ReadKey, date_from: From = None, date_to: To = None) -> Response:
    start, end = _default_range(conn, date_from, date_to)
    _noted(conn, who, "audit_trail", period=f"{start} to {end}")
    return _csv(conn, "audit-trail", f"{start}-to-{end}", export.audit_trail(conn, start, end))


@router.get("/export/accountant.zip", summary="Everything an accountant needs for a period, in one zip")
def accountant(conn: Db, who: ReadKey, date_from: From = None, date_to: To = None) -> Response:
    """Profit and loss, balance sheet, trial balance, general ledger, journal, the tax
    summary and detail, and contacts, each as CSV, with a README."""
    start, end = _default_range(conn, date_from, date_to)
    _noted(conn, who, "accountant_pack", period=f"{start} to {end}")
    return Response(
        export.accountant_pack(conn, start, end),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{_slug(conn)}-{start}-to-{end}.zip"'},
    )


# ---------------------------------------------------------------------------
# Backups


@router.get("/backups/status", summary="When the install was last backed up and checked")
def status(main: MainDb, _: ReadKey) -> dict[str, Any]:
    return {
        "last_backup": backup.recorded(main, "last_backup"),
        "last_check": backup.recorded(main, "last_check"),
    }


@router.get("/backups/download", summary="Download a backup of these books now (owner only)")
def download(request: Request, conn: Db, owner: OwnerPrincipal) -> FileResponse:
    """These books and their attachments as a zip, made on the spot. `ledgerstudio restore
    FILE` puts them back on any install: in place of the same books, or alongside others."""
    settings: Settings = request.app.state.settings
    assert owner.entity_id is not None
    work = Path(tempfile.mkdtemp())
    path = work / f"ledgerstudio-books-{_slug(conn)}-{date.today().isoformat()}.zip"
    backup.write_entity(settings, owner.entity_id, path)
    with transaction(conn):
        audit.record(conn, owner, "backup.download", "organisation", "1")

    def clean() -> None:
        path.unlink(missing_ok=True)
        work.rmdir()

    return FileResponse(
        path, media_type="application/zip", filename=path.name, background=BackgroundTask(clean)
    )
