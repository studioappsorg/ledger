"""0.9.11: repeating invoices and bills."""

from __future__ import annotations

from datetime import date, timedelta
from email.message import EmailMessage
from typing import Any

import pytest
from fastapi.testclient import TestClient

from studioapps.ledger.cli import main
from studioapps.ledger.config import Settings
from studioapps.ledger.repeats import fill, occurrence

from .conftest import Headers
from .test_sales import books, owner, smtp  # noqa: F401 - fixtures

V1 = "/api/v1"
YESTERDAY = (date.today() - timedelta(days=1)).isoformat()


def ok(response: Any, status: int = 200) -> Any:
    assert response.status_code == status, response.text
    return response.json()


def test_dates() -> None:
    assert [occurrence("2026-01-31", "month", 1, n) for n in range(4)] == [
        "2026-01-31",
        "2026-02-28",
        "2026-03-31",
        "2026-04-30",
    ]
    assert occurrence("2024-02-29", "year", 1, 1) == "2025-02-28"
    assert occurrence("2026-07-01", "week", 2, 3) == "2026-08-12"
    assert occurrence("2026-07-15", "month", 3, 2) == "2027-01-15"
    assert fill("Rent for {month}, paid ahead for {next_month} ({year})", "2026-12-05") == (
        "Rent for December 2026, paid ahead for January 2027 (2026)"
    )


def rent_invoice(client: TestClient, headers: Headers) -> dict[str, Any]:
    customer = books(client, headers)
    return ok(
        client.post(
            f"{V1}/invoices",
            json={
                "contact_id": customer["id"],
                "date": "2026-07-01",
                "lines": [{"description": "Rent for {month}", "unit_price": "1000.00", "account": "4100"}],
            },
            headers=headers,
        ),
        201,
    )


def test_monthly_invoices(client: TestClient, owner: Headers) -> None:  # noqa: F811
    template = rent_invoice(client, owner)
    repeat = ok(
        client.post(
            f"{V1}/repeats",
            json={
                "document_id": template["id"],
                "start_date": "2026-08-01",
                "times": 3,
                "due_days": 7,
                "action": "approve",
                "name": "Shop rent",
            },
            headers=owner,
        ),
        201,
    )
    assert repeat["schedule"] == "Every month" and repeat["next_date"] == "2026-08-01"
    assert repeat["upcoming"] == ["2026-08-01", "2026-09-01", "2026-10-01"] and repeat["total"] == "1100.00"

    made = ok(client.post(f"{V1}/repeats/run", headers=owner))["made"]
    assert len(made) == 3
    invoices = [ok(client.get(f"{V1}/invoices/{i}", headers=owner)) for i in made]
    assert [i["date"] for i in invoices] == ["2026-08-01", "2026-09-01", "2026-10-01"]
    assert [i["lines"][0]["description"] for i in invoices] == [
        "Rent for August 2026",
        "Rent for September 2026",
        "Rent for October 2026",
    ]
    assert (
        invoices[0]["due_date"] == "2026-08-08"
        and invoices[0]["number"]
        and invoices[0]["total"] == "1100.00"
    )

    after = ok(client.get(f"{V1}/repeats/{repeat['id']}", headers=owner))
    assert after["status"] == "ended" and after["next_date"] is None and after["made_count"] == 3
    assert [m["date"] for m in after["made"]] == ["2026-10-01", "2026-09-01", "2026-08-01"]
    assert ok(client.post(f"{V1}/repeats/run", headers=owner))["made"] == []  # never twice
    history = [
        e["action"] for e in ok(client.get(f"{V1}/audit-log?object_id={repeat['id']}", headers=owner))["data"]
    ]
    assert "repeat.create" in history


def test_pause_resume_move_and_drafts(client: TestClient, owner: Headers) -> None:  # noqa: F811
    template = rent_invoice(client, owner)
    repeat = ok(
        client.post(
            f"{V1}/repeats", json={"document_id": template["id"], "start_date": "2026-10-01"}, headers=owner
        ),
        201,
    )
    rid = repeat["id"]
    ok(client.patch(f"{V1}/repeats/{rid}", json={"status": "paused"}, headers=owner))
    assert ok(client.post(f"{V1}/repeats/run", headers=owner))["made"] == []
    ok(client.patch(f"{V1}/repeats/{rid}", json={"status": "active", "next_date": YESTERDAY}, headers=owner))
    made = ok(client.post(f"{V1}/repeats/run", headers=owner))["made"]
    assert len(made) == 1
    draft = ok(client.get(f"{V1}/invoices/{made[0]}", headers=owner))
    assert draft["status"] == "draft" and draft["date"] == YESTERDAY
    assert ok(client.get(f"{V1}/repeats/{rid}", headers=owner))["next_date"] > date.today().isoformat()

    # A price rise: change the lines.
    lines = [{"description": "Rent for {month}", "unit_price": "1200.00", "account": "4100"}]
    changed = ok(client.patch(f"{V1}/repeats/{rid}", json={"template": {"lines": lines}}, headers=owner))
    assert changed["total"] == "1320.00"
    ended = ok(client.patch(f"{V1}/repeats/{rid}", json={"status": "ended"}, headers=owner))
    assert ended["status"] == "ended"
    assert client.patch(f"{V1}/repeats/{rid}", json={"status": "active"}, headers=owner).status_code == 409


def test_emailed_each_time(client: TestClient, owner: Headers, smtp: list[EmailMessage]) -> None:  # noqa: F811
    template = rent_invoice(client, owner)
    ok(
        client.put(
            f"{V1}/settings/email",
            json={"host": "mail.example.com", "from_email": "office@harbour.example"},
            headers=owner,
        )
    )
    ok(
        client.post(
            f"{V1}/repeats",
            json={"document_id": template["id"], "start_date": YESTERDAY, "action": "send"},
            headers=owner,
        ),
        201,
    )
    made = ok(client.post(f"{V1}/repeats/run", headers=owner))["made"]
    assert len(made) == 1 and smtp[-1]["To"] == "smith@example.com"
    assert "INV-" in str(smtp[-1]["Subject"])
    assert ok(client.get(f"{V1}/invoices/{made[0]}", headers=owner))["sent_at"]


def test_locked_dates_are_skipped_not_stuck(client: TestClient, owner: Headers) -> None:  # noqa: F811
    template = rent_invoice(client, owner)
    ok(client.put(f"{V1}/organisation/lock", json={"locked_through": "2026-09-30"}, headers=owner))
    rid = ok(
        client.post(
            f"{V1}/repeats",
            json={"document_id": template["id"], "start_date": "2026-09-01", "action": "approve"},
            headers=owner,
        ),
        201,
    )["id"]
    made = ok(client.post(f"{V1}/repeats/run", headers=owner))["made"]
    assert len(made) >= 2  # October, November ...; September was locked
    after = ok(client.get(f"{V1}/repeats/{rid}", headers=owner))
    errors = [m for m in after["made"] if m["error"]]
    assert len(errors) == 1 and errors[0]["date"] == "2026-09-01" and "locked" in errors[0]["error"].lower()


def test_bills_and_the_command(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    client: TestClient,
    owner: Headers,  # noqa: F811
    settings: Settings,
) -> None:
    books(client, owner)
    supplier = ok(
        client.post(f"{V1}/contacts", json={"name": "Telstra", "kind": "supplier"}, headers=owner), 201
    )
    body = {
        "kind": "bill",
        "contact_id": supplier["id"],
        "template": {
            "lines": [
                {"description": "Phone and internet, {month}", "unit_price": "99.00", "account": "6450"}
            ]
        },
        "start_date": YESTERDAY,
        "action": "send",
    }
    assert client.post(f"{V1}/repeats", json=body, headers=owner).status_code == 422  # bills aren't emailed
    ok(client.post(f"{V1}/repeats", json={**body, "action": "approve"}, headers=owner), 201)
    monkeypatch.setenv("LEDGER_DATA_DIR", str(settings.data_dir))
    assert main(["run-repeats"]) == 0
    assert "Made 1 repeating document" in capsys.readouterr().out
    bills = ok(client.get(f"{V1}/bills", headers=owner))["data"]
    assert len(bills) == 1 and bills[0]["status"] in ("awaiting payment", "overdue")


def test_changing_keeps_the_count(client: TestClient, owner: Headers) -> None:  # noqa: F811
    template = rent_invoice(client, owner)
    repeat = ok(
        client.post(
            f"{V1}/repeats",
            json={"document_id": template["id"], "start_date": YESTERDAY, "times": 6, "action": "approve"},
            headers=owner,
        ),
        201,
    )
    ok(client.post(f"{V1}/repeats/run", headers=owner))
    moved = (date.today() + timedelta(days=10)).isoformat()
    after = ok(
        client.patch(f"{V1}/repeats/{repeat['id']}", json={"next_date": moved, "times": 6}, headers=owner)
    )
    assert after["made_count"] == 1 and after["times"] == 6 and after["next_date"] == moved
    assert len(after["upcoming"]) == 3 and len(after["made"]) == 1
    # Changing nothing about the dates leaves them alone.
    same = ok(
        client.patch(f"{V1}/repeats/{repeat['id']}", json={"next_date": moved, "name": "Rent"}, headers=owner)
    )
    assert same["upcoming"] == after["upcoming"]
