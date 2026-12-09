"""Prefixed, time-sortable identifiers such as `acc_01JD0Q5V8Z3K2M4N6P7R8S9T0V` (studioapps.common.ids)."""

from __future__ import annotations

from typing import Final

from studioapps.common import ids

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


def new_id(kind: str) -> str:
    return ids.new_id(PREFIXES[kind])


def has_prefix(value: str, kind: str) -> bool:
    return ids.has_prefix(value, PREFIXES[kind])
