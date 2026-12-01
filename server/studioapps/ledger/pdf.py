"""Quotes, invoices and credit notes as PDFs, drawn from a layout (see layouts.py).

The layout says where each block goes; this fills the blocks in from the document, the
organisation and the customer. The title follows the country pack and tax registration:
"Tax invoice" for a GST-registered Australian or New Zealand business, "VAT invoice" in the
UK, "Invoice" otherwise.
"""

from __future__ import annotations

import contextlib
import re
import sqlite3
from datetime import date as Date
from pathlib import Path
from typing import Any

from fpdf import FPDF

from . import documents, layouts, money, packs, titles
from .layouts import Layout

_DEFAULT_LINE = 1.35  # line height as a multiple of the font size


def _text(value: str) -> str:
    """The built-in PDF fonts cover Windows-1252; anything else becomes a close stand-in."""
    replacements = {chr(0x2212): "-", chr(0x2013): "-", chr(0x2014): "-", chr(0x2018): "'", chr(0x2019): "'"}
    replacements |= {chr(0x201C): '"', chr(0x201D): '"'}
    for old, new in replacements.items():
        value = value.replace(old, new)
    return value.encode("cp1252", errors="replace").decode("cp1252")


def _rgb(hex_colour: str) -> tuple[int, int, int]:
    return int(hex_colour[1:3], 16), int(hex_colour[3:5], 16), int(hex_colour[5:7], 16)


def title(conn: sqlite3.Connection, kind: documents.Kind) -> str:
    """What this kind of document is called when printed (see titles.py)."""
    return titles.for_kind(conn, kind.name, kind.label)


def day(value: str | None) -> str:
    if not value:
        return ""
    when = Date.fromisoformat(value)
    return f"{when.day} {when.strftime('%b')} {when.year}"


def amount(value: str | None) -> str:
    if value is None:
        return ""
    cents = money.parse(value)
    sign = "-" if cents < 0 else ""
    whole, part = divmod(abs(cents), 100)
    return f"{sign}{whole:,}.{part:02d}"


class _Pdf(FPDF):
    show_numbers = False

    def footer(self) -> None:
        if self.show_numbers and self.pages_count > 1:
            self.set_y(-12)
            self.set_font(self.font_family or "Helvetica", "", 8)
            self.set_text_color(130, 130, 130)
            self.cell(0, 5, f"Page {self.page_no()} of {{nb}}", align="C")


class _Drawing:
    """Everything one PDF needs while its blocks are drawn."""

    def __init__(
        self, conn: sqlite3.Connection, document: dict[str, Any], layout: Layout, files_dir: Path | None
    ):
        self.conn = conn
        self.document = document
        self.layout = layout
        self.files_dir = files_dir
        self.kind = documents.KINDS[document["kind"]]
        self.org = conn.execute("SELECT * FROM organisation WHERE id = 1").fetchone()
        found = conn.execute("SELECT * FROM contacts WHERE id = ?", (document["contact"]["id"],)).fetchone()
        self.contact: Any = found or {
            "name": "A customer",
            "address": "1 Example Street\nSometown",
            "business_number": "",
            "email": "customer@example.com",
        }
        pack = packs.get(self.org["pack"]) if self.org["pack"] else {}
        self.number_label = str(pack.get("documents", {}).get("number_label", "Tax number"))
        self.tax_name = packs.tax_name(self.org)
        self.currency = self.org["currency"]
        self.title = title(conn, self.kind)
        page = layout.page
        self.page = page
        width, height = layouts.PAGE_SIZES[page.size]
        self.pdf = _Pdf(unit="mm", format=(width, height))
        self.pdf.show_numbers = page.page_numbers
        self.pdf.alias_nb_pages()
        self.pdf.set_auto_page_break(False)
        self.pdf.set_margins(page.margin, page.margin, page.margin)
        self.pdf.set_creator("StudioApps Ledger")
        self.pdf.set_title(_text(f"{self.title} {document['number'] or 'draft'}"))
        self.pdf.add_page()
        self.width, self.height = width, height

    # -- helpers ----------------------------------------------------------------

    def fields(self) -> dict[str, str]:
        d, org, contact = self.document, self.org, self.contact
        return {
            "document.title": self.title,
            "document.number": d["number"] or "Draft",
            "document.date": day(d["date"]),
            "document.due_date": day(d.get("due_date")),
            "document.expiry_date": day(d.get("expiry_date")),
            "document.reference": d["reference"],
            "document.subtotal": amount(d["subtotal"]),
            "document.tax": amount(d["tax"]),
            "document.total": amount(d["total"]),
            "document.balance": amount(d.get("balance") if d.get("balance") is not None else d["total"]),
            "business.name": org["name"],
            "business.address": org["address"],
            "business.number": org["business_number"],
            "business.email": org["email"],
            "business.phone": org["phone"],
            "customer.name": contact["name"],
            "customer.address": contact["address"],
            "customer.email": contact["email"],
            "currency": self.currency,
            "tax_name": self.tax_name,
        }

    def fill(self, text: str) -> str:
        values = self.fields()
        return re.sub(r"\{([a-z_.]+)\}", lambda m: values.get(m.group(1), m.group(0)), text)

    def font(
        self,
        style: layouts.Style,
        *,
        bold: bool | None = None,
        size: float | None = None,
        colour: str | None = None,
    ) -> float:
        """Set the font and colour for a style; returns the line height in mm."""
        flags = ("B" if (style.bold if bold is None else bold) else "") + ("I" if style.italic else "")
        points = size or style.size
        self.pdf.set_font(self.page.font, flags, points)
        self.pdf.set_text_color(*_rgb(colour or style.colour or self.page.ink))
        return points * 0.3528 * _DEFAULT_LINE

    def lines(
        self, x: float, y: float, w: float, rows: list[str], style: layouts.Style, **font: Any
    ) -> float:
        """Write lines of text in a column; returns where they end."""
        height = self.font(style, **font)
        self.pdf.set_xy(x, y)
        for row in rows:
            self.pdf.set_x(x)
            self.pdf.multi_cell(w, height, _text(row), align=style.align, new_x="LEFT", new_y="NEXT")
        return self.pdf.get_y()

    # -- blocks -----------------------------------------------------------------

    def draw(self, block: Any, y: float) -> float:
        """Draw a block at its x and the given y; returns the y where it ends."""
        x, w, style = block.x, block.w, block.style
        kind = block.type
        if kind == "text":
            text = self.fill(block.text)
            return self.lines(x, y, w, text.splitlines() or [""], style)
        if kind == "title":
            words = self.fill(block.text) if getattr(block, "text", None) else self.title
            return self.lines(x, y, w, [words], style, colour=style.colour or self.page.accent)
        if kind == "business":
            end = y
            if block.show_name:
                end = self.lines(x, y, w, [self.org["name"]], style, bold=True, size=block.name_size)
            details = [line for line in self.org["address"].splitlines() if line.strip()]
            if self.org["business_number"]:
                details.append(f"{self.number_label} {self.org['business_number']}")
            details += [v for v in (self.org["email"], self.org["phone"]) if v]
            return self.lines(x, end, w, details, style, colour=style.colour or self.page.muted)
        if kind == "customer":
            heading = block.heading or ("Prepared for" if self.kind.name == "quote" else "Bill to")
            end = self.lines(
                x, y, w, [heading.upper()], style, bold=True, size=style.size * 0.85, colour=self.page.muted
            )
            rows = [self.contact["name"], *[r for r in self.contact["address"].splitlines() if r.strip()]]
            end = self.lines(x, end, w, rows, style)
            if self.contact["business_number"]:
                end = self.lines(
                    x,
                    end,
                    w,
                    [f"{self.number_label} {self.contact['business_number']}"],
                    style,
                    colour=self.page.muted,
                )
            return end
        if kind == "facts":
            return self.facts(block, y)
        if kind == "items":
            return self.items(block, y)
        if kind == "totals":
            return self.totals(block, y)
        if kind in ("notes", "payment"):
            body = (
                self.document["notes"]
                if kind == "notes"
                else (self.org["payment_details"] if self.kind.name == "invoice" else "")
            )
            if not body.strip():
                return y
            end = self.lines(
                x,
                y,
                w,
                [block.heading.upper()],
                style,
                bold=True,
                size=style.size * 0.85,
                colour=self.page.muted,
            )
            return self.lines(x, end, w, body.splitlines(), style)
        if kind == "image":
            path = self.files_dir / block.attachment_id if self.files_dir and block.attachment_id else None
            if path and path.is_file():
                # An image fpdf can't read (e.g. HEIC) is left out rather than failing the PDF.
                with contextlib.suppress(Exception):
                    self.pdf.image(str(path), x=x, y=y, w=w, h=block.h, keep_aspect_ratio=True)
            return float(y + block.h)
        if kind == "line":
            self.pdf.set_draw_color(*_rgb(block.colour or self.page.rule))
            self.pdf.set_line_width(block.thickness)
            self.pdf.line(x, y, x + w, y)
            self.pdf.set_line_width(0.2)
            return float(y + block.thickness)
        if kind == "rect":
            style_flag = ("F" if block.fill else "") + ("D" if block.border else "")
            if style_flag:
                if block.fill:
                    self.pdf.set_fill_color(*_rgb(block.fill))
                if block.border:
                    self.pdf.set_draw_color(*_rgb(block.border))
                self.pdf.rect(x, y, w, block.h, style=style_flag)
            return float(y + block.h)
        return y

    def facts(self, block: layouts.FactsBlock, y: float) -> float:
        d = self.document
        values = {
            "number": ("Number", d["number"] or "Draft"),
            "date": ("Date", day(d["date"])),
            "due_date": ("Due", day(d.get("due_date"))),
            "expiry_date": ("Valid until", day(d.get("expiry_date"))),
            "reference": ("Reference", d["reference"]),
        }
        style = block.style
        height = self.font(style)
        label_w = block.w * 0.45
        for key in block.rows:
            label, value = values[key]
            if not value:
                continue
            self.pdf.set_xy(block.x, y)
            self.font(style, colour=self.page.muted, bold=False)
            self.pdf.cell(label_w, height, _text(label), align="R" if style.align == "R" else "L")
            self.font(style)
            self.pdf.cell(block.w - label_w, height, _text(value), align="R" if style.align == "R" else "L")
            y += height
        return y

    def items(self, block: layouts.ItemsBlock, y: float) -> float:
        lines = self.document["lines"]
        columns = [c for c in block.columns if c.key != "tax_code" or any(line["tax_code"] for line in lines)]
        if not any(c.key == "description" for c in columns):
            columns.insert(0, layouts.ItemColumn(key="description", label="Description", width=40))
        total_share = sum(c.width for c in columns) or 1
        widths = [block.w * c.width / total_share for c in columns]
        style = block.style
        bottom = self.height - self.page.margin - (8 if self.page.page_numbers else 0)

        def header(top: float) -> float:
            height = self.font(style, bold=True, size=style.size * 0.85, colour=self.page.muted) + 2
            if block.header_fill:
                self.pdf.set_fill_color(*_rgb(block.header_fill))
                self.pdf.rect(block.x, top, block.w, height, style="F")
            self.pdf.set_xy(block.x, top)
            for column, width in zip(columns, widths, strict=True):
                align = "L" if column.key in ("description", "account", "tax_code") else "R"
                self.pdf.cell(width, height, _text((column.label or column.key).upper()), align=align)
            top += height
            self.pdf.set_draw_color(*_rgb(self.page.rule))
            self.pdf.line(block.x, top, block.x + block.w, top)
            return top

        y = header(y)
        line_h = self.font(style)
        description_w = widths[next(i for i, c in enumerate(columns) if c.key == "description")]
        for index, line in enumerate(lines):
            self.font(style)
            wrapped = self.pdf.multi_cell(
                description_w, line_h, _text(line["description"]), dry_run=True, output="LINES"
            )
            row_h = line_h * max(1, len(wrapped)) + 3  # type: ignore[arg-type]
            if y + row_h > bottom:
                self.pdf.add_page()
                y = header(self.page.margin)
            if block.stripes and index % 2 == 1:
                self.pdf.set_fill_color(246, 248, 250)
                self.pdf.rect(block.x, y, block.w, row_h, style="F")
            cursor = block.x
            for column, width in zip(columns, widths, strict=True):
                self.font(style)
                self.pdf.set_xy(cursor, y + 1.5)
                value = {
                    "description": line["description"],
                    "quantity": line["quantity"],
                    "unit_price": amount(line["unit_price"]),
                    "tax_code": line["tax_code"] or "",
                    "amount": amount(line["amount"]),
                    "account": line["account"]["name"],
                }[column.key]
                if column.key == "description":
                    self.pdf.multi_cell(width, line_h, _text(value), align="L")
                else:
                    align = "L" if column.key in ("account", "tax_code") else "R"
                    self.pdf.cell(width, line_h, _text(value), align=align)
                cursor += width
            y += row_h
            self.pdf.set_draw_color(*_rgb(self.page.rule))
            self.pdf.line(block.x, y, block.x + block.w, y)
        return y

    def totals(self, block: layouts.TotalsBlock, y: float) -> float:
        d, kind = self.document, self.kind
        inclusive = d["amounts"] == "inclusive"
        rows = [("Subtotal", d["subtotal"])]
        if any(line["tax_code"] for line in d["lines"]) or money.parse(d["tax"]):
            rows.append((f"{self.tax_name}{' included' if inclusive else ''}", d["tax"]))
        rows.append((f"Total {self.currency}", d["total"]))
        owing = kind.sign > 0 and kind.name != "quote"
        if owing and d.get("paid") and money.parse(d["paid"]) > 0:
            rows.append(("Paid", f"-{d['paid']}"))
        if owing and d.get("credited") and money.parse(d["credited"]) > 0:
            rows.append(("Credited", f"-{d['credited']}"))
        if owing and d.get("balance") is not None:
            rows.append((f"Amount due {self.currency}", d["balance"]))
        style = block.style
        for label, value in rows:
            strong = label.startswith(("Total", "Amount due"))
            height = (
                self.font(
                    style,
                    bold=strong,
                    size=style.size * (1.1 if strong else 1),
                    colour=None if strong else self.page.muted,
                )
                + 1.2
            )
            self.pdf.set_xy(block.x, y)
            self.pdf.cell(block.w * 0.6, height, _text(label), align="R")
            self.font(style, bold=strong, size=style.size * (1.1 if strong else 1))
            self.pdf.cell(block.w * 0.4, height, _text(amount(value)), align="R")
            y += height
        return y

    # -- the page ---------------------------------------------------------------

    def render(self) -> bytes:
        blocks = self.layout.blocks
        fixed = [b for b in blocks if b.anchor == "page"]
        following = [b for b in blocks if b.anchor == "after_items"]
        items_end: float | None = None
        for block in fixed:
            self.pdf.page = 1
            end = self.draw(block, block.y)
            if block.type == "items":
                items_end = end
        # After the table: on the page it ended, or a new one if they don't fit.
        if following:
            if items_end is None:
                items_end = max((b.y + b.h for b in fixed), default=self.page.margin)
            self.pdf.page = self.pdf.pages_count
            room = self.height - self.page.margin - (8 if self.page.page_numbers else 0)
            needed = max(b.y + b.h for b in following)
            base = items_end
            if base + needed > room:
                self.pdf.add_page()
                base = self.page.margin
            for block in following:
                self.draw(block, base + block.y)
        return bytes(self.pdf.output())


def render(
    conn: sqlite3.Connection,
    document: dict[str, Any],
    layout: Layout | None = None,
    files_dir: Path | None = None,
) -> bytes:
    """The document as a PDF, in the layout its kind uses (or the one given)."""
    chosen = layout or layouts.for_kind(conn, document["kind"])
    return _Drawing(conn, document, chosen, files_dir).render()


def sample(conn: sqlite3.Connection, kind: str) -> dict[str, Any]:
    """A made-up document, for previewing a design before there are real ones."""
    contact = conn.execute("SELECT id FROM contacts ORDER BY created_at LIMIT 1").fetchone()
    org = conn.execute("SELECT tax_registered FROM organisation WHERE id = 1").fetchone()
    code = "GST" if org and org["tax_registered"] else None
    lines = [
        ("Design and setup", "1", "1200.00"),
        ("Monthly support, July to September (three months at the usual rate)", "3", "150.00"),
        ("Travel", "1", "150.00"),
    ]
    rows = []
    subtotal = 0
    for number, (description, quantity, price) in enumerate(lines, start=1):
        line_amount = money.parse(price) * int(quantity)
        subtotal += line_amount
        rows.append(
            {
                "line_no": number,
                "description": description,
                "quantity": quantity,
                "unit_price": price,
                "tax_code": code,
                "amount": money.format(line_amount),
                "account": {"id": "", "code": "4100", "name": "Services income"},
            }
        )
    tax = subtotal // 10 if code else 0
    return {
        "kind": kind,
        "number": {"quote": "Q-0007", "invoice": "INV-0042", "credit_note": "CN-0003"}.get(kind, "0001"),
        "contact": {"id": contact["id"] if contact else ""},
        "date": Date.today().isoformat(),
        "due_date": Date.today().isoformat() if kind == "invoice" else None,
        "expiry_date": Date.today().isoformat() if kind == "quote" else None,
        "reference": "PO 1234",
        "amounts": "exclusive",
        "subtotal": money.format(subtotal),
        "tax": money.format(tax),
        "total": money.format(subtotal + tax),
        "notes": "Thanks for choosing us.",
        "balance": money.format(subtotal + tax) if kind == "invoice" else None,
        "lines": rows,
    }
