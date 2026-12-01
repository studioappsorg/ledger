from __future__ import annotations

import random
import sqlite3

import pytest
from fastapi.testclient import TestClient

from studioapps.ledger import money
from studioapps.ledger.config import Settings
from studioapps.ledger.db import connect

from .conftest import CHART, Headers, entry, first_book

SALE = entry("2026-07-01", ("1000", "110.00", None), ("4000", None, "100.00"), ("2100", None, "10.00"))


def test_money_round_trips() -> None:
    assert money.parse("1234.5") == 123450
    assert money.parse("0.01") == 1
    assert money.format(123450) == "1234.50"
    assert money.format(-5) == "-0.05"
    for bad in ("1.234", "1e3", "abc", "", "1,000.00"):
        with pytest.raises(ValueError):
            money.parse(bad)


def test_post_a_balanced_entry(client: TestClient, auth: Headers, chart: dict[str, str]) -> None:
    response = client.post("/api/v1/journal", json=SALE, headers=auth)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["number"] == 1 and body["total"] == "110.00"
    assert [(line["account"]["code"], line["debit"], line["credit"]) for line in body["lines"]] == [
        ("1000", "110.00", None),
        ("4000", None, "100.00"),
        ("2100", None, "10.00"),
    ]
    assert client.get(f"/api/v1/journal/{body['id']}", headers=auth).json() == body


def test_accounts_by_id_or_code(client: TestClient, auth: Headers, chart: dict[str, str]) -> None:
    by_id = entry("2026-07-01", (chart["6000"], "5.00", None), ("1000", None, "5.00"))
    assert client.post("/api/v1/journal", json=by_id, headers=auth).status_code == 201


@pytest.mark.parametrize(
    ("body", "problem"),
    [
        (entry("2026-07-01", ("1000", "110.00", None), ("4000", None, "100.00")), "unbalanced"),
        (entry("2026-07-01", ("1000", "10.00", None), ("9999", None, "10.00")), "unknown-account"),
    ],
)
def test_bad_entries_are_refused(
    client: TestClient, auth: Headers, chart: dict[str, str], body: dict[str, object], problem: str
) -> None:
    response = client.post("/api/v1/journal", json=body, headers=auth)
    assert response.status_code == 422 and response.json()["type"].endswith(problem), response.text
    assert client.get("/api/v1/journal", headers=auth).json()["data"] == []


def test_line_validation(client: TestClient, auth: Headers, chart: dict[str, str]) -> None:
    both = {"date": "2026-07-01", "lines": [{"account": "1000", "debit": "1", "credit": "1"}] * 2}
    neither = {"date": "2026-07-01", "lines": [{"account": "1000"}] * 2}
    one_line = {"date": "2026-07-01", "lines": [{"account": "1000", "debit": "1"}]}
    zero = entry("2026-07-01", ("1000", "0", None), ("4000", None, "0"))
    negative = entry("2026-07-01", ("1000", "-5", None), ("4000", None, "-5"))
    too_precise = entry("2026-07-01", ("1000", "1.005", None), ("4000", None, "1.005"))
    bad_date = entry("2026-02-30", ("1000", "1", None), ("4000", None, "1"))
    for body in (both, neither, one_line, zero, negative, too_precise, bad_date):
        response = client.post("/api/v1/journal", json=body, headers=auth)
        assert response.status_code == 422, (body, response.text)


def test_numbers_have_no_gaps_even_after_failures(
    client: TestClient, auth: Headers, chart: dict[str, str]
) -> None:
    unbalanced = entry("2026-07-01", ("1000", "1.00", None), ("4000", None, "2.00"))
    for _ in range(3):
        assert client.post("/api/v1/journal", json=SALE, headers=auth).status_code == 201
        assert client.post("/api/v1/journal", json=unbalanced, headers=auth).status_code == 422
    numbers = [e["number"] for e in client.get("/api/v1/journal", headers=auth).json()["data"]]
    assert numbers == [3, 2, 1]


def test_idempotency_key_prevents_double_posting(
    client: TestClient, auth: Headers, chart: dict[str, str]
) -> None:
    headers = {**auth, "Idempotency-Key": "sale-0001"}
    first = client.post("/api/v1/journal", json=SALE, headers=headers)
    again = client.post("/api/v1/journal", json=SALE, headers=headers)
    assert first.status_code == again.status_code == 201
    assert again.headers["Idempotent-Replayed"] == "true" and again.json() == first.json()
    assert len(client.get("/api/v1/journal", headers=auth).json()["data"]) == 1


def test_reversal(client: TestClient, auth: Headers, chart: dict[str, str]) -> None:
    original = client.post("/api/v1/journal", json=SALE, headers=auth).json()
    response = client.post(
        f"/api/v1/journal/{original['id']}/reverse", json={"date": "2026-07-02"}, headers=auth
    )
    assert response.status_code == 201, response.text
    reversal = response.json()
    assert reversal["reverses_id"] == original["id"] and reversal["memo"] == "Reversal of entry 1"
    assert [(line["debit"], line["credit"]) for line in reversal["lines"]] == [
        (None, "110.00"),
        ("100.00", None),
        ("10.00", None),
    ]
    assert (
        client.get(f"/api/v1/journal/{original['id']}", headers=auth).json()["reversed_by_id"]
        == reversal["id"]
    )

    twice = client.post(
        f"/api/v1/journal/{original['id']}/reverse", json={"date": "2026-07-03"}, headers=auth
    )
    assert twice.status_code == 409 and twice.json()["type"].endswith("already-reversed")
    of_reversal = client.post(f"/api/v1/journal/{reversal['id']}/reverse", json={}, headers=auth)
    assert of_reversal.status_code == 409 and of_reversal.json()["type"].endswith("is-reversal")

    tb = client.get("/api/v1/reports/trial-balance?as_at=2026-07-31", headers=auth).json()
    assert tb["accounts"] == [] and tb["balanced"]


def test_reversal_cannot_predate_the_original(
    client: TestClient, auth: Headers, chart: dict[str, str]
) -> None:
    original = client.post("/api/v1/journal", json=SALE, headers=auth).json()
    early = client.post(
        f"/api/v1/journal/{original['id']}/reverse", json={"date": "2026-06-30"}, headers=auth
    )
    assert early.status_code == 422


def test_trial_balance(client: TestClient, auth: Headers, chart: dict[str, str]) -> None:
    client.post("/api/v1/journal", json=SALE, headers=auth)
    client.post(
        "/api/v1/journal",
        json=entry("2026-08-15", ("6100", "2.50", None), ("1000", None, "2.50")),
        headers=auth,
    )
    july = client.get("/api/v1/reports/trial-balance?as_at=2026-07-31", headers=auth).json()
    assert july["total_debit"] == july["total_credit"] == "110.00" and july["balanced"]
    august = client.get("/api/v1/reports/trial-balance?as_at=2026-08-31", headers=auth).json()
    rows = {row["account"]["code"]: (row["debit"], row["credit"]) for row in august["accounts"]}
    assert rows == {
        "1000": ("107.50", None),
        "2100": (None, "10.00"),
        "4000": (None, "100.00"),
        "6100": ("2.50", None),
    }
    assert august["total_debit"] == august["total_credit"] == "110.00"


def test_account_lines_running_balance(client: TestClient, auth: Headers, chart: dict[str, str]) -> None:
    client.post("/api/v1/journal", json=SALE, headers=auth)
    client.post(
        "/api/v1/journal",
        json=entry("2026-08-15", ("6100", "2.50", None), ("1000", None, "2.50")),
        headers=auth,
    )
    all_lines = client.get("/api/v1/accounts/1000/lines", headers=auth).json()
    assert [(line["amount"], line["balance"]) for line in all_lines["data"]] == [
        ("110.00", "110.00"),
        ("-2.50", "107.50"),
    ]
    august = client.get("/api/v1/accounts/1000/lines?from=2026-08-01", headers=auth).json()
    assert august["opening_balance"] == "110.00" and august["closing_balance"] == "107.50"


def test_random_postings_always_balance(client: TestClient, auth: Headers, chart: dict[str, str]) -> None:
    """Many random balanced entries and reversals: the books must stay sound throughout."""
    rng = random.Random(20261116)
    codes = [code for code, _, _ in CHART]
    posted = []
    for day in range(1, 61):
        size = rng.randint(2, 6)
        amounts = [rng.randint(1, 500_000) for _ in range(size - 1)]
        lines = [(rng.choice(codes), money.format(a), None) for a in amounts]
        lines.append((rng.choice(codes), None, money.format(sum(amounts))))
        rng.shuffle(lines)
        date = f"2026-{7 + (day - 1) // 30:02d}-{(day - 1) % 30 + 1:02d}"
        response = client.post("/api/v1/journal", json=entry(date, *lines), headers=auth)
        assert response.status_code == 201, response.text
        posted.append(response.json())
        if rng.random() < 0.2:
            victim = rng.choice(posted)
            if victim["reverses_id"] is None and victim["reversed_by_id"] is None:
                reversal = client.post(
                    f"/api/v1/journal/{victim['id']}/reverse", json={"date": date}, headers=auth
                )
                if reversal.status_code == 201:
                    victim["reversed_by_id"] = reversal.json()["id"]
                    posted.append(reversal.json())
    for month_end in ("2026-07-31", "2026-08-31"):
        tb = client.get(f"/api/v1/reports/trial-balance?as_at={month_end}", headers=auth).json()
        assert tb["balanced"] and tb["total_debit"] == tb["total_credit"]
    check = client.get("/api/v1/integrity", headers=auth).json()
    assert check == {"ok": True, "problems": []}


def test_posted_entries_cannot_be_changed_even_in_sql(
    client: TestClient, auth: Headers, chart: dict[str, str], settings: Settings
) -> None:
    posted = client.post("/api/v1/journal", json=SALE, headers=auth).json()
    conn = connect(first_book(settings).database_path)
    for statement in (
        "UPDATE journal_lines SET debit = 999",
        "DELETE FROM journal_lines",
        "DELETE FROM journal_entries",
        "UPDATE journal_entries SET date = '2020-01-01'",
        "UPDATE audit_log SET actor_name = 'someone else'",
        "DELETE FROM audit_log",
    ):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(statement)
    conn.close()
    assert client.get(f"/api/v1/journal/{posted['id']}", headers=auth).json() == posted


def test_integrity_check_finds_tampering(
    client: TestClient, auth: Headers, chart: dict[str, str], settings: Settings
) -> None:
    client.post("/api/v1/journal", json=SALE, headers=auth)
    conn = connect(first_book(settings).database_path)
    conn.execute("DROP TRIGGER journal_lines_no_update")
    conn.execute("UPDATE journal_lines SET debit = 100 WHERE debit > 0")
    conn.close()
    check = client.get("/api/v1/integrity", headers=auth).json()
    assert not check["ok"] and len(check["problems"]) == 2
