from __future__ import annotations

from collections.abc import Callable

from fastapi.testclient import TestClient

from studioapps.ledger.accounts import create_user
from studioapps.ledger.config import Settings
from studioapps.ledger.db import connect, transaction
from studioapps.ledger.entities import entity_ids

from .conftest import OWNER, Headers, entry

SALE = entry("2026-07-01", ("1000", "110.00", None), ("4000", None, "110.00"))


def set_up(client: TestClient) -> Headers:
    response = client.post("/api/v1/auth/setup", json=OWNER)
    assert response.status_code == 200, response.text
    return {"X-CSRF-Token": response.json()["csrf_token"]}


def test_health_and_docs(client: TestClient) -> None:
    assert client.get("/api/v1/health").json()["status"] == "ok"
    assert client.get("/api/v1/openapi.json").status_code == 200
    assert "Ledger" in client.get("/").text


def test_api_needs_a_key(client: TestClient) -> None:
    response = client.get("/api/v1/accounts")
    assert response.status_code == 401
    assert response.headers["content-type"] == "application/problem+json"


def test_read_only_key_cannot_write(client: TestClient, make_key: Callable[[str], Headers]) -> None:
    read_only = make_key("read")
    assert client.get("/api/v1/accounts", headers=read_only).status_code == 200
    response = client.post(
        "/api/v1/accounts", json={"code": "1", "name": "Bank", "type": "asset"}, headers=read_only
    )
    assert response.status_code == 403


def test_first_run_setup_and_login(client: TestClient) -> None:
    status = client.get("/api/v1/auth/status").json()
    assert status["setup_required"] is True and status["user"] is None and status["signup"] == "closed"
    csrf = set_up(client)
    me = client.get("/api/v1/auth/me").json()["user"]
    assert me["email"] == "owner@example.com" and me["role"] == "owner"
    assert client.post("/api/v1/auth/setup", json={**OWNER, "email": "x@example.com"}).status_code == 409
    blocked = client.post("/api/v1/accounts", json={"code": "1000", "name": "Bank", "type": "asset"})
    assert blocked.status_code == 403 and blocked.json()["type"].endswith("csrf")
    made = client.post(
        "/api/v1/accounts", json={"code": "1000", "name": "Bank", "type": "asset"}, headers=csrf
    )
    assert made.status_code == 201
    client.post("/api/v1/auth/logout", headers=csrf)
    assert client.get("/api/v1/accounts").status_code == 401


def test_accountant_login_is_read_only(client: TestClient, settings: Settings) -> None:
    set_up(client)
    conn = connect(settings.database_path)
    with transaction(conn):
        create_user(
            conn,
            email="acct@example.com",
            name="Accountant",
            password="ledgers all day",
            role="accountant",
            entity_id=entity_ids(conn)[0],
        )
    conn.close()
    client.post(
        "/api/v1/auth/logout", headers={"X-CSRF-Token": client.get("/api/v1/auth/me").json()["csrf_token"]}
    )
    login = client.post(
        "/api/v1/auth/login", json={"email": "acct@example.com", "password": "ledgers all day"}
    )
    csrf = {"X-CSRF-Token": login.json()["csrf_token"]}
    assert client.get("/api/v1/accounts").status_code == 200
    denied = client.post(
        "/api/v1/accounts", json={"code": "1000", "name": "Bank", "type": "asset"}, headers=csrf
    )
    assert denied.status_code == 403
    assert (
        client.put(
            "/api/v1/organisation/lock", json={"locked_through": "2026-06-30"}, headers=csrf
        ).status_code
        == 403
    )


def test_account_rules(client: TestClient, auth: Headers, chart: dict[str, str]) -> None:
    dup = client.post(
        "/api/v1/accounts", json={"code": "1000", "name": "Other", "type": "asset"}, headers=auth
    )
    assert dup.status_code == 409
    bad_code = client.post(
        "/api/v1/accounts", json={"code": "has space", "name": "X", "type": "asset"}, headers=auth
    )
    assert bad_code.status_code == 422

    # Unused accounts can change type and be deleted.
    office = chart["6000"]
    assert (
        client.patch(f"/api/v1/accounts/{office}", json={"type": "asset"}, headers=auth).json()["type"]
        == "asset"
    )
    assert client.delete(f"/api/v1/accounts/{office}", headers=auth).status_code == 204
    assert client.get(f"/api/v1/accounts/{office}", headers=auth).status_code == 404

    # Used accounts keep their type and can only be archived.
    client.post("/api/v1/journal", json=SALE, headers=auth)
    bank = chart["1000"]
    assert client.patch(f"/api/v1/accounts/{bank}", json={"type": "expense"}, headers=auth).status_code == 409
    assert client.delete(f"/api/v1/accounts/{bank}", headers=auth).status_code == 409
    renamed = client.patch(f"/api/v1/accounts/{bank}", json={"name": "Cheque account"}, headers=auth).json()
    assert renamed["name"] == "Cheque account"

    sales = chart["4000"]
    assert client.patch(f"/api/v1/accounts/{sales}", json={"archived": True}, headers=auth).json()["archived"]
    listed = [a["code"] for a in client.get("/api/v1/accounts", headers=auth).json()["data"]]
    assert "4000" not in listed
    everything = client.get("/api/v1/accounts?include_archived=true", headers=auth).json()["data"]
    assert "4000" in [a["code"] for a in everything]
    refused = client.post("/api/v1/journal", json=SALE, headers=auth)
    assert refused.status_code == 422 and refused.json()["type"].endswith("archived-account")


def test_reversal_works_on_archived_accounts(
    client: TestClient, auth: Headers, chart: dict[str, str]
) -> None:
    posted = client.post("/api/v1/journal", json=SALE, headers=auth).json()
    client.patch(f"/api/v1/accounts/{chart['4000']}", json={"archived": True}, headers=auth)
    reversal = client.post(
        f"/api/v1/journal/{posted['id']}/reverse", json={"date": "2026-07-05"}, headers=auth
    )
    assert reversal.status_code == 201, reversal.text


def test_lock_date(client: TestClient, chart: dict[str, str], auth: Headers) -> None:
    csrf = set_up(client)
    posted = client.post("/api/v1/journal", json=SALE, headers=csrf).json()

    cookies = dict(client.cookies)
    client.cookies.clear()  # an API key alone can't lock the books: it needs the owner's login
    assert (
        client.put(
            "/api/v1/organisation/lock", json={"locked_through": "2026-06-30"}, headers=auth
        ).status_code
        == 401
    )
    client.cookies.update(cookies)
    locked = client.put("/api/v1/organisation/lock", json={"locked_through": "2026-07-31"}, headers=csrf)
    assert locked.status_code == 200 and locked.json()["locked_through"] == "2026-07-31"

    for date in ("2026-07-31", "2026-07-15"):
        refused = client.post("/api/v1/journal", json={**SALE, "date": date}, headers=csrf)
        assert refused.status_code == 409 and refused.json()["type"].endswith("period-locked")
        assert refused.json()["locked_through"] == "2026-07-31"
    assert (
        client.post("/api/v1/journal", json={**SALE, "date": "2026-08-01"}, headers=csrf).status_code == 201
    )

    # A locked entry is corrected by a reversal dated after the lock.
    in_lock = client.post(
        f"/api/v1/journal/{posted['id']}/reverse", json={"date": "2026-07-20"}, headers=csrf
    )
    assert in_lock.status_code == 409
    after = client.post(f"/api/v1/journal/{posted['id']}/reverse", json={"date": "2026-08-02"}, headers=csrf)
    assert after.status_code == 201

    unlocked = client.put("/api/v1/organisation/lock", json={"locked_through": None}, headers=csrf)
    assert unlocked.json()["locked_through"] is None
    assert client.post("/api/v1/journal", json=SALE, headers=csrf).status_code == 201


def test_organisation(client: TestClient, auth: Headers) -> None:
    org = client.get("/api/v1/organisation", headers=auth).json()
    assert org["country"] == "AU" and org["year_end"] == {"month": 6, "day": 30}
    changed = client.patch(
        "/api/v1/organisation",
        json={
            "name": "Harbour Tennis Club",
            "entity_type": "club",
            "country": "NZ",
            "currency": "NZD",
            "year_end": {"month": 3, "day": 31},
        },
        headers=auth,
    ).json()
    assert changed["name"] == "Harbour Tennis Club" and changed["year_end"] == {"month": 3, "day": 31}
    bad = client.patch("/api/v1/organisation", json={"year_end": {"month": 2, "day": 30}}, headers=auth)
    assert bad.status_code == 422
    unknown = client.patch("/api/v1/organisation", json={"colour": "blue"}, headers=auth)
    assert unknown.status_code == 422


def test_audit_log_records_changes(client: TestClient, auth: Headers, chart: dict[str, str]) -> None:
    posted = client.post("/api/v1/journal", json=SALE, headers=auth).json()
    client.patch(f"/api/v1/accounts/{chart['1000']}", json={"name": "Cheque account"}, headers=auth)
    log = client.get("/api/v1/audit-log", headers=auth).json()["data"]
    actions = [item["action"] for item in log]
    assert actions.count("account.create") == 8 and "journal.post" in actions and "account.update" in actions
    rename = client.get(f"/api/v1/audit-log?object_id={chart['1000']}", headers=auth).json()["data"]
    update = next(item for item in rename if item["action"] == "account.update")
    assert update["before"]["name"] == "Bank" and update["after"]["name"] == "Cheque account"
    post = next(item for item in log if item["action"] == "journal.post")
    assert post["object"]["id"] == posted["id"] and post["after"]["total"] == "110.00"
