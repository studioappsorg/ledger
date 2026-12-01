"""0.9.2: the inbox, the queue for receipts now and emailed bills after 1.0."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from studioapps.ledger import inbox
from studioapps.ledger.auth import Principal
from studioapps.ledger.config import Settings
from studioapps.ledger.db import connect, transaction

from .conftest import Headers, first_book
from .test_years import Books

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
PDF = b"%PDF-1.4\n%fake\n"


def drop(client: TestClient, auth: Headers, *files: tuple[str, bytes, str], **form: str) -> Any:
    response = client.post("/api/v1/inbox", files=[("files", f) for f in files], data=form, headers=auth)
    assert response.status_code == 201, response.text
    return response.json()["data"]


def test_receipts_become_records(client: TestClient, auth: Headers, settings: Settings) -> None:
    books = Books(client, auth)
    books.call("POST", "/setup", {"name": "Corner Shop", "country": "AU", "tax_registered": True})

    # Two receipts dropped in at once: two items, each with its file.
    first, second = drop(client, auth, ("cafe.png", PNG, "image/png"), ("fuel.pdf", PDF, "application/pdf"))
    assert first["status"] == "waiting" and first["source"] == "upload" and first["title"] == "cafe.png"
    assert first["files"][0]["filename"] == "cafe.png"
    listing = books.call("GET", "/inbox")
    assert listing["waiting"] == 2 and [i["id"] for i in listing["data"]] == [first["id"], second["id"]]
    needs = {i["key"]: i for i in books.call("GET", "/overview/needs-doing")["items"]}
    assert needs["inbox"]["title"] == "2 items in the inbox"

    # The file can be shown in the browser while recording it.
    shown = client.get(f"/api/v1/attachments/{first['files'][0]['id']}/file?inline=true", headers=auth)
    assert shown.status_code == 200 and shown.headers["content-disposition"].startswith("inline")

    # Recorded as money out: the file moves to the transaction.
    spent = books.money("out", "2026-07-03", "6250", "11.00")
    done = books.call(
        "POST", f"/inbox/{first['id']}/file", {"object_type": "transaction", "object_id": spent["id"]}
    )
    assert done["status"] == "done" and done["result"] == {"type": "transaction", "id": spent["id"]}
    attached = books.call("GET", f"/attachments?object_type=transaction&object_id={spent['id']}")["data"]
    assert [a["filename"] for a in attached] == ["cafe.png"]
    books.call(
        "POST",
        f"/inbox/{first['id']}/file",
        {"object_type": "transaction", "object_id": spent["id"]},
        status=409,
    )

    # Not needed: dismissed, and back again.
    books.call("POST", f"/inbox/{second['id']}/dismiss")
    assert books.call("GET", "/inbox")["waiting"] == 0
    assert [i["id"] for i in books.call("GET", "/inbox?status=dismissed")["data"]] == [second["id"]]
    books.call("POST", f"/inbox/{second['id']}/restore")
    books.call("PATCH", f"/inbox/{second['id']}", {"note": "Fuel for the van"})

    # Entered as a bill.
    supplier = books.contact("Fuel Co", "supplier")
    bill = books.document(
        "bills",
        supplier,
        "2026-07-04",
        [{"description": "Fuel", "unit_price": "50", "account": "6200"}],
        reference="F-1",
    )
    filed = books.call(
        "POST", f"/inbox/{second['id']}/file", {"object_type": "document", "object_id": bill["id"]}
    )
    assert filed["note"] == "Fuel for the van" and filed["files"][0]["filename"] == "fuel.pdf"
    assert [i["id"] for i in books.call("GET", "/inbox?status=done")["data"]] == [second["id"], first["id"]]
    books.call(
        "POST", f"/inbox/{second['id']}/file", {"object_type": "contact", "object_id": supplier}, status=422
    )


def test_several_files_as_one_item_and_bad_files(client: TestClient, auth: Headers) -> None:
    (item,) = drop(
        client,
        auth,
        ("page1.png", PNG, "image/png"),
        ("page2.png", PNG, "image/png"),
        together="true",
        note="Two pages",
    )
    assert item["title"] == "page1.png and 1 more" and len(item["files"]) == 2 and item["note"] == "Two pages"
    bad = client.post(
        "/api/v1/inbox", files=[("files", ("x.exe", b"MZ", "application/octet-stream"))], headers=auth
    )
    assert bad.status_code == 415
    assert Books(client, auth).call("GET", "/inbox")["waiting"] == 1  # nothing half-saved


def test_other_sources_use_the_same_queue(client: TestClient, auth: Headers, settings: Settings) -> None:
    """What the email collector will do after 1.0: receive an item, then attach its files."""
    Books(client, auth).call("GET", "/inbox")  # make sure the books exist
    conn = connect(first_book(settings).database_path)
    robot = Principal("system", "Email", frozenset({"read", "write"}))
    with transaction(conn):
        inbox.receive(
            conn,
            robot,
            source="email",
            title="Invoice 7731 from Acme",
            sender="accounts@acme.example",
            details={"message_id": "<1@acme.example>"},
        )
    conn.close()
    (item,) = Books(client, auth).call("GET", "/inbox")["data"]
    assert item["source"] == "email" and item["sender"] == "accounts@acme.example"
    assert item["details"]["message_id"] == "<1@acme.example>"
