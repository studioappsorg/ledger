"""Money as integer cents.

Amounts are stored and added as whole cents, never floats. The API takes and
returns them as decimal strings ("1234.50"), which every language parses exactly.
"""

from __future__ import annotations

import re
from decimal import Decimal

_AMOUNT = re.compile(r"^-?\d{1,13}(\.\d{1,2})?$")


def parse(value: str) -> int:
    """'1234.5' -> 123450. Raises ValueError for anything but a plain decimal with up to 2 places."""
    text = value.strip()
    if not _AMOUNT.match(text):
        raise ValueError(f"{value!r} is not an amount: use digits with up to 2 decimal places, e.g. 1234.50")
    return int(Decimal(text) * 100)


def format(cents: int) -> str:
    """123450 -> '1234.50'."""
    sign = "-" if cents < 0 else ""
    whole, part = divmod(abs(cents), 100)
    return f"{sign}{whole}.{part:02d}"
