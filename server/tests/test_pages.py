"""0.17: lists a numbered page at a time, in the order people read them."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

Headers = dict[str, str]


def _get(client: TestClient, path: str, auth: Headers) -> Any:
    response = client.get(f"/api/v1{path}", headers=auth)
    assert response.status_code == 200, response.text
    return response.json()


def test_contacts_by_name_with_a_total(client: TestClient, auth: Headers) -> None:
    for name in ("Zed", "alice", "Bob", "Carol"):
        made = client.post("/api/v1/contacts", json={"name": name, "kind": "customer"}, headers=auth)
        assert made.status_code == 201, made.text
    page = _get(client, "/contacts?limit=3&offset=0", auth)
    assert [c["name"] for c in page["data"]] == ["alice", "Bob", "Carol"]
    assert page["total"] == 4 and page["next_cursor"] is None
    assert [c["name"] for c in _get(client, "/contacts?limit=3&offset=3", auth)["data"]] == ["Zed"]
    assert _get(client, "/contacts?limit=3&offset=0&q=bo", auth)["total"] == 1
    assert _get(client, "/contacts?limit=3&offset=99", auth) == {"data": [], "next_cursor": None, "total": 4}


def test_without_an_offset_nothing_changes(client: TestClient, auth: Headers) -> None:
    for name in ("Zed", "alice", "Bob"):
        client.post("/api/v1/contacts", json={"name": name, "kind": "customer"}, headers=auth)
    first = _get(client, "/contacts?limit=2", auth)
    assert [c["name"] for c in first["data"]] == ["Bob", "alice"] and "total" not in first
    after = _get(client, f"/contacts?limit=2&cursor={first['next_cursor']}", auth)
    assert [c["name"] for c in after["data"]] == ["Zed"] and after["next_cursor"] is None


def test_every_list_takes_an_offset(client: TestClient, auth: Headers) -> None:
    for path in (
        "/quotes", "/invoices", "/credit-notes", "/bills", "/supplier-credits", "/transactions",
        "/payments", "/audit-log", "/journal",
    ):  # fmt: skip
        page = _get(client, f"{path}?limit=5&offset=0", auth)
        assert isinstance(page["total"], int) and len(page["data"]) <= 5, path
