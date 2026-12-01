"""0.3: a business and a club set up and keep everyday records through the API alone."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from studioapps.ledger.config import Settings

from .conftest import OWNER, Headers, first_book


def setup(client: TestClient, auth: Headers, **answers: Any) -> dict[str, Any]:
    body = {"name": "Harbour Plumbing", "country": "AU", "tax_registered": True, **answers}
    response = client.post("/api/v1/setup", json=body, headers=auth)
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


def tb(
    client: TestClient, auth: Headers, as_at: str = "2026-12-31"
) -> dict[str, tuple[str | None, str | None]]:
    report = client.get(f"/api/v1/reports/trial-balance?as_at={as_at}", headers=auth).json()
    assert report["balanced"]
    return {row["account"]["code"]: (row["debit"], row["credit"]) for row in report["accounts"]}


def test_setup_status_and_answers(client: TestClient, auth: Headers) -> None:
    before = client.get("/api/v1/setup", headers=auth).json()
    assert not before["complete"]
    result = setup(client, auth, tax_period="monthly")
    org = result["organisation"]
    assert org["name"] == "Harbour Plumbing" and org["tax"] == {
        "registered": True,
        "basis": "cash",
        "period": "monthly",
    }
    assert result["setup"]["complete"]
    banks = [a["code"] for a in client.get("/api/v1/accounts", headers=auth).json()["data"] if a["bank"]]
    assert banks == ["1000", "1050"]
    wrong = client.post(
        "/api/v1/setup", json={"name": "X", "country": "AU", "tax_period": "two-monthly"}, headers=auth
    )
    assert wrong.status_code == 422


def test_club_gets_club_accounts(client: TestClient, auth: Headers) -> None:
    setup(client, auth, name="Harbour Tennis Club", entity_type="club", country="NZ", tax_registered=False)
    accounts = {a["code"]: a["name"] for a in client.get("/api/v1/accounts", headers=auth).json()["data"]}
    assert accounts["4400"] == "Membership fees" and accounts["4500"] == "Donations"
    assert accounts["3000"] == "Accumulated funds"


def test_business_records_money_in_and_out(client: TestClient, auth: Headers) -> None:
    setup(client, auth)
    customer = client.post(
        "/api/v1/contacts", json={"name": "Mrs Smith", "email": "Smith@Example.com"}, headers=auth
    ).json()
    assert customer["email"] == "smith@example.com"

    # A cash sale, GST-inclusive, using the account's default tax code (4100 -> GST).
    sale = client.post(
        "/api/v1/transactions",
        json={
            "direction": "in",
            "date": "2026-07-03",
            "bank_account": "1000",
            "contact_id": customer["id"],
            "description": "Tap repair",
            "lines": [{"account": "4100", "amount": "165.00"}],
        },
        headers=auth,
    )
    assert sale.status_code == 201, sale.text
    assert sale.json()["total"] == "165.00" and sale.json()["lines"][0]["tax_code"] == "GST"
    entry = client.get(f"/api/v1/journal/{sale.json()['entry_id']}", headers=auth).json()
    gst_line = next(line for line in entry["lines"] if line["tax"])
    taxed = entry["lines"][gst_line["tax"]["net_line_no"] - 1]
    assert taxed["account"]["code"] == "4100" and taxed["tax_code"] == "GST"

    # Bank fees: input-taxed by default, so no GST.
    fees = client.post(
        "/api/v1/transactions",
        json={
            "direction": "out",
            "date": "2026-07-31",
            "bank_account": "1000",
            "lines": [{"account": "6050", "amount": "12.50"}],
        },
        headers=auth,
    ).json()
    assert fees["lines"][0]["tax_code"] == "INP"

    assert tb(client, auth) == {
        "1000": ("152.50", None),
        "2100": (None, "15.00"),
        "4100": (None, "150.00"),
        "6050": ("12.50", None),
    }


def test_items_fill_in_lines(client: TestClient, auth: Headers) -> None:
    setup(client, auth)
    item = client.post(
        "/api/v1/items",
        json={
            "code": "CALLOUT",
            "name": "Call-out fee",
            "sale_price": "90",
            "sale_account": "4100",
            "sale_tax_code": "GST",
        },
        headers=auth,
    )
    assert item.status_code == 201, item.text
    assert item.json()["sale"]["price"] == "90.00" and item.json()["sale"]["account"]["code"] == "4100"
    sale = client.post(
        "/api/v1/transactions",
        json={
            "direction": "in",
            "date": "2026-07-04",
            "bank_account": "1000",
            "lines": [{"item": "CALLOUT", "amount": "99.00"}],
        },
        headers=auth,
    ).json()
    assert sale["lines"][0]["description"] == "Call-out fee" and sale["lines"][0]["account"]["code"] == "4100"
    dup = client.post("/api/v1/items", json={"code": "callout", "name": "Again"}, headers=auth)
    assert dup.status_code == 409  # codes are case-insensitive
    bad_tax = client.post(
        "/api/v1/items", json={"code": "X", "name": "X", "sale_tax_code": "NOPE"}, headers=auth
    )
    assert bad_tax.status_code == 422


def test_club_without_gst(client: TestClient, auth: Headers) -> None:
    setup(client, auth, name="Harbour Tennis Club", entity_type="club", tax_registered=False)
    # Membership fees default to GST, but a club that isn't registered charges none.
    fees = client.post(
        "/api/v1/transactions",
        json={
            "direction": "in",
            "date": "2026-08-01",
            "bank_account": "1000",
            "description": "Memberships",
            "lines": [{"account": "4400", "amount": "600.00"}, {"account": "4500", "amount": "50.00"}],
        },
        headers=auth,
    ).json()
    assert [line["tax_code"] for line in fees["lines"]] == [None, "NT"]
    balls = client.post(
        "/api/v1/transactions",
        json={
            "direction": "out",
            "date": "2026-08-02",
            "bank_account": "1050",
            "lines": [{"account": "6250", "amount": "45.00"}],
        },
        headers=auth,
    ).json()
    assert balls["total"] == "45.00"
    assert tb(client, auth) == {
        "1000": ("650.00", None),
        "1050": (None, "45.00"),
        "4400": (None, "600.00"),
        "4500": (None, "50.00"),
        "6250": ("45.00", None),
    }


def test_void_transaction(client: TestClient, auth: Headers) -> None:
    setup(client, auth)
    txn = client.post(
        "/api/v1/transactions",
        json={
            "direction": "in",
            "date": "2026-07-03",
            "bank_account": "1000",
            "lines": [{"account": "4100", "amount": "110.00"}],
        },
        headers=auth,
    ).json()
    voided = client.post(f"/api/v1/transactions/{txn['id']}/void", json={}, headers=auth).json()
    assert voided["voided"] and voided["void_entry_id"]
    assert client.post(f"/api/v1/transactions/{txn['id']}/void", json={}, headers=auth).status_code == 409
    assert tb(client, auth) == {}


def test_transaction_rules(client: TestClient, auth: Headers) -> None:
    setup(client, auth)
    not_bank = client.post(
        "/api/v1/transactions",
        json={
            "direction": "in",
            "date": "2026-07-03",
            "bank_account": "4000",
            "lines": [{"account": "4100", "amount": "1"}],
        },
        headers=auth,
    )
    assert not_bank.status_code == 422 and not_bank.json()["type"].endswith("not-a-bank-account")
    no_account = client.post(
        "/api/v1/transactions",
        json={"direction": "in", "date": "2026-07-03", "bank_account": "1000", "lines": [{"amount": "1"}]},
        headers=auth,
    )
    assert no_account.status_code == 422
    bank_on_income = client.patch(
        f"/api/v1/accounts/{client.get('/api/v1/accounts/4000/lines', headers=auth).json()['account']['id']}",
        json={"bank": True},
        headers=auth,
    )
    assert bank_on_income.status_code == 422


def test_exclusive_amounts_add_tax(client: TestClient, auth: Headers) -> None:
    setup(client, auth)
    txn = client.post(
        "/api/v1/transactions",
        json={
            "direction": "out",
            "date": "2026-07-03",
            "bank_account": "1000",
            "amounts": "exclusive",
            "lines": [{"account": "6250", "amount": "100.00"}],
        },
        headers=auth,
    ).json()
    assert txn["total"] == "110.00"


def test_attachments(client: TestClient, auth: Headers, settings: Settings) -> None:
    setup(client, auth)
    txn = client.post(
        "/api/v1/transactions",
        json={
            "direction": "out",
            "date": "2026-07-03",
            "bank_account": "1000",
            "lines": [{"account": "6250", "amount": "9.90"}],
        },
        headers=auth,
    ).json()
    upload = client.post(
        "/api/v1/attachments",
        data={"object_type": "transaction", "object_id": txn["id"]},
        files={"file": ("receipt.pdf", b"%PDF-1.4 receipt", "application/pdf")},
        headers=auth,
    )
    assert upload.status_code == 201, upload.text
    attachment = upload.json()
    assert attachment["size"] == 16 and len(attachment["sha256"]) == 64
    listed = client.get(
        f"/api/v1/attachments?object_type=transaction&object_id={txn['id']}", headers=auth
    ).json()
    assert [a["id"] for a in listed["data"]] == [attachment["id"]]
    download = client.get(f"/api/v1/attachments/{attachment['id']}/file", headers=auth)
    assert download.content == b"%PDF-1.4 receipt" and download.headers["content-type"] == "application/pdf"

    wrong_type = client.post(
        "/api/v1/attachments",
        data={"object_type": "transaction", "object_id": txn["id"]},
        files={"file": ("x.exe", b"MZ", "application/octet-stream")},
        headers=auth,
    )
    assert wrong_type.status_code == 415
    missing = client.post(
        "/api/v1/attachments",
        data={"object_type": "transaction", "object_id": "txn_nope"},
        files={"file": ("r.pdf", b"%PDF", "application/pdf")},
        headers=auth,
    )
    assert missing.status_code == 404

    assert client.delete(f"/api/v1/attachments/{attachment['id']}", headers=auth).status_code == 204
    assert not (first_book(settings).attachments_dir / attachment["id"]).exists()


def test_contacts(client: TestClient, auth: Headers) -> None:
    supplier = client.post(
        "/api/v1/contacts",
        json={"name": "Joe's Electrical", "kind": "supplier", "is_1099": True, "tax_id": "12-3456789"},
        headers=auth,
    ).json()
    client.post("/api/v1/contacts", json={"name": "Ann Customer"}, headers=auth)
    suppliers = client.get("/api/v1/contacts?kind=supplier", headers=auth).json()["data"]
    assert [c["name"] for c in suppliers] == ["Joe's Electrical"] and suppliers[0]["is_1099"]
    found = client.get("/api/v1/contacts?q=ann", headers=auth).json()["data"]
    assert [c["name"] for c in found] == ["Ann Customer"]
    archived = client.patch(
        f"/api/v1/contacts/{supplier['id']}", json={"archived": True}, headers=auth
    ).json()
    assert archived["archived"]
    assert len(client.get("/api/v1/contacts", headers=auth).json()["data"]) == 1
    assert (
        client.post("/api/v1/contacts", json={"name": "X", "email": "not-an-email"}, headers=auth).status_code
        == 422
    )


def test_users_and_keys(client: TestClient) -> None:
    owner = {"X-CSRF-Token": client.post("/api/v1/auth/setup", json=OWNER).json()["csrf_token"]}
    added = client.post(
        "/api/v1/users",
        json={"email": "Book@Example.com", "name": "Bea", "role": "bookkeeper"},
        headers=owner,
    )
    assert added.status_code == 201 and len(added.json()["temporary_password"]) >= 12
    bea = added.json()["user"]
    me = client.get("/api/v1/auth/me").json()["user"]
    last_owner = client.patch(f"/api/v1/users/{me['id']}", json={"role": "bookkeeper"}, headers=owner)
    assert last_owner.status_code == 409
    assert (
        client.post(
            "/api/v1/users", json={"email": "book@example.com", "name": "B"}, headers=owner
        ).status_code
        == 409
    )

    key = client.post(
        "/api/v1/api-keys", json={"name": "bank script", "scopes": ["read"]}, headers=owner
    ).json()
    assert key["key"].startswith("ls_") and key["scopes"] == ["read"]
    assert client.get("/api/v1/me", headers={"Authorization": f"Bearer {key['key']}"}).status_code == 200
    assert client.delete(f"/api/v1/api-keys/{key['id']}", headers=owner).status_code == 204

    # A bookkeeper can enter records but can't manage logins.
    client.post("/api/v1/auth/logout", headers=owner)
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "book@example.com", "password": added.json()["temporary_password"]},
    )
    csrf = {"X-CSRF-Token": login.json()["csrf_token"]}
    assert client.post("/api/v1/contacts", json={"name": "Someone"}, headers=csrf).status_code == 201
    assert (
        client.post("/api/v1/users", json={"email": "x@example.com", "name": "X"}, headers=csrf).status_code
        == 403
    )
    assert client.delete(f"/api/v1/users/{bea['id']}", headers=csrf).status_code == 403
