from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from studioapps.ledger.app import create_app
from studioapps.ledger.auth import create_key, parse_scopes
from studioapps.ledger.config import Book, Settings
from studioapps.ledger.db import connect, transaction
from studioapps.ledger.entities import create as create_entity
from studioapps.ledger.entities import entity_ids

Headers = dict[str, str]

OWNER = {"name": "Gavin", "email": "Owner@Example.com", "password": "correct horse battery"}

CHART = [
    ("1000", "Bank", "asset"),
    ("1100", "Accounts receivable", "asset"),
    ("2000", "Accounts payable", "liability"),
    ("2100", "GST payable", "liability"),
    ("3000", "Owner's equity", "equity"),
    ("4000", "Sales", "income"),
    ("6000", "Office expenses", "expense"),
    ("6100", "Bank fees", "expense"),
]


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path / "data", scheduler=False)


def first_book(settings: Settings) -> Book:
    """The first entity's books (the one the `auth` key and the first login use)."""
    conn = connect(settings.database_path)
    try:
        return settings.book(entity_ids(conn)[0])
    finally:
        conn.close()


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as test_client:  # runs startup (migrations)
        yield test_client


@pytest.fixture
def make_key(settings: Settings, client: TestClient) -> Callable[[str], Headers]:
    def make(scopes: str = "read write") -> Headers:
        conn = connect(settings.database_path)
        ids = entity_ids(conn)
        entity_id = ids[0] if ids else create_entity(settings, conn, None)
        with transaction(conn):
            key = create_key(conn, "test", parse_scopes(scopes), entity_id)
        conn.close()
        return {"Authorization": f"Bearer {key.token}"}

    return make


@pytest.fixture
def auth(make_key: Callable[[str], Headers]) -> Headers:
    return make_key("read write")


@pytest.fixture
def chart(client: TestClient, auth: Headers) -> dict[str, str]:
    """A small chart of accounts; returns code -> id."""
    ids = {}
    for code, name, type_ in CHART:
        response = client.post(
            "/api/v1/accounts", json={"code": code, "name": name, "type": type_}, headers=auth
        )
        assert response.status_code == 201, response.text
        ids[code] = response.json()["id"]
    return ids


def entry(date: str, *lines: tuple[str, str | None, str | None], memo: str = "") -> dict[str, Any]:
    """entry("2026-07-01", ("1000", "110.00", None), ("4000", None, "110.00"))"""
    return {
        "date": date,
        "memo": memo,
        "lines": [
            {
                "account": account,
                **({"debit": debit} if debit else {}),
                **({"credit": credit} if credit else {}),
            }
            for account, debit, credit in lines
        ],
    }
