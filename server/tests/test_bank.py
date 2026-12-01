"""0.7: importing statements and matching them to the books."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from studioapps.ledger import statements

from .conftest import Headers

CSV = b"""Date,Description,Amount
01/07/2026,BANK FEE,-12.50
03/07/2026,SMITH J INV-0001,110.00
04/07/2026,CAFE ESPRESSO,-4.50
04/07/2026,CAFE ESPRESSO,-4.50
31/07/2026,INTEREST PAID,1.23
"""

OFX = b"""OFXHEADER:100
DATA:OFXSGML
<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS><BANKTRANLIST>
<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20260701120000<TRNAMT>-12.50<FITID>A1<NAME>BANK FEE
<STMTTRN><TRNTYPE>CREDIT<DTPOSTED>20260703<TRNAMT>110.00<FITID>A2<NAME>SMITH J<MEMO>INV-0001
</BANKTRANLIST></STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>
"""

QIF = b"""!Type:Bank
D07/01/2026
T-12.50
PBANK FEE
^
D07/03/2026
T110.00
PSMITH J
^
"""


def test_reading_formats() -> None:
    fmt, lines = statements.read("july.csv", CSV)
    assert fmt == "csv" and len(lines) == 5
    assert (lines[0].date, lines[0].amount, lines[0].description) == ("2026-07-01", -1250, "BANK FEE")
    fmt, lines = statements.read("july.ofx", OFX)
    assert fmt == "ofx" and [(ln.date, ln.amount, ln.bank_id) for ln in lines] == [
        ("2026-07-01", -1250, "A1"),
        ("2026-07-03", 11000, "A2"),
    ]
    assert lines[1].description == "SMITH J INV-0001"
    fmt, lines = statements.read("july.qif", QIF, date_format="%m/%d/%Y")
    assert fmt == "qif" and [(ln.date, ln.amount) for ln in lines] == [
        ("2026-07-01", -1250),
        ("2026-07-03", 11000),
    ]

    split = b"Posted,Details,Withdrawal,Deposit\n2026-07-01,Rent,1200.00,\n2026-07-02,Sale,,55.00\n"
    _, lines = statements.read("x.csv", split)
    assert [ln.amount for ln in lines] == [-120000, 5500]
    with pytest.raises(statements.StatementError):
        statements.read("x.csv", b"Foo,Bar\n1,2\n")


def setup(client: TestClient, auth: Headers) -> dict[str, Any]:
    client.post(
        "/api/v1/setup",
        json={"name": "Harbour Plumbing", "country": "AU", "tax_registered": True},
        headers=auth,
    )
    smith = client.post("/api/v1/contacts", json={"name": "Mrs Smith"}, headers=auth).json()
    fee = client.post(
        "/api/v1/transactions",
        json={
            "direction": "out",
            "date": "2026-07-01",
            "bank_account": "1000",
            "lines": [{"account": "6050", "amount": "12.50"}],
        },
        headers=auth,
    ).json()
    draft = client.post(
        "/api/v1/invoices",
        json={
            "contact_id": smith["id"],
            "date": "2026-06-20",
            "lines": [{"unit_price": "100", "account": "4100"}],
        },
        headers=auth,
    ).json()
    invoice = client.post(f"/api/v1/invoices/{draft['id']}/approve", headers=auth).json()
    return {"fee": fee, "invoice": invoice}


def upload(client: TestClient, auth: Headers, content: bytes, name: str = "july.csv", **form: str) -> Any:
    response = client.post(
        "/api/v1/bank-accounts/1000/import",
        files={"file": (name, content, "text/csv")},
        data=form,
        headers=auth,
    )
    assert response.status_code == 201, response.text
    return response.json()


def unmatched(client: TestClient, auth: Headers) -> list[dict[str, Any]]:
    data: list[dict[str, Any]] = client.get("/api/v1/bank-lines?bank_account=1000", headers=auth).json()[
        "data"
    ]
    return data


def test_import_match_and_reconcile(client: TestClient, auth: Headers) -> None:
    records = setup(client, auth)
    first = upload(client, auth, CSV)
    assert (first["format"], first["added"], first["skipped"]) == ("csv", 5, 0)
    again = upload(client, auth, CSV)
    assert (again["added"], again["skipped"]) == (0, 5)  # importing twice is safe

    lines = unmatched(client, auth)
    fee, payment, coffee1, coffee2, _interest = lines
    assert fee["suggestions"][0] == {
        "action": "match",
        "type": "transaction",
        "id": records["fee"]["id"],
        "date": "2026-07-01",
        "label": "Money out",
    }
    assert payment["suggestions"][0]["action"] == "pay"
    assert payment["suggestions"][0]["document_id"] == records["invoice"]["id"]
    assert coffee1["id"] != coffee2["id"]

    matched = client.post(
        f"/api/v1/bank-lines/{fee['id']}/match",
        json={"type": "transaction", "id": records["fee"]["id"]},
        headers=auth,
    )
    assert matched.status_code == 200 and matched.json()["status"] == "matched"
    # The same transaction can't be matched twice.
    twice = client.post(
        f"/api/v1/bank-lines/{coffee1['id']}/match",
        json={"type": "transaction", "id": records["fee"]["id"]},
        headers=auth,
    )
    assert twice.status_code == 422

    paid = client.post(
        f"/api/v1/bank-lines/{payment['id']}/pay",
        json={"document_id": records["invoice"]["id"]},
        headers=auth,
    )
    assert paid.status_code == 201, paid.text
    assert client.get(f"/api/v1/invoices/{records['invoice']['id']}", headers=auth).json()["status"] == "paid"

    for line in (coffee1, coffee2):
        created = client.post(
            f"/api/v1/bank-lines/{line['id']}/create", json={"account": "6250"}, headers=auth
        )
        assert created.status_code == 201, created.text

    rule = client.post(
        "/api/v1/bank-rules",
        json={"contains": "interest", "direction": "in", "account": "4200"},
        headers=auth,
    )
    assert rule.status_code == 201
    assert unmatched(client, auth)[0]["suggestions"][-1]["action"] == "create"
    applied = client.post("/api/v1/bank-accounts/1000/apply-rules", headers=auth).json()
    assert applied == {"created": 1}
    assert unmatched(client, auth) == []

    account = client.get("/api/v1/bank-accounts", headers=auth).json()["data"][0]
    assert account["unmatched"] == 0 and account["matched"] == 5
    # Every line matched: the books' bank balance equals the statement.
    assert account["balance"] == account["statement_total"] == "89.73"

    tb = client.get("/api/v1/reports/trial-balance?as_at=2026-07-31", headers=auth).json()
    rows = {r["account"]["code"]: (r["debit"], r["credit"]) for r in tb["accounts"]}
    assert rows["6250"] == ("8.18", None) and rows["2100"] == (
        None,
        "9.18",
    )  # 10 GST on the sale - 0.82 on coffee
    assert rows["4200"] == (None, "1.23")  # interest is input-taxed: no GST


def test_unmatch_and_ignore(client: TestClient, auth: Headers) -> None:
    setup(client, auth)
    upload(client, auth, CSV)
    line = unmatched(client, auth)[2]
    assert client.post(f"/api/v1/bank-lines/{line['id']}/ignore", headers=auth).json()["status"] == "ignored"
    assert (
        client.post(
            f"/api/v1/bank-lines/{line['id']}/create", json={"account": "6250"}, headers=auth
        ).status_code
        == 409
    )
    assert (
        client.post(f"/api/v1/bank-lines/{line['id']}/unmatch", headers=auth).json()["status"] == "unmatched"
    )


def test_csv_with_named_columns(client: TestClient, auth: Headers) -> None:
    setup(client, auth)
    odd = b"When,What,Out,In\n2026-07-01,Fee,12.50,\n2026-07-02,Sale,,20.00\n"
    result = upload(
        client,
        auth,
        odd,
        date_column="When",
        description_column="What",
        debit_column="Out",
        credit_column="In",
    )
    assert result["added"] == 2
    bad = client.post(
        "/api/v1/bank-accounts/1000/import",
        files={"file": ("x.csv", b"A,B\n1,2\n", "text/csv")},
        headers=auth,
    )
    assert bad.status_code == 422 and bad.json()["type"].endswith("bad-statement")
    not_bank = client.post(
        "/api/v1/bank-accounts/4000/import", files={"file": ("x.csv", CSV, "text/csv")}, headers=auth
    )
    assert not_bank.status_code == 422
