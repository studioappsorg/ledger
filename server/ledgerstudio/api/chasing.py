"""/api/v1: reminders for overdue invoices, and customer statements."""

from __future__ import annotations

from datetime import date as Date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request, Response
from pydantic import EmailStr, Field

from .. import audit, chasing, documents, mailer, pdf
from ..db import now, transaction
from ..deps import Db, ReadKey, WriteKey, current_book
from ..errors import ProblemError
from ..schemas import IsoDate, Strict

router = APIRouter(tags=["Getting paid"])
StatementKind = Literal["outstanding", "activity"]


def _today() -> str:
    return Date.today().isoformat()


def _org(conn: Any) -> Any:
    return conn.execute("SELECT name, email FROM organisation WHERE id = 1").fetchone()


# ---------------------------------------------------------------------------
# Overdue


@router.get("/overdue", summary="Customers with overdue invoices")
def overdue(conn: Db, _: ReadKey) -> dict[str, Any]:
    """Most owing first, with each invoice, how late it is and when it was last chased."""
    return {"data": chasing.overdue(conn, _today()), "email_ready": mailer.get(conn).configured}


class RemindAll(Strict):
    contact_ids: Annotated[list[str] | None, Field(max_length=500)] = None
    """Only these customers; all with overdue invoices when left out."""


@router.post("/overdue/remind", summary="Email reminders for overdue invoices")
def remind_all(body: RemindAll, conn: Db, key: WriteKey) -> dict[str, Any]:
    """One email per customer, listing their overdue invoices, with their statement attached.
    Customers with no email address are skipped (and listed)."""
    today = _today()
    settings = mailer.get(conn)
    if not settings.configured:
        raise ProblemError(
            409, "email-not-set-up", "Email isn't set up", "Set up email in Settings → Email first."
        )
    org = _org(conn)
    sent: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for entry in chasing.overdue(conn, today):
        if body.contact_ids is not None and entry["contact"]["id"] not in body.contact_ids:
            continue
        if not entry["contact"]["email"]:
            skipped.append({"contact": entry["contact"], "reason": "No email address"})
            continue
        draft = chasing.overdue_draft(conn, entry)
        statement = chasing.outstanding(conn, entry["contact"]["id"], today)
        try:
            message_id = mailer.send(
                settings,
                to=draft["to"],
                subject=draft["subject"],
                text=draft["text"],
                attachments=[
                    mailer.Attachment(
                        chasing.statement_filename(statement), chasing.statement_pdf(conn, statement)
                    )
                ],
                reply_to=org["email"],
            )
        except ProblemError as problem:
            skipped.append({"contact": entry["contact"], "reason": problem.detail or problem.title})
            continue
        ids = [i["id"] for i in entry["invoices"]]
        with transaction(conn):
            chasing.mark_reminded(conn, ids, now())
            for invoice_id in ids:
                audit.record(
                    conn,
                    key,
                    "invoice.remind",
                    "invoice",
                    invoice_id,
                    after={"to": draft["to"], "with": "statement", "message_id": message_id},
                )
        sent.append({"contact": entry["contact"], "invoices": len(ids), "owing": entry["owing"]})
    return {"sent": sent, "skipped": skipped}


def _invoice(conn: Any, invoice_id: str) -> dict[str, Any]:
    kind = documents.KINDS["invoice"]
    row = documents.load(conn, kind, invoice_id)
    data = documents.public(conn, row, _today())
    if row["status"] != "approved" or documents.balance(conn, row) <= 0:
        raise ProblemError(409, "nothing-owing", "Nothing is owing on this invoice", None)
    return data


@router.get("/invoices/{invoice_id}/reminder", summary="The suggested reminder for an invoice")
def reminder(invoice_id: str, conn: Db, _: ReadKey) -> dict[str, Any]:
    data = _invoice(conn, invoice_id)
    row = conn.execute("SELECT reminders, reminded_at FROM documents WHERE id = ?", (invoice_id,)).fetchone()
    return {
        **chasing.reminder_draft(conn, data, _today()),
        "reminders": row["reminders"],
        "reminded_at": row["reminded_at"],
    }


class RemindOne(Strict):
    to: EmailStr | None = None
    subject: Annotated[str | None, Field(max_length=300)] = None
    message: Annotated[str | None, Field(max_length=5000)] = None
    attach_statement: bool = False


@router.post("/invoices/{invoice_id}/remind", summary="Email a reminder for an invoice")
def remind(invoice_id: str, body: RemindOne, request: Request, conn: Db, key: WriteKey) -> dict[str, Any]:
    """The invoice is attached (and the customer's statement, if asked)."""
    data = _invoice(conn, invoice_id)
    draft = chasing.reminder_draft(conn, data, _today())
    to = str(body.to) if body.to else draft["to"]
    if not to:
        raise ProblemError(422, "no-email", "No email address", "Add an email address to the customer first.")
    attachments = [
        mailer.Attachment(
            f"{data['number']}.pdf", pdf.render(conn, data, files_dir=current_book(request).attachments_dir)
        )
    ]
    if body.attach_statement:
        statement = chasing.outstanding(conn, data["contact"]["id"], _today())
        attachments.append(
            mailer.Attachment(chasing.statement_filename(statement), chasing.statement_pdf(conn, statement))
        )
    message_id = mailer.send(
        mailer.get(conn),
        to=to,
        subject=body.subject or draft["subject"],
        text=body.message or draft["text"],
        attachments=attachments,
        reply_to=_org(conn)["email"],
    )
    with transaction(conn):
        chasing.mark_reminded(conn, [invoice_id], now())
        audit.record(
            conn,
            key,
            "invoice.remind",
            "invoice",
            invoice_id,
            after={
                "to": to,
                "with": "invoice and statement" if body.attach_statement else "invoice",
                "message_id": message_id,
            },
        )
    return reminder(invoice_id, conn, key)


# ---------------------------------------------------------------------------
# Statements


def _statement(
    conn: Any, contact_id: str, kind: str, as_at: str | None, date_from: str | None, date_to: str | None
) -> dict[str, Any]:
    return chasing.statement(conn, contact_id, kind, as_at, date_from, date_to)


@router.get("/contacts/{contact_id}/statement", summary="A customer's statement")
def statement(
    contact_id: str,
    conn: Db,
    _: ReadKey,
    kind: StatementKind = "outstanding",
    as_at: Annotated[
        IsoDate | None, Query(description="Outstanding: as at this date (default today)")
    ] = None,
    date_from: Annotated[IsoDate | None, Query(alias="from", description="Activity: from")] = None,
    date_to: Annotated[IsoDate | None, Query(alias="to", description="Activity: to (default today)")] = None,
) -> dict[str, Any]:
    """*outstanding*: every invoice unpaid on a date, less unused credit, with how late each is.
    *activity*: the opening balance, every invoice, credit, payment and refund in a period, and
    the closing balance."""
    return _statement(conn, contact_id, kind, as_at, date_from, date_to)


@router.get("/contacts/{contact_id}/statement.pdf", summary="A customer's statement as a PDF")
def statement_pdf(
    contact_id: str,
    conn: Db,
    _: ReadKey,
    kind: StatementKind = "outstanding",
    as_at: Annotated[IsoDate | None, Query()] = None,
    date_from: Annotated[IsoDate | None, Query(alias="from")] = None,
    date_to: Annotated[IsoDate | None, Query(alias="to")] = None,
) -> Response:
    data = _statement(conn, contact_id, kind, as_at, date_from, date_to)
    return Response(
        chasing.statement_pdf(conn, data),
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{chasing.statement_filename(data)}"'},
    )


class SendStatement(Strict):
    kind: StatementKind = "outstanding"
    as_at: IsoDate | None = None
    date_from: Annotated[IsoDate | None, Field(alias="from")] = None
    date_to: Annotated[IsoDate | None, Field(alias="to")] = None
    to_email: EmailStr | None = None
    subject: Annotated[str | None, Field(max_length=300)] = None
    message: Annotated[str | None, Field(max_length=5000)] = None


@router.post("/contacts/{contact_id}/statement/send", summary="Email a customer their statement")
def send_statement(contact_id: str, body: SendStatement, conn: Db, key: WriteKey) -> dict[str, Any]:
    data = _statement(conn, contact_id, body.kind, body.as_at, body.date_from, body.date_to)
    to = str(body.to_email) if body.to_email else data["contact"]["email"]
    if not to:
        raise ProblemError(422, "no-email", "No email address", "Add an email address to the customer first.")
    org = _org(conn)
    text = body.message or (
        f"Hi {data['contact']['name']},\n\nPlease find your statement attached. The balance is"
        f" {chasing.money_text(conn, data['balance'])}.\n\nKind regards,\n{org['name']}"
    )
    message_id = mailer.send(
        mailer.get(conn),
        to=to,
        subject=body.subject or f"Statement from {org['name']}",
        text=text,
        attachments=[mailer.Attachment(chasing.statement_filename(data), chasing.statement_pdf(conn, data))],
        reply_to=org["email"],
    )
    with transaction(conn):
        audit.record(
            conn,
            key,
            "contact.statement",
            "contact",
            contact_id,
            after={"to": to, "kind": data["kind"], "balance": data["balance"], "message_id": message_id},
        )
    return {"sent_to": to, "balance": data["balance"]}
