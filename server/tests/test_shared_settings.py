# ruff: noqa: F811  (the fixtures come from test_hub)
"""0.11 (StudioHub F2): the business details held by StudioHub, and invoices emailed through it."""

from __future__ import annotations

from typing import Any, ClassVar

import pytest
from fastapi.testclient import TestClient
from studioapps.mail import HubSender, MailError, Message

from studioapps.ledger.config import Settings
from tests.test_hub import BASE, behind, client, new_books, person, signed  # noqa: F401 (fixtures)
from tests.test_sales import invoice_body

DOC = {
    "version": 5,
    "mail_through_hub": True,
    "settings": {
        "profile": {
            "business_name": "Acme Bakery Pty Ltd",
            "trading_name": "Acme Bakery",
            "email": "accounts@acme.example",
            "phone": "08 9000 0000",
            "address": {
                "line1": "1 Hay St",
                "city": "Perth",
                "region": "WA",
                "postcode": "6000",
                "country": "AU",
            },
        },
        "tax": {
            "tax_name": "GST",
            "registration_label": "ABN",
            "registration_number": "51 824 753 556",
            "registered": True,
        },
        "regional": {"country": "AU", "currency": "AUD", "financial_year_start": "07-01"},
        "website": {"address": "https://acme.example"},  # not one Ledger uses: ignored
    },
}


def _hub(client: TestClient, doc: dict[str, Any] = DOC) -> None:
    client.get(f"{BASE}/auth/me", headers=person(write=False))  # the account exists
    answer = client.put("/_studio/accounts/acme-bakery/settings", json=doc, headers=signed())
    assert answer.status_code == 200, answer.text


def test_the_manifest_says_contract_2(client: TestClient) -> None:
    manifest = client.get("/_studio/manifest").json()
    assert manifest["contract"] == 2
    assert manifest["uses_settings"] == ["profile", "branding", "regional", "tax", "sending", "roles"]


def test_the_first_books_are_offered_to_the_hub(client: TestClient) -> None:
    new_books(client, "Acme Bakery")
    client.post(
        f"{BASE}/setup",
        json={"name": "Acme Bakery", "country": "AU", "tax_registered": True},
        headers=person(),
    )
    client.patch(
        f"{BASE}/organisation",
        json={
            "business_number": "51 824 753 556",
            "address": "1 Hay St\nPerth WA 6000",
            "email": "a@acme.example",
        },
        headers=person(),
    )
    offered = client.get("/_studio/accounts/acme-bakery/settings", headers=signed()).json()["settings"]
    assert offered["profile"]["business_name"] == "Acme Bakery"
    assert offered["profile"]["address"]["line1"] == "1 Hay St"
    assert offered["tax"]["registration_number"] == "51 824 753 556" and offered["tax"]["registered"] is True
    assert offered["regional"]["financial_year_start"] == "07-01"  # the year ends 30 June
    assert client.get("/_studio/accounts/acme-bakery/settings").status_code == 401


def test_new_books_start_with_the_hubs_details_and_old_ones_keep_theirs(client: TestClient) -> None:
    old = new_books(client, "Old Shop")
    _hub(client)
    new_books(client, "")
    org = client.get(f"{BASE}/organisation", headers=person(write=False)).json()
    assert (org["name"], org["email"], org["business_number"]) == (
        "Acme Bakery Pty Ltd", "accounts@acme.example", "51 824 753 556",
    )  # fmt: skip
    assert org["address"] == "1 Hay St\nPerth WA 6000"
    assert org["year_end"] == {"month": 6, "day": 30}
    shown = client.get(f"{BASE}/organisation/studiohub", headers=person(write=False)).json()
    assert shown == {
        "hub": True,
        "mail_through_hub": True,
        "business_name": "Acme Bakery",
        "change_url": "/business",
    }

    client.post(f"{BASE}/entities/{old}/open", headers=person())
    assert client.get(f"{BASE}/organisation", headers=person(write=False)).json()["name"] == "Old Shop"


class Captured:
    sent: ClassVar[list[tuple[str, Message]]] = []
    fail: MailError | None = None

    def send(self: HubSender, message: Message) -> None:  # type: ignore[misc]
        if Captured.fail:
            raise Captured.fail
        Captured.sent.append((self.url, message))


@pytest.fixture
def hub_mail(monkeypatch: pytest.MonkeyPatch) -> type[Captured]:
    Captured.sent, Captured.fail = [], None
    monkeypatch.setattr(HubSender, "send", Captured.send)
    return Captured


def _approved_invoice(client: TestClient) -> str:
    new_books(client, "Acme Bakery")
    client.post(
        f"{BASE}/setup",
        json={"name": "Acme Bakery", "country": "AU", "tax_registered": True},
        headers=person(),
    )
    customer = client.post(
        f"{BASE}/contacts", json={"name": "Mrs Smith", "email": "smith@example.com"}, headers=person()
    ).json()
    draft = client.post(f"{BASE}/invoices", json=invoice_body(customer["id"]), headers=person()).json()
    client.post(f"{BASE}/invoices/{draft['id']}/approve", headers=person())
    return str(draft["id"])


def test_invoices_are_emailed_through_the_hub_with_their_pdf(
    client: TestClient, hub_mail: type[Captured]
) -> None:
    _hub(client)
    invoice = _approved_invoice(client)
    sent = client.post(f"{BASE}/invoices/{invoice}/send", json={}, headers=person())
    assert sent.status_code == 200, sent.text  # no email settings in Ledger needed
    [(url, message)] = hub_mail.sent
    assert url == "http://hub:8090/_hub/api/apps/ledger/accounts/acme-bakery/mail"
    assert message.to == "smith@example.com" and message.subject.startswith("Tax Invoice INV-0001")
    [pdf] = message.attachments
    assert pdf.filename == "INV-0001.pdf" and pdf.content.startswith(b"%PDF")


def test_a_hub_that_cant_be_reached_means_later_not_another_way(
    client: TestClient, behind: Settings, hub_mail: type[Captured]
) -> None:
    _hub(client)
    invoice = _approved_invoice(client)
    hub_mail.fail = MailError("Couldn't reach StudioHub: refused")
    assert client.post(f"{BASE}/invoices/{invoice}/send", json={}, headers=person()).status_code == 200
    assert hub_mail.sent == []
    hub_mail.fail = None
    from datetime import UTC, datetime, timedelta

    from studioapps.mail import MailQueue

    from studioapps.ledger.shared import account_db

    conn = account_db(behind, "acc_01JACMEBAKERY0000000000000")
    assert (
        MailQueue(conn).send_due(
            HubSender("http://hub:8090", "ledger", "acme-bakery", "c"), datetime.now(UTC) + timedelta(hours=1)
        )
        == 1
    )
    assert len(hub_mail.sent) == 1  # sent on the retry


def test_overdue_reminders_need_no_email_settings_behind_the_hub(
    client: TestClient, hub_mail: type[Captured]
) -> None:
    _hub(client)
    new_books(client, "Acme Bakery")
    client.post(f"{BASE}/setup", json={"name": "Acme Bakery", "country": "AU"}, headers=person())
    assert client.get(f"{BASE}/overdue", headers=person(write=False)).json()["email_ready"] is True
    assert client.post(f"{BASE}/overdue/remind", json={}, headers=person()).status_code == 200


def test_the_owner_can_keep_ledgers_own_email(client: TestClient, hub_mail: type[Captured]) -> None:
    _hub(client, {**DOC, "mail_through_hub": False})
    invoice = _approved_invoice(client)
    refused = client.post(f"{BASE}/invoices/{invoice}/send", json={}, headers=person())
    assert refused.status_code == 409 and refused.json()["type"].endswith("email-not-set-up")
    assert hub_mail.sent == []


def test_only_owners_change_settings(client: TestClient) -> None:
    new_books(client, "Acme Bakery")
    bea = person(user="usr_bea", role="bookkeeper", email="bea@example.com")
    client.get(f"{BASE}/auth/me", headers=bea)
    refused = client.patch(f"{BASE}/organisation", json={"phone": "1"}, headers=bea)
    assert refused.status_code == 403 and refused.json()["title"] == "Only owners can change settings"
    assert client.patch(f"{BASE}/organisation", json={"phone": "1"}, headers=person()).status_code == 200
