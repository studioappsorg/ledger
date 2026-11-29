"""Shared request-model pieces."""

from __future__ import annotations

import re
from datetime import date
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict

from . import money


class Strict(BaseModel):
    """Request bodies reject unknown fields, so a typo is an error rather than silently ignored."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def normalise_email(email: str) -> str:
    return email.strip().lower()


def _positive_amount(value: str) -> str:
    cents = money.parse(value)
    if cents <= 0:
        raise ValueError("Amounts must be greater than zero")
    return money.format(cents)


PositiveAmount = Annotated[str, AfterValidator(_positive_amount)]
"""A decimal string such as "1234.50", normalised to two places."""


def _non_negative_amount(value: str) -> str:
    cents = money.parse(value)
    if cents < 0:
        raise ValueError("Amounts can't be negative")
    return money.format(cents)


NonNegativeAmount = Annotated[str, AfterValidator(_non_negative_amount)]
"""Like PositiveAmount, but zero is allowed."""

_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _iso_date(value: str) -> str:
    if not _ISO_DATE.match(value):
        raise ValueError("Use a date in the form YYYY-MM-DD")
    date.fromisoformat(value)  # rejects 2026-02-30
    return value


IsoDate = Annotated[str, AfterValidator(_iso_date)]

_CODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.-]{0,19}$")


def _account_code(value: str) -> str:
    if not _CODE.match(value):
        raise ValueError("Use 1-20 letters, digits, dots or hyphens, starting with a letter or digit")
    return value


AccountCode = Annotated[str, AfterValidator(_account_code)]
