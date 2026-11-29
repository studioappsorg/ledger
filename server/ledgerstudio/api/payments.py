"""/api/v1/payments, /api/v1/reports/aged-*, and /api/v1/settings/email"""

from __future__ import annotations

from datetime import date as Date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request
from pydantic import EmailStr, Field

from .. import audit, ledger, mailer, money, payments
from ..db import transaction
from ..deps import Db, IdempotencyKey, OwnerPrincipal, Paging, ReadKey, WriteKey, fingerprint, run_write
from ..schemas import IsoDate, PositiveAmount, Strict

router = APIRouter(tags=["Payments"])


class AllocationIn(Strict):
    document_id: Annotated[str, Field(max_length=40)]
    amount: PositiveAmount


class PaymentIn(Strict):
    direction: Literal["in", "out"]
    date: IsoDate
    bank_account: Annotated[str, Field(max_length=40)]
    contact_id: Annotated[str, Field(max_length=40)]
    reference: Annotated[str, Field(max_length=100)] = ""
    allocations: Annotated[list[AllocationIn], Field(min_length=1, max_length=100)]


class VoidIn(Strict):
    date: IsoDate | None = None


class EmailIn(Strict):
    host: Annotated[str | None, Field(max_length=200)] = None
    port: Annotated[int | None, Field(ge=1, le=65535)] = None
    username: Annotated[str | None, Field(max_length=200)] = None
    password: Annotated[str | None, Field(max_length=500)] = None
    """Write-only."""
    security: Literal["starttls", "tls", "none"] | None = None
    from_email: EmailStr | None = None
    from_name: Annotated[str | None, Field(max_length=200)] = None
    bcc_self: bool | None = None


class TestEmailIn(Strict):
    to: EmailStr


@router.get("/payments", summary="List payments")
def list_payments(
    conn: Db,
    _: ReadKey,
    page: Paging,
    direction: Literal["in", "out"] | None = None,
    contact_id: str | None = None,
) -> dict[str, Any]:
    conditions: list[str] = []
    params: list[Any] = []
    for clause, value in (("direction = ?", direction), ("contact_id = ?", contact_id)):
        if value:
            conditions.append(clause)
            params.append(value)
    if page.after:
        conditions.append("id < ?")
        params.append(page.after)
    where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
    rows = conn.execute(
        f"SELECT * FROM payments{where} ORDER BY id DESC LIMIT ?", (*params, page.limit + 1)
    ).fetchall()
    return page.result([payments.public(conn, row) for row in rows])


@router.post("/payments", status_code=201, summary="Record a payment against documents")
def create(
    body: PaymentIn, request: Request, conn: Db, key: WriteKey, idempotency_key: IdempotencyKey = None
) -> Any:
    """One payment can pay several invoices (or bills) for the same contact. It must be
    allocated in full. A payment out can also refund a customer's credit note, and a
    payment in a supplier's credit."""

    def action() -> tuple[int, Any]:
        payment_id = payments.record(
            conn,
            key,
            direction=body.direction,
            date=body.date,
            bank_account=body.bank_account,
            contact_id=body.contact_id,
            reference=body.reference,
            allocations=[payments.Allocation(a.document_id, money.parse(a.amount)) for a in body.allocations],
        )
        return 201, payments.public(conn, payments.load(conn, payment_id))

    return run_write(conn, key, idempotency_key, fingerprint(request, body), action)


@router.get("/payments/{payment_id}", summary="Get a payment")
def get(payment_id: str, conn: Db, _: ReadKey) -> dict[str, Any]:
    return payments.public(conn, payments.load(conn, payment_id))


@router.post("/payments/{payment_id}/void", summary="Void a payment")
def void(payment_id: str, body: VoidIn, request: Request, conn: Db, key: WriteKey) -> Any:
    """What it paid is owing again. Reversed on its own date if that's open, otherwise today."""

    def action() -> tuple[int, Any]:
        row = payments.load(conn, payment_id)
        lock = ledger.locked_through(conn)
        day = body.date or (row["date"] if lock is None or row["date"] > lock else Date.today().isoformat())
        payments.void(conn, key, payment_id, day)
        return 200, payments.public(conn, payments.load(conn, payment_id))

    return run_write(conn, key, None, fingerprint(request, body), action)


BUCKETS = (("current", None, 0), ("1-30", 1, 30), ("31-60", 31, 60), ("61-90", 61, 90), ("90+", 91, None))


def aged(conn: Any, side: str, as_at: str) -> dict[str, Any]:
    """What each contact owes (or is owed), by how overdue it is at `as_at`."""
    kinds = ("invoice",) if side == "sale" else ("bill",)
    rows = conn.execute(
        f"SELECT * FROM documents WHERE kind IN ({','.join('?' for _ in kinds)}) AND status = 'approved'"
        " AND date <= ? ORDER BY due_date",
        (*kinds, as_at),
    ).fetchall()
    day = Date.fromisoformat(as_at)
    contacts: dict[str, dict[str, Any]] = {}
    totals = dict.fromkeys([b[0] for b in BUCKETS], 0)
    for row in rows:
        settled = conn.execute(
            "SELECT COALESCE(SUM(a.amount), 0) FROM allocations a LEFT JOIN payments p ON p.id = a.payment_id"
            " LEFT JOIN documents c ON c.id = a.credit_id WHERE a.document_id = ? AND a.date <= ?"
            " AND (p.id IS NULL OR p.voided_at IS NULL) AND (c.id IS NULL OR c.status != 'void')",
            (row["id"], as_at),
        ).fetchone()[0]
        owing = row["total"] - settled
        if owing <= 0:
            continue
        late = (day - Date.fromisoformat(row["due_date"] or row["date"])).days
        bucket = next(
            name
            for name, low, high in BUCKETS
            if (low is None and late <= 0)
            or (low is not None and late >= low and (high is None or late <= high))
        )
        entry = contacts.setdefault(
            row["contact_id"],
            {
                "contact": dict(
                    conn.execute(
                        "SELECT id, name FROM contacts WHERE id = ?", (row["contact_id"],)
                    ).fetchone()
                ),
                **dict.fromkeys(totals, 0),
                "total": 0,
            },
        )
        entry[bucket] += owing
        entry["total"] += owing
        totals[bucket] += owing

    def fmt(entry: dict[str, Any]) -> dict[str, Any]:
        return {k: (money.format(v) if isinstance(v, int) else v) for k, v in entry.items()}

    return {
        "as_at": as_at,
        "contacts": [fmt(c) for c in sorted(contacts.values(), key=lambda c: -c["total"])],
        "totals": fmt({**totals, "total": sum(totals.values())}),
    }


@router.get("/reports/aged-receivables", summary="Who owes you, and how late")
def aged_receivables(
    conn: Db, _: ReadKey, as_at: Annotated[IsoDate | None, Query()] = None
) -> dict[str, Any]:
    return aged(conn, "sale", as_at or Date.today().isoformat())


@router.get("/reports/aged-payables", summary="Who you owe, and how late")
def aged_payables(conn: Db, _: ReadKey, as_at: Annotated[IsoDate | None, Query()] = None) -> dict[str, Any]:
    return aged(conn, "purchase", as_at or Date.today().isoformat())


@router.get("/settings/email", summary="Email (SMTP) settings")
def get_email(conn: Db, _: ReadKey) -> dict[str, Any]:
    return mailer.get(conn).public()


@router.put("/settings/email", summary="Change email settings")
def set_email(body: EmailIn, conn: Db, owner: OwnerPrincipal) -> dict[str, Any]:
    """Owner only. Fields left out keep their value; the password is never returned."""
    with transaction(conn):
        before = mailer.get(conn).public()
        saved = mailer.save(
            conn, {k: (str(v) if k == "from_email" and v else v) for k, v in body.model_dump().items()}
        )
        audit.record(conn, owner, "settings.email", "settings", "email", before, saved.public())
    return saved.public()


@router.post("/settings/email/test", summary="Send a test email")
def test_email(body: TestEmailIn, conn: Db, _: OwnerPrincipal) -> dict[str, Any]:
    mailer.send(
        mailer.get(conn),
        to=str(body.to),
        subject="LedgerStudio test email",
        text="This is a test from LedgerStudio. Your email settings work.",
    )
    return {"ok": True}
