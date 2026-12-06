"""/api/v1/overview: what the side panels show."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from .. import overview
from ..deps import Db, ReadKey
from ..errors import not_found

router = APIRouter(tags=["Overview"])


@router.get("/overview/needs-doing", summary="What needs doing in these books")
def needs_doing(conn: Db, _: ReadKey) -> dict[str, Any]:
    """Overdue invoices, bills due this week, bank lines to match, drafts, quotes about to
    expire, the latest tax return and the year end, each with where to deal with it; and
    bank balances with money in and out this month."""
    return overview.needs_doing(conn)


@router.get("/contacts/{contact_id}/summary", summary="A contact at a glance")
def contact_summary(contact_id: str, conn: Db, _: ReadKey) -> dict[str, Any]:
    """What they owe you or you owe them, their open documents, and recent payments."""
    if not conn.execute("SELECT 1 FROM contacts WHERE id = ?", (contact_id,)).fetchone():
        raise not_found("Contact", contact_id)
    return overview.contact_summary(conn, contact_id)


@router.get("/search", summary="Find documents, contacts and items in the open books")
def search(conn: Db, _: ReadKey, q: str = "", limit: int = 8) -> dict[str, Any]:
    """The same search StudioHub's search everywhere uses, in the books that are open."""
    from .. import search as finding

    return {"results": finding.find(conn, q[:100], max(1, min(limit, 20)))}
