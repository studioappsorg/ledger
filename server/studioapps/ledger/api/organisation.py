"""/api/v1/organisation: the business or club these books belong to, and the lock date."""

from __future__ import annotations

import sqlite3
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request
from pydantic import Field, field_validator

from .. import audit, packs, titles
from ..db import now, transaction
from ..deps import Db, IdempotencyKey, OwnerPrincipal, ReadKey, SettingsKey, WriteKey, fingerprint, run_write
from ..errors import ProblemError
from ..schemas import IsoDate, Strict

router = APIRouter(prefix="/organisation", tags=["Organisation"])

_FIELDS = (
    "name",
    "entity_type",
    "country",
    "currency",
    "year_end_month",
    "year_end_day",
    "tax_registered",
    "tax_basis",
    "tax_period",
    "business_number",
    "address",
    "email",
    "phone",
    "payment_terms_days",
    "payment_details",
    "quote_valid_days",
)
_DAYS_IN_MONTH = (31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)


def get(conn: sqlite3.Connection) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM organisation WHERE id = 1").fetchone()
    return {
        "name": row["name"],
        "entity_type": row["entity_type"],
        "country": row["country"],
        "currency": row["currency"],
        "year_end": {"month": row["year_end_month"], "day": row["year_end_day"]},
        "locked_through": row["locked_through"],
        "business_number": row["business_number"],
        "address": row["address"],
        "email": row["email"],
        "phone": row["phone"],
        "payment_terms_days": row["payment_terms_days"],
        "payment_details": row["payment_details"],
        "quote_valid_days": row["quote_valid_days"],
        "pack": {"country": row["pack"], "version": row["pack_version"]} if row["pack"] else None,
        "tax": {
            "registered": bool(row["tax_registered"]),
            "basis": row["tax_basis"],
            "period": row["tax_period"],
        },
        "region": row["region"],
        "updated_at": row["updated_at"],
        "document_titles": titles.effective(conn) if row["pack"] else {},
        **packs.wording(row),
    }


def _check_tax_choices(conn: sqlite3.Connection, changes: dict[str, Any]) -> None:
    country = conn.execute("SELECT pack FROM organisation WHERE id = 1").fetchone()[0]
    if country is None:
        return
    rules = packs.get(country)["tax"]
    for field, options in (("tax_basis", rules["bases"]), ("tax_period", rules["periods"])):
        if field in changes and changes[field] not in options:
            raise ProblemError(
                422,
                "bad-tax-setting",
                "Not an option for this country",
                f"{field} must be one of: {', '.join(options)}.",
            )


class YearEnd(Strict):
    month: Annotated[int, Field(ge=1, le=12)]
    day: Annotated[int, Field(ge=1, le=31)]


class OrganisationUpdate(Strict):
    name: Annotated[str | None, Field(min_length=1, max_length=200)] = None
    entity_type: Literal["business", "club"] | None = None
    country: Annotated[str | None, Field(pattern=r"^[A-Z]{2}$")] = None
    currency: Annotated[str | None, Field(pattern=r"^[A-Z]{3}$")] = None
    year_end: YearEnd | None = None
    tax_registered: bool | None = None
    tax_basis: Annotated[str | None, Field(max_length=20)] = None
    """One of the pack's bases, e.g. cash or accrual (AU), payments or invoice (NZ)."""
    tax_period: Annotated[str | None, Field(max_length=20)] = None
    """One of the pack's periods, e.g. quarterly."""
    business_number: Annotated[str | None, Field(max_length=50)] = None
    """ABN, NZBN or EIN, printed on invoices."""
    address: Annotated[str | None, Field(max_length=500)] = None
    email: Annotated[str | None, Field(max_length=200)] = None
    phone: Annotated[str | None, Field(max_length=50)] = None
    payment_terms_days: Annotated[int | None, Field(ge=0, le=365)] = None
    payment_details: Annotated[str | None, Field(max_length=1000)] = None
    """How to pay, printed on invoices: bank account details and so on."""
    quote_valid_days: Annotated[int | None, Field(ge=1, le=365)] = None

    @field_validator("year_end")
    @classmethod
    def _real_day(cls, value: YearEnd | None) -> YearEnd | None:
        if value is not None and value.day > _DAYS_IN_MONTH[value.month - 1]:
            raise ValueError("That month doesn't have that many days")
        return value


class PackChoice(Strict):
    country: Annotated[str, Field(pattern=r"^[A-Za-z]{2}$")]
    region: Annotated[str | None, Field(max_length=10)] = None
    """For a pack with regions, such as Canada's provinces."""


class Lock(Strict):
    locked_through: IsoDate | None
    """Nothing may be posted on or before this date. Null removes the lock."""


@router.get("", summary="The organisation")
def read(conn: Db, _: ReadKey) -> dict[str, Any]:
    return get(conn)


@router.patch("", summary="Change the organisation's details")
def update(
    body: OrganisationUpdate,
    request: Request,
    conn: Db,
    key: SettingsKey,
    idempotency_key: IdempotencyKey = None,
) -> Any:
    def action() -> tuple[int, Any]:
        before = get(conn)
        changes: dict[str, Any] = body.model_dump(exclude_unset=True, exclude={"year_end"})
        if body.year_end is not None:
            changes["year_end_month"] = body.year_end.month
            changes["year_end_day"] = body.year_end.day
        changes = {k: v for k, v in changes.items() if k in _FIELDS and v is not None}
        _check_tax_choices(conn, changes)
        if "tax_registered" in changes:
            changes["tax_registered"] = int(changes["tax_registered"])
        if changes:
            assignments = ", ".join(f"{column} = ?" for column in changes)
            conn.execute(
                f"UPDATE organisation SET {assignments}, updated_at = ? WHERE id = 1",
                (*changes.values(), now()),
            )
            audit.record(conn, key, "organisation.update", "organisation", "1", before, get(conn))
        return 200, get(conn)

    return run_write(conn, key, idempotency_key, fingerprint(request, body), action)


@router.put("/pack", summary="Set up from a country pack")
def apply_pack(body: PackChoice, request: Request, conn: Db, key: WriteKey) -> Any:
    """Sets the country, currency, year end and tax rules, and adds the pack's starter
    chart of accounts. Only before anything has been posted."""

    def action() -> tuple[int, Any]:
        packs.apply(conn, key, body.country, region=body.region.upper() if body.region else None)
        return 200, get(conn)

    return run_write(conn, key, None, fingerprint(request, body), action)


@router.put("/lock", summary="Set or move the lock date")
def lock(body: Lock, request: Request, conn: Db, owner: OwnerPrincipal) -> Any:
    """Owner only. Locks the books up to and including a date, usually the end of a
    filed GST period or a closed year. Moving it earlier reopens those dates, and is
    recorded in the audit log like every other change."""

    def action() -> tuple[int, Any]:
        before = get(conn)
        if body.locked_through == before["locked_through"]:
            return 200, before
        conn.execute(
            "UPDATE organisation SET locked_through = ?, updated_at = ? WHERE id = 1",
            (body.locked_through, now()),
        )
        earlier = before["locked_through"] and (
            body.locked_through is None or body.locked_through < before["locked_through"]
        )
        audit.record(
            conn, owner, "period.unlock" if earlier else "period.lock", "organisation", "1", before, get(conn)
        )
        return 200, get(conn)

    return run_write(conn, owner, None, fingerprint(request, body), action)


class DocumentTitles(Strict):
    invoice: Annotated[str | None, Field(max_length=60)] = None
    credit_note: Annotated[str | None, Field(max_length=60)] = None
    quote: Annotated[str | None, Field(max_length=60)] = None
    statement: Annotated[str | None, Field(max_length=60)] = None


@router.get("/document-titles", summary="What printed documents are called")
def document_titles(conn: Db, _: ReadKey) -> dict[str, Any]:
    """The name printed on each kind of document, the country's usual name, any of your own,
    the words the law expects (when registered for tax), and warnings where a name leaves them
    out."""
    return titles.public(conn)


@router.put("/document-titles", summary="Rename printed documents")
def set_document_titles(body: DocumentTitles, conn: Db, key: WriteKey) -> dict[str, Any]:
    """An empty string goes back to the country's usual name. Names that leave out words the law
    expects are saved, with a warning."""
    with transaction(conn):
        before = titles.effective(conn)
        titles.save(conn, body.model_dump(exclude_unset=True))
        audit.record(
            conn,
            key,
            "settings.document_titles",
            "settings",
            "document_titles",
            before,
            titles.effective(conn),
        )
    return titles.public(conn)


@router.get("/studiohub", summary="Behind StudioHub: what comes from the hub")
def studiohub(request: Request, _: ReadKey) -> dict[str, Any]:
    """`hub: false` standalone. Behind the hub: whether email goes through it, and the business
    name new books start with."""
    from ..config import HUB_ACCOUNT
    from ..shared import view

    settings = request.app.state.settings
    account_id = HUB_ACCOUNT.get()
    if not settings.hub or not account_id:
        return {"hub": False}
    return view(settings, account_id)
