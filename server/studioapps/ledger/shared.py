"""The business details shared with StudioHub, and email through the hub
(StudioHub-Functional-Design.md §5).

Ledger's details live in each set of books (`organisation`), because each set can be a
different business or club with its own name and tax number (§5.2). So behind the hub:

- the hub's sections (profile, branding, regional, tax, sending, roles) are kept per account,
  in `<account folder>/shared.db`, marked "from StudioHub";
- they're the starting values for **new** books; existing books keep their own details and
  the Settings screen says so;
- quotes, invoices, statements and reminders are emailed through the hub (with their PDF),
  from a queue that retries while the hub can't be reached. The owner can switch Ledger back
  to its own email settings in StudioHub (Business > Sending email).

Standalone (STUDIO_HUB=off) none of this is used, and Ledger sends with its own settings.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from typing import Any

from studioapps.mail import Attachment, HubSender, MailError, MailQueue, Message
from studioapps.mail.queue import TABLE_SQL as QUEUE_SQL
from studioapps.settings import Profile, Regional, SettingsStore, Tax

from .config import HUB_SLUG, Settings
from .db import connect, now, transaction

log = logging.getLogger("studioapps.ledger")

USES = ["profile", "branding", "regional", "tax", "sending", "roles"]


def account_db(settings: Settings, account_id: str) -> sqlite3.Connection:
    """The account's shared.db, made if it isn't there yet."""
    folder = settings.account_folder(account_id)
    folder.mkdir(parents=True, exist_ok=True)
    conn = connect(folder / "shared.db")
    SettingsStore(conn).create()
    conn.executescript(QUEUE_SQL)
    return conn


def mail_through_hub(conn: sqlite3.Connection) -> bool:
    row = conn.execute("SELECT value FROM shared_settings_state WHERE key = 'mail_through_hub'").fetchone()
    return row is None or row["value"] == "1"


def apply(settings: Settings, account_id: str, document: dict[str, Any]) -> list[str]:
    """Store what the hub sent (PUT /_studio/accounts/{a}/settings, or pulled)."""
    conn = account_db(settings, account_id)
    try:
        with transaction(conn):
            sections = {k: v for k, v in (document.get("settings") or {}).items() if k in USES}
            changed = SettingsStore(conn).apply_from_hub(sections, int(document["version"]))
            conn.execute(
                "INSERT INTO shared_settings_state (key, value) VALUES ('mail_through_hub', ?)"
                " ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                ("1" if document.get("mail_through_hub", True) else "0",),
            )
        return changed
    finally:
        conn.close()


def hub_version(settings: Settings, account_id: str) -> int | None:
    conn = account_db(settings, account_id)
    try:
        return SettingsStore(conn).hub_version()
    finally:
        conn.close()


def view(settings: Settings, account_id: str) -> dict[str, Any]:
    """For the Settings screen behind the hub."""
    conn = account_db(settings, account_id)
    try:
        profile: Profile = SettingsStore(conn).get("profile")
        return {
            "hub": True,
            "mail_through_hub": mail_through_hub(conn),
            "business_name": profile.trading_name or profile.business_name,
            "change_url": "/business",
        }
    finally:
        conn.close()


# --------------------------------------------------------------------------- books


def offered(settings: Settings, main: sqlite3.Connection, account_id: str) -> dict[str, Any]:
    """The account's first set of books' details as shared sections, for the hub to offer
    when Ledger joins (§5.4). Ledger's own email settings come too, so nobody retypes them."""
    from . import mailer

    row = main.execute(
        "SELECT id FROM entities WHERE account_id = ? ORDER BY created_at, id LIMIT 1", (account_id,)
    ).fetchone()
    if row is None:
        return {}
    book = settings.book(row["id"], account_id)
    if not book.database_path.exists():
        return {}
    conn = connect(book.database_path)
    try:
        org = conn.execute("SELECT * FROM organisation WHERE id = 1").fetchone()
        email = mailer.get(conn)
    finally:
        conn.close()
    if org is None:
        return {}
    lines = [line.strip() for line in (org["address"] or "").splitlines() if line.strip()]
    found: dict[str, Any] = {
        "profile": {
            "business_name": org["name"],
            "email": org["email"] or "",
            "phone": org["phone"] or "",
            "address": {"line1": lines[0][:200] if lines else "", "line2": ", ".join(lines[1:])[:200],
                        "country": org["country"] or ""},
        },
        "regional": {
            "country": org["country"] or "",
            "currency": org["currency"] or "",
            "financial_year_start": _year_start(org["year_end_month"], org["year_end_day"]),
        },
        "tax": {
            "registered": bool(org["tax_registered"]),
            "registration_number": org["business_number"] or "",
            **({"tax_name": org["tax_name"]} if org["tax_name"] else {}),
        },
    }  # fmt: skip
    if email.configured:
        found["sending"] = {
            "method": "smtp", "from_name": email.from_name, "from_email": email.from_email,
            "smtp": {"host": email.host, "port": email.port, "security": email.security,
                     "username": email.username, "password": email.password},
        }  # fmt: skip
    return found


def _year_start(month: int, day: int) -> str:
    """The day after the year end: 30 June → 07-01."""
    from datetime import date, timedelta

    try:
        start = date(2025, month, day) + timedelta(days=1)  # not a leap year: 28 Feb → 03-01
    except ValueError:
        return ""
    return f"{start.month:02d}-{start.day:02d}"


def start_new_book(settings: Settings, account_id: str | None, book: sqlite3.Connection) -> None:
    """A new set of books behind the hub starts with the hub's details (§5.2)."""
    if not settings.hub or not account_id:
        return
    shared = account_db(settings, account_id)
    try:
        store = SettingsStore(shared)
        if store.source("profile") != "hub":
            return
        profile: Profile = store.get("profile")
        tax: Tax = store.get("tax")
        regional: Regional = store.get("regional")
    finally:
        shared.close()
    address = "\n".join(profile.address.lines())
    values: dict[str, Any] = {
        "name": profile.business_name or profile.trading_name,
        "email": str(profile.email or ""),
        "phone": profile.phone,
        "address": address,
    }
    if tax.registration_number:
        values["business_number"] = tax.registration_number
    if tax.registered:
        values["tax_registered"] = 1
    if regional.financial_year_start:
        month, day = (int(p) for p in regional.financial_year_start.split("-"))
        from datetime import date, timedelta

        end = date(2025, month, day) - timedelta(days=1)
        values["year_end_month"], values["year_end_day"] = end.month, end.day
    sets = ", ".join(f"{k} = ?" for k in values)
    book.execute(f"UPDATE organisation SET {sets}, updated_at = ? WHERE id = 1", (*values.values(), now()))


# --------------------------------------------------------------------------- email through the hub


class HubMail:
    """Sends Ledger's email through StudioHub for accounts that do (design §5.3)."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._lock = threading.Lock()

    def applies(self, account_id: str | None) -> bool:
        if not account_id or not self.settings.hub_url or not self.settings.app_credential:
            return False
        conn = account_db(self.settings, account_id)
        try:
            return mail_through_hub(conn)
        finally:
            conn.close()

    def sender(self, account_id: str) -> HubSender:
        from .config import HUB_ACCOUNT_NAMES

        return HubSender(
            self.settings.hub_url, HUB_SLUG, HUB_ACCOUNT_NAMES[account_id], self.settings.app_credential
        )

    def send(self, account_id: str, message: Message) -> str:
        """Queue it, then try straight away. Returns the queue's id. A hub that can't be reached
        now means a retry later, not a failure: the message is never sent another way."""
        conn = account_db(self.settings, account_id)
        try:
            mail_id = MailQueue(conn).add(message)
            self._send_due(conn, account_id)
            failed = conn.execute(
                "SELECT last_error FROM mail_queue WHERE id = ? AND status = 'failed'", (mail_id,)
            ).fetchone()
        finally:
            conn.close()
        if failed:
            from .errors import ProblemError

            raise ProblemError(502, "email-failed", "The email couldn't be sent", failed["last_error"])
        return mail_id

    def _send_due(self, conn: sqlite3.Connection, account_id: str) -> int:
        with self._lock:
            try:
                return MailQueue(conn).send_due(self.sender(account_id))
            except MailError:
                return 0

    def retry_all(self, main: sqlite3.Connection) -> int:
        sent = 0
        for row in main.execute("SELECT id FROM accounts WHERE status = 'active'").fetchall():
            try:
                folder = self.settings.account_folder(row["id"])
            except KeyError:
                continue
            if not (folder / "shared.db").exists():
                continue
            conn = account_db(self.settings, row["id"])
            try:
                sent += self._send_due(conn, row["id"])
            finally:
                conn.close()
        return sent


def message(
    *, to: str, subject: str, text: str, reply_to: str, attachments: list[Any], from_name: str = ""
) -> Message:
    return Message(
        to=to, subject=subject, text=text, reply_to=reply_to, from_name=from_name,
        attachments=[Attachment(a.filename, a.content, a.content_type) for a in attachments],
    )  # fmt: skip


def pull(settings: Settings) -> int:
    """Ask the hub for each account's settings with the last version seen (start-up, hourly)."""
    from urllib.parse import quote

    from .hub import _get_json

    if not settings.hub_url or not settings.app_credential:
        return 0
    main = connect(settings.database_path)
    try:
        rows = main.execute(
            "SELECT id, hub_username FROM accounts WHERE status = 'active' AND hub_username IS NOT NULL"
        ).fetchall()
    finally:
        main.close()
    pulled = 0
    for row in rows:
        try:
            seen = hub_version(settings, row["id"])
            query = f"?version={seen}" if seen is not None else ""
            answer = _get_json(
                f"{settings.hub_url}/_hub/api/apps/{HUB_SLUG}/accounts/{quote(row['hub_username'])}/settings{query}",
                settings.app_credential,
            )
            if answer.get("changed"):
                apply(settings, row["id"], answer)
                pulled += 1
        except Exception:
            log.warning("Couldn't get %s's settings from StudioHub", row["hub_username"], exc_info=True)
    return pulled


def keep_current(settings: Settings, route: HubMail, stop: threading.Event) -> None:
    """Pull the settings hourly, and retry waiting email every minute."""
    minutes = 0
    while not stop.is_set():
        if minutes % 60 == 0:
            pull(settings)
        main = connect(settings.database_path)
        try:
            route.retry_all(main)
        except Exception:
            log.exception("Retrying email through StudioHub failed")
        finally:
            main.close()
        minutes += 1
        stop.wait(60)
