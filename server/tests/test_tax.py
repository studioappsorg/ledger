"""Gate 1: worked examples for every country pack, checked by hand.

Each example states the figures a person would get with a calculator, so a failure
here means the engine disagrees with arithmetic, not with itself.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient

from studioapps.ledger import money, packs
from studioapps.ledger.tax import Component, calculate_with

from .conftest import Headers


def comp(code: str, rate: str, base: str = "net", claimable: bool = True) -> Component:
    return Component(code, code, base, "acc_x", claimable, Decimal(rate))


GST = [comp("GST", "10")]
NZ_GST = [comp("GST", "15")]
WET = [comp("WET", "29"), comp("GST_WET", "10", "compound")]
US = [
    comp("STATE", "6.25", claimable=False),
    comp("COUNTY", "1", claimable=False),
    comp("CITY", "1", claimable=False),
]


def figures(parts: list[Component], amount: str, inclusive: bool) -> tuple[str, list[str], str]:
    result = calculate_with(parts, money.parse(amount), inclusive=inclusive)
    return (
        money.format(result.net),
        [money.format(t.amount) for t in result.taxes],
        money.format(result.total),
    )


@pytest.mark.parametrize(
    ("parts", "amount", "inclusive", "expected"),
    [
        # Australia, GST 10%
        (GST, "100.00", False, ("100.00", ["10.00"], "110.00")),
        (GST, "110.00", True, ("100.00", ["10.00"], "110.00")),
        (GST, "100.00", True, ("90.91", ["9.09"], "100.00")),  # 1/11 of 100 = 9.0909
        (GST, "0.05", False, ("0.05", ["0.01"], "0.06")),  # 0.5 cent rounds up
        (GST, "0.04", False, ("0.04", ["0.00"], "0.04")),
        (GST, "33.33", True, ("30.30", ["3.03"], "33.33")),
        # Australia, wine: WET 29% of the wholesale value, then GST on value + WET
        (WET, "100.00", False, ("100.00", ["29.00", "12.90"], "141.90")),
        (WET, "141.90", True, ("100.00", ["29.00", "12.90"], "141.90")),
        (WET, "1000.00", True, ("704.72", ["204.37", "90.91"], "1000.00")),
        # New Zealand, GST 15%; inclusive tax is 3/23 of the price
        (NZ_GST, "100.00", False, ("100.00", ["15.00"], "115.00")),
        (NZ_GST, "115.00", True, ("100.00", ["15.00"], "115.00")),
        (NZ_GST, "100.00", True, ("86.96", ["13.04"], "100.00")),  # 100 x 3/23 = 13.043
        # US, stacked state, county and city taxes (8.25% in all), each rounded on its own
        (US, "100.00", False, ("100.00", ["6.25", "1.00", "1.00"], "108.25")),
        (US, "19.99", False, ("19.99", ["1.25", "0.20", "0.20"], "21.64")),
        (US, "108.25", True, ("100.00", ["6.25", "1.00", "1.00"], "108.25")),
        # No tax at all
        ([], "57.20", False, ("57.20", [], "57.20")),
        ([], "57.20", True, ("57.20", [], "57.20")),
    ],
)
def test_worked_examples(
    parts: list[Component], amount: str, inclusive: bool, expected: tuple[str, list[str], str]
) -> None:
    assert figures(parts, amount, inclusive) == expected


def test_inclusive_always_adds_back_exactly() -> None:
    """Whatever the amount, net + taxes is exactly what was entered."""
    for parts in (GST, NZ_GST, WET, US):
        for cents in range(1, 5000, 7):
            result = calculate_with(parts, cents, inclusive=True)
            assert result.total == cents and result.net >= 0


def test_wet_compound_matches_hand_calculation() -> None:
    """WET on 250.00 wholesale = 72.50; GST on 322.50 = 32.25 (not 25.00 on the net)."""
    result = calculate_with(WET, 25000, inclusive=False)
    assert [(t.base, t.amount) for t in result.taxes] == [(25000, 7250), (32250, 3225)]


# ---------------------------------------------------------------------------
# Packs


def test_packs_are_complete() -> None:
    for country, pack in packs.available().items():
        account_codes = {a["code"] for a in pack["accounts"]}
        component_codes = {c["code"] for c in pack["components"]}
        tax_codes = {c["code"] for c in pack["tax_codes"]}
        for component in pack["components"]:
            assert component["account"] in account_codes, (country, component["code"])
            assert component["rates"], (country, component["code"])
        for code in pack["tax_codes"]:
            assert set(code["components"]) <= component_codes, (country, code["code"])
        regions = pack.get("regions", [])
        for region in regions:
            assert region["default_tax_code"] in tax_codes, (country, region["code"])
        allowed = tax_codes | ({"@default"} if regions or pack.get("default_tax_code") else set())
        for account in pack["accounts"] + pack.get("club_accounts", []):
            assert account.get("tax_code", "NT") in allowed, (country, account["code"])
        assert set(pack.get("club_renames", {})) <= account_codes
        assert pack["tax"]["default_period"] in pack["tax"]["periods"]
        assert set(pack["roles"].values()) <= account_codes, country
    assert set(packs.available()) == {"AU", "NZ", "US", "CA", "GB", "XX"}


def setup_pack(client: TestClient, auth: Headers, country: str, registered: bool = True) -> dict[str, Any]:
    response = client.put("/api/v1/organisation/pack", json={"country": country}, headers=auth)
    assert response.status_code == 200, response.text
    if registered:
        response = client.patch("/api/v1/organisation", json={"tax_registered": True}, headers=auth)
    body: dict[str, Any] = response.json()
    return body


def test_apply_pack(client: TestClient, auth: Headers) -> None:
    org = setup_pack(client, auth, "NZ")
    assert org["country"] == "NZ" and org["currency"] == "NZD" and org["year_end"] == {"month": 3, "day": 31}
    assert org["pack"] == {"country": "NZ", "version": 1} and org["tax"]["period"] == "two-monthly"
    accounts = {a["code"]: a for a in client.get("/api/v1/accounts", headers=auth).json()["data"]}
    assert accounts["4000"]["tax_code"] == "GST" and accounts["6050"]["tax_code"] == "EXEMPT"
    codes = [c["code"] for c in client.get("/api/v1/tax/codes", headers=auth).json()["data"]]
    assert codes == ["GST", "ZERO", "EXEMPT", "NT"]
    bad = client.patch("/api/v1/organisation", json={"tax_period": "quarterly"}, headers=auth)
    assert bad.status_code == 422  # not an NZ option


def test_pack_can_change_until_books_start(client: TestClient, auth: Headers) -> None:
    setup_pack(client, auth, "AU")
    setup_pack(client, auth, "US")  # switching is fine while nothing is posted
    assert client.get("/api/v1/organisation", headers=auth).json()["currency"] == "USD"
    client.post(
        "/api/v1/journal",
        json={
            "date": "2026-01-05",
            "lines": [{"account": "1000", "debit": "1"}, {"account": "3000", "credit": "1"}],
        },
        headers=auth,
    )
    late = client.put("/api/v1/organisation/pack", json={"country": "AU"}, headers=auth)
    assert late.status_code == 409


def test_us_schedule_c_lines(client: TestClient, auth: Headers) -> None:
    setup_pack(client, auth, "US")
    accounts = {a["code"]: a for a in client.get("/api/v1/accounts", headers=auth).json()["data"]}
    assert accounts["6300"]["report_line"] == "Schedule C line 18"


def test_calculator_uses_dated_rates(client: TestClient, auth: Headers) -> None:
    setup_pack(client, auth, "NZ")

    def tax_on(date: str) -> str:
        body = {"date": date, "tax_code": "GST", "amount": "100.00"}
        result: str = client.post("/api/v1/tax/calculate", json=body, headers=auth).json()["tax"]
        return result

    assert tax_on("2010-09-30") == "12.50" and tax_on("2010-10-01") == "15.00"


def test_post_sale_with_gst(client: TestClient, auth: Headers) -> None:
    setup_pack(client, auth, "AU")
    body = {
        "date": "2026-07-10",
        "memo": "Cash sale",
        "lines": [
            {"account": "1000", "debit": "110.00"},
            {"account": "4000", "credit": "100.00", "tax_code": "GST"},
        ],
    }
    entry = client.post("/api/v1/journal", json=body, headers=auth).json()
    lines = [
        (ln["account"]["code"], ln["debit"], ln["credit"], ln["tax_code"], ln["tax"]) for ln in entry["lines"]
    ]
    assert lines == [
        ("1000", "110.00", None, None, None),
        ("4000", None, "100.00", "GST", None),
        ("2100", None, "10.00", None, {"component": "GST", "base": "100.00", "net_line_no": 2}),
    ]


def test_post_inclusive_purchase_with_gst(client: TestClient, auth: Headers) -> None:
    setup_pack(client, auth, "AU")
    body = {
        "date": "2026-07-10",
        "amounts": "inclusive",
        "lines": [
            {"account": "6250", "debit": "55.00", "tax_code": "GST"},
            {"account": "1000", "credit": "55.00"},
        ],
    }
    entry = client.post("/api/v1/journal", json=body, headers=auth).json()
    assert [(ln["account"]["code"], ln["debit"], ln["credit"]) for ln in entry["lines"]] == [
        ("6250", "50.00", None),
        ("2100", "5.00", None),
        ("1000", None, "55.00"),
    ]


def test_wine_sale_posts_wet_and_gst(client: TestClient, auth: Headers) -> None:
    setup_pack(client, auth, "AU")
    body = {
        "date": "2026-07-10",
        "lines": [
            {"account": "1100", "debit": "141.90"},
            {"account": "4000", "credit": "100.00", "tax_code": "WET"},
        ],
    }
    entry = client.post("/api/v1/journal", json=body, headers=auth).json()
    assert [(ln["account"]["code"], ln["credit"]) for ln in entry["lines"][1:]] == [
        ("4000", "100.00"),
        ("2150", "29.00"),
        ("2100", "12.90"),
    ]


def test_us_sales_tax_and_purchase_cost(client: TestClient, auth: Headers) -> None:
    setup_pack(client, auth, "US")
    for code, rate in (("STATE", "6.25"), ("COUNTY", "1"), ("CITY", "1")):
        response = client.put(
            f"/api/v1/tax/components/{code}/rates/2026-01-01", json={"rate": rate}, headers=auth
        )
        assert response.status_code == 200, response.text

    sale = {
        "date": "2026-03-02",
        "lines": [
            {"account": "1000", "debit": "108.25"},
            {"account": "4000", "credit": "100.00", "tax_code": "TAX"},
        ],
    }
    entry = client.post("/api/v1/journal", json=sale, headers=auth).json()
    taxes = [(ln["tax"]["component"], ln["credit"]) for ln in entry["lines"] if ln["tax"]]
    assert taxes == [("STATE", "6.25"), ("COUNTY", "1.00"), ("CITY", "1.00")]  # DISTRICT is 0: no line

    # Sales tax paid on a purchase can't be claimed back: it's part of the cost.
    purchase = {
        "date": "2026-03-03",
        "lines": [
            {"account": "6450", "debit": "50.00", "tax_code": "TAX"},
            {"account": "1000", "credit": "54.13"},
        ],
    }
    entry = client.post("/api/v1/journal", json=purchase, headers=auth).json()
    assert [(ln["account"]["code"], ln["debit"], ln["credit"]) for ln in entry["lines"]] == [
        ("6450", "54.13", None),
        ("1000", None, "54.13"),
    ]

    # The rate in use can't be changed; a new rate from a later date can be added.
    changed = client.put("/api/v1/tax/components/STATE/rates/2026-01-01", json={"rate": "7"}, headers=auth)
    assert changed.status_code == 409
    later = client.put("/api/v1/tax/components/STATE/rates/2026-07-01", json={"rate": "6.5"}, headers=auth)
    assert later.status_code == 200 and later.json()["rates"][-1] == {"from": "2026-07-01", "rate": "6.5"}


def test_tax_needs_registration(client: TestClient, auth: Headers) -> None:
    setup_pack(client, auth, "AU", registered=False)
    body = {
        "date": "2026-07-10",
        "lines": [
            {"account": "1000", "debit": "100.00"},
            {"account": "4000", "credit": "100.00", "tax_code": "GST"},
        ],
    }
    response = client.post("/api/v1/journal", json=body, headers=auth)
    assert response.status_code == 422 and response.json()["type"].endswith("not-registered")
    free = {**body, "lines": [body["lines"][0], {**body["lines"][1], "tax_code": "FRE"}]}
    assert client.post("/api/v1/journal", json=free, headers=auth).status_code == 201


def test_reversal_of_taxed_entry(client: TestClient, auth: Headers) -> None:
    setup_pack(client, auth, "AU")
    body = {
        "date": "2026-07-10",
        "lines": [
            {"account": "1000", "debit": "110.00"},
            {"account": "4000", "credit": "100.00", "tax_code": "GST"},
        ],
    }
    entry = client.post("/api/v1/journal", json=body, headers=auth).json()
    reversal = client.post(
        f"/api/v1/journal/{entry['id']}/reverse", json={"date": "2026-07-11"}, headers=auth
    ).json()
    assert reversal["lines"][2]["tax"] == {"component": "GST", "base": "100.00", "net_line_no": 2}
    assert reversal["lines"][2]["debit"] == "10.00"


def test_bad_rates_refused(client: TestClient, auth: Headers) -> None:
    setup_pack(client, auth, "US")
    for rate in ("-1", "101", "abc", "6.123456"):
        response = client.put(
            "/api/v1/tax/components/STATE/rates/2026-01-01", json={"rate": rate}, headers=auth
        )
        assert response.status_code == 422, rate
