"""Country packs: everything country-specific, kept as data rather than code.

A pack (`country_packs/au.json`, `nz.json`, `us.json`) holds the currency, year end, tax
settings, tax components with dated rates, tax codes with their return boxes, and a
starter chart of accounts (with tax form lines, such as Schedule C, where they apply).
Changing a rule means changing a pack, not the program.
"""

from __future__ import annotations

import json
import sqlite3
from functools import cache
from importlib import resources
from typing import Any

from . import audit
from .auth import Principal
from .db import now
from .errors import ProblemError
from .ids import new_id

FORMAT = "ledgerstudio-pack"


@cache
def available() -> dict[str, dict[str, Any]]:
    """Every bundled pack, keyed by country code."""
    packs = {}
    for entry in resources.files("ledgerstudio.country_packs").iterdir():
        if entry.name.endswith(".json"):
            pack = json.loads(entry.read_text(encoding="utf-8"))
            if pack.get("format") != FORMAT:
                raise RuntimeError(f"{entry.name} is not a LedgerStudio pack")
            packs[pack["country"]] = pack
    return packs


def get(country: str) -> dict[str, Any]:
    pack = available().get(country.upper())
    if pack is None:
        raise ProblemError(
            404,
            "not-found",
            "No pack for that country",
            f"Packs are available for: {', '.join(sorted(available()))}.",
        )
    return pack


def summary(pack: dict[str, Any]) -> dict[str, Any]:
    return {
        "country": pack["country"],
        "name": pack["name"],
        "version": pack["version"],
        "currency": pack["currency"],
        "year_end": pack["year_end"],
        "tax": pack["tax"],
        "custom": bool(pack.get("custom")),
        "region_label": pack.get("region_label"),
        "regions": [{"code": r["code"], "name": r["name"]} for r in pack.get("regions", [])],
    }


def fill(text: str, tax_name: str, rate: str = "") -> str:
    """A pack's text with {tax} and {rate} filled in (the custom pack names its tax at setup)."""
    return text.replace("{tax}", tax_name).replace("{rate}", rate)


def tax_name(org: sqlite3.Row) -> str:
    """What the organisation's tax is called: GST, VAT, GST/HST, Sales tax, or its own name."""
    if org["tax_name"]:
        return str(org["tax_name"])
    if org["pack"]:
        return str(get(org["pack"])["tax"]["name"])
    return "Tax"


def wording(org: sqlite3.Row) -> dict[str, Any]:
    """The words and features that depend on the pack, for the app to show."""
    pack = get(org["pack"]) if org["pack"] else {}
    tax = pack.get("tax", {})
    name = tax_name(org)
    components = pack.get("components", [])
    region = next((r for r in pack.get("regions", []) if r["code"] == org["region"]), None)
    return {
        "labels": {
            "tax": name,
            "registered": fill(tax.get("registered_label", f"We're registered for {name}"), name),
            "return": fill(tax.get("return", f"{name} return"), name),
            "lodge": fill(tax.get("lodge", "your tax authority"), name),
            "number": pack.get("documents", {}).get("number_label", "Tax number"),
            "country": org["country_name"] or pack.get("name", org["country"]),
            "region": region["name"] if region else None,
        },
        "features": {
            "tax_rates": any(c.get("user_rates") for c in components),
            "form_1099": "form_1099" in pack,
            "schedule_c": org["country"] == "US"
            and any(a.get("report_line") for a in pack.get("accounts", [])),
        },
    }


def apply(
    conn: sqlite3.Connection,
    actor: Principal,
    country: str,
    *,
    region: str | None = None,
    tax_name: str | None = None,
    tax_rate: str | None = None,
    currency: str | None = None,
    country_name: str | None = None,
) -> None:
    """Set the organisation up from a pack. Only while nothing has been posted: changing
    tax rules under existing figures would change what was already reported.

    Accounts the pack lists are added unless an account already has that code; a club
    also gets the pack's club accounts (membership fees, donations ...). Tax
    components and codes are replaced by the pack's. Must run inside a write transaction.
    """
    pack = get(country)
    custom = bool(pack.get("custom"))
    regions = {r["code"]: r for r in pack.get("regions", [])}
    if regions and region not in regions:
        raise ProblemError(
            422,
            "region-required",
            f"Choose a {pack.get('region_label', 'region').lower()}",
            f"For {pack['name']}, region must be one of: {', '.join(regions)}.",
        )
    default_code = regions[region]["default_tax_code"] if regions and region else pack.get("default_tax_code")
    name = ((tax_name or "").strip() or pack["tax"]["name"]) if custom else pack["tax"]["name"]
    rate = tax_rate or "0"

    def words(text: str) -> str:
        return fill(text, name, rate.rstrip("0").rstrip(".") if "." in rate else rate)

    if conn.execute("SELECT 1 FROM journal_entries LIMIT 1").fetchone():
        raise ProblemError(
            409,
            "books-started",
            "The books have already started",
            "A country pack can only be applied before anything is posted.",
        )
    tax = pack["tax"]
    conn.execute(
        "UPDATE organisation SET pack = ?, pack_version = ?, country = ?, currency = ?,"
        " year_end_month = ?, year_end_day = ?, tax_basis = ?, tax_period = ?, updated_at = ? WHERE id = 1",
        (
            pack["country"],
            pack["version"],
            pack["country"],
            (currency or pack["currency"]).upper() if custom else pack["currency"],
            pack["year_end"]["month"],
            pack["year_end"]["day"],
            tax["bases"][0],
            tax["default_period"],
            now(),
        ),
    )

    conn.execute(
        "UPDATE organisation SET region = ?, tax_name = ?, country_name = ? WHERE id = 1",
        (
            region if regions else None,
            name if custom else None,
            ((country_name or "").strip() or None) if custom else None,
        ),
    )
    conn.execute("DELETE FROM tax_codes")
    conn.execute("DELETE FROM tax_components")  # rates go with them (ON DELETE CASCADE)
    conn.execute("UPDATE accounts SET tax_code = NULL")

    club = conn.execute("SELECT entity_type FROM organisation WHERE id = 1").fetchone()[0] == "club"
    accounts = pack["accounts"] + (pack.get("club_accounts", []) if club else [])
    renames = pack.get("club_renames", {}) if club else {}
    added = 0
    moment = now()
    for account in accounts:
        exists = conn.execute("SELECT 1 FROM accounts WHERE code = ?", (account["code"],)).fetchone()
        if exists:
            continue
        conn.execute(
            "INSERT INTO accounts (id, code, name, type, report_line, bank, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                new_id("account"),
                account["code"],
                words(renames.get(account["code"], account["name"])),
                account["type"],
                account.get("report_line", ""),
                int(account.get("bank", False)),
                moment,
                moment,
            ),
        )
        added += 1

    for component in pack["components"]:
        account = conn.execute("SELECT id FROM accounts WHERE code = ?", (component["account"],)).fetchone()
        if account is None:
            raise RuntimeError(f"Pack {country}: component {component['code']} names a missing account")
        conn.execute(
            "INSERT INTO tax_components (code, name, base, account_id, claimable, user_rates)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                component["code"],
                words(component["name"]),
                component["base"],
                account["id"],
                int(component["claimable"]),
                int(component.get("user_rates", False)),
            ),
        )
        conn.executemany(
            "INSERT INTO tax_rates (component_code, effective_from, rate) VALUES (?, ?, ?)",
            [
                (component["code"], r["from"], rate if custom and component.get("user_rates") else r["rate"])
                for r in component["rates"]
            ],
        )
    for code in pack["tax_codes"]:
        conn.execute(
            "INSERT INTO tax_codes (code, name, description, components, boxes) VALUES (?, ?, ?, ?, ?)",
            (
                code["code"],
                words(code["name"]),
                words(code["description"]),
                json.dumps(code["components"]),
                json.dumps(code["boxes"]),
            ),
        )
    for account in accounts:
        if "tax_code" in account:
            code = default_code if account["tax_code"] == "@default" else account["tax_code"]
            conn.execute("UPDATE accounts SET tax_code = ? WHERE code = ?", (code, account["code"]))

    conn.execute("UPDATE accounts SET role = NULL")
    for role, code in pack.get("roles", {}).items():
        conn.execute("UPDATE accounts SET role = ? WHERE code = ?", (role, code))

    audit.record(
        conn,
        actor,
        "pack.apply",
        "organisation",
        "1",
        after={"pack": pack["country"], "version": pack["version"], "accounts_added": added},
    )
