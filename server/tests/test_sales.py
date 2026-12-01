"""0.5: a quote becomes an invoice, is emailed as a PDF, and is paid in part and in full."""

from __future__ import annotations

import smtplib
from email.message import EmailMessage
from typing import Any, ClassVar

import pytest
from fastapi.testclient import TestClient

from .conftest import OWNER, Headers


class FakeSMTP:
    sent: ClassVar[list[EmailMessage]] = []

    def __init__(self, host: str, port: int, timeout: int = 0) -> None:
        self.host = host

    def __enter__(self) -> FakeSMTP:
        return self

    def __exit__(self, *_: object) -> None:
        pass

    def starttls(self, context: object = None) -> None:
        pass

    def login(self, username: str, password: str) -> None:
        pass

    def send_message(self, message: EmailMessage) -> None:
        FakeSMTP.sent.append(message)


@pytest.fixture
def smtp(monkeypatch: pytest.MonkeyPatch) -> list[EmailMessage]:
    FakeSMTP.sent = []
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    return FakeSMTP.sent


@pytest.fixture
def owner(client: TestClient) -> Headers:
    return {"X-CSRF-Token": client.post("/api/v1/auth/setup", json=OWNER).json()["csrf_token"]}


def books(
    client: TestClient, headers: Headers, registered: bool = True, country: str = "AU"
) -> dict[str, Any]:
    client.post(
        "/api/v1/setup",
        json={"name": "Harbour Plumbing", "country": country, "tax_registered": registered},
        headers=headers,
    )
    client.patch(
        "/api/v1/organisation",
        json={
            "business_number": "51 824 753 556",
            "address": "1 Quay St\nPerth WA 6000",
            "payment_details": "BSB 000-000 Acc 1234",
        },
        headers=headers,
    )
    customer = client.post(
        "/api/v1/contacts", json={"name": "Mrs Smith", "email": "smith@example.com"}, headers=headers
    ).json()
    return customer


def invoice_body(contact_id: str, **extra: Any) -> dict[str, Any]:
    return {
        "contact_id": contact_id,
        "date": "2026-07-01",
        "lines": [
            {"description": "Labour", "quantity": "2", "unit_price": "45.00", "account": "4100"},
            {"description": "Washers", "quantity": "1", "unit_price": "10.00", "account": "4000"},
        ],
        **extra,
    }


def tb(client: TestClient, headers: Headers) -> dict[str, tuple[str | None, str | None]]:
    report = client.get("/api/v1/reports/trial-balance?as_at=2026-12-31", headers=headers).json()
    assert report["balanced"]
    return {row["account"]["code"]: (row["debit"], row["credit"]) for row in report["accounts"]}


def test_quote_to_paid_invoice(client: TestClient, auth: Headers, smtp: list[EmailMessage]) -> None:
    customer = books(client, auth)
    client.put(
        "/api/v1/settings/email",
        json={"host": "mail.example.com", "from_email": "office@harbour.example"},
        headers=auth,
    )  # owner only: an API key is refused
    assert client.get("/api/v1/settings/email", headers=auth).json()["configured"] is False

    quote = client.post("/api/v1/quotes", json=invoice_body(customer["id"]), headers=auth)
    assert quote.status_code == 201, quote.text
    quote_body = quote.json()
    assert quote_body["number"] == "Q-0001"
    assert quote_body["status"] == "expired"  # valid for 30 days from July 2026, so already past
    assert (quote_body["subtotal"], quote_body["tax"], quote_body["total"]) == ("100.00", "10.00", "110.00")
    assert quote_body["expiry_date"] == "2026-07-31"

    assert (
        client.post(f"/api/v1/quotes/{quote_body['id']}/accept", headers=auth).json()["status"] == "accepted"
    )
    invoice = client.post(
        f"/api/v1/quotes/{quote_body['id']}/convert", json={"date": "2026-07-05"}, headers=auth
    )
    assert invoice.status_code == 201, invoice.text
    draft = invoice.json()
    assert draft["status"] == "draft" and draft["number"] is None and draft["total"] == "110.00"
    assert draft["related_id"] == quote_body["id"] and draft["due_date"] == "2026-07-19"
    assert client.get(f"/api/v1/quotes/{quote_body['id']}", headers=auth).json()["status"] == "invoiced"

    approved = client.post(f"/api/v1/invoices/{draft['id']}/approve", headers=auth).json()
    assert approved["number"] == "INV-0001" and approved["status"] == "overdue"  # due in July 2026
    assert approved["balance"] == "110.00"
    assert tb(client, auth) == {
        "1100": ("110.00", None),
        "2100": (None, "10.00"),
        "4000": (None, "10.00"),
        "4100": (None, "90.00"),
    }

    # Approved invoices can't be edited.
    edit = client.put(f"/api/v1/invoices/{draft['id']}", json=invoice_body(customer["id"]), headers=auth)
    assert edit.status_code == 409

    pdf = client.get(f"/api/v1/invoices/{draft['id']}/pdf", headers=auth)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF") and len(pdf.content) > 1500

    part = client.post(
        f"/api/v1/invoices/{draft['id']}/payments",
        json={"date": "2026-07-10", "bank_account": "1000", "amount": "50"},
        headers=auth,
    ).json()
    assert part["balance"] == "60.00" and part["status"] == "overdue" and part["paid"] == "50.00"
    rest = client.post(
        f"/api/v1/invoices/{draft['id']}/payments",
        json={"date": "2026-07-20", "bank_account": "1000"},
        headers=auth,
    ).json()
    assert rest["balance"] == "0.00" and rest["status"] == "paid" and len(rest["payments"]) == 2
    over = client.post(
        f"/api/v1/invoices/{draft['id']}/payments",
        json={"date": "2026-07-21", "bank_account": "1000", "amount": "1"},
        headers=auth,
    )
    assert over.status_code == 422 and over.json()["type"].endswith("over-allocated")
    assert tb(client, auth) == {
        "1000": ("110.00", None),
        "2100": (None, "10.00"),
        "4000": (None, "10.00"),
        "4100": (None, "90.00"),
    }


def test_email_invoice(client: TestClient, owner: Headers, smtp: list[EmailMessage]) -> None:
    customer = books(client, owner)
    draft = client.post("/api/v1/invoices", json=invoice_body(customer["id"]), headers=owner).json()
    not_set_up = client.post(f"/api/v1/invoices/{draft['id']}/send", json={}, headers=owner)
    assert not_set_up.status_code == 409  # a draft can't be sent
    client.post(f"/api/v1/invoices/{draft['id']}/approve", headers=owner)
    no_email = client.post(f"/api/v1/invoices/{draft['id']}/send", json={}, headers=owner)
    assert no_email.status_code == 409 and no_email.json()["type"].endswith("email-not-set-up")

    settings = client.put(
        "/api/v1/settings/email",
        json={
            "host": "mail.example.com",
            "username": "office",
            "password": "secret",
            "from_email": "office@harbour.example",
            "from_name": "Harbour Plumbing",
        },
        headers=owner,
    ).json()
    assert settings["password_set"] and "password" not in settings and settings["configured"]

    sent = client.post(f"/api/v1/invoices/{draft['id']}/send", json={}, headers=owner)
    assert sent.status_code == 200, sent.text
    assert sent.json()["sent_at"]
    message = smtp[-1]
    assert (
        message["To"] == "smith@example.com"
        and message["Subject"] == "Tax Invoice INV-0001 from Harbour Plumbing"
    )
    attachments = list(message.iter_attachments())
    assert attachments[0].get_filename() == "INV-0001.pdf" and attachments[0].get_content().startswith(
        b"%PDF"
    )


def test_unregistered_invoice_is_plain_invoice(client: TestClient, auth: Headers) -> None:
    customer = books(client, auth, registered=False)
    draft = client.post("/api/v1/invoices", json=invoice_body(customer["id"]), headers=auth).json()
    assert draft["tax"] == "0.00" and all(line["tax_code"] is None for line in draft["lines"])
    from studioapps.ledger import pdf as pdf_module

    assert pdf_module.title is not None
    approved = client.post(f"/api/v1/invoices/{draft['id']}/approve", headers=auth).json()
    content = client.get(f"/api/v1/invoices/{approved['id']}/pdf", headers=auth).content
    assert b"Tax Invoice" not in content


def test_credit_note_reduces_invoice(client: TestClient, auth: Headers) -> None:
    customer = books(client, auth)
    invoice = client.post("/api/v1/invoices", json=invoice_body(customer["id"]), headers=auth).json()
    client.post(f"/api/v1/invoices/{invoice['id']}/approve", headers=auth)
    credit = client.post(
        "/api/v1/credit-notes",
        json={
            "contact_id": customer["id"],
            "date": "2026-07-03",
            "related_id": invoice["id"],
            "lines": [{"description": "Washers returned", "unit_price": "10.00", "account": "4000"}],
        },
        headers=auth,
    ).json()
    approved = client.post(f"/api/v1/credit-notes/{credit['id']}/approve", headers=auth).json()
    assert (
        approved["number"] == "CN-0001" and approved["status"] == "used" and approved["remaining"] == "0.00"
    )
    after = client.get(f"/api/v1/invoices/{invoice['id']}", headers=auth).json()
    assert after["credited"] == "11.00" and after["balance"] == "99.00"
    assert tb(client, auth) == {"1100": ("99.00", None), "2100": (None, "9.00"), "4100": (None, "90.00")}

    # The invoice can't be voided while a credit is applied; the credit note can.
    assert client.post(f"/api/v1/invoices/{invoice['id']}/void", json={}, headers=auth).status_code == 409
    assert client.post(f"/api/v1/credit-notes/{credit['id']}/void", json={}, headers=auth).status_code == 409
    # (Credits that have been used stay; void the invoice by paying or crediting it in full instead.)


def test_void_after_payment_voided(client: TestClient, auth: Headers) -> None:
    customer = books(client, auth)
    invoice = client.post("/api/v1/invoices", json=invoice_body(customer["id"]), headers=auth).json()
    client.post(f"/api/v1/invoices/{invoice['id']}/approve", headers=auth)
    paid = client.post(
        f"/api/v1/invoices/{invoice['id']}/payments",
        json={"date": "2026-07-10", "bank_account": "1000"},
        headers=auth,
    ).json()
    assert client.post(f"/api/v1/invoices/{invoice['id']}/void", json={}, headers=auth).status_code == 409
    payment_id = paid["payments"][0]["id"]
    assert client.post(f"/api/v1/payments/{payment_id}/void", json={}, headers=auth).json()["voided"]
    voided = client.post(f"/api/v1/invoices/{invoice['id']}/void", json={}, headers=auth).json()
    assert voided["status"] == "void"
    assert tb(client, auth) == {}


def test_numbers_have_no_gaps(client: TestClient, auth: Headers) -> None:
    customer = books(client, auth)
    first = client.post("/api/v1/invoices", json=invoice_body(customer["id"]), headers=auth).json()
    dropped = client.post("/api/v1/invoices", json=invoice_body(customer["id"]), headers=auth).json()
    assert client.delete(f"/api/v1/invoices/{dropped['id']}", headers=auth).status_code == 204
    third = client.post("/api/v1/invoices", json=invoice_body(customer["id"]), headers=auth).json()
    numbers = [
        client.post(f"/api/v1/invoices/{d['id']}/approve", headers=auth).json()["number"]
        for d in (third, first)
    ]
    assert numbers == ["INV-0001", "INV-0002"]
    assert client.delete(f"/api/v1/invoices/{first['id']}", headers=auth).status_code == 409


def test_one_payment_for_two_invoices(client: TestClient, auth: Headers) -> None:
    customer = books(client, auth)
    ids = []
    for _ in range(2):
        draft = client.post("/api/v1/invoices", json=invoice_body(customer["id"]), headers=auth).json()
        client.post(f"/api/v1/invoices/{draft['id']}/approve", headers=auth)
        ids.append(draft["id"])
    payment = client.post(
        "/api/v1/payments",
        json={
            "direction": "in",
            "date": "2026-07-15",
            "bank_account": "1000",
            "contact_id": customer["id"],
            "allocations": [
                {"document_id": ids[0], "amount": "110.00"},
                {"document_id": ids[1], "amount": "40.00"},
            ],
        },
        headers=auth,
    )
    assert payment.status_code == 201, payment.text
    assert payment.json()["amount"] == "150.00"
    assert client.get(f"/api/v1/invoices/{ids[1]}", headers=auth).json()["balance"] == "70.00"


def test_aged_receivables(client: TestClient, auth: Headers) -> None:
    customer = books(client, auth)
    for day in ("2026-05-01", "2026-07-01"):
        draft = client.post(
            "/api/v1/invoices", json={**invoice_body(customer["id"]), "date": day}, headers=auth
        ).json()
        client.post(f"/api/v1/invoices/{draft['id']}/approve", headers=auth)
    report = client.get("/api/v1/reports/aged-receivables?as_at=2026-07-10", headers=auth).json()
    row = report["contacts"][0]
    assert row["contact"]["name"] == "Mrs Smith"
    assert (row["current"], row["31-60"], row["total"]) == ("110.00", "110.00", "220.00")


def test_inclusive_prices_and_quantities(client: TestClient, auth: Headers) -> None:
    customer = books(client, auth)
    draft = client.post(
        "/api/v1/invoices",
        json={
            "contact_id": customer["id"],
            "date": "2026-07-01",
            "amounts": "inclusive",
            "lines": [
                {"description": "Pipe (m)", "quantity": "2.5", "unit_price": "11.00", "account": "4000"}
            ],
        },
        headers=auth,
    ).json()
    assert draft["lines"][0]["amount"] == "27.50"
    assert (draft["subtotal"], draft["tax"], draft["total"]) == ("25.00", "2.50", "27.50")
    bad = client.post(
        "/api/v1/invoices",
        json={
            **invoice_body(customer["id"]),
            "lines": [{"quantity": "0", "unit_price": "1", "account": "4000"}],
        },
        headers=auth,
    )
    assert bad.status_code == 422


def test_us_invoice_with_sales_tax(client: TestClient, auth: Headers) -> None:
    customer = books(client, auth, country="US")
    client.put("/api/v1/tax/components/STATE/rates/2026-01-01", json={"rate": "6.25"}, headers=auth)
    draft = client.post(
        "/api/v1/invoices",
        json={
            "contact_id": customer["id"],
            "date": "2026-07-01",
            "lines": [{"description": "Widget", "unit_price": "100", "account": "4000"}],
        },
        headers=auth,
    ).json()
    assert (draft["tax"], draft["total"]) == ("6.25", "106.25")
    approved = client.post(f"/api/v1/invoices/{draft['id']}/approve", headers=auth).json()
    content = client.get(f"/api/v1/invoices/{approved['id']}/pdf", headers=auth).content
    assert content.startswith(b"%PDF")
