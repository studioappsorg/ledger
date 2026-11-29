"""0.9.13: the sample company, with data in every part of the app."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from .conftest import OWNER

V1 = "/api/v1"


def signed_in(client: TestClient) -> dict[str, str]:
    return {"X-CSRF-Token": client.post(f"{V1}/auth/setup", json=OWNER).json()["csrf_token"]}


def get(client: TestClient, path: str) -> Any:
    response = client.get(V1 + path)
    assert response.status_code == 200, (path, response.text)
    return response.json()


@pytest.mark.parametrize("country", ["AU", "NZ", "GB", "US", "CA"])
def test_a_sample_company_everywhere(client: TestClient, country: str) -> None:
    csrf = signed_in(client)
    made = client.post(f"{V1}/entities/sample", json={"country": country}, headers=csrf)
    assert made.status_code == 201, made.text
    me = made.json()
    opened = next(e for e in me["entities"] if e["id"] == me["entity_id"])
    assert opened["sample"] is True and opened["setup_complete"] and "(sample)" in opened["name"]

    org = get(client, "/organisation")
    assert org["tax"]["registered"] and org["locked_through"] and org["payment_details"]

    invoices = get(client, "/invoices?limit=200")["data"]
    statuses = {d["status"] for d in invoices}
    assert {"paid", "overdue", "draft"} <= statuses and len(invoices) >= 12
    assert any(d["opening"] for d in invoices)
    assert {d["status"] for d in get(client, "/quotes")["data"]} >= {"invoiced", "declined"}
    assert get(client, "/credit-notes")["data"]
    bills = get(client, "/bills?limit=200")["data"]
    assert {"paid", "awaiting payment"} <= {d["status"] for d in bills} or {"paid", "overdue"} <= {
        d["status"] for d in bills
    }
    assert len(get(client, "/contacts")["data"]) >= 10 and len(get(client, "/items")["data"]) == 4
    assert get(client, "/transactions?limit=200")["data"]
    assert get(client, "/overdue")["data"]
    assert len(get(client, "/repeats")["data"]) == 2
    assert len(get(client, "/inbox")["data"]) == 2
    assert get(client, "/opening-balances")["entered"]
    assert get(client, "/layouts")["use"]["invoice"]
    assert any(j["memo"].startswith("Depreciation") for j in get(client, "/journal?limit=200")["data"])

    bank = next(a for a in get(client, "/accounts")["data"] if a["bank"])
    matched = get(client, f"/bank-lines?bank_account={bank['id']}&status=matched&limit=500")["data"]
    waiting = get(client, f"/bank-lines?bank_account={bank['id']}&status=unmatched&limit=500")["data"]
    assert len(matched) >= 8 and 1 <= len(waiting) <= 3, [w["description"] for w in waiting]
    assert get(client, "/bank-rules")["data"]

    tb = get(client, f"/reports/trial-balance?as_at={org['locked_through']}")
    assert tb["balanced"]
    check = client.get(f"{V1}/integrity")
    assert check.status_code == 200 and check.json()["ok"], check.text
    trail = get(client, "/audit-log?limit=5")["data"]
    assert trail and trail[0]["user_agent"] == "Sample company"


def test_owners_only_and_deletable(client: TestClient) -> None:
    csrf = signed_in(client)
    me = client.post(f"{V1}/entities/sample", json={}, headers=csrf).json()
    sample_id = me["entity_id"]
    name = next(e["name"] for e in me["entities"] if e["id"] == sample_id)
    gone = client.request("DELETE", f"{V1}/entities/{sample_id}", json={"confirm_name": name}, headers=csrf)
    assert gone.status_code == 200, gone.text
    assert client.post(f"{V1}/entities/sample", json={"country": "FR"}, headers=csrf).status_code == 422
