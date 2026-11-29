"""/api/v1/health, /api/v1/me and /api/v1/integrity"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from .. import __version__, audit, ledger
from ..deps import Db, MainDb, ReadKey

router = APIRouter(tags=["System"])


@router.get("/health", summary="Health check")
def health(conn: MainDb) -> dict[str, Any]:
    """Unauthenticated. Used by Docker and uptime monitors."""
    conn.execute("SELECT 1").fetchone()
    return {"status": "ok", "version": __version__}


@router.get("/me", summary="Describe the current API key or login")
def me(key: ReadKey) -> dict[str, Any]:
    return {
        "id": key.id,
        "name": key.name,
        "kind": key.kind,
        "role": key.role,
        "scopes": sorted(key.scopes),
        "entity_id": key.entity_id,
    }


@router.get("/integrity", summary="Check the books are sound")
def integrity(conn: Db, _: ReadKey) -> dict[str, Any]:
    """Re-checks the whole journal: every entry balances, the trial balance totals zero,
    entry numbers have no gaps, and reversals point both ways."""
    problems = ledger.integrity_problems(conn) + audit.verify(conn)[0]
    return {"ok": not problems, "problems": problems}
