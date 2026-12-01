"""/api/v1/contacts: customers and suppliers."""

from __future__ import annotations

import sqlite3
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request
from pydantic import EmailStr, Field

from .. import audit
from ..db import now
from ..deps import Db, IdempotencyKey, Paging, ReadKey, WriteKey, fingerprint, run_write
from ..errors import not_found
from ..ids import new_id
from ..schemas import Strict, normalise_email

router = APIRouter(prefix="/contacts", tags=["Contacts"])

Kind = Literal["customer", "supplier", "both"]
Short = Annotated[str, Field(max_length=200)]
Long = Annotated[str, Field(max_length=2000)]


class ContactIn(Strict):
    name: Annotated[str, Field(min_length=1, max_length=200)]
    kind: Kind = "customer"
    email: EmailStr | Literal[""] = ""
    phone: Short = ""
    address: Long = ""
    business_number: Short = ""
    """ABN, NZBN, EIN ..."""
    tax_id: Short = ""
    """US: the payee's taxpayer ID, for 1099s."""
    is_1099: bool = False
    """US: a contractor who may need a 1099-NEC."""
    notes: Long = ""


class ContactUpdate(Strict):
    name: Annotated[str | None, Field(min_length=1, max_length=200)] = None
    kind: Kind | None = None
    email: EmailStr | Literal[""] | None = None
    phone: Short | None = None
    address: Long | None = None
    business_number: Short | None = None
    tax_id: Short | None = None
    is_1099: bool | None = None
    notes: Long | None = None
    archived: bool | None = None


_FIELDS = ("name", "kind", "email", "phone", "address", "business_number", "tax_id", "is_1099", "notes")


def public(row: sqlite3.Row) -> dict[str, Any]:
    data = {field: row[field] for field in _FIELDS}
    data["is_1099"] = bool(row["is_1099"])
    return {
        "id": row["id"],
        **data,
        "archived": row["archived_at"] is not None,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def load(conn: sqlite3.Connection, contact_id: str) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute("SELECT * FROM contacts WHERE id = ?", (contact_id,)).fetchone()
    if row is None:
        raise not_found("Contact", contact_id)
    return row


def _clean(values: dict[str, Any]) -> dict[str, Any]:
    if values.get("email"):
        values["email"] = normalise_email(str(values["email"]))
    if "is_1099" in values:
        values["is_1099"] = int(values["is_1099"])
    return values


@router.get("", summary="List contacts")
def list_contacts(
    conn: Db,
    _: ReadKey,
    page: Paging,
    q: Annotated[str | None, Query(description="Search name and email")] = None,
    kind: Annotated[Literal["customer", "supplier"] | None, Query()] = None,
    include_archived: bool = False,
) -> dict[str, Any]:
    """Newest first."""
    conditions: list[str] = []
    params: list[Any] = []
    if not include_archived:
        conditions.append("archived_at IS NULL")
    if q:
        conditions.append("(name LIKE ? OR email LIKE ?)")
        params += [f"%{q}%", f"%{q}%"]
    if kind:
        conditions.append("kind IN (?, 'both')")
        params.append(kind)
    if page.after:
        conditions.append("id < ?")
        params.append(page.after)
    where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
    rows = conn.execute(
        f"SELECT * FROM contacts{where} ORDER BY id DESC LIMIT ?", (*params, page.limit + 1)
    ).fetchall()
    return page.result([public(row) for row in rows])


@router.post("", status_code=201, summary="Create a contact")
def create(
    body: ContactIn, request: Request, conn: Db, key: WriteKey, idempotency_key: IdempotencyKey = None
) -> Any:
    def action() -> tuple[int, Any]:
        contact_id = new_id("contact")
        values = _clean(body.model_dump())
        moment = now()
        conn.execute(
            f"INSERT INTO contacts (id, {', '.join(_FIELDS)}, created_at, updated_at)"
            f" VALUES (?, {', '.join('?' for _ in _FIELDS)}, ?, ?)",
            (contact_id, *(values[f] for f in _FIELDS), moment, moment),
        )
        created = public(load(conn, contact_id))
        audit.record(conn, key, "contact.create", "contact", contact_id, after=created)
        return 201, created

    return run_write(conn, key, idempotency_key, fingerprint(request, body), action)


@router.get("/{contact_id}", summary="Get a contact")
def get(contact_id: str, conn: Db, _: ReadKey) -> dict[str, Any]:
    return public(load(conn, contact_id))


@router.patch("/{contact_id}", summary="Change, archive or restore a contact")
def update(
    contact_id: str,
    body: ContactUpdate,
    request: Request,
    conn: Db,
    key: WriteKey,
    idempotency_key: IdempotencyKey = None,
) -> Any:
    """Contacts are archived rather than deleted, so past documents keep their names."""

    def action() -> tuple[int, Any]:
        before = public(load(conn, contact_id))
        changes = _clean({k: v for k, v in body.model_dump(exclude_unset=True).items() if k in _FIELDS})
        changes = {k: v for k, v in changes.items() if v is not None}
        if body.archived is not None and body.archived != before["archived"]:
            changes["archived_at"] = now() if body.archived else None
        if changes:
            assignments = ", ".join(f"{column} = ?" for column in changes)
            conn.execute(
                f"UPDATE contacts SET {assignments}, updated_at = ? WHERE id = ?",
                (*changes.values(), now(), contact_id),
            )
            audit.record(
                conn, key, "contact.update", "contact", contact_id, before, public(load(conn, contact_id))
            )
        return 200, public(load(conn, contact_id))

    return run_write(conn, key, idempotency_key, fingerprint(request, body), action)
