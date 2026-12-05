"""StudioHub's Home (contract 2, StudioHub design §7): Ledger's figures for an account, what needs
a person's attention filtered by their role and books, and a paid invoice reported for activity."""

from __future__ import annotations

import base64
import json
import threading
import time
from datetime import date
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from studioapps.ledger import home, hubevents
from studioapps.ledger.config import Settings
from tests.test_hub import BASE, KEY, KID, behind, client, person  # noqa: F401  (fixtures)


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def asking(user: str, role: str, key: Ed25519PrivateKey = KEY) -> dict[str, str]:
    """The hub's signed call for one person, with their hub id and role in Ledger."""
    issued = int(time.time())
    parts = [
        _b64(json.dumps(p, separators=(",", ":")).encode())
        for p in (
            {"alg": "EdDSA", "typ": "JWT", "kid": KID},
            {
                "aud": "ledger",
                "sub": "studiohub",
                "user": user,
                "role": role,
                "iat": issued,
                "exp": issued + 120,
            },
        )
    ]
    signing_input = ".".join(parts)
    return {"Authorization": f"Bearer {signing_input}.{_b64(key.sign(signing_input.encode()))}"}


@pytest.fixture
def sample(client: TestClient) -> str:  # noqa: F811
    made = client.post(f"{BASE}/entities/sample", json={"country": "AU"}, headers=person())
    assert made.status_code == 201, made.text
    put = client.put(
        "/_studio/accounts/acme-bakery/users/usr_bea",
        json={
            "id": "usr_bea",
            "userName": "bea@example.com",
            "name": {"formatted": "Bea"},
            "role": "accountant",
        },
        headers=asking("usr_ada", "owner"),
    )
    assert put.status_code == 200, put.text
    entity_id: str = made.json()["entity_id"]
    return entity_id


def test_the_manifest_declares_home(client: TestClient) -> None:  # noqa: F811
    manifest = client.get("/_studio/manifest").json()
    assert manifest["attention"] is True
    stats = {s["id"]: s for s in manifest["stats"]}
    assert (
        stats["owed_to_you"]["link"] == "/ledger/invoices"
        and "accountant" not in stats["owed_to_you"]["roles"]
    )
    assert "accountant" in stats["cash_in_month"]["roles"]
    assert manifest["events"][0]["type"] == "invoice.paid" and manifest["events"][0]["feed"] is True


def test_figures_add_up_the_books(client: TestClient, sample: str, behind: Settings) -> None:  # noqa: F811
    assert client.get("/_studio/accounts/acme-bakery/stats").status_code == 401  # the hub's calls only
    figures = client.get("/_studio/accounts/acme-bakery/stats", headers=asking("usr_ada", "owner")).json()[
        "stats"
    ]
    assert set(figures) == {"owed_to_you", "cash_in_month", "overdue_invoices", "bills_due"}
    owed = figures["owed_to_you"]
    assert owed["value"] > 0 and owed["text"].startswith("$")
    assert isinstance(figures["overdue_invoices"], int)
    assert home.money_text(123456789, "AUD") == "$1,234,567.89"
    assert home.money_text(-500, "GBP") == "-£5.00" and home.money_text(100, "CHF") == "1.00 CHF"


def test_attention_is_for_the_person_and_their_role(client: TestClient, sample: str) -> None:  # noqa: F811
    path = "/_studio/accounts/acme-bakery/attention?user="
    reply = client.get(path + "usr_ada", headers=asking("usr_ada", "owner"))
    assert reply.status_code == 200, reply.text
    owner = reply.json()["items"]
    keys = {i["key"] for i in owner}
    assert "overdue-invoices" in keys, owner
    overdue = next(i for i in owner if i["key"] == "overdue-invoices")
    assert overdue["level"] == "urgent" and overdue["count"] >= 1
    assert overdue["link"] == f"/ledger/overdue?books={sample}"
    assert overdue["detail"].startswith("$") and overdue["detail"].endswith(" owing")
    assert not any(i["key"].startswith("drafts") for i in owner)  # muted items stay in Ledger

    accountant = client.get(path + "usr_bea", headers=asking("usr_bea", "accountant")).json()["items"]
    assert not any(i["key"] in ("overdue-invoices", "inbox", "bills-due") for i in accountant)

    stranger = client.get(path + "usr_nobody", headers=asking("usr_nobody", "owner")).json()
    assert stranger == {"items": []}
    assert (
        client.get(path + "usr_bea", headers=asking("usr_ada", "owner")).status_code == 400
    )  # not who it says


def test_a_paid_invoice_is_reported_once_saved(
    client: TestClient,  # noqa: F811
    sample: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[dict[str, Any]] = []
    done = threading.Event()
    wanted: list[str] = []

    def capture(body: dict[str, Any]) -> None:
        sent.append(body)  # the sample company's own payments are reported too
        if wanted and body["id"].endswith(wanted[0]):
            done.set()

    monkeypatch.setattr(hubevents, "send", capture)
    monkeypatch.setattr(hubevents, "SAVED_WAIT", 0.05)
    reader = person(write=False)
    invoices = client.get(f"{BASE}/invoices", headers=reader).json()["data"]
    owing = next(
        i for i in invoices if i["status"] in ("approved", "overdue", "sent") and float(i["balance"]) > 0
    )
    wanted.append(owing["id"])
    paid = client.post(
        f"{BASE}/invoices/{owing['id']}/payments",
        json={"date": date.today().isoformat(), "bank_account": "1000"},
        headers=person(),
    )
    assert paid.status_code in (200, 201), paid.text
    assert done.wait(5)
    event = next(e for e in sent if e["id"].endswith(owing["id"]))
    assert event["type"] == "invoice.paid" and event["account"] == "acme-bakery"
    assert event["data"]["number"] == owing["number"] and event["data"]["customer"]["name"]
    assert event["link"] == f"/ledger/invoices/{owing['id']}?books={sample}"
    assert event["id"].endswith(owing["id"])


def test_on_its_own_nothing_is_reported(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[Any] = []
    monkeypatch.setattr(hubevents, "send", sent.append)
    hubevents.configure(Settings(data_dir=tmp_path))
    hubevents.emit("invoice.paid", "standalone", {})
    time.sleep(0.2)
    assert not [e for e in sent if e["id"] == "standalone"]
