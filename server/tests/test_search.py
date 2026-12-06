# ruff: noqa: F811  (pytest fixtures imported from test_hub and test_home)
"""Search (StudioHub's search everywhere, contract 2, design §7.4, and Ledger's own /api/search):
documents, contacts and items, only in books the person belongs to."""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.test_home import asking, sample  # noqa: F401  (fixtures and helpers)
from tests.test_hub import BASE, behind, client, person  # noqa: F401


def test_search_finds_documents_contacts_and_items(client: TestClient, sample: str) -> None:
    invoices = client.get(f"{BASE}/invoices", headers=person(write=False)).json()["data"]
    numbered = next(i for i in invoices if i.get("number"))
    customer = numbered["contact"]["name"]
    path = "/_studio/accounts/acme-bakery/search?user=usr_ada&q="

    assert client.get(path + "x").status_code == 401  # the hub's calls only
    found = client.get(path + customer.split()[0], headers=asking("usr_ada", "owner")).json()["results"]
    assert any(r["type"] == "contact" and r["title"] == customer for r in found)
    assert any(r["type"] == "invoice" and customer in r["subtitle"] for r in found)
    invoice = next(r for r in found if r["type"] == "invoice")
    assert invoice["link"].startswith("/ledger/invoices/") and invoice["link"].endswith(f"?books={sample}")
    assert "$" in invoice["subtitle"]

    # By number, as people type it: INV-0001, inv1, 1.
    number = numbered["number"]
    for typed in (number, number.lower().replace("-", ""), str(int(number.split("-")[1]))):
        first = client.get(path + typed, headers=asking("usr_ada", "owner")).json()["results"][0]
        assert first["title"] == number, typed

    # Someone who doesn't belong to these books finds nothing; nor does an empty search.
    assert client.get(
        path.replace("usr_ada", "usr_nobody") + "a", headers=asking("usr_nobody", "owner")
    ).json() == {"results": []}
    assert client.get(path + "%20", headers=asking("usr_ada", "owner")).json() == {"results": []}
    assert (
        client.get(path.replace("usr_ada", "usr_bea") + "a", headers=asking("usr_ada", "owner")).status_code
        == 400
    )

    # Ledger's own search answers from the same code, in the open books.
    own = client.get(f"{BASE}/search", params={"q": customer.split()[0]}, headers=person(write=False)).json()[
        "results"
    ]
    assert [r["title"] for r in own] == [r["title"] for r in found]
    assert own[0]["link"].startswith("/") and "books=" not in own[0]["link"]
    assert client.get("/_studio/manifest").json()["search"] is True
