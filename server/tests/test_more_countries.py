"""0.9: Canada (with provinces), the UK, and any other country. Figures worked by hand."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from .conftest import Headers
from .test_years import Books


def set_up(client: TestClient, auth: Headers, **answers: Any) -> Books:
    books = Books(client, auth)
    books.call("POST", "/setup", {"name": "Test books", "tax_registered": True, **answers})
    return books


def boxes(books: Books, start: str, end: str, basis: str = "accrual") -> dict[str, str]:
    sheet = books.call("GET", f"/reports/tax?from={start}&to={end}&basis={basis}")
    return {b["box"]: b["amount"] for b in sheet["boxes"]}


def test_packs_are_offered(client: TestClient, auth: Headers) -> None:
    packs = {p["country"]: p for p in Books(client, auth).call("GET", "/packs")["data"]}
    assert {"AU", "NZ", "US", "CA", "GB", "XX"} <= set(packs)
    assert packs["CA"]["region_label"] == "Province or territory" and len(packs["CA"]["regions"]) == 13
    assert packs["XX"]["custom"] and packs["XX"]["name"] == "Another country"


def test_canada_british_columbia(client: TestClient, auth: Headers) -> None:
    books = Books(client, auth)
    missing = books.call(
        "POST", "/setup", {"name": "Maple", "country": "CA", "tax_registered": True}, status=422
    )
    assert missing["type"].endswith("region-required")
    books = set_up(client, auth, country="CA", region="bc")
    org = books.call("GET", "/organisation")
    assert org["currency"] == "CAD" and org["region"] == "BC"
    assert org["labels"]["tax"] == "GST/HST" and org["labels"]["region"] == "British Columbia"
    assert org["labels"]["number"] == "GST/HST number"

    # The province's usual code is the default: GST 5% + PST 7%.
    books.money("in", "2026-02-01", "4000", "112.00")
    # On a purchase the GST is claimed back; the PST can't be, so it's part of the cost.
    books.money("out", "2026-02-02", "6250", "112.00")
    tb = books.trial_balance("2026-02-28")
    assert tb["6250"] == "107.00" and tb["2110"] == "-7.00" and "2100" not in tb  # 5 collected, 5 claimed
    assert boxes(books, "2026-01-01", "2026-03-31") == {
        "101": "100.00",
        "103": "5.00",
        "106": "5.00",
        "PST": "7.00",
    }
    # The return's total is GST only: the PST goes on British Columbia's own return.
    sheet = books.call("GET", "/reports/tax?from=2026-01-01&to=2026-03-31")
    assert sheet["tax_collected"] == "5.00" and sheet["net_payable"] == "0.00"
    books.sound()


def test_canada_quebec_and_nova_scotia(client: TestClient, auth: Headers) -> None:
    books = set_up(client, auth, country="CA", region="QC")
    books.money("in", "2026-02-01", "4000", "114.98")  # GST 5.00 + QST 9.98 (9.975% rounded)
    books.money("out", "2026-02-02", "6250", "114.98")  # both claimable
    figures = boxes(books, "2026-01-01", "2026-03-31")
    assert figures["101"] == "100.00" and figures["103"] == "5.00" and figures["106"] == "5.00"
    assert figures["QST"] == "9.98" and figures["QST_ITR"] == "9.98"

    # Nova Scotia's HST fell from 15% to 14% on 1 April 2025.
    books.money("in", "2025-03-31", "4000", "115.00", tax_code="HST_NS")
    books.money("in", "2025-04-01", "4000", "114.00", tax_code="HST_NS")
    assert boxes(books, "2025-03-31", "2025-03-31")["103"] == "15.00"
    assert boxes(books, "2025-04-01", "2025-04-01")["103"] == "14.00"
    books.sound()


def test_united_kingdom(client: TestClient, auth: Headers) -> None:
    books = set_up(client, auth, country="GB", tax_basis="cash")
    org = books.call("GET", "/organisation")
    assert (
        org["currency"] == "GBP" and org["labels"]["tax"] == "VAT" and org["labels"]["number"] == "VAT number"
    )
    assert org["labels"]["country"] == "United Kingdom" and org["year_end"] == {"month": 3, "day": 31}

    books.money("in", "2026-05-01", "4000", "120.00")  # 20% VAT: 100 + 20
    books.money("out", "2026-05-02", "6250", "60.00")  # 50 + 10
    books.money("out", "2026-05-03", "6150", "30.00")  # insurance: exempt
    sheet = books.call("GET", "/reports/tax?from=2026-04-01&to=2026-06-30")
    figures = {b["box"]: b["amount"] for b in sheet["boxes"]}
    assert figures == {"1": "20.00", "4": "10.00", "6": "100.00", "7": "80.00"}
    assert sheet["net_payable"] == "10.00" and sheet["basis"] == "cash"
    books.sound()


def test_another_country(client: TestClient, auth: Headers) -> None:
    books = set_up(
        client, auth, country="XX", country_name="Kenya", currency="kes", tax_name="VAT", tax_rate="16"
    )
    org = books.call("GET", "/organisation")
    assert org["currency"] == "KES" and org["country"] == "XX"
    assert org["labels"]["country"] == "Kenya" and org["labels"]["tax"] == "VAT"
    assert org["features"]["tax_rates"] is True
    codes = {c["code"]: c["name"] for c in books.call("GET", "/tax/codes")["data"]}
    assert codes["STD"] == "VAT 16%" and codes["NT"] == "No VAT"
    accounts = {a["code"]: a["name"] for a in books.call("GET", "/accounts")["data"]}
    assert accounts["2100"] == "VAT payable"

    books.money("in", "2026-03-01", "4000", "116.00")
    books.money("out", "2026-03-02", "6250", "58.00")
    sheet = books.call("GET", "/reports/tax?from=2026-01-01&to=2026-03-31")
    assert {b["label"]: b["amount"] for b in sheet["boxes"]} == {
        "Total sales, excluding tax": "100.00",
        "VAT on sales": "16.00",
        "Total purchases, excluding tax": "50.00",
        "VAT on purchases": "8.00",
    }
    books.sound()


def test_another_country_not_registered(client: TestClient, auth: Headers) -> None:
    books = Books(client, auth)
    books.call(
        "POST", "/setup", {"name": "Small", "country": "XX", "currency": "INR", "tax_registered": False}
    )
    org = books.call("GET", "/organisation")
    assert (
        org["currency"] == "INR"
        and org["labels"]["tax"] == "Tax"
        and org["labels"]["country"] == "Another country"
    )
    books.money("in", "2026-03-01", "4000", "100.00")
    assert books.trial_balance("2026-03-31")["4000"] == "-100.00"
