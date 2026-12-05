"""/api/v1/tax and /api/v1/packs: tax codes, rates, a calculator, and the country packs."""

from __future__ import annotations

import json
import sqlite3
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any

from fastapi import APIRouter, Request
from pydantic import Field, field_validator

from .. import audit, money, packs, tax
from ..deps import Db, IdempotencyKey, ReadKey, SettingsKey, fingerprint, run_write
from ..errors import ProblemError, not_found
from ..schemas import IsoDate, Strict

router = APIRouter(tags=["Tax"])


def _rates(conn: sqlite3.Connection, component: str) -> list[dict[str, str]]:
    return [
        {"from": row["effective_from"], "rate": row["rate"]}
        for row in conn.execute(
            "SELECT * FROM tax_rates WHERE component_code = ? ORDER BY effective_from", (component,)
        )
    ]


def component_dict(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    account = conn.execute(
        "SELECT id, code, name FROM accounts WHERE id = ?", (row["account_id"],)
    ).fetchone()
    return {
        "code": row["code"],
        "name": row["name"],
        "base": row["base"],
        "account": {"id": account["id"], "code": account["code"], "name": account["name"]},
        "claimable": bool(row["claimable"]),
        "user_rates": bool(row["user_rates"]),
        "rates": _rates(conn, row["code"]),
    }


def code_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "code": row["code"],
        "name": row["name"],
        "description": row["description"],
        "components": json.loads(row["components"]),
        "boxes": json.loads(row["boxes"]),
        "archived": row["archived_at"] is not None,
    }


class Calculation(Strict):
    date: IsoDate
    tax_code: Annotated[str, Field(min_length=1, max_length=20)]
    amount: str
    inclusive: bool = False

    @field_validator("amount")
    @classmethod
    def _amount(cls, value: str) -> str:
        if money.parse(value) < 0:
            raise ValueError("Use a positive amount")
        return value


class Rate(Strict):
    rate: str
    """Percent, e.g. "6.25"."""

    @field_validator("rate")
    @classmethod
    def _rate(cls, value: str) -> str:
        try:
            number = Decimal(value)
        except InvalidOperation:
            raise ValueError("Use a percentage such as 6.25") from None
        exponent = number.as_tuple().exponent
        if (
            not number.is_finite()
            or number < 0
            or number > 100
            or (isinstance(exponent, int) and exponent < -4)
        ):
            raise ValueError("Use a percentage between 0 and 100, with up to 4 decimal places")
        return str(number.normalize()) if number != 0 else "0"


@router.get("/packs", summary="Country packs available")
def list_packs(_: ReadKey) -> dict[str, Any]:
    return {"data": [packs.summary(pack) for _, pack in sorted(packs.available().items())]}


@router.get("/packs/{country}", summary="A country pack in full")
def get_pack(country: str, _: ReadKey) -> dict[str, Any]:
    return packs.get(country)


@router.get("/tax/codes", summary="Tax codes")
def list_codes(conn: Db, _: ReadKey) -> dict[str, Any]:
    return {"data": [code_dict(row) for row in conn.execute("SELECT * FROM tax_codes ORDER BY rowid")]}


@router.get("/tax/components", summary="Tax components and their rates")
def list_components(conn: Db, _: ReadKey) -> dict[str, Any]:
    rows = conn.execute("SELECT * FROM tax_components ORDER BY rowid").fetchall()
    return {"data": [component_dict(conn, row) for row in rows]}


@router.put("/tax/components/{code}/rates/{effective_from}", summary="Set a rate from a date")
def set_rate(
    code: str,
    effective_from: IsoDate,
    body: Rate,
    request: Request,
    conn: Db,
    key: SettingsKey,
    idempotency_key: IdempotencyKey = None,
) -> Any:
    """Adds a rate that applies from a date, or changes one. A rate can't be changed
    once something has been posted under it, because that would change past figures:
    add a new rate from a later date instead."""

    def action() -> tuple[int, Any]:
        row = conn.execute("SELECT * FROM tax_components WHERE code = ?", (code,)).fetchone()
        if row is None:
            raise not_found("Tax component", code)
        before = component_dict(conn, row)
        later = conn.execute(
            "SELECT MIN(effective_from) FROM tax_rates WHERE component_code = ? AND effective_from > ?",
            (code, effective_from),
        ).fetchone()[0]
        used = conn.execute(
            "SELECT 1 FROM journal_lines l JOIN journal_entries e ON e.id = l.entry_id"
            " WHERE l.tax_component = ? AND e.date >= ? AND (? IS NULL OR e.date < ?) LIMIT 1",
            (code, effective_from, later, later),
        ).fetchone()
        current = conn.execute(
            "SELECT rate FROM tax_rates WHERE component_code = ? AND effective_from <= ?"
            " ORDER BY effective_from DESC LIMIT 1",
            (code, effective_from),
        ).fetchone()
        if used and (current is None or Decimal(current["rate"]) != Decimal(body.rate)):
            raise ProblemError(
                409,
                "rate-in-use",
                "That rate is already in use",
                "Entries have been posted under it. Add a new rate from a later date instead.",
            )
        conn.execute(
            "INSERT INTO tax_rates (component_code, effective_from, rate) VALUES (?, ?, ?)"
            " ON CONFLICT (component_code, effective_from) DO UPDATE SET rate = excluded.rate",
            (code, effective_from, body.rate),
        )
        after = component_dict(conn, row)
        audit.record(conn, key, "tax.rate", "tax_component", code, before, after)
        return 200, after

    return run_write(conn, key, idempotency_key, fingerprint(request, body), action)


@router.post("/tax/calculate", summary="Work out the tax on an amount")
def calculate(body: Calculation, conn: Db, _: ReadKey) -> dict[str, Any]:
    """Nothing is saved. Shows the net, each tax and the total, as an invoice would."""
    result = tax.calculate(
        conn, date=body.date, code=body.tax_code, amount=money.parse(body.amount), inclusive=body.inclusive
    )
    return result.as_dict()
