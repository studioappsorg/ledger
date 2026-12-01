"""0.9.4: the audit trail. Who did what, when, from where; tamper-evident; per-record history."""

from __future__ import annotations

import csv
import io
import sqlite3
from typing import Any

import pytest
from fastapi.testclient import TestClient

from studioapps.ledger import audit
from studioapps.ledger.cli import main
from studioapps.ledger.config import Settings
from studioapps.ledger.db import connect

from .conftest import OWNER, first_book
from .test_entities import V1, books, call, login

AGENT = {"User-Agent": "AuditTest/1.0"}


def shop(client: TestClient) -> dict[str, str]:
    csrf = {**call_setup(client), **AGENT}
    books(client, csrf, "Corner Shop", "AU")
    return csrf


def call_setup(client: TestClient) -> dict[str, str]:
    response = client.post(f"{V1}/auth/setup", json=OWNER, headers=AGENT)
    assert response.status_code == 200, response.text
    return {"X-CSRF-Token": response.json()["csrf_token"]}


def money_in(client: TestClient, csrf: dict[str, str], amount: str) -> dict[str, Any]:
    accounts = call(client, csrf, "GET", "/accounts")["data"]
    bank = next(a for a in accounts if a["bank"])
    income = next(a for a in accounts if a["type"] == "income")
    return call(
        client,
        csrf,
        "POST",
        "/transactions",
        {
            "direction": "in",
            "date": "2026-07-01",
            "description": "Cash sale",
            "bank_account": bank["id"],
            "lines": [{"account": income["id"], "amount": amount}],
        },
        status=201,
    )


def test_money_entries_say_who_and_from_where(client: TestClient) -> None:
    csrf = shop(client)
    sale = money_in(client, csrf, "110.00")
    call(client, csrf, "POST", f"/transactions/{sale['id']}/void", {})

    log = call(client, csrf, "GET", "/audit-log?area=money")["data"]
    actions = [e["action"] for e in log]
    assert "transaction.in" in actions and "transaction.void" in actions
    void = next(e for e in log if e["action"] == "transaction.void")
    assert void["actor"]["name"] == OWNER["name"] and void["actor"]["kind"] == "user"
    assert void["user_agent"] == "AuditTest/1.0" and void["ip"]
    assert void["before"]["voided"] is False and void["after"]["voided"] is True

    # The record's history: its own changes and its journal entries, oldest first.
    history = call(client, csrf, "GET", f"/history/transaction/{sale['id']}")["data"]
    kinds = [(e["object"]["type"], e["action"]) for e in history]
    assert kinds.index(("transaction", "transaction.in")) < kinds.index(("transaction", "transaction.void"))
    assert ("transaction", "transaction.void") in kinds
    assert any(t == "journal_entry" for t, _ in kinds)


def test_filters_and_people(client: TestClient) -> None:
    csrf = shop(client)
    money_in(client, csrf, "50.00")
    people = call(client, csrf, "GET", "/audit-log/people")
    owner = next(p for p in people["data"] if p["name"] == OWNER["name"])
    assert "money" in people["areas"]
    mine = call(client, csrf, "GET", f"/audit-log?actor_id={owner['id']}")["data"]
    assert mine and all(e["actor"]["id"] == owner["id"] for e in mine)
    assert call(client, csrf, "GET", "/audit-log?from=2000-01-01&to=2000-01-02")["data"] == []
    settings_only = call(client, csrf, "GET", "/audit-log?area=settings")["data"]
    assert all(not e["action"].startswith("transaction.") for e in settings_only)


def test_exports_are_noted_and_trail_downloads(client: TestClient) -> None:
    csrf = shop(client)
    money_in(client, csrf, "20.00")
    response = client.get(f"{V1}/export/audit-trail.csv?from=2026-01-01&to=2030-12-31", headers=csrf)
    assert response.status_code == 200
    rows = list(csv.reader(io.StringIO(response.text.lstrip("﻿"))))
    assert rows[0][:5] == ["When (UTC)", "Who", "How", "From", "What"]
    assert any(r[4] == "transaction.in" for r in rows[1:])
    log = call(client, csrf, "GET", "/audit-log?area=exports")["data"]
    assert log[0]["action"] == "export.audit_trail"


def test_logins_go_in_the_install_trail(client: TestClient) -> None:
    csrf = shop(client)
    bad = TestClient(client.app).post(f"{V1}/auth/login", json={"email": OWNER["email"], "password": "nope"})
    assert bad.status_code == 401
    login(client, OWNER["email"], OWNER["password"])
    activity = call(client, csrf, "GET", "/users/activity")["data"]
    actions = [e["action"] for e in activity]
    assert "login.failed" in actions and "login.success" in actions and "user.first" in actions


def test_chain_detects_changes_and_cuts(client: TestClient, settings: Settings) -> None:
    csrf = shop(client)
    for amount in ("1.00", "2.00", "3.00"):
        money_in(client, csrf, amount)
    path = first_book(settings).database_path
    conn = connect(path)
    problems, head = audit.verify(conn)
    assert problems == [] and head is not None

    # Append-only: the database refuses edits ...
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE audit_log SET actor_name = 'someone else'")
    conn.close()

    # ... and an edit made around the triggers is caught by the chain.
    raw = sqlite3.connect(path)
    raw.execute("DROP TRIGGER audit_log_no_update")
    raw.execute(
        "UPDATE audit_log SET after = '{}' WHERE rowid = (SELECT rowid FROM audit_log"
        " WHERE action = 'transaction.in' ORDER BY rowid LIMIT 1)"
    )
    raw.commit()
    raw.close()
    conn = connect(path)
    problems, _ = audit.verify(conn)
    assert problems and "changed" in problems[0]
    conn.close()


def test_check_catches_entries_cut_off_the_end(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    client: TestClient,
    settings: Settings,
) -> None:
    csrf = shop(client)
    money_in(client, csrf, "5.00")
    monkeypatch.setenv("LEDGER_DATA_DIR", str(settings.data_dir))
    assert main(["check"]) == 0
    capsys.readouterr()

    path = first_book(settings).database_path
    raw = sqlite3.connect(path)
    raw.execute("DROP TRIGGER audit_log_no_delete")
    raw.execute("DELETE FROM audit_log WHERE rowid = (SELECT MAX(rowid) FROM audit_log)")
    raw.commit()
    raw.close()
    assert main(["check"]) == 1
    assert "missing" in capsys.readouterr().out

    main_conn = connect(settings.database_path)
    checks = main_conn.execute("SELECT after FROM audit_log WHERE action = 'check.run'").fetchall()
    assert len(checks) == 2
    main_conn.close()


def test_document_history_includes_its_own_changes(client: TestClient) -> None:
    csrf = shop(client)
    contact = call(client, csrf, "POST", "/contacts", {"name": "Acme", "kind": "customer"}, status=201)
    income = next(a for a in call(client, csrf, "GET", "/accounts")["data"] if a["type"] == "income")
    doc = call(
        client,
        csrf,
        "POST",
        "/invoices",
        {
            "contact_id": contact["id"],
            "date": "2026-07-01",
            "lines": [
                {"description": "Work", "quantity": "1", "unit_price": "100.00", "account": income["id"]}
            ],
        },
        status=201,
    )
    call(client, csrf, "POST", f"/invoices/{doc['id']}/approve")
    actions = [e["action"] for e in call(client, csrf, "GET", f"/history/document/{doc['id']}")["data"]]
    assert "invoice.create" in actions and "invoice.approve" in actions and "journal.post" in actions
    contact_history = call(client, csrf, "GET", f"/history/contact/{contact['id']}")["data"]
    assert contact_history[0]["action"] == "contact.create"
