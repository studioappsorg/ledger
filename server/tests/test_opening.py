"""0.9.9: opening balances when switching from another system."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from .conftest import OWNER
from .test_entities import V1, books, call, money_in

SWITCH = "2026-07-01"


def shop(client: TestClient) -> dict[str, str]:
    csrf = {"X-CSRF-Token": client.post(f"{V1}/auth/setup", json=OWNER).json()["csrf_token"]}
    books(client, csrf, "Corner Shop", "AU")
    return csrf


def body(**changes: Any) -> dict[str, Any]:
    """Bank 5,000 + owed to us 1,650 = owed by us 400 + capital 6,250."""
    return {
        "switch_date": SWITCH,
        "lines": [
            {"account": "1000", "debit": "5000.00"},
            {"account": "3000", "credit": "6250.00"},
        ],
        "invoices": [
            {
                "contact": "Acme Pty Ltd",
                "number": "1043",
                "date": "2026-06-10",
                "due_date": "2026-06-24",
                "amount": "1100.00",
            },
            {
                "contact": "Bob's Bakery",
                "number": "1051",
                "date": "2026-06-28",
                "due_date": "2026-07-12",
                "amount": "550.00",
            },
        ],
        "bills": [
            {
                "contact": "Telstra",
                "number": "T-88",
                "date": "2026-06-20",
                "due_date": "2026-07-20",
                "amount": "400.00",
            }
        ],
        **changes,
    }


def balances(
    client: TestClient, csrf: dict[str, str], as_at: str = "2026-06-30"
) -> dict[str, tuple[str | None, str | None]]:
    tb = call(client, csrf, "GET", f"/reports/trial-balance?as_at={as_at}")
    assert tb["balanced"]
    return {row["account"]["code"]: (row["debit"], row["credit"]) for row in tb["accounts"]}


def test_bringing_books_across(client: TestClient) -> None:
    csrf = shop(client)
    assert call(client, csrf, "GET", "/opening-balances") == {"entered": False}
    done = call(client, csrf, "POST", "/opening-balances", body(), 201)
    assert done["entered"] and done["as_at"] == "2026-06-30" and done["invoices"] == 2 and done["bills"] == 1

    rows = balances(client, csrf)
    assert rows["1000"] == ("5000.00", None)
    assert rows["1100"] == ("1650.00", None)  # receivable: the two invoices
    assert rows["2000"] == (None, "400.00")  # payable: the bill
    assert rows["3000"] == (None, "6250.00")
    assert not any(code.startswith("39") for code in rows)  # the opening balances account nets to zero

    # The invoices are there to be paid, chased and aged, under their old numbers.
    invoices = {d["number"]: d for d in call(client, csrf, "GET", "/invoices")["data"]}
    assert set(invoices) == {"1043", "1051"} and invoices["1043"]["opening"] is True
    assert invoices["1043"]["status"] == "overdue" and invoices["1043"]["balance"] == "1100.00"
    contacts = {c["name"] for c in call(client, csrf, "GET", "/contacts")["data"]}
    assert {"Acme Pty Ltd", "Bob's Bakery", "Telstra"} <= contacts

    # The period is locked, and nothing landed on a GST return.
    assert call(client, csrf, "GET", "/organisation")["locked_through"] == "2026-06-30"
    gst = call(client, csrf, "GET", "/reports/tax?from=2026-04-01&to=2026-06-30")
    assert gst["net_payable"] == "0.00"

    # Paying one works as usual; then it can't be undone, and they can't be voided.
    acme = invoices["1043"]
    call(
        client,
        csrf,
        "POST",
        "/payments",
        {
            "direction": "in",
            "date": "2026-07-05",
            "bank_account": "1000",
            "contact_id": acme["contact"]["id"],
            "allocations": [{"document_id": acme["id"], "amount": "1100.00"}],
        },
        201,
    )
    assert call(client, csrf, "GET", f"/invoices/{acme['id']}")["status"] == "paid"
    assert call(client, csrf, "GET", "/opening-balances")["can_undo"] is False
    call(client, csrf, "DELETE", "/opening-balances", status=409)
    call(client, csrf, "POST", f"/invoices/{invoices['1051']['id']}/void", {}, 409)
    call(client, csrf, "POST", "/opening-balances", body(), 409)  # only once

    trail = [e["action"] for e in call(client, csrf, "GET", "/audit-log?area=money")["data"]]
    assert "opening.enter" in trail


def test_undo_and_enter_again(client: TestClient) -> None:
    csrf = shop(client)
    call(client, csrf, "POST", "/opening-balances", body(), 201)
    assert call(client, csrf, "DELETE", "/opening-balances") == {"entered": False}
    assert balances(client, csrf) == {}
    assert call(client, csrf, "GET", "/organisation")["locked_through"] is None
    assert {d["status"] for d in call(client, csrf, "GET", "/invoices")["data"]} == {"void"}

    again = call(client, csrf, "POST", "/opening-balances", body(lock=False), 201)
    assert again["entered"] and balances(client, csrf)["1100"] == ("1650.00", None)
    assert call(client, csrf, "GET", "/organisation")["locked_through"] is None


def test_must_balance_and_come_first(client: TestClient) -> None:
    csrf = shop(client)
    response = client.post(
        f"{V1}/opening-balances",
        json=body(lines=[{"account": "1000", "debit": "5000.00"}, {"account": "3000", "credit": "6000.00"}]),
        headers=csrf,
    )
    assert response.status_code == 422 and "250.00" in response.json()["detail"]
    # Receivable and payable come from the invoices and bills, not typed in.
    lines = [{"account": "1100", "debit": "1650.00"}, {"account": "3000", "credit": "1650.00"}]
    assert (
        client.post(
            f"{V1}/opening-balances", json=body(lines=lines, invoices=[], bills=[]), headers=csrf
        ).status_code
        == 422
    )

    money_in(client, csrf, "10.00")  # dated 2026-07-01
    late = client.post(f"{V1}/opening-balances", json=body(switch_date="2026-07-15"), headers=csrf)
    assert late.status_code == 409 and late.json()["type"].endswith("entries-before")
    assert client.post(f"{V1}/opening-balances", json=body(), headers=csrf).status_code == 201


def test_owner_only(client: TestClient, auth: dict[str, str]) -> None:
    assert client.post(f"{V1}/opening-balances", json=body(), headers=auth).status_code == 401
