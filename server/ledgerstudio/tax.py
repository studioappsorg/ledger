"""The tax engine: works out the tax on a line, for any number of stacked taxes.

A tax code is an ordered list of components. Each component's tax is

    rate x base, rounded half-up to the cent

where the base is the net amount, or for a compound component the net amount plus
the taxes before it (Australian GST on wine is charged on the price including WET).
Each component is rounded on its own and shown as its own line.

Amounts can be tax-exclusive (tax is added on top) or tax-inclusive (tax is inside the
amount). For inclusive amounts the net is worked out so that net + taxes is exactly the
amount entered; any rounding cent goes to the net, never to the tax.

`expand` turns a line with a tax code into the journal lines the posting engine records:
the net line plus one line per component, posted to the component's tax account. On
purchases (debit lines) a component that can't be claimed back, such as US sales tax,
is added to the cost instead.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from . import money
from .errors import ProblemError
from .ledger import Line

_CENT = Decimal(1)


@dataclass(frozen=True, slots=True)
class Component:
    code: str
    name: str
    base: str  # "net" or "compound"
    account_id: str
    claimable: bool
    rate: Decimal  # percent


@dataclass(frozen=True, slots=True)
class TaxPart:
    component: Component
    base: int  # cents the tax was charged on
    amount: int  # cents


@dataclass(frozen=True, slots=True)
class TaxResult:
    net: int
    taxes: list[TaxPart] = field(default_factory=list)

    @property
    def tax(self) -> int:
        return sum(part.amount for part in self.taxes)

    @property
    def total(self) -> int:
        return self.net + self.tax

    def as_dict(self) -> dict[str, Any]:
        return {
            "net": money.format(self.net),
            "tax": money.format(self.tax),
            "total": money.format(self.total),
            "taxes": [
                {
                    "component": part.component.code,
                    "name": part.component.name,
                    "rate": str(part.component.rate),
                    "base": money.format(part.base),
                    "amount": money.format(part.amount),
                    "claimable": part.component.claimable,
                }
                for part in self.taxes
            ],
        }


def _round(value: Decimal) -> int:
    return int(value.quantize(_CENT, rounding=ROUND_HALF_UP))


# ---------------------------------------------------------------------------
# Looking up codes and rates


def rate_on(conn: sqlite3.Connection, component: str, date: str) -> Decimal:
    row = conn.execute(
        "SELECT rate FROM tax_rates WHERE component_code = ? AND effective_from <= ?"
        " ORDER BY effective_from DESC LIMIT 1",
        (component, date),
    ).fetchone()
    if row is None:
        raise ProblemError(
            422, "no-tax-rate", "No tax rate for that date", f"{component} has no rate in force on {date}."
        )
    return Decimal(row["rate"])


def tax_code(conn: sqlite3.Connection, code: str) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute("SELECT * FROM tax_codes WHERE code = ?", (code,)).fetchone()
    if row is None:
        raise ProblemError(422, "unknown-tax-code", "Unknown tax code", f"There is no tax code {code}.")
    if row["archived_at"] is not None:
        raise ProblemError(422, "archived-tax-code", "Tax code is archived", f"{code} is no longer in use.")
    return row


def components(conn: sqlite3.Connection, code: str, date: str) -> list[Component]:
    found = []
    for component_code in json.loads(tax_code(conn, code)["components"]):
        row = conn.execute("SELECT * FROM tax_components WHERE code = ?", (component_code,)).fetchone()
        found.append(
            Component(
                code=row["code"],
                name=row["name"],
                base=row["base"],
                account_id=row["account_id"],
                claimable=bool(row["claimable"]),
                rate=rate_on(conn, row["code"], date),
            )
        )
    return found


# ---------------------------------------------------------------------------
# Calculating


def _taxes_on(net: int, parts: list[Component]) -> list[TaxPart]:
    taxes: list[TaxPart] = []
    for component in parts:
        base = net if component.base == "net" else net + sum(t.amount for t in taxes)
        taxes.append(TaxPart(component, base, _round(Decimal(base) * component.rate / 100)))
    return taxes


def _multiplier(parts: list[Component]) -> Decimal:
    """Total as a multiple of net, before rounding (e.g. 1.1 for 10% GST, 1.419 for WET + GST)."""
    taxes: list[Decimal] = []
    for component in parts:
        base = Decimal(1) if component.base == "net" else Decimal(1) + sum(taxes, Decimal(0))
        taxes.append(base * component.rate / 100)
    return Decimal(1) + sum(taxes, Decimal(0))


def calculate_with(parts: list[Component], amount: int, *, inclusive: bool) -> TaxResult:
    """The tax on `amount` cents for these components (pure: no database)."""
    if amount < 0:
        raise ValueError("amount must not be negative")
    if not parts:
        return TaxResult(net=amount)
    if not inclusive:
        return TaxResult(net=amount, taxes=_taxes_on(amount, parts))
    net = _round(Decimal(amount) / _multiplier(parts))
    taxes = _taxes_on(net, parts)
    return TaxResult(net=amount - sum(t.amount for t in taxes), taxes=taxes)


def calculate(conn: sqlite3.Connection, *, date: str, code: str, amount: int, inclusive: bool) -> TaxResult:
    return calculate_with(components(conn, code, date), amount, inclusive=inclusive)


def registered(conn: sqlite3.Connection) -> bool:
    return bool(conn.execute("SELECT tax_registered FROM organisation WHERE id = 1").fetchone()[0])


# ---------------------------------------------------------------------------
# Turning taxed lines into journal lines


@dataclass(frozen=True, slots=True)
class TaxedLine:
    account: str
    debit: int = 0
    credit: int = 0
    description: str = ""
    tax_code: str | None = None


def expand(conn: sqlite3.Connection, *, date: str, lines: list[TaxedLine], inclusive: bool) -> list[Line]:
    """Journal lines for an entry whose lines may carry tax codes."""
    out: list[Line] = []
    is_registered: bool | None = None
    for line in lines:
        if line.tax_code is None:
            out.append(Line(line.account, line.debit, line.credit, line.description))
            continue
        parts = components(conn, line.tax_code, date)
        if parts:
            if is_registered is None:
                is_registered = registered(conn)
            if not is_registered:
                raise ProblemError(
                    422,
                    "not-registered",
                    "Not registered for tax",
                    f"Tax code {line.tax_code} charges tax, but the organisation isn't registered. "
                    "Use a code with no tax, or turn on tax registration.",
                )
        purchase = line.debit > 0
        result = calculate_with(parts, line.debit or line.credit, inclusive=inclusive)
        folded = sum(t.amount for t in result.taxes if purchase and not t.component.claimable)
        net = result.net + folded
        net_line_no = len(out) + 1
        out.append(
            Line(
                line.account,
                net if purchase else 0,
                0 if purchase else net,
                line.description,
                tax_code=line.tax_code,
            )
        )
        for part in result.taxes:
            if part.amount == 0 or (purchase and not part.component.claimable):
                continue
            out.append(
                Line(
                    part.component.account_id,
                    part.amount if purchase else 0,
                    0 if purchase else part.amount,
                    f"{part.component.name} on line {net_line_no}",
                    tax_component=part.component.code,
                    tax_base=part.base,
                    net_line_no=net_line_no,
                )
            )
    return out
