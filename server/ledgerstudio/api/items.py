"""/api/v1/items: products and services, with prices, accounts and tax codes,
so a quote, invoice or bill line can be filled in with one pick."""

from __future__ import annotations

import sqlite3
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request
from pydantic import Field

from .. import audit, ledger, money, tax
from ..db import now
from ..deps import Db, IdempotencyKey, ReadKey, WriteKey, fingerprint, run_write
from ..errors import ProblemError, not_found
from ..ids import new_id
from ..schemas import AccountCode, PositiveAmount, Strict

router = APIRouter(prefix="/items", tags=["Items"])

Ref = Annotated[str, Field(min_length=1, max_length=40)]
"""Account id or code."""
TaxCode = Annotated[str, Field(min_length=1, max_length=20)]


class ItemIn(Strict):
    code: AccountCode
    name: Annotated[str, Field(min_length=1, max_length=200)]
    description: Annotated[str, Field(max_length=2000)] = ""
    kind: Literal["product", "service"] = "service"
    sale_price: PositiveAmount | None = None
    """Before tax."""
    sale_account: Ref | None = None
    sale_tax_code: TaxCode | None = None
    purchase_price: PositiveAmount | None = None
    purchase_account: Ref | None = None
    purchase_tax_code: TaxCode | None = None


class ItemUpdate(Strict):
    code: AccountCode | None = None
    name: Annotated[str | None, Field(min_length=1, max_length=200)] = None
    description: Annotated[str | None, Field(max_length=2000)] = None
    kind: Literal["product", "service"] | None = None
    sale_price: PositiveAmount | None = None
    sale_account: Ref | None = None
    sale_tax_code: TaxCode | None = None
    purchase_price: PositiveAmount | None = None
    purchase_account: Ref | None = None
    purchase_tax_code: TaxCode | None = None
    archived: bool | None = None


def _account(conn: sqlite3.Connection, account_id: str | None) -> dict[str, str] | None:
    if account_id is None:
        return None
    row = conn.execute("SELECT id, code, name FROM accounts WHERE id = ?", (account_id,)).fetchone()
    return {"id": row["id"], "code": row["code"], "name": row["name"]}


def public(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    def price(cents: int | None) -> str | None:
        return money.format(cents) if cents is not None else None

    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "description": row["description"],
        "kind": row["kind"],
        "sale": {
            "price": price(row["sale_price"]),
            "account": _account(conn, row["sale_account_id"]),
            "tax_code": row["sale_tax_code"],
        },
        "purchase": {
            "price": price(row["purchase_price"]),
            "account": _account(conn, row["purchase_account_id"]),
            "tax_code": row["purchase_tax_code"],
        },
        "archived": row["archived_at"] is not None,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def load(conn: sqlite3.Connection, item_ref: str) -> sqlite3.Row:
    column = "id" if item_ref.startswith("itm_") else "code"
    row: sqlite3.Row | None = conn.execute(f"SELECT * FROM items WHERE {column} = ?", (item_ref,)).fetchone()
    if row is None:
        raise not_found("Item", item_ref)
    return row


def _columns(conn: sqlite3.Connection, values: dict[str, Any]) -> dict[str, Any]:
    """Turn request fields into column values, checking accounts and tax codes exist."""
    out: dict[str, Any] = {}
    for field, value in values.items():
        if field in ("sale_price", "purchase_price"):
            out[field] = money.parse(value) if value is not None else None
        elif field in ("sale_account", "purchase_account"):
            out[f"{field}_id"] = ledger.find_account(conn, value)["id"] if value else None
        elif field in ("sale_tax_code", "purchase_tax_code"):
            if value:
                tax.tax_code(conn, value)
            out[field] = value
        elif field != "archived":
            out[field] = value
    return out


def _code_taken(conn: sqlite3.Connection, code: str, except_id: str = "") -> None:
    if conn.execute("SELECT 1 FROM items WHERE code = ? AND id != ?", (code, except_id)).fetchone():
        raise ProblemError(409, "code-taken", "Code already used", f"Another item already has code {code}.")


@router.get("", summary="List items")
def list_items(conn: Db, _: ReadKey, include_archived: bool = False) -> dict[str, Any]:
    """In code order."""
    sql = "SELECT * FROM items" + ("" if include_archived else " WHERE archived_at IS NULL")
    return {"data": [public(conn, row) for row in conn.execute(sql + " ORDER BY code").fetchall()]}


@router.post("", status_code=201, summary="Create an item")
def create(
    body: ItemIn, request: Request, conn: Db, key: WriteKey, idempotency_key: IdempotencyKey = None
) -> Any:
    def action() -> tuple[int, Any]:
        _code_taken(conn, body.code)
        item_id = new_id("item")
        columns = _columns(conn, body.model_dump())
        moment = now()
        names = ", ".join(columns)
        conn.execute(
            f"INSERT INTO items (id, {names}, created_at, updated_at)"
            f" VALUES (?, {', '.join('?' for _ in columns)}, ?, ?)",
            (item_id, *columns.values(), moment, moment),
        )
        created = public(conn, load(conn, item_id))
        audit.record(conn, key, "item.create", "item", item_id, after=created)
        return 201, created

    return run_write(conn, key, idempotency_key, fingerprint(request, body), action)


@router.get("/{item_ref}", summary="Get an item by id or code")
def get(item_ref: str, conn: Db, _: ReadKey) -> dict[str, Any]:
    return public(conn, load(conn, item_ref))


@router.patch("/{item_id}", summary="Change, archive or restore an item")
def update(
    item_id: str,
    body: ItemUpdate,
    request: Request,
    conn: Db,
    key: WriteKey,
    idempotency_key: IdempotencyKey = None,
) -> Any:
    def action() -> tuple[int, Any]:
        row = load(conn, item_id)
        before = public(conn, row)
        values = body.model_dump(exclude_unset=True)
        if values.get("code") and values["code"] != row["code"]:
            _code_taken(conn, values["code"], row["id"])
        changes = _columns(conn, values)
        if body.archived is not None and body.archived != before["archived"]:
            changes["archived_at"] = now() if body.archived else None
        if changes:
            assignments = ", ".join(f"{column} = ?" for column in changes)
            conn.execute(
                f"UPDATE items SET {assignments}, updated_at = ? WHERE id = ?",
                (*changes.values(), now(), row["id"]),
            )
            audit.record(
                conn, key, "item.update", "item", row["id"], before, public(conn, load(conn, row["id"]))
            )
        return 200, public(conn, load(conn, row["id"]))

    return run_write(conn, key, idempotency_key, fingerprint(request, body), action)
