"""Sending quotes and invoices by email, over the owner's own SMTP server.

Settings live in the `settings` table under "email". The password is write-only: the
API reports whether one is set, never what it is.
"""

from __future__ import annotations

import json
import smtplib
import sqlite3
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from typing import Any

from .db import now
from .errors import ProblemError


@dataclass(frozen=True, slots=True)
class EmailSettings:
    host: str = ""
    port: int = 587
    username: str = ""
    password: str = ""
    security: str = "starttls"  # starttls, tls or none
    from_email: str = ""
    from_name: str = ""
    bcc_self: bool = False

    @property
    def configured(self) -> bool:
        return bool(self.host and self.from_email)

    def public(self) -> dict[str, Any]:
        return {
            "host": self.host,
            "port": self.port,
            "username": self.username,
            "security": self.security,
            "from_email": self.from_email,
            "from_name": self.from_name,
            "bcc_self": self.bcc_self,
            "password_set": bool(self.password),
            "configured": self.configured,
        }


def get(conn: sqlite3.Connection) -> EmailSettings:
    row = conn.execute("SELECT value FROM settings WHERE name = 'email'").fetchone()
    return EmailSettings(**json.loads(row["value"])) if row else EmailSettings()


def save(conn: sqlite3.Connection, values: dict[str, Any]) -> EmailSettings:
    current = get(conn)
    merged = {field: getattr(current, field) for field in EmailSettings.__dataclass_fields__}
    merged.update({k: v for k, v in values.items() if v is not None})
    updated = EmailSettings(**merged)
    conn.execute(
        "INSERT INTO settings (name, value, updated_at) VALUES ('email', ?, ?)"
        " ON CONFLICT (name) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
        (json.dumps({field: getattr(updated, field) for field in EmailSettings.__dataclass_fields__}), now()),
    )
    return updated


HUB_ROUTE: Any = None
"""Behind StudioHub: shared.HubMail, which sends for accounts whose email goes through the hub."""


def through_hub() -> bool:
    """Is this account's email sent by StudioHub?"""
    from .config import HUB_ACCOUNT

    return HUB_ROUTE is not None and bool(HUB_ROUTE.applies(HUB_ACCOUNT.get()))


def ready(conn: sqlite3.Connection) -> bool:
    """Can email be sent? Behind StudioHub it's set up there."""
    return through_hub() or get(conn).configured


@dataclass(frozen=True, slots=True)
class Attachment:
    filename: str
    content: bytes
    content_type: str = "application/pdf"


def send(
    settings: EmailSettings,
    *,
    to: str,
    subject: str,
    text: str,
    attachments: list[Attachment] | None = None,
    reply_to: str = "",
) -> str:
    """Send one message; returns its Message-ID. Raises ProblemError with a plain reason.

    Behind StudioHub it goes through the hub with the account's sending settings (unless the
    owner chose Ledger's own in StudioHub), and the queue's id is returned instead."""
    from .config import HUB_ACCOUNT

    account_id = HUB_ACCOUNT.get()
    if HUB_ROUTE is not None and HUB_ROUTE.applies(account_id):
        from .shared import message as hub_message

        sent: str = HUB_ROUTE.send(
            account_id,
            hub_message(to=to, subject=subject, text=text, reply_to=reply_to, attachments=attachments or [],
                        from_name=settings.from_name),
        )  # fmt: skip
        return sent
    if not settings.configured:
        raise ProblemError(
            409, "email-not-set-up", "Email isn't set up", "Add your email server in Settings → Email first."
        )
    message = EmailMessage()
    message["From"] = formataddr((settings.from_name, settings.from_email))
    message["To"] = to
    if reply_to:
        message["Reply-To"] = reply_to
    if settings.bcc_self:
        message["Bcc"] = settings.from_email
    message["Subject"] = subject
    message["Message-ID"] = make_msgid(domain=settings.from_email.rpartition("@")[2] or None)
    message.set_content(text)
    for attachment in attachments or []:
        main, _, sub = attachment.content_type.partition("/")
        message.add_attachment(attachment.content, maintype=main, subtype=sub, filename=attachment.filename)

    try:
        if settings.security == "tls":
            with smtplib.SMTP_SSL(
                settings.host, settings.port, context=ssl.create_default_context(), timeout=30
            ) as smtp:
                _deliver(smtp, settings, message)
        else:
            with smtplib.SMTP(settings.host, settings.port, timeout=30) as smtp:
                if settings.security == "starttls":
                    smtp.starttls(context=ssl.create_default_context())
                _deliver(smtp, settings, message)
    except (smtplib.SMTPException, OSError) as exc:
        raise ProblemError(
            502, "email-failed", "The email couldn't be sent", f"The email server said: {exc}"
        ) from None
    return str(message["Message-ID"])


def _deliver(smtp: smtplib.SMTP, settings: EmailSettings, message: EmailMessage) -> None:
    if settings.username:
        smtp.login(settings.username, settings.password)
    smtp.send_message(message)
