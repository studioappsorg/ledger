"""Repeating invoices and bills: rent, retainers, subscriptions, club fees.

A repeat is a template (the contact, lines and notes) and a schedule: every N weeks, months or
years from a start date, until an end date or a number of times. Each time comes due it makes
a draft, or an approved document, or (invoices) an approved one emailed to the customer.

Dates keep the start's day of the month: a repeat starting on the 31st falls on the last day of
shorter months, then back on the 31st. Line descriptions can say {month}, {year}, {next_month}
or {date}, filled in for each one ("Rent for {month}" -> "Rent for November 2026").

`run_due` is called hourly by the server for every set of books, and by `ledgerstudio
run-repeats`. Making a document and moving the schedule on happen in one transaction, so a
date is never made twice; emails go out afterwards.
"""

from __future__ import annotations

import calendar
import json
import logging
import sqlite3
from datetime import date as Date
from datetime import timedelta
from typing import Any

from . import audit, documents, mailer, money, pdf
from .auth import Principal
from .db import now, transaction
from .errors import ProblemError, not_found
from .ids import new_id

log = logging.getLogger("ledgerstudio.repeats")
MAX_PER_RUN = 24
"""Catching up after a long gap makes at most this many of one repeat in a run."""


def occurrence(start: str, unit: str, every: int, n: int) -> str:
    """The date of the n-th one (0 is the start)."""
    first = Date.fromisoformat(start)
    if unit == "week":
        return (first + timedelta(weeks=every * n)).isoformat()
    months = every * n * (12 if unit == "year" else 1)
    year, month = divmod(first.month - 1 + months, 12)
    year += first.year
    day = min(first.day, calendar.monthrange(year, month + 1)[1])
    return Date(year, month + 1, day).isoformat()


def _next(row: sqlite3.Row | dict[str, Any], step: int, made: int) -> str | None:
    """The next date, `step` dates on from the start, with `made` made in all; None when the
    schedule is over."""
    if row["times"] is not None and made >= row["times"]:
        return None
    when = occurrence(row["start_date"], row["unit"], row["every"], step)
    if row["end_date"] and when > row["end_date"]:
        return None
    return when


def describe(row: sqlite3.Row | dict[str, Any]) -> str:
    """ "Every month", "Every 2 weeks", "Every year"."""
    unit = row["unit"]
    return f"Every {unit}" if row["every"] == 1 else f"Every {row['every']} {unit}s"


def fill(text: str, when: str) -> str:
    day = Date.fromisoformat(when)
    following = (day.replace(day=1) + timedelta(days=32)).replace(day=1)
    return (
        text.replace("{month}", f"{calendar.month_name[day.month]} {day.year}")
        .replace("{next_month}", f"{calendar.month_name[following.month]} {following.year}")
        .replace("{year}", str(day.year))
        .replace("{date}", pdf.day(when))
    )


def template_from(conn: sqlite3.Connection, document_id: str) -> tuple[str, str, dict[str, Any]]:
    """(kind, contact id, template) from an existing invoice or bill."""
    row = conn.execute("SELECT * FROM documents WHERE id = ?", (document_id,)).fetchone()
    if row is None or row["kind"] not in ("invoice", "bill"):
        raise not_found("Invoice or bill", document_id)
    lines = [
        {
            "description": line["description"],
            "quantity": line["quantity"],
            "unit_price": money.format(line["unit_price"]),
            "account": line["account_id"],
            "item": line["item_id"],
            "tax_code": line["tax_code"] or "",
        }
        for line in conn.execute(
            "SELECT * FROM document_lines WHERE document_id = ? ORDER BY line_no", (document_id,)
        )
    ]
    template = {
        "reference": row["reference"],
        "amounts": row["amounts"],
        "notes": row["notes"],
        "lines": lines,
    }
    return row["kind"], row["contact_id"], template


def create(
    conn: sqlite3.Connection,
    actor: Principal,
    *,
    kind: str,
    contact_id: str,
    template: dict[str, Any],
    name: str,
    every: int,
    unit: str,
    start_date: str,
    end_date: str | None,
    times: int | None,
    due_days: int | None,
    action: str,
) -> str:
    """Runs inside a write transaction."""
    if kind == "bill" and action == "send":
        raise ProblemError(422, "bad-action", "Bills aren't emailed", "Choose draft or approve for a bill.")
    if not conn.execute("SELECT 1 FROM contacts WHERE id = ?", (contact_id,)).fetchone():
        raise ProblemError(422, "unknown-contact", "Unknown contact", None)
    if not template.get("lines"):
        raise ProblemError(422, "no-lines", "Add at least one line", None)
    if end_date and end_date < start_date:
        raise ProblemError(422, "bad-end", "The end is before the start", None)
    repeat_id = new_id("repeat")
    moment = now()
    values = {"start_date": start_date, "unit": unit, "every": every, "times": times, "end_date": end_date}
    conn.execute(
        "INSERT INTO repeats (id, kind, name, contact_id, template, every, unit, start_date, next_date,"
        " end_date, times, due_days, action, created_by, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            repeat_id,
            kind,
            name,
            contact_id,
            json.dumps(template),
            every,
            unit,
            start_date,
            _next(values, 0, 0),
            end_date,
            times,
            due_days,
            action,
            actor.id,
            moment,
            moment,
        ),
    )
    audit.record(conn, actor, "repeat.create", "repeat", repeat_id, after=public(conn, load(conn, repeat_id)))
    return repeat_id


def load(conn: sqlite3.Connection, repeat_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM repeats WHERE id = ?", (repeat_id,)).fetchone()
    if row is None:
        raise not_found("Repeating document", repeat_id)
    found: sqlite3.Row = row
    return found


def _total(conn: sqlite3.Connection, kind: str, template: dict[str, Any], when: str) -> str:
    """What each one comes to, at today's tax rates."""
    try:
        priced = documents._priced_lines(
            conn, documents.KINDS[kind], when, _lines(template, when), template.get("amounts") == "inclusive"
        )
    except ProblemError:
        return ""
    return money.format(sum(line["net"] + line["tax"] for line in priced))


def _lines(template: dict[str, Any], when: str) -> list[documents.LineIn]:
    return [
        documents.LineIn(
            description=fill(line.get("description", ""), when),
            quantity=str(line.get("quantity") or "1"),
            unit_price=money.parse(str(line["unit_price"])),
            account=line.get("account"),
            item=line.get("item"),
            tax_code=line.get("tax_code"),
        )
        for line in template["lines"]
    ]


def public(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    template = json.loads(row["template"])
    contact = conn.execute(
        "SELECT id, name, email FROM contacts WHERE id = ?", (row["contact_id"],)
    ).fetchone()
    upcoming: list[str] = []
    if row["status"] == "active":
        for n in range(3):
            when = _next(row, row["step"] + n, row["made"] + n)
            if when is None:
                break
            upcoming.append(when)
    made = [
        {
            "date": r["date"],
            "document_id": r["document_id"],
            "number": documents.display_number(documents.KINDS[row["kind"]], r["number"])
            if r["number"]
            else None,
            "status": r["status"],
            "error": r["error"],
        }
        for r in conn.execute(
            "SELECT r.date, r.document_id, r.error, d.number, d.status FROM repeat_runs r"
            " LEFT JOIN documents d ON d.id = r.document_id WHERE r.repeat_id = ?"
            " ORDER BY r.id DESC LIMIT 24",
            (row["id"],),
        )
    ]
    return {
        "id": row["id"],
        "kind": row["kind"],
        "name": row["name"] or (template["lines"][0]["description"] if template["lines"] else ""),
        "contact": {"id": contact["id"], "name": contact["name"], "email": contact["email"]},
        "schedule": describe(row),
        "every": row["every"],
        "unit": row["unit"],
        "start_date": row["start_date"],
        "next_date": row["next_date"] if row["status"] == "active" else None,
        "end_date": row["end_date"],
        "times": row["times"],
        "made_count": row["made"],
        "due_days": row["due_days"],
        "action": row["action"],
        "status": row["status"],
        "last_error": row["last_error"],
        "template": template,
        "total": _total(conn, row["kind"], template, row["next_date"] or row["start_date"]),
        "upcoming": upcoming,
        "made": made,
    }


def update(conn: sqlite3.Connection, actor: Principal, repeat_id: str, changes: dict[str, Any]) -> None:
    """Change the schedule, what happens each time, the lines, or pause, resume or end it.
    Runs inside a write transaction."""
    row = load(conn, repeat_id)
    if row["status"] == "ended":
        raise ProblemError(409, "ended", "This one has ended", "Set up a new one instead.")
    before = public(conn, row)
    fields = dict(row)
    for key in ("name", "every", "unit", "end_date", "times", "due_days", "action", "status"):
        if key in changes:
            fields[key] = changes[key]
    if "template" in changes:
        fields["template"] = json.dumps(changes["template"])
    if fields["kind"] == "bill" and fields["action"] == "send":
        raise ProblemError(422, "bad-action", "Bills aren't emailed", None)
    moved = bool(changes.get("next_date")) and changes["next_date"] != row["next_date"]
    reshaped = fields["every"] != row["every"] or fields["unit"] != row["unit"]
    if moved or reshaped:
        # The schedule restarts from the (new) next date, keeping the count made so far.
        fields["start_date"] = changes.get("next_date") or row["next_date"] or row["start_date"]
        fields["step"] = 0
    fields["next_date"] = (
        _next(fields, fields["step"], fields["made"]) if fields["status"] != "ended" else None
    )
    if fields["next_date"] is None and fields["status"] == "active":
        fields["status"] = "ended"
    conn.execute(
        "UPDATE repeats SET name = ?, every = ?, unit = ?, start_date = ?, step = ?, next_date = ?,"
        " end_date = ?, times = ?, due_days = ?, action = ?, status = ?, template = ?, last_error = NULL,"
        " updated_at = ?"
        " WHERE id = ?",
        (
            fields["name"],
            fields["every"],
            fields["unit"],
            fields["start_date"],
            fields["step"],
            fields["next_date"],
            fields["end_date"],
            fields["times"],
            fields["due_days"],
            fields["action"],
            fields["status"],
            fields["template"],
            now(),
            repeat_id,
        ),
    )
    audit.record(
        conn, actor, "repeat.update", "repeat", repeat_id, before, public(conn, load(conn, repeat_id))
    )


def _make_one(conn: sqlite3.Connection, actor: Principal, row: sqlite3.Row, when: str) -> str:
    """Make the document for one date. Runs inside a write transaction."""
    kind = documents.KINDS[row["kind"]]
    template = json.loads(row["template"])
    org = conn.execute("SELECT payment_terms_days FROM organisation WHERE id = 1").fetchone()
    days = row["due_days"] if row["due_days"] is not None else org["payment_terms_days"]
    document_id = documents.save_draft(
        conn,
        actor,
        kind,
        document_id=None,
        contact_id=row["contact_id"],
        date=when,
        due_date=(Date.fromisoformat(when) + timedelta(days=days)).isoformat(),
        expiry_date=None,
        reference=fill(template.get("reference", ""), when),
        inclusive=template.get("amounts") == "inclusive",
        notes=fill(template.get("notes", ""), when),
        lines=_lines(template, when),
    )
    if row["action"] in ("approve", "send"):
        documents.approve(conn, actor, kind, document_id)
    return document_id


def run_due(conn: sqlite3.Connection, actor: Principal, today: str, files_dir: Any = None) -> list[str]:
    """Make everything due on or before `today`. Returns the ids of the documents made."""
    made_ids: list[str] = []
    to_send: list[tuple[str, str]] = []
    for repeat_id in [
        r[0]
        for r in conn.execute(
            "SELECT id FROM repeats WHERE status = 'active' AND next_date <= ? ORDER BY next_date", (today,)
        )
    ]:
        for _ in range(MAX_PER_RUN):
            with transaction(conn):
                row = load(conn, repeat_id)
                when = row["next_date"]
                if row["status"] != "active" or when is None or when > today:
                    break
                made = row["made"] + 1
                following = _next(row, row["step"] + 1, made)
                error = None
                document_id = None
                conn.execute("SAVEPOINT one")
                try:
                    document_id = _make_one(conn, actor, row, when)
                    conn.execute("RELEASE one")
                except ProblemError as problem:
                    conn.execute("ROLLBACK TO one")
                    conn.execute("RELEASE one")
                    error = f"{problem.title}. {problem.detail or ''}".strip()
                conn.execute(
                    "INSERT INTO repeat_runs (repeat_id, date, document_id, error, created_at)"
                    " VALUES (?, ?, ?, ?, ?)",
                    (repeat_id, when, document_id, error, now()),
                )
                conn.execute(
                    "UPDATE repeats SET made = ?, step = step + 1, next_date = ?, status = ?, last_error = ?,"
                    " updated_at = ? WHERE id = ?",
                    (made, following, "active" if following else "ended", error, now(), repeat_id),
                )
                if document_id:
                    made_ids.append(document_id)
                    if row["action"] == "send":
                        to_send.append((repeat_id, document_id))
                else:
                    log.warning("Repeat %s on %s: %s", repeat_id, when, error)
    for repeat_id, document_id in to_send:
        _send(conn, actor, repeat_id, document_id, files_dir)
    return made_ids


def _send(
    conn: sqlite3.Connection, actor: Principal, repeat_id: str, document_id: str, files_dir: Any
) -> None:
    kind = documents.KINDS["invoice"]
    data = documents.public(conn, documents.load(conn, kind, document_id))
    org = conn.execute("SELECT name, email FROM organisation WHERE id = 1").fetchone()
    to = data["contact"]["email"]
    try:
        if not to:
            raise ProblemError(422, "no-email", "No email address for the customer", None)
        heading = pdf.title(conn, kind)
        message_id = mailer.send(
            mailer.get(conn),
            to=to,
            subject=f"{heading} {data['number']} from {org['name']}",
            text=(
                f"Hi {data['contact']['name']},\n\nPlease find {heading.lower()} {data['number']} attached."
                f" {data['balance']} is due by {pdf.day(data.get('due_date'))}.\n\nThank you,\n{org['name']}"
            ),
            attachments=[
                mailer.Attachment(f"{data['number']}.pdf", pdf.render(conn, data, files_dir=files_dir))
            ],
            reply_to=org["email"],
        )
    except ProblemError as problem:
        with transaction(conn):
            conn.execute(
                "UPDATE repeats SET last_error = ? WHERE id = ?",
                (f"{data['number']} was made but not emailed: {problem.title}.", repeat_id),
            )
        return
    with transaction(conn):
        conn.execute("UPDATE documents SET sent_at = ? WHERE id = ?", (now(), document_id))
        audit.record(
            conn, actor, "invoice.send", "invoice", document_id, after={"to": to, "message_id": message_id}
        )
