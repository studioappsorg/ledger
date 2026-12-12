"""The Demo module's sample business (demo.py): a year of Swan River Yoga's books, built through
Ledger's own API so it balances.

`tests/demo/ledger-demo.json` is Demo's document for Ledger, made with
`studio-demo build --app ledger --now 2026-12-12T07:30:00Z` (studioappsorg/demo). Its dates are
fixed, so the test also checks old dates load. Make it again when the format changes."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from studioapps.ledger import hubevents
from studioapps.ledger.config import Settings

from .test_hub import BASE, _forget_names, behind, client, main_row, person, signed

__all__ = ["_forget_names", "behind", "client"]

DOC: dict[str, Any] = json.loads((Path(__file__).parent / "demo" / "ledger-demo.json").read_text())
PEOPLE = {"priya": "usr_priya", "jordan": "usr_jordan"}
STAFF = [{"key": "priya", "name": "Priya Nair", "email": "user@swanriveryoga.example"}]


def body(**changes: Any) -> dict[str, Any]:
    records = {**DOC["records"], "staff": STAFF}
    return {**DOC, "records": records, "business": {"name": "Swan River Yoga", "currency": "AUD"},
            "people": PEOPLE, "refs": {}, "replace": False, **changes}  # fmt: skip


def provision(client: TestClient) -> None:
    r = client.post(
        "/_studio/accounts/acme-bakery/provision", json={"account_id": "acc_01JACMEBAKERY0000000000000"},
        headers=signed(),
    )  # fmt: skip
    assert r.status_code == 200, r.text


def test_builds_a_year_of_books_that_balance(client: TestClient, behind: Settings) -> None:
    sent: list[dict[str, Any]] = []
    hubevents.send = sent.append  # nothing loaded is reported to the hub
    provision(client)
    assert client.get("/_studio/accounts/acme-bakery/demo", headers=signed()).json() == {
        "empty": True,
        "format": 1,
    }
    assert client.get("/_studio/manifest").json()["demo"] == {"format": 1}

    r = client.post("/_studio/accounts/acme-bakery/demo/load", json=body(), headers=signed())
    assert r.status_code == 200, r.text
    result = r.json()
    records = DOC["records"]
    assert result["counts"]["contacts"] == len(records["contacts"])
    assert result["counts"]["bills"] == len(records["bills"])
    assert result["counts"]["bank_matched"] > 0
    assert result["warnings"] == []
    books = result["ids"]["books"]
    assert client.get("/_studio/accounts/acme-bakery/demo", headers=signed()).json()["empty"] is False

    # The account's owner sees the new books, balanced, with the manager's work in them.
    me = client.get(f"{BASE}/entities/{books}/open", headers=person())
    opened = client.post(f"{BASE}/entities/{books}/open", headers=person())
    assert opened.status_code == 200, (me.text, opened.text)
    trial = client.get(f"{BASE}/reports/trial-balance", headers=person()).json()
    assert (
        trial["total_debit"] == trial["total_credit"] and Decimal(trial["total_debit"].replace(",", "")) > 0
    )
    workplace = client.get(
        f"{BASE}/invoices?from=2026-10-01&to=2026-10-31&limit=200", headers=person()
    ).json()
    team_day = next(i for i in workplace["data"] if i["reference"] == "Team day: yoga and breakfast")
    assert Decimal(team_day["balance"]) == Decimal(team_day["total"])  # still owed, weeks past due
    manager = main_row(behind, "SELECT m.role FROM memberships m JOIN users u ON u.id = m.user_id"
                       " WHERE u.hub_user_id = 'usr_priya' AND m.entity_id = ?", books)  # fmt: skip
    assert manager["role"] == "bookkeeper"
    assert sent == []


def test_only_into_an_empty_account_unless_replacing(client: TestClient, behind: Settings) -> None:
    provision(client)
    first = client.post("/_studio/accounts/acme-bakery/demo/load", json=body(), headers=signed())
    assert first.status_code == 200, first.text
    assert (
        client.post("/_studio/accounts/acme-bakery/demo/load", json=body(), headers=signed()).status_code
        == 409
    )
    again = client.post("/_studio/accounts/acme-bakery/demo/load", json=body(replace=True), headers=signed())
    assert again.status_code == 200, again.text
    count = main_row(
        behind, "SELECT COUNT(*) FROM entities WHERE account_id = 'acc_01JACMEBAKERY0000000000000'"
    )
    assert count[0] == 1  # replaced, not added to
    assert main_row(behind, "SELECT 1 FROM entities WHERE id = ?", first.json()["ids"]["books"]) is None


def test_needs_a_manager_and_a_known_format(client: TestClient) -> None:
    provision(client)
    no_staff = body(people={})
    assert (
        client.post("/_studio/accounts/acme-bakery/demo/load", json=no_staff, headers=signed()).status_code
        == 422
    )
    assert (
        client.post(
            "/_studio/accounts/acme-bakery/demo/load", json=body(format=2), headers=signed()
        ).status_code
        == 422
    )
    assert client.post("/_studio/accounts/acme-bakery/demo/load", json=body()).status_code == 401
