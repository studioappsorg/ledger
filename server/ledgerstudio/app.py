"""Application factory."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date
from typing import Any

from fastapi import APIRouter, FastAPI, Request

from . import __version__, errors, web
from . import audit as audit_log
from .accounts import LoginThrottle
from .api import (
    accounts,
    attachments,
    auth,
    bank,
    chasing,
    contacts,
    data,
    documents,
    entities,
    inbox,
    items,
    journal,
    layouts,
    opening,
    organisation,
    overview,
    payments,
    repeats,
    reports,
    setup,
    system,
    tax,
    tenancy,
    transactions,
    users,
    yearend,
)
from .config import Settings
from .db import connect, migrate

log = logging.getLogger("ledgerstudio")


def run_schedules(settings: Settings) -> int:
    """Make the repeating invoices and bills that have come due, in every set of books."""
    from . import repeats
    from .entities import entity_ids

    main = connect(settings.database_path)
    try:
        ids = entity_ids(main)
    finally:
        main.close()
    made = 0
    for entity_id in ids:
        book = settings.book(entity_id)
        if not book.database_path.exists():
            continue
        conn = connect(book.database_path)
        try:
            made += len(
                repeats.run_due(conn, audit_log.SYSTEM, date.today().isoformat(), book.attachments_dir)
            )
        except Exception:  # one set of books going wrong mustn't stop the others
            log.exception("Repeating documents failed for %s", entity_id)
        finally:
            conn.close()
    return made


async def _hourly(settings: Settings) -> None:
    await asyncio.sleep(15)  # let startup finish
    while True:
        try:
            made = await asyncio.to_thread(run_schedules, settings)
            if made:
                log.info("Made %d repeating document(s)", made)
        except Exception:
            log.exception("Scheduled work failed")
        await asyncio.sleep(3600)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        applied = migrate(settings)
        if applied:
            log.info("Applied migrations: %s", ", ".join(applied))
        task = asyncio.create_task(_hourly(settings)) if settings.scheduler else None
        yield
        if task:
            task.cancel()

    app = FastAPI(
        title="LedgerStudio API",
        version=__version__,
        summary="Free, self-hosted bookkeeping for people starting out.",
        lifespan=lifespan,
        openapi_url="/api/v1/openapi.json",
        docs_url="/api/docs",
        redoc_url=None,
    )
    app.state.settings = settings

    @app.middleware("http")
    async def remember_origin(request: Request, call_next: Any) -> Any:
        """Every audit entry a request makes notes where it came from."""
        token = audit_log.origin.set(
            audit_log.Origin(
                request.client.host if request.client else "", request.headers.get("user-agent", "")
            )
        )
        try:
            return await call_next(request)
        finally:
            audit_log.origin.reset(token)

    app.state.login_throttle = LoginThrottle()
    errors.install(app)

    v1 = APIRouter(prefix="/api/v1")
    for module in (
        system,
        auth,
        entities,
        users,
        setup,
        organisation,
        accounts,
        tax,
        contacts,
        items,
        transactions,
        documents.quotes,
        documents.invoices,
        documents.credit_notes,
        documents.bills,
        documents.supplier_credits,
        payments,
        bank,
        journal,
        attachments,
        reports,
        yearend,
        data,
        overview,
        inbox,
        layouts,
        opening,
        chasing,
        repeats,
        tenancy,
    ):
        v1.include_router(module if isinstance(module, APIRouter) else module.router)
    app.include_router(v1)
    app.include_router(web.router)  # last: it answers every other GET with the web app
    return app
