"""0.9.12: what printed documents are called, and the words the law expects."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from .conftest import Headers
from .test_layouts import pdf_text, set_up
from .test_years import Books

V1 = "/api/v1"


def approved_invoice(books: Books, customer: str) -> dict[str, Any]:
    draft = books.call(
        "POST",
        "/invoices",
        {
            "contact_id": customer,
            "date": "2026-07-01",
            "lines": [{"description": "Work", "unit_price": "100.00", "account": "4100"}],
        },
    )
    return books.call("POST", f"/invoices/{draft['id']}/approve")


def test_australian_names_and_rules(client: TestClient, auth: Headers) -> None:
    books, customer = set_up(client, auth)
    names = books.call("GET", "/organisation/document-titles")
    assert names["titles"] == {
        "invoice": "Tax Invoice",
        "credit_note": "Adjustment Note",
        "quote": "Quote",
        "statement": "Statement",
    }
    assert names["required"]["invoice"] == ["Tax Invoice", "GST Invoice"] and names["warnings"] == {}
    assert books.call("GET", "/organisation")["document_titles"]["invoice"] == "Tax Invoice"

    invoice = approved_invoice(books, customer)
    assert "(Tax Invoice)" in pdf_text(client.get(f"{V1}/invoices/{invoice['id']}/pdf", headers=auth).content)

    # Your own name: kept, and printed. Leaving out the words the law expects is warned about.
    plain = books.call("PUT", "/organisation/document-titles", {"invoice": "Invoice", "quote": "Proposal"})
    assert plain["titles"]["invoice"] == "Invoice" and plain["titles"]["quote"] == "Proposal"
    assert "Tax Invoice" in plain["warnings"]["invoice"]
    text = pdf_text(client.get(f"{V1}/invoices/{invoice['id']}/pdf", headers=auth).content)
    assert "(Invoice)" in text and "Tax Invoice" not in text

    receipt = books.call("PUT", "/organisation/document-titles", {"invoice": "TAX INVOICE / RECEIPT"})
    assert receipt["warnings"] == {}  # any case will do
    text = pdf_text(client.get(f"{V1}/invoices/{invoice['id']}/pdf", headers=auth).content)
    assert "TAX INVOICE" in text and "RECEIPT" in text

    # An empty name goes back to the usual one.
    back = books.call("PUT", "/organisation/document-titles", {"invoice": "", "quote": ""})
    assert back["custom"] == {} and back["titles"]["invoice"] == "Tax Invoice"


def test_not_registered_has_no_rules(client: TestClient, auth: Headers) -> None:
    books = Books(client, auth)
    books.call("POST", "/setup", {"name": "Side Hustle", "country": "AU", "tax_registered": False})
    names = books.call("GET", "/organisation/document-titles")
    assert names["titles"]["invoice"] == "Invoice" and names["titles"]["credit_note"] == "Credit Note"
    assert names["required"] == {} and names["warnings"] == {}


def test_american_estimates(client: TestClient, auth: Headers) -> None:
    books = Books(client, auth)
    books.call(
        "POST",
        "/setup",
        {"name": "Main St Plumbing", "country": "US", "tax_registered": False, "region": "TX"},
    )
    names = books.call("GET", "/organisation/document-titles")["titles"]
    assert names["quote"] == "Estimate" and names["credit_note"] == "Credit Memo"


def test_a_design_with_its_own_title(client: TestClient, auth: Headers) -> None:
    books, _ = set_up(client, auth)
    made = books.call("POST", "/layouts", {"name": "Copy", "starter": "classic"})
    definition = made["definition"]
    for block in definition["blocks"]:
        if block["type"] == "title":
            block["text"] = "{document.title} - Copy"
    preview = client.post(
        f"{V1}/layouts/preview", json={"definition": definition, "kind": "invoice"}, headers=auth
    )
    assert preview.status_code == 200, preview.text
    assert "(Tax Invoice - Copy)" in pdf_text(preview.content)


def test_statement_title(client: TestClient, auth: Headers) -> None:
    books, customer = set_up(client, auth)
    books.call("PUT", "/organisation/document-titles", {"statement": "Statement of Account"})
    pdf = client.get(f"{V1}/contacts/{customer}/statement.pdf", headers=auth)
    assert "(Statement of Account)" in pdf_text(pdf.content)
