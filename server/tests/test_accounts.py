"""0.9.14: accounts, each with its books in a folder of its own."""

from __future__ import annotations

import shutil

from fastapi.testclient import TestClient

from studioapps.ledger import tenancy
from studioapps.ledger.config import Settings
from studioapps.ledger.db import connect, migrate, transaction
from studioapps.ledger.entities import entity_ids

from .test_entities import books, call, login, money_in, set_up

V1 = "/api/v1"


def test_a_new_install_has_one_account(client: TestClient, settings: Settings) -> None:
    csrf = set_up(client)
    me = call(client, csrf, "GET", "/auth/me")
    assert me["is_admin"] is True
    assert [a["role"] for a in me["accounts"]] == ["owner"]
    account_id = me["accounts"][0]["id"]
    assert me["entities"][0]["account"]["id"] == account_id
    book = settings.book(me["entity_id"])
    assert book.folder == settings.data_dir / "accounts" / account_id / "books" / me["entity_id"]
    assert book.database_path.exists() and not settings.books_dir.exists()

    renamed = call(client, csrf, "PATCH", "/account", {"name": "Gavin's businesses"})
    assert renamed["name"] == "Gavin's businesses" and renamed["role"] == "owner"
    assert [p["role"] for p in renamed["people"]] == ["owner"] and len(renamed["books"]) == 1
    every = call(client, csrf, "GET", "/admin/accounts")["data"]
    assert len(every) == 1 and every[0]["books"] == 1 and every[0]["bytes"] > 0


def test_people_given_books_are_members(client: TestClient, settings: Settings) -> None:
    csrf = set_up(client)
    books(client, csrf, "Corner Shop", "AU")
    added = call(
        client, csrf, "POST", "/users", {"email": "pat@example.com", "name": "Pat", "role": "bookkeeper"}, 201
    )
    pat, pat_csrf = login(client, "pat@example.com", added["temporary_password"])
    me = call(pat, pat_csrf, "GET", "/auth/me")
    assert [a["role"] for a in me["accounts"]] == ["member"] and me["is_admin"] is False
    assert me["can_create_entities"] is False
    call(pat, pat_csrf, "POST", "/entities", {}, 403)
    assert call(pat, pat_csrf, "GET", "/account")["people"] == []  # only owners see who's in it
    call(pat, pat_csrf, "PATCH", "/account", {"name": "Mine now"}, 403)
    call(pat, pat_csrf, "GET", "/admin/accounts", status=403)
    owners_view = call(client, csrf, "GET", "/account")
    assert {p["email"]: p["role"] for p in owners_view["people"]} == {
        "owner@example.com": "owner",
        "pat@example.com": "member",
    }

    # Taking the books away takes them out of the account too.
    call(client, csrf, "DELETE", f"/users/{added['user']['id']}", status=204)
    assert [p["role"] for p in call(client, csrf, "GET", "/account")["people"]] == ["owner"]


def test_accounts_are_kept_apart(client: TestClient, settings: Settings) -> None:
    csrf = set_up(client)
    books(client, csrf, "Corner Shop", "AU")
    added = call(
        client, csrf, "POST", "/users", {"email": "sam@example.com", "name": "Sam", "role": "accountant"}, 201
    )
    # Sam gets an account of their own (as sign-up will give them, from 0.9.15).
    main = connect(settings.database_path)
    with transaction(main):
        own = tenancy.create(main, "Sam's practice", added["user"]["id"])
    main.close()
    sam, sam_csrf = login(client, "sam@example.com", added["temporary_password"])
    made = call(sam, sam_csrf, "POST", "/entities", {"name": "Sam Consulting"}, 201)
    assert settings.book(made["entity_id"]).folder.parent.parent.name == own
    # Sam can open both: the client's books (as accountant) and their own.
    assert {(e["name"], e["account"]["id"] == own) for e in made["entities"]} == {
        ("Corner Shop", False),
        ("Sam Consulting", True),
    }
    # The shop's owner sees nothing of Sam's account, and can't start books in it.
    names = [e["name"] for e in call(client, csrf, "GET", "/entities")["data"]]
    assert names == ["Corner Shop"]
    call(client, csrf, "POST", "/entities", {"account_id": own}, 403)
    assert all(b["name"] != "Sam Consulting" for b in call(client, csrf, "GET", "/account")["books"])


def test_upgrading_an_install_from_before_accounts(client: TestClient, settings: Settings) -> None:
    csrf = set_up(client)
    books(client, csrf, "Corner Shop", "AU")
    money_in(client, csrf, "75.00")
    # Put it back as 0.9.13 kept it: books/<entity>, no accounts, no administrator.
    main = connect(settings.database_path)
    [entity_id] = entity_ids(main)
    account_id = tenancy.of_entity(main, entity_id)
    with transaction(main):
        main.execute("UPDATE entities SET account_id = NULL")
        main.execute("DELETE FROM accounts")
        main.execute("UPDATE users SET is_admin = 0")
    main.close()
    assert account_id
    settings.books_dir.mkdir()
    shutil.move(str(settings.book(entity_id).folder), str(settings.books_dir / entity_id))
    shutil.rmtree(settings.accounts_dir)
    settings.forget_places()

    done = migrate(settings)
    assert any("moved into account" in step for step in done)
    me = call(client, csrf, "GET", "/auth/me")
    assert me["is_admin"] and me["accounts"][0]["role"] == "owner"
    new_account = me["accounts"][0]["id"]
    assert settings.book(entity_id).folder == settings.accounts_dir / new_account / "books" / entity_id
    assert not settings.books_dir.exists()
    tb = call(client, csrf, "GET", "/reports/trial-balance?as_at=2026-12-31")
    assert tb["balanced"] and tb["accounts"]
    assert migrate(settings) == []  # only once
