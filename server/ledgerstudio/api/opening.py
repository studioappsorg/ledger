"""/api/v1/opening-balances: bringing books across from another system."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter
from pydantic import Field

from .. import opening
from ..db import transaction
from ..deps import Db, OwnerPrincipal, ReadKey
from ..schemas import IsoDate, NonNegativeAmount, PositiveAmount, Strict

router = APIRouter(prefix="/opening-balances", tags=["Opening balances"])

Text = Annotated[str, Field(max_length=200)]


class BalanceLine(Strict):
    account: Annotated[str, Field(min_length=1, max_length=40)]
    """Account id or code."""
    debit: NonNegativeAmount = "0"
    credit: NonNegativeAmount = "0"


class Owing(Strict):
    contact: Annotated[str, Field(min_length=1, max_length=200)]
    """A contact's id, or a name (a new name becomes a new contact)."""
    number: Text = ""
    """The invoice or bill number in the old system."""
    date: IsoDate | None = None
    due_date: IsoDate | None = None
    amount: PositiveAmount
    """What's still owing, including tax."""


class OpeningIn(Strict):
    switch_date: IsoDate
    """The first day in LedgerStudio. Balances are as at the end of the day before."""
    lines: Annotated[list[BalanceLine], Field(default_factory=list, max_length=1000)]
    invoices: Annotated[list[Owing], Field(default_factory=list, max_length=5000)]
    bills: Annotated[list[Owing], Field(default_factory=list, max_length=5000)]
    lock: bool = True
    """Lock everything up to the opening balances' date, so they can't be changed by accident."""


@router.get("", summary="Whether opening balances have been entered")
def get(conn: Db, _: ReadKey) -> dict[str, Any]:
    return opening.summary(conn)


@router.post("", status_code=201, summary="Enter the opening balances (owner only)")
def enter(body: OpeningIn, conn: Db, owner: OwnerPrincipal) -> dict[str, Any]:
    """The old system's trial balance as at the day before the switch (every account except
    receivable and payable), and the invoices and bills still owing then. Debits must equal
    credits, counting the invoices as debits and the bills as credits."""
    with transaction(conn):
        opening.post(
            conn,
            owner,
            switch_date=body.switch_date,
            lines=[line.model_dump() for line in body.lines],
            invoices=[item.model_dump() for item in body.invoices],
            bills=[item.model_dump() for item in body.bills],
            lock=body.lock,
        )
    return opening.summary(conn)


@router.delete("", summary="Undo the opening balances (owner only)")
def undo(conn: Db, owner: OwnerPrincipal) -> dict[str, Any]:
    """Reverses them, while nothing has been paid or credited against the invoices and bills."""
    with transaction(conn):
        opening.undo(conn, owner)
    return opening.summary(conn)
