"""/api/v1/year-end: the year-end screen and the closing stock entry."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request

from .. import money, yearend
from ..deps import Db, IdempotencyKey, ReadKey, WriteKey, fingerprint, run_write
from ..schemas import IsoDate, NonNegativeAmount, Strict

router = APIRouter(prefix="/year-end", tags=["Year end"])


@router.get("", summary="A year end: stock, lock state and help")
def get(
    conn: Db,
    _: ReadKey,
    year_end: Annotated[IsoDate | None, Query(description="Defaults to the most recent year end")] = None,
) -> dict[str, Any]:
    """The opening and closing stock for a financial year, whether it's locked, the
    recent year ends to choose from, and the country pack's year-end help."""
    today = date.today().isoformat()
    chosen = year_end or yearend.latest_year_end(conn, today)
    return {**yearend.status(conn, chosen), "year_ends": yearend.recent_year_ends(conn, today)}


class ClosingStock(Strict):
    year_end: IsoDate
    value: NonNegativeAmount
    """The counted stock value, e.g. "4250.00"; 0 when nothing is left."""
    memo: str = ""


@router.post("/closing-stock", summary="Enter the closing stock value at a year end")
def closing_stock(
    body: ClosingStock,
    request: Request,
    conn: Db,
    key: WriteKey,
    idempotency_key: IdempotencyKey = None,
) -> Any:
    """Brings the stock account to the value given, posting the difference to cost of
    sales. Entering it again posts only the further change."""

    def action() -> tuple[int, Any]:
        value = money.parse(body.value)
        return 200, yearend.closing_stock(conn, key, year_end=body.year_end, value=value, memo=body.memo)

    return run_write(conn, key, idempotency_key, fingerprint(request, body), action)
