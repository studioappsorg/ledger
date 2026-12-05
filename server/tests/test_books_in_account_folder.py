# ruff: noqa: F811  (the fixtures come from test_hub)
"""0.12 (StudioHub F3): an account's folder is the list of its books, so restoring the folder
brings every set of books back, behind the hub and standalone."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from studioapps.ledger import entities
from studioapps.ledger.app import create_app
from studioapps.ledger.config import Settings
from studioapps.ledger.db import connect, transaction
from tests.test_hub import ACME, BASE, behind, client, new_books, person  # noqa: F401 (fixtures)


def _forget(settings: Settings, entity_id: str) -> None:
    """What a restore looks like to Ledger: the folder is back, the main database doesn't know it."""
    main = connect(settings.database_path)
    with transaction(main):
        main.execute("DELETE FROM entities WHERE id = ?", (entity_id,))
    main.close()


def _listed(client: TestClient) -> set[str]:
    me = client.get(f"{BASE}/auth/me", headers=person(write=False)).json()
    return {e["id"] for e in me["entities"]}


def test_books_restored_into_the_folder_are_listed_again(client: TestClient, behind: Settings) -> None:
    first = new_books(client, "Acme Bakery")
    second = new_books(client, "Acme Catering")
    _forget(behind, second)
    assert _listed(client) == {first}

    main = connect(behind.database_path)
    try:
        assert entities.reconcile(behind, main, ACME) == [second]
        assert entities.reconcile(behind, main, ACME) == []  # once only
    finally:
        main.close()
    assert _listed(client) == {first, second}  # the owner owns them again


def test_ledger_lists_them_when_it_starts(client: TestClient, behind: Settings) -> None:
    new_books(client, "Acme Bakery")
    second = new_books(client, "Acme Catering")
    _forget(behind, second)
    with TestClient(create_app(behind)) as again:
        assert second in _listed(again)


def test_standalone_finds_its_books_too(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data", web_dir=tmp_path, scheduler=False)
    with TestClient(create_app(settings)):
        pass
    main = connect(settings.database_path)
    entity_id = entities.create(settings, main, None, "Harbour Plumbing")
    with transaction(main):
        account_id = main.execute("SELECT account_id FROM entities").fetchone()["account_id"]
        main.execute(
            "INSERT INTO users (id, email, name, password_hash, created_at) VALUES ('usr_a', 'a@x.co', 'A', '!', '')"
        )
        main.execute(
            "INSERT INTO account_members (account_id, user_id, role, created_at) VALUES (?, 'usr_a', 'owner', '')",
            (account_id,),
        )
    main.close()
    folder = settings.book(entity_id).folder
    assert folder.parent.parent.parent.name == "accounts"  # data/accounts/<account>/books/<entity>
    _forget(settings, entity_id)
    with TestClient(create_app(settings)):
        pass
    main = connect(settings.database_path)
    try:
        row = main.execute("SELECT account_id FROM entities WHERE id = ?", (entity_id,)).fetchone()
        owners = main.execute("SELECT role FROM memberships WHERE entity_id = ?", (entity_id,)).fetchall()
    finally:
        main.close()
    assert row is not None and [r["role"] for r in owners] == ["owner"]


def test_health_reports_checks(client: TestClient) -> None:
    checks = client.get("/_studio/health").json()["checks"]
    assert {c["id"]: c["status"] for c in checks} == {"database": "ok", "disk": "ok", "sending": "ok"}
