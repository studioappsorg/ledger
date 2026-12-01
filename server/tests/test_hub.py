"""Behind StudioHub: its accounts and people are Ledger's, sign-in comes from the
gateway, each account's books are in the hub's account folder, each request sees only its
own account, and the hub's calls are signed."""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi.testclient import TestClient

from studioapps.ledger import hub
from studioapps.ledger.accounts import hash_password
from studioapps.ledger.app import create_app
from studioapps.ledger.auth import create_key, parse_scopes
from studioapps.ledger.config import HUB_ACCOUNT_NAMES, Settings
from studioapps.ledger.db import connect, transaction

KEY = Ed25519PrivateKey.generate()
KID = "kid_test"
CSRF = "hub-csrf-token"
ACME = "acc_01JACMEBAKERY0000000000000"
OTHER = "acc_01JOTHERSHOP00000000000000"
IDS = {"acme-bakery": ACME, "other-shop": OTHER}
HUB_USERS: dict[str, Any] = {"users": []}
BASE = "/ledger/api/v1"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def token(aud: str = "ledger", exp_in: int = 120, key: Ed25519PrivateKey = KEY) -> str:
    """A token the way StudioHub signs its calls (studiohub/jws.py)."""
    issued = int(time.time())
    parts = [
        _b64(json.dumps(p, separators=(",", ":")).encode())
        for p in (
            {"alg": "EdDSA", "typ": "JWT", "kid": KID},
            {"aud": aud, "iat": issued, "exp": issued + exp_in},
        )
    ]
    signing_input = ".".join(parts)
    return f"{signing_input}.{_b64(key.sign(signing_input.encode()))}"


def signed() -> dict[str, str]:
    return {"Authorization": f"Bearer {token()}"}


def person(
    account: str = "acme-bakery",
    user: str = "usr_ada",
    role: str = "owner",
    email: str = "Ada@Example.com",
    write: bool = True,
) -> dict[str, str]:
    """The headers the gateway adds for a signed-in person (and, for changes, the security
    token the page sends back, which the gateway has already checked)."""
    headers = {
        "X-Studio-Account": account,
        "X-Studio-Account-Id": IDS[account],
        "X-Studio-User": user,
        "X-Studio-Email": email,
        "X-Studio-Name": "Ada%20Lovelace",
        "X-Studio-Role": role,
        "X-Studio-Csrf": CSRF,
    }
    if write:
        headers["X-CSRF-Token"] = CSRF
    return headers


@pytest.fixture(autouse=True)
def _forget_names() -> Iterator[None]:
    yield
    HUB_ACCOUNT_NAMES.clear()
    hub._ready.clear()


@pytest.fixture
def behind(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    web = tmp_path / "web"
    web.mkdir()
    (web / "index.html").write_text(
        '<!doctype html><html><head><link rel="stylesheet" href="/styles.css">'
        '<script type="module" src="/app.js"></script></head><body></body></html>'
    )
    jwks = {"keys": [{"kty": "OKP", "crv": "Ed25519", "kid": KID,
                      "x": _b64(KEY.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw))}]}  # fmt: skip

    def fake_hub(url: str, credential: str = "") -> dict[str, Any]:
        if url == "http://hub:8090/.well-known/jwks.json":
            return jwks
        assert credential == "shc_secret"
        assert url == "http://hub:8090/_hub/api/apps/ledger/accounts/acme-bakery/users"
        return HUB_USERS

    monkeypatch.setattr(hub, "_get_json", fake_hub)
    root = tmp_path / "data"
    return Settings(
        data_dir=root / "_apps" / "ledger",
        hub_root=root,
        web_dir=web,
        base_url="https://studio.acme.test/ledger",
        scheduler=False,
        hub=True,
        base_path="/ledger",
        hub_url="http://hub:8090",
        app_credential="shc_secret",
        gateway_ips=("testclient",),
    )


@pytest.fixture
def client(behind: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(behind)) as test_client:
        yield test_client


def main_row(settings: Settings, sql: str, *args: Any) -> Any:
    conn = connect(settings.database_path)
    try:
        return conn.execute(sql, args).fetchone()
    finally:
        conn.close()


def new_books(client: TestClient, name: str, **who: Any) -> str:
    response = client.post(f"{BASE}/entities", json={"name": name}, headers=person(**who))
    assert response.status_code == 201, response.text
    entity_id: str = response.json()["entity_id"]
    return entity_id


def test_only_the_gateway_gets_in(behind: Settings) -> None:
    with TestClient(create_app(behind), client=("172.31.250.9", 4000)) as other:
        response = other.get(f"{BASE}/auth/status", headers=person())
        assert response.status_code == 403
        assert response.json()["title"] == "Open Ledger from StudioHub"
        # The hub's own calls come over the internal network, with its signature instead.
        assert other.get("/_studio/health").json() == {"status": "ok", "version": hub.__version__}
        assert other.get("/_studio/manifest").json()["slug"] == "ledger"


def test_the_manifest_offers_ledgers_roles(client: TestClient) -> None:
    manifest = client.get("/_studio/manifest").json()
    assert [r["id"] for r in manifest["roles"]] == ["owner", "bookkeeper", "accountant"]
    assert manifest["default_role"] == "bookkeeper"
    assert manifest["api_paths"] == ["/api/v1/"]
    assert manifest["public_paths"] == []


def test_the_hubs_owner_starts_books_in_the_hubs_folder(client: TestClient, behind: Settings) -> None:
    status = client.get(f"{BASE}/auth/status", headers=person(write=False)).json()
    assert status["hub"] is True and status["setup_required"] is False
    me = status["user"]
    assert me["user"]["email"] == "ada@example.com" and me["user"]["name"] == "Ada Lovelace"
    assert me["csrf_token"] == CSRF
    assert me["can_create_entities"] is True and me["entities"] == [] and me["is_admin"] is False
    assert [a["id"] for a in me["accounts"]] == [ACME]

    entity_id = new_books(client, "Acme Bakery")
    folder = behind.hub_root / "acme-bakery" / "ledger" / "books" / entity_id  # type: ignore[operator]
    assert (folder / "ledgerstudio.db").is_file()
    assert (behind.data_dir / "ledgerstudio.db").is_file()  # the main database is the app's own
    me = client.get(f"{BASE}/auth/me", headers=person(write=False)).json()
    assert me["entity_id"] == entity_id
    assert [(e["id"], e["role"]) for e in me["entities"]] == [(entity_id, "owner")]
    assert main_row(behind, "SELECT hub_username FROM accounts WHERE id = ?", ACME)[0] == "acme-bakery"

    # Works with the books like on its own: the setup questions, then the books themselves.
    setup = client.post(f"{BASE}/setup", json={"name": "Acme Bakery", "country": "AU"}, headers=person())
    assert setup.status_code in (200, 201), setup.text
    org = client.get(f"{BASE}/organisation", headers=person(write=False)).json()
    assert org["name"] == "Acme Bakery" and org["country"] == "AU"


def test_the_hub_says_what_role_on_every_set_of_books(client: TestClient, behind: Settings) -> None:
    first = new_books(client, "First")
    second = new_books(client, "Second")
    bea = person(user="usr_bea", role="bookkeeper", email="bea@example.com", write=False)
    me = client.get(f"{BASE}/auth/me", headers=bea).json()
    assert {(e["id"], e["role"]) for e in me["entities"]} == {(first, "bookkeeper"), (second, "bookkeeper")}
    assert me["can_create_entities"] is False
    assert (
        client.post(
            f"{BASE}/entities", json={"name": "Mine"}, headers={**bea, "X-CSRF-Token": CSRF}
        ).status_code
        == 403
    )

    # An accountant can read the books and change nothing.
    cal = person(user="usr_cal", role="accountant", email="cal@example.com")
    assert client.get(f"{BASE}/contacts", headers=cal).status_code == 200
    assert client.post(f"{BASE}/contacts", json={"name": "Flour Co"}, headers=cal).status_code == 403
    assert (
        client.post(
            f"{BASE}/contacts", json={"name": "Flour Co"}, headers=bea | {"X-CSRF-Token": CSRF}
        ).status_code
        == 201
    )

    # The hub decides: an owner it makes a bookkeeper is one on all the books, even ones they started.
    me = client.get(f"{BASE}/auth/me", headers=person(role="bookkeeper", write=False)).json()
    assert {e["role"] for e in me["entities"]} == {"bookkeeper"}
    assert me["can_create_entities"] is False
    assert main_row(behind, "SELECT role FROM account_members WHERE account_id = ? AND user_id ="
                    " (SELECT id FROM users WHERE hub_user_id = 'usr_ada')", ACME)[0] == "member"  # fmt: skip


def test_each_request_sees_only_its_own_account(client: TestClient) -> None:
    acme = new_books(client, "Acme")
    other = new_books(client, "Other", account="other-shop")
    me = client.get(f"{BASE}/auth/me", headers=person(write=False)).json()
    assert [e["id"] for e in me["entities"]] == [acme]
    assert [a["id"] for a in me["accounts"]] == [ACME]
    listed = client.get(f"{BASE}/entities", headers=person(write=False)).json()
    assert [e["id"] for e in listed["data"]] == [acme]
    # Another account's books can't be opened from this one, even by the same person.
    assert client.post(f"{BASE}/entities/{other}/open", headers=person()).status_code == 404
    there = client.get(f"{BASE}/auth/me", headers=person(account="other-shop", write=False)).json()
    assert [e["id"] for e in there["entities"]] == [other] and there["entity_id"] == other
    # Each account keeps its own open books.
    assert client.get(f"{BASE}/auth/me", headers=person(write=False)).json()["entity_id"] == acme


def test_no_account_or_no_person_means_no_way_in(client: TestClient) -> None:
    assert client.get(f"{BASE}/auth/me").status_code == 404
    nobody = {"X-Studio-Account": "acme-bakery", "X-Studio-Account-Id": ACME}
    assert client.get(f"{BASE}/auth/me", headers=nobody).status_code == 401
    assert client.get(f"{BASE}/auth/status", headers=nobody).json()["user"] is None
    bad = {**person(), "X-Studio-Account": "Not An Account!"}
    assert client.get(f"{BASE}/auth/me", headers=bad).status_code == 404


def test_the_hub_looks_after_signing_in_and_people(client: TestClient, behind: Settings) -> None:
    new_books(client, "Acme")
    for method, path in [
        ("POST", "/auth/login"),
        ("POST", "/auth/setup"),
        ("POST", "/auth/logout"),
        ("POST", "/auth/password"),
        ("POST", "/auth/register"),
        ("POST", "/auth/two-factor/start"),
        ("POST", "/users"),
        ("PATCH", "/users/usr_x"),
        ("PUT", "/users/two-factor"),
        ("GET", "/admin/accounts"),
        ("POST", "/admin/invitations"),
    ]:
        response = client.request(method, BASE + path, headers=person(), json={})
        assert response.status_code == 409, (method, path, response.text)
        assert response.json()["title"] == "Managed in StudioHub"
    # Seeing who has access is fine.
    assert client.get(f"{BASE}/users", headers=person(write=False)).status_code == 200


def test_cookies_of_its_own_are_ignored(client: TestClient, behind: Settings) -> None:
    """Only the gateway says who someone is: a Ledger session cookie from the browser is
    dropped, and the server-side session never reaches the browser."""
    new_books(client, "Acme")
    response = client.get(f"{BASE}/auth/me", headers=person(write=False))
    assert "set-cookie" not in response.headers
    client.cookies.set("ls_session", "hub.forged")
    assert (
        client.get(
            f"{BASE}/auth/me", headers={"X-Studio-Account": "acme-bakery", "X-Studio-Account-Id": ACME}
        ).status_code
        == 401
    )
    client.cookies.clear()
    # Changes still need the session's security token (the gateway checks it too).
    assert client.post(f"{BASE}/contacts", json={"name": "x"}, headers=person(write=False)).status_code == 403


def test_api_keys_work_on_their_own_account_only(client: TestClient, behind: Settings) -> None:
    acme = new_books(client, "Acme")
    other = new_books(client, "Other", account="other-shop")
    conn = connect(behind.database_path)
    with transaction(conn):
        acme_key = create_key(conn, "script", parse_scopes("read write"), acme).token
        other_key = create_key(conn, "script", parse_scopes("read write"), other).token
    conn.close()
    account = {"X-Studio-Account": "acme-bakery", "X-Studio-Account-Id": ACME}
    ok = client.get(f"{BASE}/contacts", headers={**account, "Authorization": f"Bearer {acme_key}"})
    assert ok.status_code == 200, ok.text
    wrong = client.get(f"{BASE}/contacts", headers={**account, "Authorization": f"Bearer {other_key}"})
    assert wrong.status_code == 401


def test_the_page_is_served_under_the_base_path(client: TestClient) -> None:
    page = client.get("/ledger/invoices", headers=person(write=False)).text
    assert 'href="/ledger/styles.css"' in page and 'src="/ledger/app.js"' in page
    assert 'window.__STUDIO__ = {"base": "/ledger", "hub": true}' in page
    assert '<script src="/_hub/bar.js" defer></script>' in page


def test_the_hubs_calls_need_its_signature(client: TestClient, behind: Settings) -> None:
    body = {"account_id": ACME}
    path = "/_studio/accounts/acme-bakery/provision"
    assert client.post(path, json=body).status_code == 401
    assert (
        client.post(path, json=body, headers={"Authorization": f"Bearer {token(aud='mail')}"}).status_code
        == 401
    )
    assert (
        client.post(path, json=body, headers={"Authorization": f"Bearer {token(exp_in=-60)}"}).status_code
        == 401
    )
    stranger = Ed25519PrivateKey.generate()
    assert (
        client.post(path, json=body, headers={"Authorization": f"Bearer {token(key=stranger)}"}).status_code
        == 401
    )
    done = client.post(path, json=body, headers=signed())
    assert done.json() == {"account": "acme-bakery", "provisioned": True}
    assert (behind.hub_root / "acme-bakery" / "ledger").is_dir()  # type: ignore[operator]


def test_the_hub_keeps_people_in_step(client: TestClient, behind: Settings) -> None:
    first = new_books(client, "Acme")
    put = client.put(
        "/_studio/accounts/acme-bakery/users/usr_bea",
        json={
            "id": "usr_bea",
            "userName": "Bea@Example.com",
            "name": {"formatted": "Bea"},
            "role": "accountant",
        },
        headers=signed(),
    )
    assert put.status_code == 200, put.text
    bea = put.json()["id"]
    assert (
        main_row(behind, "SELECT role FROM memberships WHERE user_id = ? AND entity_id = ?", bea, first)[0]
        == "accountant"
    )
    assert main_row(behind, "SELECT password_hash FROM users WHERE id = ?", bea)[0] == hub.NO_LOCAL_PASSWORD

    # Books started later are theirs too, with their role, as soon as they next arrive.
    second = new_books(client, "Second")
    me = client.get(
        f"{BASE}/auth/me",
        headers=person(user="usr_bea", role="accountant", email="bea@example.com", write=False),
    ).json()
    assert {(e["id"], e["role"]) for e in me["entities"]} == {(first, "accountant"), (second, "accountant")}

    assert client.delete("/_studio/accounts/acme-bakery/users/usr_bea", headers=signed()).status_code == 204
    assert main_row(behind, "SELECT COUNT(*) FROM memberships WHERE user_id = ?", bea)[0] == 0
    assert main_row(behind, "SELECT COUNT(*) FROM users WHERE id = ?", bea)[0] == 1  # kept for the records

    # Resync: the hub's list is the answer.
    HUB_USERS["users"] = [
        {"id": "usr_cal", "userName": "cal@example.com", "name": {"formatted": "Cal"}, "role": "bookkeeper"}
    ]
    try:
        synced = client.post("/_studio/accounts/acme-bakery/sync", headers=signed())
        assert synced.json() == {"users": 1}
    finally:
        HUB_USERS["users"] = []
    cal = main_row(behind, "SELECT id FROM users WHERE hub_user_id = 'usr_cal'")[0]
    assert (
        main_row(behind, "SELECT role FROM memberships WHERE user_id = ? AND entity_id = ?", cal, first)[0]
        == "bookkeeper"
    )
    # Ada wasn't on the list, so her access went too.
    ada = main_row(behind, "SELECT id FROM users WHERE hub_user_id = 'usr_ada'")[0]
    assert main_row(behind, "SELECT COUNT(*) FROM account_members WHERE user_id = ?", ada)[0] == 0


def test_logins_move_to_the_hub(client: TestClient, behind: Settings) -> None:
    first = new_books(client, "Acme")
    conn = connect(behind.database_path)
    with transaction(conn):
        conn.execute(
            "INSERT INTO users (id, email, name, password_hash, created_at) VALUES"
            " ('usr_old', 'dee@example.com', 'Dee', ?, '2026-01-01T00:00:00Z')",
            (hash_password("a long old password"),),
        )
        conn.execute(
            "INSERT INTO account_members (account_id, user_id, role, created_at) VALUES (?, 'usr_old', 'member', '2026')",
            (ACME,),
        )
        conn.execute(
            "INSERT INTO memberships (user_id, entity_id, role, created_at) VALUES ('usr_old', ?, 'bookkeeper', '2026')",
            (first,),
        )
    conn.close()
    listed = client.get("/_studio/accounts/acme-bakery/local-users", headers=signed()).json()
    assert listed == {
        "data": [{"id": "usr_old", "email": "dee@example.com", "name": "Dee", "role": "member"}]
    }
    assert (
        client.delete("/_studio/accounts/acme-bakery/local-users/usr_old", headers=signed()).status_code
        == 204
    )
    assert client.get("/_studio/accounts/acme-bakery/local-users", headers=signed()).json() == {"data": []}
    # When she arrives from the hub, she's linked to her old row by email, records and all.
    me = client.get(
        f"{BASE}/auth/me",
        headers=person(user="usr_dee", role="bookkeeper", email="dee@example.com", write=False),
    ).json()
    assert me["user"]["id"] == "usr_old"


def test_the_sample_company_works_behind_the_hub(client: TestClient, behind: Settings) -> None:
    made = client.post(f"{BASE}/entities/sample", json={"country": "AU"}, headers=person())
    assert made.status_code == 201, made.text
    entity_id = made.json()["entity_id"]
    assert entity_id.startswith("ent_")
    assert (behind.hub_root / "acme-bakery" / "ledger" / "books" / entity_id / "ledgerstudio.db").is_file()  # type: ignore[operator]
    assert client.get(f"{BASE}/contacts", headers=person(write=False)).json()["data"]


def test_on_its_own_nothing_changes(tmp_path: Path) -> None:
    alone = Settings(data_dir=tmp_path / "data", scheduler=False)
    with TestClient(create_app(alone)) as test_client:
        status = test_client.get("/api/v1/auth/status").json()
        assert status["hub"] is False and status["setup_required"] is True
        # No hub endpoints: the address is just another page of the web app.
        assert "json" not in test_client.get("/_studio/manifest").headers.get("content-type", "")
        assert (
            test_client.post(
                "/api/v1/auth/login", json={"email": "a@example.com", "password": "x"}
            ).status_code
            == 401
        )
