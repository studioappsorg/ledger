"""0.9.3: designs for quotes, invoices and credit notes."""

from __future__ import annotations

import re
import zlib
from typing import Any

from fastapi.testclient import TestClient

from studioapps.ledger import layouts

from .conftest import Headers
from .test_years import Books

PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
    b"\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00\xc9\xfe\x92\xef\x00\x00\x00\x00IEND\xaeB`\x82"
)


def pdf_text(content: bytes) -> str:
    """The text drawn in a PDF (fpdf compresses each page's drawing commands)."""
    out = []
    for stream in re.findall(rb"stream\r?\n(.*?)\r?\nendstream", content, re.DOTALL):
        try:
            out.append(zlib.decompressobj().decompress(stream).decode("latin-1"))
        except zlib.error:
            out.append(stream.decode("latin-1"))
    return "\n".join(out)


def pages(content: bytes) -> int:
    return len(re.findall(rb"/Type /Page\b", content))


def set_up(client: TestClient, auth: Headers) -> tuple[Books, str]:
    books = Books(client, auth)
    books.call("POST", "/setup", {"name": "Harbour Plumbing", "country": "AU", "tax_registered": True})
    books.call(
        "PATCH",
        "/organisation",
        {"payment_details": "BSB 123-456 Account 7890", "address": "1 Wharf St\nFremantle WA"},
    )
    customer = books.contact("Mrs Smith", address="9 Beach Rd\nCottesloe WA")
    return books, customer


def test_starters_and_preview(client: TestClient, auth: Headers) -> None:
    books, _ = set_up(client, auth)
    listing = books.call("GET", "/layouts")
    assert [s["key"] for s in listing["starters"]] == ["classic", "modern", "compact"]
    assert listing["use"] == {"quote": None, "invoice": None, "credit_note": None}
    assert "document.due_date" in listing["fields"]
    for key in ("classic", "modern", "compact"):
        made = books.call("POST", "/layouts", {"name": key.title(), "starter": key})
        response = client.post(
            "/api/v1/layouts/preview",
            json={"definition": made["definition"], "kind": "invoice"},
            headers=auth,
        )
        assert response.status_code == 200 and response.content.startswith(b"%PDF"), key
        text = pdf_text(response.content)
        assert "Tax Invoice" in text and "Harbour Plumbing" in text and "Design and setup" in text, key
    letter = books.call("POST", "/layouts", {"name": "US", "starter": "classic", "size": "Letter"})
    assert letter["definition"]["page"]["size"] == "Letter"
    items = next(b for b in letter["definition"]["blocks"] if b["type"] == "items")
    assert items["w"] > 174  # widened for the wider page


def test_design_used_for_invoices(client: TestClient, auth: Headers) -> None:
    books, customer = set_up(client, auth)
    design = books.call("POST", "/layouts", {"name": "Ours", "starter": "modern"})
    definition: dict[str, Any] = design["definition"]

    # A logo uploaded to the design, and text with fields.
    logo = client.post(
        "/api/v1/attachments",
        files={"file": ("logo.png", PNG, "image/png")},
        data={"object_type": "layout", "object_id": design["id"]},
        headers=auth,
    ).json()
    for block in definition["blocks"]:
        if block["type"] == "image":
            block["attachment_id"] = logo["id"]
        if block["id"] == "thanks":
            block["text"] = (
                "Please pay {document.balance} {currency} by {document.due_date}. Thanks, {customer.name}!"
            )
    saved = books.call("PUT", f"/layouts/{design['id']}", {"name": "Ours", "definition": definition})
    assert saved["name"] == "Ours"

    invoice = books.document(
        "invoices",
        customer,
        "2026-07-01",
        [{"description": f"Job {n}", "unit_price": "100", "account": "4100"} for n in range(1, 4)],
        due_date="2026-07-15",
    )
    classic = client.get(f"/api/v1/invoices/{invoice['id']}/pdf", headers=auth).content
    assert "Please pay" not in pdf_text(classic)

    use = books.call("PUT", "/layouts/use/invoice", {"layout_id": design["id"]})
    assert use["use"]["invoice"] == design["id"]
    assert books.call("GET", f"/layouts/{design['id']}")["used_for"] == ["invoice"]
    ours = client.get(f"/api/v1/invoices/{invoice['id']}/pdf", headers=auth).content
    text = pdf_text(ours)
    assert "Please pay 330.00 AUD by 15 Jul 2026. Thanks, Mrs Smith!" in text
    assert "BSB 123-456" in text and "Cottesloe" in text and b"/Subtype /Image" in ours

    # A long invoice runs onto more pages, with the totals after the table.
    long = books.document(
        "invoices",
        customer,
        "2026-07-02",
        [{"description": f"Part {n}", "unit_price": "10", "account": "4100"} for n in range(1, 60)],
    )
    content = client.get(f"/api/v1/invoices/{long['id']}/pdf", headers=auth).content
    assert pages(content) >= 2 and "Page 2 of" in pdf_text(content)

    # Images must belong to the design; deleting it goes back to Classic.
    definition["blocks"][1]["attachment_id"] = "att_00000000000000000000000000"
    books.call("PUT", f"/layouts/{design['id']}", {"name": "Ours", "definition": definition}, status=422)
    client.delete(f"/api/v1/layouts/{design['id']}", headers=auth)
    assert books.call("GET", "/layouts")["use"]["invoice"] is None
    assert "Please pay" not in pdf_text(
        client.get(f"/api/v1/invoices/{invoice['id']}/pdf", headers=auth).content
    )


def test_bad_designs_are_refused(client: TestClient, auth: Headers) -> None:
    books, _ = set_up(client, auth)
    design = books.call("POST", "/layouts", {"name": "X"})
    bad = {"page": {"size": "A3"}, "blocks": []}
    books.call("PUT", f"/layouts/{design['id']}", {"name": "X", "definition": bad}, status=422)
    unknown = {"blocks": [{"id": "a", "type": "barcode"}]}
    books.call("PUT", f"/layouts/{design['id']}", {"name": "X", "definition": unknown}, status=422)
    books.call("POST", "/layouts", {"name": "Y", "starter": "fancy"}, status=422)
    assert layouts.CLASSIC.page.size == "A4"
