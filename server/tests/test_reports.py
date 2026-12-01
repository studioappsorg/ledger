"""0.7: reports and tax worksheets, checked against the test years' hand-worked figures."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from . import test_years
from .conftest import Headers, first_book


def get(client: TestClient, auth: Headers, path: str) -> Any:
    response = client.get(f"/api/v1{path}", headers=auth)
    assert response.status_code == 200, response.text
    return response.json()


def boxes(worksheet: dict[str, Any]) -> dict[str, str]:
    return {b["box"]: b["amount"] for b in worksheet["boxes"]}


def test_australian_year_reports(client: TestClient, auth: Headers) -> None:
    test_years.test_australian_business_year(client, auth)

    pl = get(client, auth, "/reports/profit-loss?from=2025-07-01&to=2026-06-30")
    assert (pl["total_income"], pl["total_expenses"], pl["net_profit"]) == ("11900.00", "3720.00", "8180.00")
    # With no dates, the year runs from the start of the financial year (1 July).
    default = get(client, auth, "/reports/profit-loss?to=2026-06-30")
    assert default["from"] == "2025-07-01"

    bs = get(client, auth, "/reports/balance-sheet?as_at=2026-06-30")
    assert bs["balanced"] and bs["year_start"] == "2025-07-01"
    assert (bs["total_assets"], bs["total_liabilities"], bs["total_equity"]) == (
        "14140.00",
        "960.00",
        "13180.00",
    )
    assert {"account": None, "label": "Current year earnings", "amount": "8180.00"} in bs["equity"]
    # A year later the profit has moved to retained earnings.
    later = get(client, auth, "/reports/balance-sheet?as_at=2026-07-31")
    assert {"account": None, "label": "Retained earnings from earlier years", "amount": "8180.00"} in later[
        "equity"
    ]

    # Cash basis (the default for a small AU business): only what was paid counts.
    #   G1 = 11 paid invoices x 1,100 - the 110 credit note = 11,990
    #   1A = 11 x 100 - 10 = 1,090;  1B = 11 bills x 30 + 200 on the van = 530
    cash = get(client, auth, "/reports/tax?from=2025-07-01&to=2026-06-30")
    assert cash["basis"] == "cash"
    assert {k: v for k, v in boxes(cash).items() if k in ("G1", "1A", "1B")} == {
        "G1": "11990.00",
        "1A": "1090.00",
        "1B": "530.00",
    }
    assert cash["net_payable"] == "560.00"
    # Accrual basis: everything dated in the year, so the net agrees with the GST account (630).
    accrual = get(client, auth, "/reports/tax?from=2025-07-01&to=2026-06-30&basis=accrual")
    assert {k: v for k, v in boxes(accrual).items() if k in ("G1", "1A", "1B")} == {
        "G1": "13090.00",
        "1A": "1190.00",
        "1B": "560.00",
    }
    assert accrual["net_payable"] == "630.00"
    # The first quarter on its own.
    q1 = get(client, auth, "/reports/tax?from=2025-07-01&to=2025-09-30")
    assert {k: v for k, v in boxes(q1).items() if k in ("G1", "1A", "1B")} == {
        "G1": "3300.00",
        "1A": "300.00",
        "1B": "290.00",
    }
    details = get(client, auth, "/reports/tax/details?from=2025-07-01&to=2025-09-30&tax_code=GST&side=sale")
    assert len(details["data"]) == 3 and details["data"][0]["tax"] == "100.00"


def test_new_zealand_year_reports(client: TestClient, auth: Headers) -> None:
    test_years.test_new_zealand_business_year(client, auth)
    # Payments basis. Box 5 = 12 x 575; box 11 = 12 x 230 - 23 credit; GST 900 - 357 = 543.
    worksheet = get(client, auth, "/reports/tax?from=2025-04-01&to=2026-03-31")
    assert worksheet["basis"] == "payments"
    assert {k: v for k, v in boxes(worksheet).items() if k in ("5", "8", "11", "12")} == {
        "5": "6900.00",
        "8": "900.00",
        "11": "2737.00",
        "12": "357.00",
    }
    assert worksheet["net_payable"] == "543.00"
    pl = get(client, auth, "/reports/profit-loss?from=2025-04-01&to=2026-03-31")
    assert pl["net_profit"] == "3650.00"  # 6,030 - 2,380


def test_us_year_reports(client: TestClient, auth: Headers) -> None:
    test_years.test_us_business_year(client, auth)
    worksheet = get(client, auth, "/reports/tax?from=2026-01-01&to=2026-12-31")
    assert {k: v for k, v in boxes(worksheet).items() if v != "0.00"} == {
        "gross_sales": "1700.00",
        "taxable_sales": "1200.00",
        "nontaxable_sales": "500.00",
        "tax_collected": "87.00",
    }
    by_level = {c["component"]: c["sales"] for c in worksheet["components"]}
    assert by_level == {"COUNTY": "12.00", "STATE": "75.00"}

    contractors = get(client, auth, "/reports/1099?year=2026")
    assert contractors["threshold"] == "2000.00"
    assert [(c["contact"]["name"], c["paid"], c["needs_1099"]) for c in contractors["contractors"]] == [
        ("Sam Builder", "2500.00", True)
    ]
    assert get(client, auth, "/reports/1099?year=2025")["threshold"] == "600.00"

    schedule = get(client, auth, "/reports/schedule-c?year=2026")
    lines = {line["line"]: line["amount"] for line in schedule["lines"]}
    assert lines == {
        "Schedule C line 1": "1700.00",
        "Schedule C line 11": "2500.00",
        "Schedule C line 22": "214.50",
    }
    assert schedule["net_profit"] == "-1014.50"


def test_club_year_reports(client: TestClient, auth: Headers) -> None:
    test_years.test_australian_club_year(client, auth)
    pl = get(client, auth, "/reports/profit-loss?from=2025-07-01&to=2026-06-30")
    assert (pl["total_income"], pl["total_expenses"], pl["net_profit"]) == ("6750.00", "2025.60", "4724.40")
    bs = get(client, auth, "/reports/balance-sheet?as_at=2026-06-30")
    assert bs["balanced"] and bs["net_assets"] == "4724.40"


def test_year_start_handles_odd_year_ends(client: TestClient, auth: Headers) -> None:
    from studioapps.ledger import reports
    from studioapps.ledger.db import connect

    # Day 29 of February means the last day of February.
    client.patch("/api/v1/organisation", json={"year_end": {"month": 2, "day": 29}}, headers=auth)
    settings = client.app.state.settings  # type: ignore[attr-defined]
    conn = connect(first_book(settings).database_path)
    assert reports.year_start(conn, "2028-02-29") == "2027-03-01"
    assert reports.year_start(conn, "2026-03-01") == "2026-03-01"
    conn.close()
