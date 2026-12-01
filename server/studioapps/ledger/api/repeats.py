"""/api/v1/repeats: repeating invoices and bills."""

from __future__ import annotations

from datetime import date as Date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request
from pydantic import Field

from .. import repeats
from ..db import transaction
from ..deps import Db, ReadKey, WriteKey, current_book
from ..errors import ProblemError
from ..schemas import IsoDate, Strict
from .documents import LineIn

router = APIRouter(prefix="/repeats", tags=["Repeating"])
Unit = Literal["week", "month", "year"]
Action = Literal["draft", "approve", "send"]


class Template(Strict):
    reference: Annotated[str, Field(max_length=100)] = ""
    amounts: Literal["exclusive", "inclusive"] = "exclusive"
    notes: Annotated[str, Field(max_length=2000)] = ""
    lines: Annotated[list[LineIn], Field(min_length=1, max_length=300)]
    """Descriptions can say {month}, {next_month}, {year} or {date}."""


class RepeatIn(Strict):
    document_id: Annotated[str | None, Field(max_length=40)] = None
    """Copy the contact and lines from this invoice or bill. Or give kind, contact_id and template."""
    kind: Literal["invoice", "bill"] | None = None
    contact_id: Annotated[str | None, Field(max_length=40)] = None
    template: Template | None = None
    name: Annotated[str, Field(max_length=200)] = ""
    every: Annotated[int, Field(ge=1, le=52)] = 1
    unit: Unit = "month"
    start_date: IsoDate
    """The first one. Later ones keep its day of the month."""
    end_date: IsoDate | None = None
    times: Annotated[int | None, Field(ge=1, le=1000)] = None
    due_days: Annotated[int | None, Field(ge=0, le=365)] = None
    """Each is due this many days after its date. Default: the usual payment terms."""
    action: Action = "draft"
    """draft: make a draft to check; approve: make it approved; send: approve and email (invoices)."""


class RepeatChange(Strict):
    name: Annotated[str | None, Field(max_length=200)] = None
    every: Annotated[int | None, Field(ge=1, le=52)] = None
    unit: Unit | None = None
    next_date: IsoDate | None = None
    end_date: IsoDate | None = None
    times: Annotated[int | None, Field(ge=1, le=1000)] = None
    due_days: Annotated[int | None, Field(ge=0, le=365)] = None
    action: Action | None = None
    status: Literal["active", "paused", "ended"] | None = None
    template: Template | None = None


@router.get("", summary="Repeating invoices and bills")
def list_repeats(
    conn: Db, _: ReadKey, kind: Annotated[Literal["invoice", "bill"] | None, Query()] = None
) -> dict[str, Any]:
    rows = conn.execute(
        "SELECT * FROM repeats WHERE (? IS NULL OR kind = ?)"
        " ORDER BY status = 'ended', status = 'paused', next_date, created_at",
        (kind, kind),
    ).fetchall()
    return {"data": [repeats.public(conn, r) for r in rows]}


@router.post("", status_code=201, summary="Set up a repeating invoice or bill")
def create(body: RepeatIn, conn: Db, key: WriteKey) -> dict[str, Any]:
    with transaction(conn):
        if body.document_id:
            kind, contact_id, template = repeats.template_from(conn, body.document_id)
        elif body.kind and body.contact_id and body.template:
            kind, contact_id, template = body.kind, body.contact_id, body.template.model_dump()
        else:
            raise ProblemError(
                422,
                "what-to-repeat",
                "What should repeat?",
                "Give document_id, or kind, contact_id and template.",
            )
        repeat_id = repeats.create(
            conn,
            key,
            kind=kind,
            contact_id=contact_id,
            template=template,
            name=body.name,
            every=body.every,
            unit=body.unit,
            start_date=body.start_date,
            end_date=body.end_date,
            times=body.times,
            due_days=body.due_days,
            action=body.action,
        )
    return repeats.public(conn, repeats.load(conn, repeat_id))


@router.post("/run", summary="Make whatever has come due now")
def run(request: Request, conn: Db, key: WriteKey) -> dict[str, Any]:
    """The server does this hourly by itself; this is for not waiting."""
    made = repeats.run_due(conn, key, Date.today().isoformat(), current_book(request).attachments_dir)
    return {"made": made}


@router.get("/{repeat_id}", summary="A repeating invoice or bill")
def get(repeat_id: str, conn: Db, _: ReadKey) -> dict[str, Any]:
    return repeats.public(conn, repeats.load(conn, repeat_id))


@router.patch("/{repeat_id}", summary="Change, pause, resume or end a repeating invoice or bill")
def change(repeat_id: str, body: RepeatChange, conn: Db, key: WriteKey) -> dict[str, Any]:
    """Moving `next_date` restarts the schedule from that date. Ending can't be undone."""
    changes = body.model_dump(exclude_unset=True)
    if "template" in changes and body.template is not None:
        changes["template"] = body.template.model_dump()
    with transaction(conn):
        repeats.update(conn, key, repeat_id, changes)
    return repeats.public(conn, repeats.load(conn, repeat_id))
