"""/api/v1/setup: the first-run questions, answered in one go."""

from __future__ import annotations

import sqlite3
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request
from pydantic import Field

from .. import audit, packs
from ..db import now
from ..deps import Db, ReadKey, WriteKey, fingerprint, run_write
from ..errors import ProblemError
from ..schemas import Strict
from . import organisation

router = APIRouter(prefix="/setup", tags=["Setup"])


class Setup(Strict):
    """The setup wizard's five questions."""

    name: Annotated[str, Field(min_length=1, max_length=200)]
    entity_type: Literal["business", "club"] = "business"
    country: Annotated[str, Field(pattern=r"^[A-Za-z]{2}$")]
    tax_registered: bool = False
    tax_basis: Annotated[str | None, Field(max_length=20)] = None
    tax_period: Annotated[str | None, Field(max_length=20)] = None
    year_end: organisation.YearEnd | None = None
    """Defaults to the country's usual year end."""
    region: Annotated[str | None, Field(max_length=10)] = None
    """For a pack with regions (Canada's provinces): sets the usual tax code."""
    # For "another country" (country XX): what the books need to know instead of a pack.
    country_name: Annotated[str | None, Field(max_length=100)] = None
    currency: Annotated[str | None, Field(pattern=r"^[A-Za-z]{3}$")] = None
    tax_name: Annotated[str | None, Field(max_length=40)] = None
    tax_rate: Annotated[str | None, Field(pattern=r"^\d{1,2}(\.\d{1,4})?$")] = None
    """The standard rate as a percentage, e.g. "15" or "7.5"."""


def status(conn: sqlite3.Connection) -> dict[str, Any]:
    org = conn.execute("SELECT name, pack FROM organisation WHERE id = 1").fetchone()
    has_bank = conn.execute(
        "SELECT 1 FROM accounts WHERE bank = 1 AND archived_at IS NULL LIMIT 1"
    ).fetchone()
    steps = {
        "organisation": bool(org["name"]),
        "country": org["pack"] is not None,
        "bank_account": has_bank is not None,
    }
    return {"steps": [{"key": k, "done": v} for k, v in steps.items()], "complete": all(steps.values())}


@router.get("", summary="What's set up so far")
def get_status(conn: Db, _: ReadKey) -> dict[str, Any]:
    return status(conn)


@router.post("", summary="Answer the setup questions")
def run_setup(body: Setup, request: Request, conn: Db, key: WriteKey) -> Any:
    """Names the organisation and sets it up from its country's pack: currency, year end,
    tax rules and a starter chart of accounts (with club accounts for a club). Can be run
    again with different answers until the first entry is posted."""
    pack = packs.get(body.country)
    rules = pack["tax"]
    basis = body.tax_basis or rules["bases"][0]
    period = body.tax_period or rules["default_period"]
    for field, value, options in (
        ("tax_basis", basis, rules["bases"]),
        ("tax_period", period, rules["periods"]),
    ):
        if value not in options:
            raise ProblemError(
                422,
                "bad-tax-setting",
                "Not an option for this country",
                f"{field} must be one of: {', '.join(options)}.",
            )

    def action() -> tuple[int, Any]:
        before = organisation.get(conn)
        conn.execute(
            "UPDATE organisation SET name = ?, entity_type = ?, updated_at = ? WHERE id = 1",
            (body.name, body.entity_type, now()),
        )
        packs.apply(
            conn,
            key,
            body.country,
            region=body.region.upper() if body.region else None,
            tax_name=body.tax_name,
            tax_rate=body.tax_rate if body.tax_registered else "0",
            currency=body.currency,
            country_name=body.country_name,
        )
        year_end = body.year_end or organisation.YearEnd(**pack["year_end"])
        conn.execute(
            "UPDATE organisation SET tax_registered = ?, tax_basis = ?, tax_period = ?,"
            " year_end_month = ?, year_end_day = ?, updated_at = ? WHERE id = 1",
            (int(body.tax_registered), basis, period, year_end.month, year_end.day, now()),
        )
        after = organisation.get(conn)
        audit.record(conn, key, "organisation.setup", "organisation", "1", before, after)
        return 200, {"organisation": after, "setup": status(conn)}

    return run_write(conn, key, None, fingerprint(request, body), action)
