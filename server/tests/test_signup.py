"""0.9.15: signing up, forgotten passwords and invitations, by emailed link."""

from __future__ import annotations

import re
from email.message import EmailMessage

from fastapi.testclient import TestClient

from studioapps.ledger.config import Settings

from .test_entities import books, call, login, set_up
from .test_sales import smtp

V1 = "/api/v1"
__all__ = ["smtp"]


def body_of(message: EmailMessage) -> str:
    part = message.get_body(("plain",))
    assert part is not None
    return str(part.get_content())


def link(message: EmailMessage, path: str) -> str:
    found = re.search(rf"/{path}\?token=([\w-]+)", body_of(message))
    assert found, body_of(message)
    return found.group(1)


def install_email(client: TestClient, csrf: dict[str, str]) -> None:
    call(
        client,
        csrf,
        "PUT",
        "/admin/email",
        {"host": "mail.example.com", "from_email": "hello@install.example"},
    )


def test_signing_up(client: TestClient, settings: Settings, smtp: list[EmailMessage]) -> None:
    csrf = set_up(client)
    status = client.get(f"{V1}/auth/status").json()
    assert status["signup"] == "closed" and status["can_reset_password"] is False
    stranger = TestClient(client.app)
    new = {"name": "Robin", "email": "robin@example.com", "password": "a good long password"}
    assert stranger.post(f"{V1}/auth/register", json=new).status_code == 403

    # Sign-up needs the install's email first.
    call(client, csrf, "PUT", "/admin/signup", {"mode": "open"}, 409)
    install_email(client, csrf)
    assert call(client, csrf, "PUT", "/admin/signup", {"mode": "open"})["mode"] == "open"
    assert client.get(f"{V1}/auth/status").json()["signup"] == "open"

    sent = stranger.post(f"{V1}/auth/register", json={**new, "account_name": "Robin's Bikes"})
    assert sent.status_code == 202 and smtp[-1]["To"] == "robin@example.com"
    assert smtp[-1]["From"].endswith("<hello@install.example>") or "hello@install.example" in smtp[-1]["From"]
    token = link(smtp[-1], "verify")
    credentials = {"email": new["email"], "password": new["password"]}
    assert stranger.post(f"{V1}/auth/login", json=credentials).status_code == 401  # nothing made yet

    me = stranger.post(f"{V1}/auth/verify", json={"token": token}).json()
    assert me["is_admin"] is False and [(a["name"], a["role"]) for a in me["accounts"]] == [
        ("Robin's Bikes", "owner")
    ]
    assert len(me["entities"]) == 1 and me["entities"][0]["account"]["id"] == me["accounts"][0]["id"]
    assert settings.book(me["entity_id"]).folder.parent.parent.name == me["accounts"][0]["id"]
    assert stranger.post(f"{V1}/auth/verify", json={"token": token}).status_code == 410  # once only

    # Signing up again with the same address: told by email, and the reply gives nothing away.
    again = TestClient(client.app).post(f"{V1}/auth/register", json=new)
    assert again.status_code == 202 and "already has a login" in body_of(smtp[-1])
    # The administrator sees the new account; the shop owner's books aren't Robin's.
    assert len(call(client, csrf, "GET", "/admin/accounts")["data"]) == 2
    assert [e["name"] for e in me["entities"]] == ["Robin's Bikes"]  # the welcome questions start with it


def test_forgotten_password(client: TestClient, smtp: list[EmailMessage]) -> None:
    csrf = set_up(client)
    install_email(client, csrf)
    assert client.get(f"{V1}/auth/status").json()["can_reset_password"] is True
    someone = TestClient(client.app)
    assert someone.post(f"{V1}/auth/forgot", json={"email": "nobody@example.com"}).status_code == 202
    assert smtp == []  # no login, no email (and no clue)
    assert someone.post(f"{V1}/auth/forgot", json={"email": "Owner@Example.com"}).status_code == 202
    token = link(smtp[-1], "reset")
    weak = someone.post(f"{V1}/auth/reset", json={"token": token, "password": "short"})
    assert weak.status_code == 422
    assert someone.post(f"{V1}/auth/forgot", json={"email": "owner@example.com"}).status_code == 202
    token = link(smtp[-1], "reset")
    assert (
        someone.post(
            f"{V1}/auth/reset", json={"token": token, "password": "a brand new password"}
        ).status_code
        == 204
    )
    assert client.get(f"{V1}/auth/me").status_code == 401  # every session ended
    login(client, "owner@example.com", "a brand new password")
    assert (
        someone.post(f"{V1}/auth/reset", json={"token": token, "password": "another password"}).status_code
        == 410
    )


def test_inviting_people_to_books(client: TestClient, smtp: list[EmailMessage]) -> None:
    csrf = set_up(client)
    books(client, csrf, "Corner Shop", "AU")
    body = {"email": "pat@example.com", "name": "Pat", "role": "bookkeeper", "invite": True}
    call(client, csrf, "POST", "/users", body, 409)  # no install email yet
    install_email(client, csrf)
    invited = call(client, csrf, "POST", "/users", body, 201)
    assert invited["invited"] is True and invited["temporary_password"] is None
    token = link(smtp[-1], "invite")
    assert "Corner Shop" in str(smtp[-1]["Subject"])

    pat = TestClient(client.app)
    about = pat.get(f"{V1}/auth/invitation", params={"token": token}).json()
    assert about["kind"] == "books" and about["books"] == "Corner Shop" and about["role"] == "bookkeeper"
    me = pat.post(
        f"{V1}/auth/accept", json={"token": token, "name": "Pat Lee", "password": "pat's own password"}
    ).json()
    assert [(e["name"], e["role"]) for e in me["entities"]] == [("Corner Shop", "bookkeeper")]
    assert [a["role"] for a in me["accounts"]] == ["member"]

    # Someone already here is just given the books, and told by email.
    call(client, csrf, "POST", "/entities", {"name": "Second Shop"}, 201)
    books(client, csrf, "Second Shop", "AU")
    given = call(client, csrf, "POST", "/users", {**body, "role": "accountant"}, 201)
    assert given["invited"] is False and given["user"]["role"] == "accountant"
    assert "You've been given Second Shop" in str(smtp[-1]["Subject"])


def test_inviting_someone_to_start_an_account(client: TestClient, smtp: list[EmailMessage]) -> None:
    csrf = set_up(client)
    install_email(client, csrf)
    call(client, csrf, "PUT", "/admin/signup", {"mode": "invite"})
    stranger = TestClient(client.app)
    blocked = stranger.post(
        f"{V1}/auth/register",
        json={"name": "X", "email": "x@example.com", "password": "a good long password"},
    )
    assert blocked.status_code == 403
    call(client, csrf, "POST", "/admin/invitations", {"email": "sam@example.com", "name": "Sam"}, 202)
    token = link(smtp[-1], "invite")
    assert stranger.get(f"{V1}/auth/invitation", params={"token": token}).json()["kind"] == "account"
    me = stranger.post(
        f"{V1}/auth/accept", json={"token": token, "name": "Sam Ng", "password": "sam's own password"}
    ).json()
    assert [a["role"] for a in me["accounts"]] == ["owner"] and len(me["entities"]) == 1
    # Only the administrator can do any of this.
    sam_csrf = {"X-CSRF-Token": me["csrf_token"]}
    for method, path, payload in (
        ("GET", "/admin/email", None),
        ("PUT", "/admin/signup", {"mode": "open"}),
        ("POST", "/admin/invitations", {"email": "z@example.com"}),
    ):
        assert stranger.request(method, V1 + path, json=payload, headers=sam_csrf).status_code == 403


def test_two_factor_codes_come_from_the_install(client: TestClient, smtp: list[EmailMessage]) -> None:
    csrf = set_up(client)
    install_email(client, csrf)  # the books themselves have no email set up
    started = call(client, csrf, "POST", "/auth/two-factor/start")
    assert started["sent_to"] and "hello@install.example" in str(smtp[-1]["From"])
