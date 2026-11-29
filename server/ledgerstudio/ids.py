"""Prefixed, time-sortable identifiers such as `acc_01JD0Q5V8Z3K2M4N6P7R8S9T0V`.

The body is a ULID (48-bit millisecond timestamp + 80 random bits, Crockford
base32). IDs sort by creation time, which makes them usable as pagination cursors.
"""

from __future__ import annotations

import secrets
import time
from typing import Final

_ALPHABET: Final = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"

PREFIXES: Final = {
    "user": "usr",
    "entity": "ent",
    "api_key": "key",
    "account": "acc",
    "entry": "jnl",
    "line": "jln",
    "audit": "aud",
    "contact": "ctc",
    "item": "itm",
    "transaction": "txn",
    "attachment": "att",
    "document": "doc",
    "payment": "pay",
    "bank_import": "bim",
    "bank_line": "bln",
    "bank_rule": "brl",
    "inbox_item": "inb",
    "layout": "lay",
    "repeat": "rep",
    "tenant": "acn",  # an account on the install (a customer), not a ledger account
}


def _ulid() -> str:
    value = (int(time.time() * 1000) << 80) | secrets.randbits(80)
    chars = []
    for _ in range(26):
        chars.append(_ALPHABET[value & 0x1F])
        value >>= 5
    return "".join(reversed(chars))


def new_id(kind: str) -> str:
    return f"{PREFIXES[kind]}_{_ulid()}"


def has_prefix(value: str, kind: str) -> bool:
    prefix = PREFIXES[kind] + "_"
    return value.startswith(prefix) and len(value) == len(prefix) + 26
