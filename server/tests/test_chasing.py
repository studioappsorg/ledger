"""0.9.10: reminders for overdue invoices, and customer statements."""

from __future__ import annotations

from email.message import EmailMessage
from typing import Any

from fastapi.testclient import TestClient

from .conftest import Headers
from .test_sales import books, invoice_body, owner, smtp  # noqa: F401 - fixtures

V1 = "/api/v1"


def ok(response: Any, status: int = 200) -> Any:
    assert response.status_code == status, response.text
    return response.json()


def approved(client: TestClient, headers: Headers, path: str, body: dict[str, Any]) -> dict[str, Any]:
    draft = ok(client.post(f"{V1}/{path}", json=body, headers=headers), 201)
    return ok(client.post(f"{V1}/{path}/{draft['id']}/approve", headers=headers))


def setting_up(client: TestClient, owner: Headers) -> dict[str, Any]:  # noqa: F811
    """Mrs Smith: invoice 1 (110, part-paid 50 on 20 Jul), invoice 2 (110), an unused 22.00 credit."""
    customer = books(client, owner)
    ok(
        client.put(
            f"{V1}/settings/email",
            json={"host": "mail.example.com", "from_email": "office@harbour.example"},
            headers=owner,
        )
    )
    first = approved(client, owner, "invoices", invoice_body(customer["id"]))
    second = approved(client, owner, "invoices", invoice_body(customer["id"], date="2026-08-01"))
    ok(
        client.post(
            f"{V1}/invoices/{first['id']}/payments",
            json={"date": "2026-07-20", "bank_account": "1000", "amount": "50.00"},
            headers=owner,
        ),
        201,
    )
    credit = approved(
        client,
        owner,
        "credit-notes",
        {
            "contact_id": customer["id"],
            "date": "2026-09-01",
            "lines": [{"description": "Goodwill", "unit_price": "20.00", "account": "4100"}],
        },
    )
    return {"customer": customer, "first": first, "second": second, "credit": credit}


def test_statements(client: TestClient, owner: Headers) -> None:  # noqa: F811
    s = setting_up(client, owner)
    cid = s["customer"]["id"]

    now_ = ok(client.get(f"{V1}/contacts/{cid}/statement?as_at=2026-11-16", headers=owner))
    assert [(r["kind"], r["owing"]) for r in now_["lines"]] == [
        ("invoice", "60.00"),
        ("invoice", "110.00"),
        ("credit_note", "-22.00"),
    ]
    assert now_["balance"] == "148.00"
    aging = {a["key"]: a["amount"] for a in now_["aging"]}
    assert aging["90_plus"] == "170.00" and aging["current"] == "-22.00"  # both due in July and August

    early = ok(client.get(f"{V1}/contacts/{cid}/statement?as_at=2026-07-10", headers=owner))
    assert early["balance"] == "110.00" and early["lines"][0]["days_late"] == 0  # paid later; not yet due

    period = ok(
        client.get(
            f"{V1}/contacts/{cid}/statement?kind=activity&from=2026-07-01&to=2026-09-30", headers=owner
        )
    )
    assert period["opening_balance"] == "0.00" and period["balance"] == "148.00"
    assert [(r["charges"], r["credits"]) for r in period["lines"]] == [
        ("110.00", None),
        (None, "50.00"),
        ("110.00", None),
        (None, "22.00"),
    ]
    later = ok(
        client.get(
            f"{V1}/contacts/{cid}/statement?kind=activity&from=2026-08-01&to=2026-09-30", headers=owner
        )
    )
    assert later["opening_balance"] == "60.00"

    pdf = client.get(f"{V1}/contacts/{cid}/statement.pdf?as_at=2026-11-16", headers=owner)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")


def test_reminders(client: TestClient, owner: Headers, smtp: list[EmailMessage]) -> None:  # noqa: F811
    s = setting_up(client, owner)
    first = s["first"]["id"]

    draft = ok(client.get(f"{V1}/invoices/{first}/reminder", headers=owner))
    assert draft["to"] == "smith@example.com" and "still owing" in draft["text"] and draft["reminders"] == 0
    done = ok(client.post(f"{V1}/invoices/{first}/remind", json={"attach_statement": True}, headers=owner))
    assert done["reminders"] == 1 and done["reminded_at"]
    message = smtp[-1]
    names = [part.get_filename() for part in message.iter_attachments()]
    assert names[0].endswith(".pdf") and names[1].startswith("Statement-Mrs-Smith")
    assert "Reminder: invoice" in str(message["Subject"])

    # Everyone at once: one email per customer; those without an email address are listed.
    nobody = ok(client.post(f"{V1}/contacts", json={"name": "No Email Co"}, headers=owner), 201)
    approved(client, owner, "invoices", invoice_body(nobody["id"]))
    overdue = ok(client.get(f"{V1}/overdue", headers=owner))
    smith = next(e for e in overdue["data"] if e["contact"]["name"] == "Mrs Smith")
    assert smith["owing"] == "170.00" and len(smith["invoices"]) == 2 and smith["last_reminded"]
    sent_before = len(smtp)
    result = ok(client.post(f"{V1}/overdue/remind", json={}, headers=owner))
    assert [r["contact"]["name"] for r in result["sent"]] == ["Mrs Smith"]
    assert [r["contact"]["name"] for r in result["skipped"]] == ["No Email Co"]
    assert len(smtp) == sent_before + 1 and "Total overdue" in smtp[-1].get_body().get_content()  # type: ignore[union-attr]
    assert ok(client.get(f"{V1}/invoices/{first}/reminder", headers=owner))["reminders"] == 2

    history = [e["action"] for e in ok(client.get(f"{V1}/history/document/{first}", headers=owner))["data"]]
    assert history.count("invoice.remind") == 2

    # Nothing to chase on a paid invoice.
    paid = approved(client, owner, "invoices", invoice_body(s["customer"]["id"], date="2026-11-01"))
    ok(
        client.post(
            f"{V1}/invoices/{paid['id']}/payments",
            json={"date": "2026-11-02", "bank_account": "1000"},
            headers=owner,
        ),
        201,
    )
    assert client.get(f"{V1}/invoices/{paid['id']}/reminder", headers=owner).status_code == 409


def test_emailing_a_statement(client: TestClient, owner: Headers, smtp: list[EmailMessage]) -> None:  # noqa: F811
    s = setting_up(client, owner)
    sent = ok(
        client.post(
            f"{V1}/contacts/{s['customer']['id']}/statement/send",
            json={"kind": "activity", "from": "2026-07-01", "to": "2026-09-30"},
            headers=owner,
        )
    )
    assert sent == {"sent_to": "smith@example.com", "balance": "148.00"}
    assert [p.get_filename() for p in smtp[-1].iter_attachments()] == ["Statement-Mrs-Smith-2026-09-30.pdf"]
