"""Telling StudioHub what happened, for its activity feed (contract 2 events, design §4.3).

Behind the hub only. An event is sent from a background thread once the change it reports has
been saved (checked by looking for it again), so a request that fails never reports anything.
Each event has a stable id, so sending one twice is harmless: the hub keeps it once.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .config import HUB_ACCOUNT, HUB_ACCOUNT_NAMES, HUB_SLUG, Settings
from .db import connect

log = logging.getLogger("studioapps.ledger")

_settings: Settings | None = None
Sender = Callable[[dict[str, Any]], None]
SAVED_WAIT = 1.0
"""Seconds before checking the change was saved and sending."""


def configure(settings: Settings | None) -> None:
    global _settings
    _settings = (
        settings if settings and settings.hub and settings.hub_url and settings.app_credential else None
    )


def _post(body: dict[str, Any]) -> None:
    assert _settings is not None
    request = urllib.request.Request(
        f"{_settings.hub_url}/_hub/api/apps/{HUB_SLUG}/events",
        data=json.dumps(body).encode(),
        method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {_settings.app_credential}"},
    )
    with urllib.request.urlopen(request, timeout=10) as response:  # the hub's internal address
        response.read()


send: Sender = _post
"""Replaced in tests."""

quiet_books: set[str] = set()
"""Books being filled with the Demo module's sample business (demo.py): what's loaded is the past,
so none of it is reported."""


def emit(
    event_type: str,
    event_id: str,
    data: dict[str, Any],
    *,
    link: str = "",
    saved: tuple[Path, str, tuple[Any, ...]] | None = None,
) -> None:
    """Report an event for the account in hand. `link` is inside Ledger ("/invoices/inv_1"); with
    `saved`, it opens the books the change was saved in. `saved` is (books database, query, args):
    the event goes only if the query finds a row."""
    if _settings is None:
        return
    account_id = HUB_ACCOUNT.get()
    username = HUB_ACCOUNT_NAMES.get(account_id or "")
    if not username:
        return
    # Each set of books is a folder named for it: books/<entity id>/ledgerstudio.db.
    books = saved[0].parent.name if saved and saved[0].parent.name.startswith("ent_") else ""
    if books and books in quiet_books:
        return
    if link:
        link = f"{_settings.base_path}{link}" + (f"?books={books}" if books else "")
    body = {
        "id": event_id,
        "type": event_type,
        "account": username,
        "occurred_at": datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "data": data,
        "link": link or None,
    }
    from .hubactions import caused_by

    if caused_by():  # an automation's step led to this: the hub stops loops with it
        body["caused_by"] = caused_by()

    def deliver() -> None:
        time.sleep(SAVED_WAIT)
        if saved is not None:
            database, query, args = saved
            conn = connect(database)
            try:
                if conn.execute(query, args).fetchone() is None:
                    return  # the change didn't stick
            finally:
                conn.close()
        for attempt in range(3):
            try:
                send(body)
                return
            except Exception as exc:
                if attempt == 2:
                    log.info("Couldn't tell StudioHub about %s: %s", event_type, exc)
                time.sleep(2 * (attempt + 1))

    threading.Thread(target=deliver, name="ledger-hub-event", daemon=True).start()
