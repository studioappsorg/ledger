"""Designs for quotes, invoices and credit notes.

A layout is a page (A4 or US Letter) with blocks placed on it in millimetres: the business's
details, the customer's address, the title, number and dates, the items table, the totals,
notes, how to pay, free text with {fields}, images such as a logo, lines and boxes.

Most blocks sit at a fixed place on the first page. The items table grows with the lines,
so blocks marked `after_items` are placed below wherever it ends (their `y` is the gap
below the table), moving to a new page when they don't fit.

Layouts are stored per set of books; each kind of sales document uses one (or the built-in
Classic layout if none is chosen). The same layout draws the PDF that's downloaded and the
one that's emailed.
"""

from __future__ import annotations

import copy
import json
import sqlite3
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .db import now
from .errors import ProblemError, not_found
from .ids import new_id

KINDS = ("quote", "invoice", "credit_note")
Hex = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]
Mm = Annotated[float, Field(ge=-50, le=500)]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Style(Model):
    size: Annotated[float, Field(ge=5, le=48)] = 10
    bold: bool = False
    italic: bool = False
    align: Literal["L", "C", "R"] = "L"
    colour: Hex | None = None
    """Defaults to the page's ink colour (muted for labels)."""


class Base(Model):
    id: Annotated[str, Field(min_length=1, max_length=40)]
    x: Mm = 0
    y: Mm = 0
    w: Annotated[float, Field(gt=0, le=500)] = 60
    h: Annotated[float, Field(ge=0, le=500)] = 10
    anchor: Literal["page", "after_items"] = "page"
    style: Style = Style()


class TextBlock(Base):
    type: Literal["text"]
    text: Annotated[str, Field(max_length=4000)] = ""
    """Free text; {fields} such as {document.due_date} or {customer.name} are filled in."""


class TitleBlock(Base):
    type: Literal["title"]
    """The document's title: Tax Invoice, Invoice, Quote, Adjustment Note ..."""
    text: Annotated[str, Field(max_length=200)] = ""
    """Words of this design's own instead of the document's usual name (Settings → Designs).
    {document.title} gives the usual name, so "{document.title} / Receipt" works."""


class BusinessBlock(Base):
    type: Literal["business"]
    show_name: bool = True
    name_size: Annotated[float, Field(ge=6, le=48)] = 15


class CustomerBlock(Base):
    type: Literal["customer"]
    heading: Annotated[str, Field(max_length=60)] = "Bill to"


Fact = Literal["number", "date", "due_date", "expiry_date", "reference"]


_ALL_FACTS: tuple[Fact, ...] = ("number", "date", "due_date", "expiry_date", "reference")


def _all_facts() -> list[Fact]:
    return list(_ALL_FACTS)


class FactsBlock(Base):
    type: Literal["facts"]
    rows: list[Fact] = Field(default_factory=_all_facts)


Column = Literal["description", "quantity", "unit_price", "tax_code", "amount", "account"]


class ItemColumn(Model):
    key: Column
    label: Annotated[str, Field(max_length=40)] = ""
    width: Annotated[float, Field(gt=0, le=100)] = 10
    """A share of the table's width (the shares are scaled to fit)."""


class ItemsBlock(Base):
    type: Literal["items"]
    columns: list[ItemColumn] = Field(
        default_factory=lambda: [
            ItemColumn(key="description", label="Description", width=46),
            ItemColumn(key="quantity", label="Qty", width=10),
            ItemColumn(key="unit_price", label="Price", width=16),
            ItemColumn(key="tax_code", label="Tax", width=10),
            ItemColumn(key="amount", label="Amount", width=18),
        ]
    )
    header_fill: Hex | None = None
    stripes: bool = False


class TotalsBlock(Base):
    type: Literal["totals"]


class NotesBlock(Base):
    type: Literal["notes"]
    heading: Annotated[str, Field(max_length=60)] = "Notes"


class PaymentBlock(Base):
    type: Literal["payment"]
    heading: Annotated[str, Field(max_length=60)] = "How to pay"


class ImageBlock(Base):
    type: Literal["image"]
    attachment_id: Annotated[str | None, Field(max_length=40)] = None


class LineBlock(Base):
    type: Literal["line"]
    thickness: Annotated[float, Field(ge=0.1, le=5)] = 0.3
    colour: Hex | None = None


class RectBlock(Base):
    type: Literal["rect"]
    fill: Hex | None = None
    border: Hex | None = None


Block = Annotated[
    TextBlock
    | TitleBlock
    | BusinessBlock
    | CustomerBlock
    | FactsBlock
    | ItemsBlock
    | TotalsBlock
    | NotesBlock
    | PaymentBlock
    | ImageBlock
    | LineBlock
    | RectBlock,
    Field(discriminator="type"),
]


class Page(Model):
    size: Literal["A4", "Letter"] = "A4"
    margin: Annotated[float, Field(ge=5, le=40)] = 18
    font: Literal["Helvetica", "Times", "Courier"] = "Helvetica"
    ink: Hex = "#243044"
    muted: Hex = "#6f7d93"
    accent: Hex = "#2f7a68"
    rule: Hex = "#dce2eb"
    page_numbers: bool = True


class Layout(Model):
    version: Literal[1] = 1
    page: Page = Page()
    blocks: Annotated[list[Block], Field(max_length=60)] = Field(default_factory=list)


PAGE_SIZES = {"A4": (210.0, 297.0), "Letter": (215.9, 279.4)}

FIELDS = {
    "document.title": "Tax Invoice",
    "document.number": "INV-0042",
    "document.date": "16 Nov 2026",
    "document.due_date": "30 Nov 2026",
    "document.expiry_date": "",
    "document.reference": "PO 1234",
    "document.subtotal": "1,800.00",
    "document.tax": "180.00",
    "document.total": "1,980.00",
    "document.balance": "1,980.00",
    "business.name": "",
    "business.address": "",
    "business.number": "",
    "business.email": "",
    "business.phone": "",
    "customer.name": "",
    "customer.address": "",
    "customer.email": "",
    "currency": "",
    "tax_name": "",
}
"""The {fields} free text can use (the values here are examples)."""


# ---------------------------------------------------------------------------
# Starters


def _classic() -> dict[str, Any]:
    return {
        "version": 1,
        "page": {"size": "A4", "margin": 18},
        "blocks": [
            {
                "id": "business",
                "type": "business",
                "x": 18,
                "y": 18,
                "w": 95,
                "h": 34,
                "style": {"size": 9.5},
            },
            {
                "id": "title",
                "type": "title",
                "x": 118,
                "y": 18,
                "w": 74,
                "h": 9,
                "style": {"size": 18, "bold": True, "align": "R", "colour": "#2f7a68"},
            },
            {
                "id": "facts",
                "type": "facts",
                "x": 118,
                "y": 30,
                "w": 74,
                "h": 26,
                "style": {"size": 9.5, "align": "R"},
            },
            {
                "id": "customer",
                "type": "customer",
                "x": 18,
                "y": 60,
                "w": 95,
                "h": 28,
                "style": {"size": 10.5},
            },
            {"id": "items", "type": "items", "x": 18, "y": 96, "w": 174, "h": 40},
            {"id": "totals", "type": "totals", "x": 105, "y": 4, "w": 87, "h": 30, "anchor": "after_items"},
            {"id": "notes", "type": "notes", "x": 18, "y": 38, "w": 174, "h": 12, "anchor": "after_items"},
            {
                "id": "payment",
                "type": "payment",
                "x": 18,
                "y": 54,
                "w": 174,
                "h": 12,
                "anchor": "after_items",
            },
        ],
    }


def _modern() -> dict[str, Any]:
    return {
        "version": 1,
        "page": {"size": "A4", "margin": 15, "accent": "#2f7a68"},
        "blocks": [
            {"id": "band", "type": "rect", "x": 0, "y": 0, "w": 210, "h": 42, "fill": "#2f7a68"},
            {"id": "logo", "type": "image", "x": 15, "y": 9, "w": 40, "h": 24},
            {
                "id": "title",
                "type": "title",
                "x": 110,
                "y": 12,
                "w": 85,
                "h": 12,
                "style": {"size": 24, "bold": True, "align": "R", "colour": "#ffffff"},
            },
            {
                "id": "number",
                "type": "text",
                "x": 110,
                "y": 26,
                "w": 85,
                "h": 6,
                "text": "{document.number}",
                "style": {"size": 11, "align": "R", "colour": "#ffffff"},
            },
            {
                "id": "business",
                "type": "business",
                "x": 15,
                "y": 52,
                "w": 80,
                "h": 30,
                "name_size": 12,
                "style": {"size": 9},
            },
            {
                "id": "customer",
                "type": "customer",
                "x": 20,
                "y": 90,
                "w": 85,
                "h": 30,
                "heading": "To",
                "style": {"size": 10.5},
            },
            {
                "id": "facts",
                "type": "facts",
                "x": 125,
                "y": 52,
                "w": 70,
                "h": 26,
                "style": {"size": 9.5, "align": "R"},
            },
            {
                "id": "items",
                "type": "items",
                "x": 15,
                "y": 128,
                "w": 180,
                "h": 40,
                "header_fill": "#e8f2ef",
                "stripes": True,
            },
            {"id": "totals", "type": "totals", "x": 110, "y": 4, "w": 85, "h": 30, "anchor": "after_items"},
            {"id": "payment", "type": "payment", "x": 15, "y": 4, "w": 85, "h": 24, "anchor": "after_items"},
            {"id": "notes", "type": "notes", "x": 15, "y": 40, "w": 180, "h": 12, "anchor": "after_items"},
            {
                "id": "thanks",
                "type": "text",
                "x": 15,
                "y": 56,
                "w": 180,
                "h": 6,
                "anchor": "after_items",
                "text": "Thank you for your business.",
                "style": {"size": 9, "italic": True, "colour": "#6f7d93"},
            },
        ],
    }


def _compact() -> dict[str, Any]:
    return {
        "version": 1,
        "page": {"size": "A4", "margin": 12, "font": "Helvetica"},
        "blocks": [
            {
                "id": "title",
                "type": "title",
                "x": 12,
                "y": 12,
                "w": 90,
                "h": 8,
                "style": {"size": 14, "bold": True},
            },
            {
                "id": "facts",
                "type": "facts",
                "x": 12,
                "y": 22,
                "w": 70,
                "h": 22,
                "rows": ["number", "date", "due_date", "reference"],
                "style": {"size": 8.5},
            },
            {
                "id": "business",
                "type": "business",
                "x": 120,
                "y": 12,
                "w": 78,
                "h": 30,
                "name_size": 11,
                "style": {"size": 8.5, "align": "R"},
            },
            {
                "id": "customer",
                "type": "customer",
                "x": 12,
                "y": 48,
                "w": 90,
                "h": 24,
                "style": {"size": 9.5},
            },
            {"id": "items", "type": "items", "x": 12, "y": 76, "w": 186, "h": 40, "style": {"size": 9}},
            {
                "id": "totals",
                "type": "totals",
                "x": 118,
                "y": 3,
                "w": 80,
                "h": 26,
                "anchor": "after_items",
                "style": {"size": 9},
            },
            {
                "id": "payment",
                "type": "payment",
                "x": 12,
                "y": 3,
                "w": 100,
                "h": 20,
                "anchor": "after_items",
                "style": {"size": 8.5},
            },
            {
                "id": "notes",
                "type": "notes",
                "x": 12,
                "y": 32,
                "w": 186,
                "h": 10,
                "anchor": "after_items",
                "style": {"size": 8.5},
            },
        ],
    }


STARTERS: dict[str, tuple[str, Any]] = {
    "classic": ("Classic", _classic),
    "modern": ("Modern, with a logo", _modern),
    "compact": ("Compact", _compact),
}


def starter(key: str, size: str = "A4") -> Layout:
    if key not in STARTERS:
        raise ProblemError(
            422, "unknown-starter", "No such starting design", f"Start from: {', '.join(STARTERS)}."
        )
    layout = Layout.model_validate(STARTERS[key][1]())
    if size == "Letter":
        layout = to_letter(layout)
    return layout


def to_letter(layout: Layout) -> Layout:
    """US Letter is 5.9mm wider and 17.6mm shorter than A4. Blocks reaching the right-hand
    side move across (or, if they start at the left, widen) so the right margin stays."""
    copied = copy.deepcopy(layout)
    copied.page.size = "Letter"
    for block in copied.blocks:
        if block.x + block.w >= 180:
            if block.x <= 30:
                block.w += 5.9
            else:
                block.x += 5.9
    return copied


CLASSIC = Layout.model_validate(_classic())


# ---------------------------------------------------------------------------
# Storage


def public(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    used_for = [
        r[0]
        for r in conn.execute("SELECT kind FROM layout_use WHERE layout_id = ? ORDER BY kind", (row["id"],))
    ]
    return {
        "id": row["id"],
        "name": row["name"],
        "definition": json.loads(row["definition"]),
        "used_for": used_for,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def load(conn: sqlite3.Connection, layout_id: str) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute("SELECT * FROM layouts WHERE id = ?", (layout_id,)).fetchone()
    if row is None:
        raise not_found("Design", layout_id)
    return row


def create(conn: sqlite3.Connection, name: str, layout: Layout) -> str:
    layout_id = new_id("layout")
    moment = now()
    conn.execute(
        "INSERT INTO layouts (id, name, definition, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
        (layout_id, name, layout.model_dump_json(exclude_none=True), moment, moment),
    )
    return layout_id


def for_kind(conn: sqlite3.Connection, kind: str) -> Layout:
    """The layout a kind of document uses: the one chosen for it, or Classic."""
    row = conn.execute(
        "SELECT l.definition FROM layout_use u JOIN layouts l ON l.id = u.layout_id WHERE u.kind = ?", (kind,)
    ).fetchone()
    if row is None:
        org = conn.execute("SELECT country FROM organisation WHERE id = 1").fetchone()
        return to_letter(CLASSIC) if org and org["country"] in ("US", "CA") else CLASSIC
    return Layout.model_validate_json(row["definition"])
