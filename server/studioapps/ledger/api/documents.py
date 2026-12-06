"""/api/v1/quotes, /invoices and /credit-notes (and /bills, /supplier-credits from 0.6).

The same endpoints for every kind of document, made by `router_for`."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import date as Date
from datetime import timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request, Response
from pydantic import EmailStr, Field

from .. import audit, documents, ledger, mailer, money, payments, pdf
from ..db import now, transaction
from ..deps import Db, IdempotencyKey, Paging, ReadKey, WriteKey, current_book, fingerprint, run_write
from ..errors import ProblemError
from ..schemas import IsoDate, Strict

Text = Annotated[str, Field(max_length=2000)]


class LineIn(Strict):
    description: Annotated[str, Field(max_length=1000)] = ""
    quantity: Annotated[str, Field(max_length=20)] = "1"
    unit_price: Annotated[str, Field(max_length=20)]
    """Per unit; includes tax when the document's amounts are inclusive."""
    account: Annotated[str | None, Field(max_length=40)] = None
    item: Annotated[str | None, Field(max_length=40)] = None
    tax_code: Annotated[str | None, Field(max_length=20)] = None
    """Defaults to the item's or account's code. Send "" for no tax."""


class DocumentIn(Strict):
    contact_id: Annotated[str, Field(max_length=40)]
    date: IsoDate
    due_date: IsoDate | None = None
    """Invoices and bills. Defaults to the organisation's payment terms."""
    expiry_date: IsoDate | None = None
    """Quotes. Defaults to the organisation's quote validity."""
    reference: Annotated[str, Field(max_length=100)] = ""
    amounts: Literal["exclusive", "inclusive"] = "exclusive"
    notes: Text = ""
    lines: Annotated[list[LineIn], Field(min_length=1, max_length=300)]
    related_id: Annotated[str | None, Field(max_length=40)] = None
    """Credits: the invoice or bill this credit is for; it's applied when approved."""


class DateIn(Strict):
    date: IsoDate | None = None


class SendIn(Strict):
    to: EmailStr | None = None
    """Defaults to the contact's email."""
    subject: Annotated[str | None, Field(max_length=300)] = None
    message: Annotated[str | None, Field(max_length=5000)] = None


class PaymentIn(Strict):
    date: IsoDate
    bank_account: Annotated[str, Field(max_length=40)]
    amount: str | None = None
    """Defaults to the full amount owing."""
    reference: Annotated[str, Field(max_length=100)] = ""


class ApplyIn(Strict):
    document_id: Annotated[str, Field(max_length=40)]


def _plus_days(day: str, days: int) -> str:
    return (Date.fromisoformat(day) + timedelta(days=days)).isoformat()


def _lines(body: DocumentIn) -> list[documents.LineIn]:
    out = []
    for number, line in enumerate(body.lines, start=1):
        try:
            price = money.parse(line.unit_price)
            documents.parse_quantity(line.quantity)
        except ValueError as exc:
            raise ProblemError(422, "bad-line", f"Line {number} isn't right", str(exc)) from None
        if price < 0:
            raise ProblemError(422, "bad-line", f"Line {number} isn't right", "Prices can't be negative.")
        out.append(
            documents.LineIn(
                description=line.description,
                quantity=line.quantity,
                unit_price=price,
                account=line.account,
                item=line.item,
                tax_code=line.tax_code,
            )
        )
    return out


def _open_date(conn: sqlite3.Connection, preferred: str) -> str:
    """`preferred` if it's after the lock date, otherwise today."""
    lock = ledger.locked_through(conn)
    return preferred if lock is None or preferred > lock else Date.today().isoformat()


def email_document(
    conn: sqlite3.Connection,
    actor: Any,
    kind: documents.Kind,
    data: dict[str, Any],
    *,
    to: str | None,
    subject: str | None,
    message: str | None,
    files_dir: Any,
) -> tuple[str, str]:
    """Email a document's PDF to its contact (or `to`). Returns (address, message id). The
    caller marks it sent (`mark_sent`). Used by the API and by StudioHub's `invoice.send`."""
    row = documents.load(conn, kind, data["id"])
    if kind.posts and row["status"] != "approved":
        raise ProblemError(409, "not-approved", "Approve it first", "Only approved documents can be sent.")
    if row["status"] == "void":
        raise ProblemError(409, "void", "It's void", None)
    address = to or data["contact"]["email"]
    if not address:
        raise ProblemError(422, "no-email", "No email address", "Add an email address to the contact first.")
    org = conn.execute("SELECT name, email FROM organisation WHERE id = 1").fetchone()
    heading = pdf.title(conn, kind)
    subject = subject or f"{heading} {data['number']} from {org['name']}"
    if message:
        text = message
    elif kind.name == "quote":
        text = (
            f"Hi {data['contact']['name']},\n\nPlease find our quote {data['number']} attached,"
            f" for {data['total']}.\n\nThank you,\n{org['name']}"
        )
    elif kind.sign > 0:
        text = (
            f"Hi {data['contact']['name']},\n\nPlease find {heading.lower()} {data['number']} attached."
            f" {data['balance']} is due by {data.get('due_date')}.\n\nThank you,\n{org['name']}"
        )
    else:
        text = (
            f"Hi {data['contact']['name']},\n\nPlease find {heading.lower()} {data['number']}"
            f" attached.\n\n{org['name']}"
        )
    message_id = mailer.send(
        mailer.get(conn),
        to=address,
        subject=subject,
        text=text,
        attachments=[mailer.Attachment(f"{data['number']}.pdf", pdf.render(conn, data, files_dir=files_dir))],
        reply_to=org["email"],
    )
    return address, message_id


def mark_sent(
    conn: sqlite3.Connection, actor: Any, kind: documents.Kind, document_id: str, to: str, message_id: str
) -> None:
    """Call inside a transaction, once the email has gone."""
    row = documents.load(conn, kind, document_id)
    new_status = "sent" if kind.name == "quote" and row["status"] == "draft" else row["status"]
    conn.execute(
        "UPDATE documents SET sent_at = ?, status = ? WHERE id = ?", (now(), new_status, document_id)
    )
    audit.record(
        conn, actor, f"{kind.name}.send", kind.name, document_id, after={"to": to, "message_id": message_id}
    )


def _add_send(
    router: APIRouter,
    kind: documents.Kind,
    label: str,
    view: Callable[[sqlite3.Connection, str], dict[str, Any]],
) -> None:
    @router.post("/{document_id}/send", summary=f"Email the {label}")
    def send(document_id: str, body: SendIn, request: Request, conn: Db, key: WriteKey) -> dict[str, Any]:
        """Emails the PDF to the contact (or `to`). Drafts can't be sent, except quotes."""
        data = view(conn, document_id)
        to, message_id = email_document(
            conn, key, kind, data, to=str(body.to) if body.to else None, subject=body.subject,
            message=body.message, files_dir=current_book(request).attachments_dir,
        )  # fmt: skip
        with transaction(conn):
            mark_sent(conn, key, kind, document_id, to, message_id)
        return view(conn, document_id)


def router_for(kind_name: str, path: str, tag: str) -> APIRouter:
    kind = documents.KINDS[kind_name]
    router = APIRouter(prefix=f"/{path}", tags=[tag])
    label = kind.label.lower()

    def view(conn: sqlite3.Connection, document_id: str) -> dict[str, Any]:
        row = documents.load(conn, kind, document_id)
        data = documents.public(conn, row, Date.today().isoformat())
        if kind.posts:
            data["payments"] = payments.for_document(conn, document_id)
        if kind.sign < 0:
            data["applied_to"] = [
                {"id": r["document_id"], "amount": money.format(r["amount"]), "date": r["date"]}
                for r in conn.execute("SELECT * FROM allocations WHERE credit_id = ?", (document_id,))
            ]
        return data

    def save(conn: sqlite3.Connection, key: Any, body: DocumentIn, document_id: str | None) -> str:
        org = conn.execute(
            "SELECT payment_terms_days, quote_valid_days FROM organisation WHERE id = 1"
        ).fetchone()
        due = body.due_date
        expiry = body.expiry_date
        if kind.name == "quote":
            expiry = expiry or _plus_days(body.date, org["quote_valid_days"])
            due = None
        elif kind.sign > 0:
            due = due or _plus_days(body.date, org["payment_terms_days"])
            expiry = None
        else:
            due = expiry = None
        if kind.name == "bill" and body.reference:
            duplicate = conn.execute(
                "SELECT id FROM documents WHERE kind = 'bill' AND contact_id = ? AND reference = ?"
                " AND status != 'void' AND id != ?",
                (body.contact_id, body.reference, document_id or ""),
            ).fetchone()
            if duplicate:
                raise ProblemError(
                    409,
                    "duplicate-bill",
                    "That bill is already entered",
                    f"There's already a bill from this supplier with reference {body.reference}.",
                    existing_id=duplicate["id"],
                )
        if body.related_id and kind.sign > 0:
            raise ProblemError(422, "bad-related", "Only credits can point to another document", None)
        return documents.save_draft(
            conn,
            key,
            kind,
            document_id=document_id,
            contact_id=body.contact_id,
            date=body.date,
            due_date=due,
            expiry_date=expiry,
            reference=body.reference,
            inclusive=body.amounts == "inclusive",
            notes=body.notes,
            lines=_lines(body),
            related_id=body.related_id,
        )

    @router.get("", summary=f"List {label}s")
    def list_documents(
        conn: Db,
        _: ReadKey,
        page: Paging,
        status: Annotated[str | None, Query(description="draft, approved, void ...")] = None,
        contact_id: str | None = None,
        date_from: Annotated[IsoDate | None, Query(alias="from")] = None,
        date_to: Annotated[IsoDate | None, Query(alias="to")] = None,
    ) -> dict[str, Any]:
        """Newest first. `status` filters on the stored status (draft, sent, approved, void ...)."""
        conditions = ["kind = ?"]
        params: list[Any] = [kind.name]
        for clause, value in (
            ("status = ?", status),
            ("contact_id = ?", contact_id),
            ("date >= ?", date_from),
            ("date <= ?", date_to),
        ):
            if value:
                conditions.append(clause)
                params.append(value)
        if page.after:
            conditions.append("id < ?")
            params.append(page.after)
        rows = conn.execute(
            f"SELECT * FROM documents WHERE {' AND '.join(conditions)} ORDER BY id DESC LIMIT ?",
            (*params, page.limit + 1),
        ).fetchall()
        today = Date.today().isoformat()
        return page.result([documents.public(conn, row, today) for row in rows])

    @router.post("", status_code=201, summary=f"Create a draft {label}")
    def create(
        body: DocumentIn, request: Request, conn: Db, key: WriteKey, idempotency_key: IdempotencyKey = None
    ) -> Any:
        def action() -> tuple[int, Any]:
            return 201, view(conn, save(conn, key, body, None))

        return run_write(conn, key, idempotency_key, fingerprint(request, body), action)

    @router.get("/{document_id}", summary=f"Get a {label}")
    def get(document_id: str, conn: Db, _: ReadKey) -> dict[str, Any]:
        return view(conn, document_id)

    @router.put("/{document_id}", summary=f"Change a draft {label}")
    def update(document_id: str, body: DocumentIn, request: Request, conn: Db, key: WriteKey) -> Any:
        def action() -> tuple[int, Any]:
            return 200, view(conn, save(conn, key, body, document_id))

        return run_write(conn, key, None, fingerprint(request, body), action)

    @router.delete("/{document_id}", status_code=204, summary=f"Delete a draft {label}")
    def delete(document_id: str, conn: Db, key: WriteKey) -> Response:
        """Only unnumbered drafts. Anything with a number is voided instead, so numbers have no gaps."""
        with transaction(conn):
            row = documents.load(conn, kind, document_id)
            if row["status"] != "draft" or row["number"] is not None:
                raise ProblemError(
                    409, "not-deletable", "Void it instead", "Numbered documents are kept and voided."
                )
            before = documents.public(conn, row)
            conn.execute("DELETE FROM documents WHERE id = ?", (document_id,))
            audit.record(conn, key, f"{kind.name}.delete", kind.name, document_id, before=before)
        return Response(status_code=204)

    @router.post("/{document_id}/void", summary=f"Void a {label}")
    def void(document_id: str, body: DateIn, request: Request, conn: Db, key: WriteKey) -> Any:
        """An approved document is reversed on its own date if that's still open, otherwise today."""

        def action() -> tuple[int, Any]:
            row = documents.load(conn, kind, document_id)
            documents.void(conn, key, kind, document_id, body.date or _open_date(conn, row["date"]))
            return 200, view(conn, document_id)

        return run_write(conn, key, None, fingerprint(request, body), action)

    @router.get("/{document_id}/pdf", summary=f"The {label} as a PDF", include_in_schema=kind.side == "sale")
    def as_pdf(document_id: str, request: Request, conn: Db, _: ReadKey) -> Response:
        data = view(conn, document_id)
        content = pdf.render(conn, data, files_dir=current_book(request).attachments_dir)
        filename = f"{data['number'] or 'draft'}.pdf"
        return Response(
            content,
            media_type="application/pdf",
            headers={"Content-Disposition": f'inline; filename="{filename}"'},
        )

    if kind.side == "sale":
        _add_send(router, kind, label, view)

    if kind.posts:

        @router.post("/{document_id}/approve", summary=f"Approve a {label}")
        def approve(document_id: str, request: Request, conn: Db, key: WriteKey) -> Any:
            """Gives it its number and posts it. After this it can't be edited, only paid,
            credited or voided."""

            def action() -> tuple[int, Any]:
                documents.approve(conn, key, kind, document_id)
                return 200, view(conn, document_id)

            return run_write(conn, key, None, fingerprint(request, None), action)

    if kind.posts and kind.sign > 0:

        @router.post("/{document_id}/payments", status_code=201, summary=f"Record a payment on a {label}")
        def pay(
            document_id: str,
            body: PaymentIn,
            request: Request,
            conn: Db,
            key: WriteKey,
            idempotency_key: IdempotencyKey = None,
        ) -> Any:
            def action() -> tuple[int, Any]:
                row = documents.load(conn, kind, document_id)
                cents = money.parse(body.amount) if body.amount else documents.balance(conn, row)
                payments.record(
                    conn,
                    key,
                    direction="in" if kind.side == "sale" else "out",
                    date=body.date,
                    bank_account=body.bank_account,
                    contact_id=row["contact_id"],
                    reference=body.reference,
                    allocations=[payments.Allocation(document_id, cents)],
                )
                return 201, view(conn, document_id)

            return run_write(conn, key, idempotency_key, fingerprint(request, body), action)

    if kind.sign < 0:

        @router.post("/{document_id}/apply", summary=f"Use the {label} against a document")
        def apply(document_id: str, body: ApplyIn, request: Request, conn: Db, key: WriteKey) -> Any:
            def action() -> tuple[int, Any]:
                row = documents.load(conn, kind, document_id)
                if row["status"] != "approved":
                    raise ProblemError(409, "not-approved", "Approve it first", None)
                documents.apply_credit(
                    conn, kind, document_id, body.document_id, _open_date(conn, Date.today().isoformat())
                )
                audit.record(
                    conn, key, f"{kind.name}.apply", kind.name, document_id, after={"to": body.document_id}
                )
                return 200, view(conn, document_id)

            return run_write(conn, key, None, fingerprint(request, body), action)

    if kind.name == "quote":

        def set_status(conn: sqlite3.Connection, key: Any, document_id: str, status: str) -> dict[str, Any]:
            with transaction(conn):
                row = documents.load(conn, kind, document_id)
                if row["status"] in ("invoiced", "void"):
                    raise ProblemError(409, "closed", "This quote is closed", None)
                before = documents.public(conn, row)
                conn.execute(
                    "UPDATE documents SET status = ?, updated_at = ? WHERE id = ?",
                    (status, now(), document_id),
                )
                audit.record(
                    conn,
                    key,
                    f"quote.{status}",
                    "quote",
                    document_id,
                    before,
                    documents.public(conn, documents.load(conn, kind, document_id)),
                )
            return view(conn, document_id)

        @router.post("/{document_id}/accept", summary="Mark a quote accepted")
        def accept(document_id: str, conn: Db, key: WriteKey) -> dict[str, Any]:
            return set_status(conn, key, document_id, "accepted")

        @router.post("/{document_id}/decline", summary="Mark a quote declined")
        def decline(document_id: str, conn: Db, key: WriteKey) -> dict[str, Any]:
            return set_status(conn, key, document_id, "declined")

        @router.post("/{document_id}/convert", status_code=201, summary="Turn a quote into a draft invoice")
        def convert(document_id: str, body: DateIn, request: Request, conn: Db, key: WriteKey) -> Any:
            """Copies the lines into a new draft invoice dated today (or `date`) and marks the
            quote invoiced."""

            def action() -> tuple[int, Any]:
                row = documents.load(conn, kind, document_id)
                if row["status"] in ("invoiced", "void", "declined"):
                    raise ProblemError(
                        409, "closed", "This quote can't be invoiced", f"It's {row['status']}."
                    )
                lines = conn.execute(
                    "SELECT * FROM document_lines WHERE document_id = ? ORDER BY line_no", (document_id,)
                ).fetchall()
                invoice_kind = documents.KINDS["invoice"]
                day = body.date or Date.today().isoformat()
                terms = conn.execute("SELECT payment_terms_days FROM organisation WHERE id = 1").fetchone()[0]
                invoice_id = documents.save_draft(
                    conn,
                    key,
                    invoice_kind,
                    document_id=None,
                    contact_id=row["contact_id"],
                    date=day,
                    due_date=_plus_days(day, terms),
                    expiry_date=None,
                    reference=row["reference"],
                    inclusive=row["amounts"] == "inclusive",
                    notes=row["notes"],
                    lines=[
                        documents.LineIn(
                            description=line["description"],
                            quantity=line["quantity"],
                            unit_price=line["unit_price"],
                            account=line["account_id"],
                            item=line["item_id"],
                            tax_code=line["tax_code"] or "",
                        )
                        for line in lines
                    ],
                    related_id=None,
                )
                conn.execute("UPDATE documents SET related_id = ? WHERE id = ?", (document_id, invoice_id))
                conn.execute(
                    "UPDATE documents SET status = 'invoiced', updated_at = ? WHERE id = ?",
                    (now(), document_id),
                )
                audit.record(
                    conn, key, "quote.convert", "quote", document_id, after={"invoice_id": invoice_id}
                )
                invoice = documents.public(conn, documents.load(conn, invoice_kind, invoice_id))
                return 201, invoice

            return run_write(conn, key, None, fingerprint(request, body), action)

    return router


quotes = router_for("quote", "quotes", "Quotes")
invoices = router_for("invoice", "invoices", "Invoices")
credit_notes = router_for("credit_note", "credit-notes", "Credit notes")
bills = router_for("bill", "bills", "Bills")
supplier_credits = router_for("supplier_credit", "supplier-credits", "Supplier credits")
