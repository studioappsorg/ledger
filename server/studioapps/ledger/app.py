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

log = logging.getLogger("studioapps.ledger")


def run_schedules(settings: Settings) -> int:
    """Make the repeating invoices and bills that have come due, in every set of books."""
    from . import repeats
    from .config import HUB_ACCOUNT
    from .entities import entity_ids

    main = connect(settings.database_path)
    try:
        ids = entity_ids(main)
        owners = {
            r["id"]: r["account_id"] for r in main.execute("SELECT id, account_id FROM entities")
        } if ids else {}  # fmt: skip
    finally:
        main.close()
    made = 0
    for entity_id in ids:
        book = settings.book(entity_id)
        if not book.database_path.exists():
            continue
        conn = connect(book.database_path)
        scope = HUB_ACCOUNT.set(owners.get(entity_id) if settings.hub else None)
        try:
            made += len(
                repeats.run_due(conn, audit_log.SYSTEM, date.today().isoformat(), book.attachments_dir)
            )
        except Exception:  # one set of books going wrong mustn't stop the others
            log.exception("Repeating documents failed for %s", entity_id)
        finally:
            HUB_ACCOUNT.reset(scope)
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
        if settings.hub:
            from .hub import load_names

            settings.data_dir.mkdir(parents=True, exist_ok=True)
            if settings.database_path.exists():
                load_names(settings)  # so each account's books can be found while migrating
        applied = migrate(settings)
        if applied:
            log.info("Applied migrations: %s", ", ".join(applied))
        from .entities import reconcile_all

        if found := reconcile_all(settings):  # books in an account's folder are its books
            log.info("Listed %d set(s) of books found in account folders", found)
        task = asyncio.create_task(_hourly(settings)) if settings.scheduler else None
        if settings.hub:
            import threading

            from .hub import load_names, report_started

            load_names(settings)
            threading.Thread(target=report_started, args=(settings,), daemon=True).start()
            from . import hubevents

            hubevents.configure(settings)
            from . import mailer, shared

            mailer.HUB_ROUTE = shared.HubMail(settings)
            stop = threading.Event()
            if settings.scheduler:  # the business details from the hub, and email waiting to go
                threading.Thread(
                    target=shared.keep_current, args=(settings, mailer.HUB_ROUTE, stop), daemon=True
                ).start()
        yield
        if task:
            task.cancel()
        if settings.hub:
            stop.set()
            mailer.HUB_ROUTE = None

    if settings.hub:
        return _behind_hub(settings, lifespan)
    return _app(settings, lifespan)


def _app(settings: Settings, lifespan: Any = None) -> FastAPI:
    """The API and the web app."""
    app = FastAPI(
        title="Ledger API",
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


def _behind_hub(settings: Settings, lifespan: Any) -> FastAPI:
    """Behind StudioHub: the hub's calls at /_studio/, and everything else at the base path,
    each request for the account and person the gateway names (see hub.py)."""
    from studioapps.hub import GatewayOnly
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    from .hub import HubScope, hub_keys, studio_router

    outer = FastAPI(title="Ledger", version=__version__, lifespan=lifespan, openapi_url=None, docs_url=None)
    outer.state.settings = settings
    errors.install(outer)
    outer.include_router(studio_router(settings, hub_keys(settings)))
    inner = _app(settings)
    # The sample company is built through the API, signed in as its owner, from inside the
    # server: that goes to a copy of the app without the gateway's checks.
    inner.state.plain = _app(settings)
    outer.state.plain = inner.state.plain  # and the Demo module's sample books (demo.py), from /_studio
    inner.add_middleware(HubScope, settings=settings)
    outer.mount(settings.base_path or "/", inner)
    # Added last, run first: only the gateway gets past, and only its X-Forwarded-For counts.
    outer.add_middleware(ProxyHeadersMiddleware, trusted_hosts=list(settings.gateway_ips))
    outer.add_middleware(
        GatewayOnly, name="Ledger", gateway_ips=settings.gateway_ips, problems=errors.problems
    )
    return outer
