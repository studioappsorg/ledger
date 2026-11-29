"""Reading bank statement files: CSV, OFX (and QFX) and QIF.

Every bank's CSV is a little different, so CSV reading takes a column mapping; the
common shapes are recognised automatically from the header row. Amounts come out as
signed cents (money in positive), dates as YYYY-MM-DD.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation


@dataclass(frozen=True, slots=True)
class StatementLine:
    date: str
    description: str
    amount: int  # cents, money in positive
    bank_id: str = ""  # the bank's own id for the line, when the file has one


@dataclass(frozen=True, slots=True)
class CsvMapping:
    date: str
    description: str
    amount: str = ""  # one signed amount column, or ...
    debit: str = ""  # ... separate money-out and money-in columns
    credit: str = ""
    date_format: str = ""  # e.g. %d/%m/%Y; blank = guess
    negate: bool = False  # some cards show purchases as positive


class StatementError(ValueError):
    pass


_DATE_FORMATS = (
    "%Y-%m-%d",
    "%d/%m/%Y",
    "%d/%m/%y",
    "%m/%d/%Y",
    "%m/%d/%y",
    "%d-%m-%Y",
    "%d %b %Y",
    "%d %B %Y",
    "%Y%m%d",
)


def _cents(text: str) -> int:
    cleaned = text.strip().replace(",", "").replace("$", "").replace(" ", "")
    negative = cleaned.startswith("(") and cleaned.endswith(")")
    cleaned = cleaned.strip("()")
    if cleaned.endswith("CR"):
        cleaned = cleaned[:-2]
    elif cleaned.endswith("DR"):
        cleaned, negative = cleaned[:-2], True
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        raise StatementError(f"{text!r} isn't an amount") from None
    cents = int((value * 100).quantize(Decimal(1)))
    return -cents if negative else cents


def _parse_date(text: str, fmt: str = "") -> str:
    text = text.strip()
    for candidate in (fmt,) if fmt else _DATE_FORMATS:
        try:
            return datetime.strptime(text, candidate).date().isoformat()
        except ValueError:
            continue
    raise StatementError(f"{text!r} isn't a date I recognise; set the date format")


def guess_csv_mapping(header: list[str]) -> CsvMapping | None:
    lower = {h.strip().lower(): h for h in header}

    def find(*names: str) -> str:
        for name in names:
            for key, original in lower.items():
                if key == name or key.startswith(name):
                    return original
        return ""

    date_col = find("date", "transaction date", "posted", "posting date")
    description = find("description", "narrative", "details", "memo", "payee", "transaction details")
    amount = find("amount", "value")
    debit = find("debit", "withdrawal", "money out", "paid out")
    credit = find("credit", "deposit", "money in", "paid in")
    if date_col and description and (amount or (debit and credit)):
        return CsvMapping(
            date_col, description, "" if debit and credit and not amount else amount, debit, credit
        )
    return None


def read_csv(text: str, mapping: CsvMapping | None = None) -> list[StatementLine]:
    rows = list(csv.reader(io.StringIO(text.lstrip("﻿"))))
    rows = [row for row in rows if any(cell.strip() for cell in row)]
    if not rows:
        raise StatementError("The file is empty")
    header = rows[0]
    mapping = mapping or guess_csv_mapping(header)
    if mapping is None:
        raise StatementError(
            "I couldn't tell which columns hold the date, description and amount. Choose them and try again."
        )
    index = {name: i for i, name in enumerate(header)}
    for column in (mapping.date, mapping.description, mapping.amount, mapping.debit, mapping.credit):
        if column and column not in index:
            raise StatementError(f"There's no column called {column!r}")
    out = []
    for number, row in enumerate(rows[1:], start=2):

        def cell(column: str, row: list[str] = row) -> str:
            return row[index[column]].strip() if column and index[column] < len(row) else ""

        try:
            if mapping.amount:
                amount = _cents(cell(mapping.amount))
            else:
                out_cell, in_cell = cell(mapping.debit), cell(mapping.credit)
                amount = (_cents(in_cell) if in_cell else 0) - (abs(_cents(out_cell)) if out_cell else 0)
            if mapping.negate:
                amount = -amount
            out.append(
                StatementLine(
                    _parse_date(cell(mapping.date), mapping.date_format), cell(mapping.description), amount
                )
            )
        except StatementError as exc:
            raise StatementError(f"Row {number}: {exc}") from None
    return out


_OFX_TRANSACTION = re.compile(r"<STMTTRN>(.*?)(?:</STMTTRN>|(?=<STMTTRN>)|(?=</BANKTRANLIST>))", re.S | re.I)


def _ofx_field(block: str, name: str) -> str:
    found = re.search(rf"<{name}>([^<\r\n]*)", block, re.I)
    return found.group(1).strip() if found else ""


def read_ofx(text: str) -> list[StatementLine]:
    """OFX 1 (SGML) and 2 (XML) alike: each <STMTTRN> holds DTPOSTED, TRNAMT, FITID, NAME/MEMO."""
    out = []
    for block in _OFX_TRANSACTION.findall(text):
        posted = _ofx_field(block, "DTPOSTED")[:8]
        amount = _ofx_field(block, "TRNAMT")
        if not posted or not amount:
            continue
        name = _ofx_field(block, "NAME")
        memo = _ofx_field(block, "MEMO")
        description = name if not memo or memo == name else f"{name} {memo}".strip()
        out.append(
            StatementLine(
                date=_parse_date(posted, "%Y%m%d"),
                description=description,
                amount=_cents(amount),
                bank_id=_ofx_field(block, "FITID"),
            )
        )
    if not out and "<OFX" not in text.upper():
        raise StatementError("That isn't an OFX file")
    return out


def read_qif(text: str, date_format: str = "") -> list[StatementLine]:
    out = []
    fields: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("!"):
            continue
        if line == "^":
            if "D" in fields and "T" in fields:
                day = fields["D"].replace("'", "/").replace(" ", "")
                out.append(
                    StatementLine(
                        date=_parse_date(day, date_format),
                        description=fields.get("P") or fields.get("M", ""),
                        amount=_cents(fields["T"]),
                    )
                )
            fields = {}
            continue
        fields[line[0]] = line[1:].strip()
    return out


def read(
    filename: str, content: bytes, mapping: CsvMapping | None = None, date_format: str = ""
) -> tuple[str, list[StatementLine]]:
    """Work out the format from the name and content, and read the lines."""
    text = content.decode("utf-8-sig", errors="replace")
    lower = filename.lower()
    if lower.endswith((".ofx", ".qfx")) or "<OFX" in text[:2000].upper() or "OFXHEADER" in text[:200].upper():
        return "ofx", read_ofx(text)
    if lower.endswith(".qif") or text.lstrip().startswith("!Type"):
        return "qif", read_qif(text, date_format)
    return "csv", read_csv(text, mapping)


def fingerprints(account_id: str, lines: list[StatementLine]) -> list[str]:
    """A stable id per line, so importing the same file twice adds nothing.

    Identical lines in one file (two 4.50 coffees on the same day) are told apart by how
    many came before them.
    """
    seen: Counter[tuple[str, int, str]] = Counter()
    out = []
    for line in lines:
        if line.bank_id:
            out.append(f"id:{line.bank_id}")
            continue
        key = (line.date, line.amount, line.description.lower())
        seen[key] += 1
        digest = hashlib.sha256(f"{account_id}|{key}|{seen[key]}".encode()).hexdigest()[:32]
        out.append(f"h:{digest}")
    return out


def today() -> str:
    return date.today().isoformat()
