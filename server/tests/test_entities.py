"""0.8: several sets of books (entities) on one install."""

from __future__ import annotations

import io
import sqlite3
import zipfile
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from studioapps.ledger import backup
from studioapps.ledger.app import create_app
from studioapps.ledger.config import Settings
from studioapps.ledger.db import BOOK_MIGRATIONS, connect, migrations, statements
from studioapps.ledger.entities import entity_ids

from .conftest import OWNER, Headers
from .test_api import set_up

V1 = "/api/v1"


def call(
    client: TestClient, csrf: Headers, method: str, path: str, body: Any = None, status: int = 200
) -> Any:
    response = client.request(method, V1 + path, json=body, headers=csrf)
    assert response.status_code == status, f"{method} {path}: {response.status_code} {response.text}"
    return response.json() if response.content else None


def books(client: TestClient, csrf: Headers, name: str, country: str) -> None:
    call(client, csrf, "POST", "/setup", {"name": name, "country": country, "tax_registered": True})


def money_in(client: TestClient, csrf: Headers, amount: str) -> None:
    bank = next(a for a in call(client, csrf, "GET", "/accounts")["data"] if a["bank"])
    income = next(a for a in call(client, csrf, "GET", "/accounts")["data"] if a["type"] == "income")
    call(
        client,
        csrf,
        "POST",
        "/transactions",
        {
            "direction": "in",
            "date": "2026-07-01",
            "bank_account": bank["id"],
            "lines": [{"account": income["id"], "amount": amount}],
        },
        status=201,
    )


def login(app_client: TestClient, email: str, password: str) -> tuple[TestClient, Headers]:
    other = TestClient(app_client.app)
    response = other.post(f"{V1}/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return other, {"X-CSRF-Token": response.json()["csrf_token"]}


def test_entities_are_separate_books(client: TestClient, settings: Settings) -> None:
    csrf = set_up(client)
    first = call(client, csrf, "GET", "/entities")
    assert len(first["data"]) == 1 and first["data"][0]["role"] == "owner" and first["can_create"]
    au_id = first["open"]
    books(client, csrf, "Corner Shop", "AU")
    money_in(client, csrf, "110.00")

    # A second set of books opens straight away, empty, ready for the setup questions.
    me = call(client, csrf, "POST", "/entities", {"name": "Kiwi Test"}, status=201)
    nz_id = me["entity_id"]
    assert nz_id != au_id and len(me["entities"]) == 2
    assert call(client, csrf, "GET", "/setup")["complete"] is False
    assert call(client, csrf, "GET", "/organisation")["name"] == "Kiwi Test"
    books(client, csrf, "Kiwi Test", "NZ")
    assert call(client, csrf, "GET", "/organisation")["currency"] == "NZD"
    assert call(client, csrf, "GET", "/transactions")["data"] == []

    # Switching back shows the first books as they were.
    me = call(client, csrf, "POST", f"/entities/{au_id}/open")
    assert me["entity_id"] == au_id
    assert call(client, csrf, "GET", "/organisation")["currency"] == "AUD"
    assert len(call(client, csrf, "GET", "/transactions")["data"]) == 1
    listed = {e["name"]: e for e in call(client, csrf, "GET", "/entities")["data"]}
    assert listed["Corner Shop"]["country"] == "AU" and listed["Corner Shop"]["entries"] == 1
    assert listed["Kiwi Test"]["country"] == "NZ" and listed["Kiwi Test"]["setup_complete"]

    # The next login opens the books used last.
    call(client, csrf, "POST", f"/entities/{nz_id}/open")
    fresh, _ = login(client, OWNER["email"], OWNER["password"])
    assert fresh.get(f"{V1}/auth/me").json()["entity_id"] == nz_id

    # Each set of books is its own folder.
    assert settings.book(au_id).database_path.exists() and settings.book(nz_id).database_path.exists()
    call(client, csrf, "POST", "/entities/ent_00000000000000000000000000/open", status=404)


def test_roles_are_per_entity(client: TestClient) -> None:
    csrf = set_up(client)
    books(client, csrf, "Corner Shop", "AU")
    au_id = call(client, csrf, "GET", "/entities")["open"]
    nz_id = call(client, csrf, "POST", "/entities", {}, status=201)["entity_id"]
    books(client, csrf, "Kiwi Test", "NZ")

    # A bookkeeper for the NZ books only.
    added = call(
        client,
        csrf,
        "POST",
        "/users",
        {"email": "pat@example.com", "name": "Pat", "role": "bookkeeper"},
        status=201,
    )
    pat, pat_csrf = login(client, "pat@example.com", added["temporary_password"])
    me = pat.get(f"{V1}/auth/me").json()
    assert me["entity_id"] == nz_id and [e["id"] for e in me["entities"]] == [nz_id]
    assert me["user"]["role"] == "bookkeeper" and me["can_create_entities"] is False
    call(pat, pat_csrf, "POST", f"/entities/{au_id}/open", status=404)
    call(pat, pat_csrf, "POST", "/entities", {}, status=403)
    call(pat, pat_csrf, "PUT", "/organisation/lock", {"locked_through": "2026-06-30"}, status=403)

    # Given access to the AU books too, as accountant: no new password, a different role there.
    call(client, csrf, "POST", f"/entities/{au_id}/open")
    again = call(
        client,
        csrf,
        "POST",
        "/users",
        {"email": "PAT@example.com", "name": "Pat", "role": "accountant"},
        status=201,
    )
    assert again["temporary_password"] is None
    call(pat, pat_csrf, "POST", f"/entities/{au_id}/open")
    assert pat.get(f"{V1}/auth/me").json()["user"]["role"] == "accountant"
    call(pat, pat_csrf, "POST", "/accounts", {"code": "1999", "name": "X", "type": "asset"}, status=403)
    assert {u["email"] for u in call(client, csrf, "GET", "/users")["data"]} == {
        "owner@example.com",
        "pat@example.com",
    }

    # Removed from the AU books, Pat keeps the NZ ones and their login.
    call(client, csrf, "DELETE", f"/users/{again['user']['id']}", status=204)
    me = pat.get(f"{V1}/auth/me").json()
    assert me["entity_id"] is None and [e["id"] for e in me["entities"]] == [nz_id]
    call(pat, pat_csrf, "GET", "/accounts", status=409)  # nothing open until they choose
    call(pat, pat_csrf, "POST", f"/entities/{nz_id}/open")
    call(pat, pat_csrf, "GET", "/accounts")


def test_api_keys_work_on_one_entity(client: TestClient, auth: Headers) -> None:
    call(client, auth, "POST", "/setup", {"name": "Corner Shop", "country": "AU"})  # the key's books
    csrf = set_up(client)  # the first login owns those books (they had no owner)
    assert call(client, csrf, "GET", "/organisation")["name"] == "Corner Shop"
    call(client, csrf, "POST", "/entities", {"name": "Other"}, status=201)
    key = call(client, csrf, "POST", "/api-keys", {"name": "script"}, status=201)["key"]
    other = {"Authorization": f"Bearer {key}"}
    assert call(client, other, "GET", "/organisation")["name"] == "Other"
    assert call(client, auth, "GET", "/organisation")["name"] == "Corner Shop"
    listed = call(client, other, "GET", "/entities")
    assert [e["name"] for e in listed["data"]] == ["Other"] and listed["can_create"] is False
    call(client, other, "POST", "/entities", {}, status=401)  # keys can't make books


def test_deleting_an_entity(client: TestClient, settings: Settings) -> None:
    csrf = set_up(client)
    books(client, csrf, "Corner Shop", "AU")
    keep_id = call(client, csrf, "GET", "/entities")["open"]
    gone_id = call(client, csrf, "POST", "/entities", {}, status=201)["entity_id"]
    books(client, csrf, "Test Club Inc", "NZ")
    money_in(client, csrf, "50.00")
    key = call(client, csrf, "POST", "/api-keys", {"name": "script"}, status=201)["key"]
    added = call(
        client,
        csrf,
        "POST",
        "/users",
        {"email": "pat@example.com", "name": "Pat", "role": "bookkeeper"},
        status=201,
    )
    pat, pat_csrf = login(client, "pat@example.com", added["temporary_password"])

    # Only an owner, and only with the name typed again.
    call(pat, pat_csrf, "DELETE", f"/entities/{gone_id}", {"confirm_name": "Test Club Inc"}, status=403)
    wrong = call(client, csrf, "DELETE", f"/entities/{gone_id}", {"confirm_name": "Test Club"}, status=422)
    assert wrong["type"].endswith("confirm-name")
    call(client, csrf, "DELETE", f"/entities/{gone_id}", {}, status=422)

    done = call(client, csrf, "DELETE", f"/entities/{gone_id}", {"confirm_name": " test club inc "})
    assert done["name"] == "Test Club Inc"
    assert done["me"]["entity_id"] == keep_id  # moved to the books that are left
    assert not settings.book(gone_id).folder.exists()
    final = settings.backup_dir / done["final_backup"]
    assert final.exists() and backup.inspect(final)["journal_entries"] == 1

    # Everything that pointed at the books has gone with them.
    assert client.get(f"{V1}/organisation", headers={"Authorization": f"Bearer {key}"}).status_code == 401
    assert pat.get(f"{V1}/auth/me").json()["entities"] == []
    call(pat, pat_csrf, "GET", "/accounts", status=409)
    assert [e["id"] for e in call(client, csrf, "GET", "/entities")["data"]] == [keep_id]

    # The final backup brings them back, owned by their owner, if the administrator wants.
    _, _, restored_id = backup.restore(settings, final)
    assert restored_id == gone_id
    names = {e["name"] for e in call(client, csrf, "GET", "/entities")["data"]}
    assert names == {"Corner Shop", "Test Club Inc"}

    # Deleting the last books leaves an empty install that can start again.
    call(client, csrf, "DELETE", f"/entities/{keep_id}", {"confirm_name": "Corner Shop"})
    last = call(client, csrf, "DELETE", f"/entities/{gone_id}", {"confirm_name": "Test Club Inc"})
    assert last["me"]["entity_id"] is None and last["me"]["entities"] == []
    call(client, csrf, "GET", "/accounts", status=409)
    # Still the owner of the account, so new books can be started in it.
    assert call(client, csrf, "POST", "/entities", {}, status=201)["entity_id"]


def test_entity_backup_download_and_restore(client: TestClient, settings: Settings) -> None:
    csrf = set_up(client)
    books(client, csrf, "Corner Shop", "AU")
    money_in(client, csrf, "110.00")
    response = client.get(f"{V1}/backups/download")
    assert (
        response.status_code == 200 and "ledger-books-corner-shop" in response.headers["content-disposition"]
    )
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    assert {"manifest.json", "ledgerstudio.db"} <= set(archive.namelist())
    file = settings.backup_dir / "download.zip"
    settings.backup_dir.mkdir(parents=True, exist_ok=True)
    file.write_bytes(response.content)

    # Restoring it while the books are still here puts them back as they were.
    money_in(client, csrf, "5.00")
    manifest, safety, entity_id = backup.restore(settings, file)
    assert manifest["kind"] == "entity" and safety is not None
    assert entity_id == call(client, csrf, "GET", "/entities")["open"]
    assert len(call(client, csrf, "GET", "/transactions")["data"]) == 1


def _make_07_install(settings: Settings) -> None:
    """A 0.7 data folder: one database with books and logins, attachments beside it."""
    settings.data_dir.mkdir(parents=True)
    conn = sqlite3.connect(settings.database_path)
    conn.execute(
        "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL)"
    )
    for version, name, script in migrations(BOOK_MIGRATIONS):
        if version > 5:
            break
        for statement in statements(script):
            conn.execute(statement)
        conn.execute("INSERT INTO schema_migrations VALUES (?, ?, '2026-11-01')", (version, name))
    from studioapps.ledger.accounts import hash_password

    conn.execute(
        "INSERT INTO users (id, email, name, role, password_hash, created_at)"
        " VALUES ('usr_1', 'owner@example.com', 'Gavin', 'owner', ?, '2026-11-01')",
        (hash_password(OWNER["password"]),),
    )
    conn.execute(
        "INSERT INTO users (id, email, name, role, password_hash, created_at)"
        " VALUES ('usr_2', 'acct@example.com', 'Acct', 'accountant', ?, '2026-11-01')",
        (hash_password("ledgers all day"),),
    )
    import hashlib

    conn.execute(
        "INSERT INTO api_keys (id, name, prefix, key_hash, scopes, created_at)"
        " VALUES ('key_1', 'old', 'ls_oldkey', ?, 'read', '2026-11-01')",
        (hashlib.sha256(b"ls_oldkey123").hexdigest(),),
    )
    conn.execute("UPDATE organisation SET name = 'Harbour Plumbing' WHERE id = 1")
    conn.commit()
    conn.close()
    (settings.data_dir / "attachments").mkdir()
    (settings.data_dir / "attachments" / "att_1").write_bytes(b"receipt")


def test_upgrade_from_07(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data")
    _make_07_install(settings)
    with TestClient(create_app(settings)) as client:
        conn = connect(settings.database_path)
        ids = entity_ids(conn)
        conn.close()
        assert len(ids) == 1
        book = settings.book(ids[0])
        assert (book.attachments_dir / "att_1").read_bytes() == b"receipt"
        assert not (settings.data_dir / "attachments").exists()
        assert list(settings.backup_dir.glob("before-upgrade-to-0.8-*.db"))

        # Logins, roles and keys carry on.
        response = client.post(
            f"{V1}/auth/login", json={"email": OWNER["email"], "password": OWNER["password"]}
        )
        assert response.status_code == 200
        me = response.json()
        assert me["entity_id"] == ids[0] and me["user"]["role"] == "owner"
        assert me["entities"][0]["name"] == "Harbour Plumbing"
        old_key = {"Authorization": "Bearer ls_oldkey123"}
        assert client.get(f"{V1}/organisation", headers=old_key).json()["name"] == "Harbour Plumbing"
        login(client, "acct@example.com", "ledgers all day")

        # The books no longer hold logins of their own.
        book_conn = connect(book.database_path)
        tables = {row[0] for row in book_conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        book_conn.close()
        assert not {"users", "sessions", "api_keys"} & tables

    # Starting again changes nothing.
    with TestClient(create_app(settings)):
        conn = connect(settings.database_path)
        assert entity_ids(conn) == ids
        conn.close()


def test_07_backup_restores_as_an_entity(tmp_path: Path, client: TestClient, settings: Settings) -> None:
    csrf = set_up(client)
    old = Settings(data_dir=tmp_path / "old")
    _make_07_install(old)
    archive = tmp_path / "ledgerstudio-2026-11-01-000000.zip"
    with zipfile.ZipFile(archive, "w") as out:
        out.writestr(
            "manifest.json",
            '{"format": "ledgerstudio-backup", "version": 1, "app_version": "0.7.0",'
            ' "created_at": "2026-11-01", "organisation": "Harbour Plumbing", "migrations": [1, 2, 3, 4, 5],'
            ' "journal_entries": 0, "attachments": 1}',
        )
        out.write(old.database_path, "ledgerstudio.db")
        out.write(old.data_dir / "attachments" / "att_1", "attachments/att_1")
    _, _, entity_id = backup.restore(settings, archive)
    names = {e["name"] for e in call(client, csrf, "GET", "/entities")["data"]}
    assert "Harbour Plumbing" in names  # owned by the install's first login
    assert entity_id is not None and (settings.book(entity_id).attachments_dir / "att_1").exists()
