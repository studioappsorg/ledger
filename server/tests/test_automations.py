"""StudioHub automations (F6, contract 2): Ledger's actions, called by the hub signed, in one set
of books, once per Idempotency-Key; and `invoice.paid` carrying the run back as `caused_by`."""

from __future__ import annotations

import json
import threading
import time
from typing import Any

import pytest
from fastapi.testclient import TestClient

from studioapps.ledger import hubevents, mailer
from tests.test_home import _b64, sample  # noqa: F401  (fixture)
from tests.test_hub import BASE, KEY, KID, behind, client, new_books, person  # noqa: F401

ACTIONS = "/_studio/accounts/acme-bakery/actions"


def signed(run: str = "run_01", automation: str = "Booking paid") -> dict[str, str]:
    issued = int(time.time())
    claims = {"aud": "ledger", "iat": issued, "exp": issued + 120, "sub": "studiohub", "run": run,
              "automation": automation}  # fmt: skip
    parts = [
        _b64(json.dumps(p, separators=(",", ":")).encode())
        for p in ({"alg": "EdDSA", "typ": "JWT", "kid": KID}, claims)
    ]
    signing_input = ".".join(parts)
    return {"Authorization": f"Bearer {signing_input}.{_b64(KEY.sign(signing_input.encode()))}"}


def act(
    client: TestClient,  # noqa: F811
    action: str,
    body: dict[str, Any],
    key: str,
    run: str = "run_01",
) -> Any:
    return client.post(f"{ACTIONS}/{action}", json=body, headers={**signed(run), "Idempotency-Key": key})


INVOICE = {
    "customer": {"name": "Sam Lee", "email": "Sam@Example.com"},
    "lines": [{"description": "Massage, 60 minutes", "unit_price": "110.00"}],
    "reference": "Booking bkg_1",
}


def test_the_manifest_offers_the_actions(client: TestClient) -> None:  # noqa: F811
    manifest = client.get("/_studio/manifest").json()
    offered = {a["id"]: a for a in manifest["actions"]}
    assert set(offered) == {"invoice.create", "invoice.send", "payment.record", "people.list", "people.link"}
    assert all(a["roles"] == ["owner", "bookkeeper"] for a in offered.values())
    assert manifest["events"][0]["example"]["email"] == "sam@example.com"


def test_create_an_invoice_once_per_key(client: TestClient, sample: str) -> None:  # noqa: F811
    assert (
        client.post(f"{ACTIONS}/invoice.create", json=INVOICE, headers={"Idempotency-Key": "k"}).status_code
        == 401
    )
    made = act(client, "invoice.create", INVOICE, "run_01:1")
    assert made.status_code == 200, made.text
    invoice = made.json()
    assert invoice["number"].startswith("INV-") and invoice["status"] == "awaiting payment"
    assert (
        invoice["books"] == sample
        and invoice["url"] == f"/ledger/invoices/{invoice['invoice_id']}?books={sample}"
    )
    assert act(client, "invoice.create", INVOICE, "run_01:1").json() == invoice  # a retry: no second invoice

    found = client.get(f"{BASE}/invoices/{invoice['invoice_id']}", headers=person(write=False)).json()
    assert found["contact"]["email"] == "sam@example.com" and found["contact"]["name"] == "Sam Lee"
    assert found["lines"][0]["description"] == "Massage, 60 minutes"
    again = act(client, "invoice.create", INVOICE, "run_02:1").json()  # another run, the same customer
    assert again["contact_id"] == invoice["contact_id"] and again["number"] != invoice["number"]

    history = client.get(f"{BASE}/audit?object_id={invoice['invoice_id']}", headers=person())
    if history.status_code == 200:  # the audit log names the automation
        assert any("Booking paid" in json.dumps(e) for e in history.json()["data"])

    assert act(client, "invoice.create", {**INVOICE, "books": "ent_nope"}, "run_03:1").status_code == 422
    assert act(client, "invoice.create", {"lines": []}, "run_04:1").status_code == 422
    assert act(client, "nothing.here", {}, "run_05:1").status_code == 404


def test_a_payment_tells_the_hub_with_the_run(
    client: TestClient,  # noqa: F811
    sample: str,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[dict[str, Any]] = []
    done = threading.Event()

    def capture(body: dict[str, Any]) -> None:
        sent.append(body)  # the sample company's own payments are reported too
        if body["data"].get("payment_id") and body.get("caused_by"):
            done.set()

    monkeypatch.setattr(hubevents, "send", capture)
    monkeypatch.setattr(hubevents, "SAVED_WAIT", 0.05)
    invoice = act(client, "invoice.create", INVOICE, "run_01:1").json()
    sent.clear()
    done.clear()

    paid = act(client, "payment.record", {"invoice_id": invoice["invoice_id"]}, "run_07:2", run="run_07")
    assert paid.status_code == 200, paid.text
    assert paid.json()["paid"] is True and paid.json()["status"] == "paid"
    assert done.wait(5)
    event = next(e for e in sent if e["data"].get("invoice_id") == invoice["invoice_id"])
    assert event["caused_by"] == "run_07"
    data = event["data"]
    assert data["invoice_id"] == invoice["invoice_id"] and data["email"] == "sam@example.com"
    assert data["amount"] > 0 and data["customer"]["name"] == "Sam Lee"
    assert data["books"] == sample
    again = act(client, "payment.record", {"invoice_id": invoice["invoice_id"]}, "run_08:2")
    assert again.status_code == 422  # nothing owing


def test_paid_on_creation_and_sent(client: TestClient, sample: str, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    emails: list[dict[str, Any]] = []
    monkeypatch.setattr(hubevents, "send", lambda body: None)

    def fake_send(_settings: Any, **message: Any) -> str:
        emails.append(message)
        return "msg_1"

    monkeypatch.setattr(mailer, "send", fake_send)
    invoice = act(client, "invoice.create", {**INVOICE, "paid": True}, "run_01:1").json()
    assert invoice["status"] == "paid"
    sent = act(client, "invoice.send", {"invoice_id": invoice["invoice_id"]}, "run_01:2")
    assert sent.status_code == 200, sent.text
    assert sent.json()["to"] == "sam@example.com" and emails[0]["to"] == "sam@example.com"
    assert emails[0]["attachments"][0].filename == f"{invoice['number']}.pdf"
    assert (
        act(client, "invoice.send", {"invoice_id": invoice["invoice_id"]}, "run_01:2").json() == sent.json()
    )
    assert len(emails) == 1  # the retry didn't send it again
    draft = act(client, "invoice.create", {**INVOICE, "approve": False}, "run_02:1").json()
    refused = act(client, "invoice.send", {"invoice_id": draft["invoice_id"]}, "run_02:2")
    assert refused.status_code == 409  # approve it first


def test_new_books_have_no_invoices_from_elsewhere(client: TestClient, sample: str) -> None:  # noqa: F811
    other = new_books(client, "Second shop")
    made = act(client, "invoice.create", {**INVOICE, "books": other}, "run_01:1")
    # Fresh books have no chart of accounts yet, so there's nothing to post to.
    assert made.status_code == 422


def test_an_invoice_for_a_booking_says_so_when_paid(
    client: TestClient,  # noqa: F811
    sample: str,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """StudioHub's recipes tell "Booking paid" from "Website sale" by the invoice's source (F7)."""
    sent: list[dict[str, Any]] = []
    done = threading.Event()

    def capture(body: dict[str, Any]) -> None:
        sent.append(body)
        if body["data"].get("payment_id") and body.get("caused_by") == "run_09":
            done.set()

    monkeypatch.setattr(hubevents, "send", capture)
    monkeypatch.setattr(hubevents, "SAVED_WAIT", 0.05)
    source = {"app": "bookings", "id": "bkg_1", "name": "Massage, 60 minutes"}
    invoice = act(client, "invoice.create", {**INVOICE, "source": source}, "run_09:1", run="run_09").json()
    plain = act(client, "invoice.create", INVOICE, "run_10:1", run="run_10").json()
    act(client, "payment.record", {"invoice_id": invoice["invoice_id"]}, "run_09:2", run="run_09")
    assert done.wait(5)
    event = next(e for e in sent if e["data"].get("invoice_id") == invoice["invoice_id"])
    assert event["data"]["source"] == source
    done.clear()
    act(client, "payment.record", {"invoice_id": plain["invoice_id"]}, "run_10:2", run="run_10")
    time.sleep(0.3)
    other = [e for e in sent if e["data"].get("invoice_id") == plain["invoice_id"]]
    assert other and other[0]["data"]["source"] is None
    bad = act(client, "invoice.create", {**INVOICE, "source": {"app": "bookings"}}, "run_11:1")
    assert bad.status_code == 422  # a source names the app and the record


def test_people_list_and_link_for_bring_in(client: TestClient, sample: str) -> None:  # noqa: F811
    """StudioHub F10: everyone with an email in the account's books, merged by email, and their
    Contact ids kept."""
    act(
        client,
        "invoice.create",
        {**INVOICE, "customer": {"name": "Zed Zee", "email": "ZED@example.com"}},
        "r:1",
    )
    answer = act(client, "people.list", {"limit": 500}, "people:1")
    assert answer.status_code == 200, answer.text
    listed = answer.json()
    zed = next(p for p in listed["people"] if p["email"] == "zed@example.com")
    assert zed["name"] == "Zed Zee" and "contact_id" not in zed
    emails = [p["email"] for p in listed["people"]]
    assert emails == sorted(emails) and len(emails) == len(set(emails))
    page = act(client, "people.list", {"limit": 1}, "people:2").json()
    assert len(page["people"]) == 1 and page["next"] == page["people"][0]["email"]
    linked = act(
        client, "people.link", {"links": [{"email": "zed@example.com", "contact_id": "per_9"}]}, "link:1"
    )
    assert linked.json()["linked"] >= 1
    again = act(client, "people.list", {"limit": 500}, "people:3").json()
    assert next(p for p in again["people"] if p["email"] == "zed@example.com")["contact_id"] == "per_9"
