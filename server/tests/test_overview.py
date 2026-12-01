"""0.9.1: what the side panels show."""

from __future__ import annotations

from datetime import date

from fastapi.testclient import TestClient

from studioapps.ledger import overview
from studioapps.ledger.config import Settings
from studioapps.ledger.db import connect

from .conftest import Headers, first_book
from .test_bank import CSV, upload
from .test_years import Books


def test_last_tax_period() -> None:
    assert overview.last_tax_period("quarterly", date(2026, 11, 16)) == ("2026-07-01", "2026-09-30")
    assert overview.last_tax_period("quarterly", date(2026, 1, 5)) == ("2025-10-01", "2025-12-31")
    assert overview.last_tax_period("monthly", date(2026, 3, 1)) == ("2026-02-01", "2026-02-28")
    assert overview.last_tax_period("two-monthly", date(2026, 3, 1)) == ("2026-01-01", "2026-02-28")
    assert overview.last_tax_period("annual", date(2026, 3, 1)) == ("2025-01-01", "2025-12-31")


def test_needs_doing(client: TestClient, auth: Headers, settings: Settings) -> None:
    books = Books(client, auth)
    books.call("POST", "/setup", {"name": "Corner Shop", "country": "AU", "tax_registered": True})
    customer = books.contact("Smith J")
    supplier = books.contact("Acme Supplies", "supplier")
    line = [{"description": "Work", "unit_price": "100", "account": "4100"}]
    late = books.document("invoices", customer, "2026-06-01", line, due_date="2026-06-15")
    books.document("invoices", customer, "2026-07-01", line, due_date="2026-07-31")  # not due yet
    books.document(
        "bills",
        supplier,
        "2026-07-01",
        [{"description": "Stock", "unit_price": "50", "account": "5000"}],
        due_date="2026-07-20",
        reference="A-1",
    )
    books.call("POST", "/quotes", {"contact_id": customer, "date": "2026-07-01", "lines": line})
    books.money("in", "2026-07-02", "4000", "220.00")
    books.money("out", "2026-07-03", "6250", "22.00")
    upload(client, auth, CSV)

    conn = connect(first_book(settings).database_path)
    try:
        result = overview.needs_doing(conn, date(2026, 7, 16))
    finally:
        conn.close()
    items = {i["key"]: i for i in result["items"]}
    assert items["overdue-invoices"]["title"] == "1 overdue invoice"
    assert items["overdue-invoices"]["amount"] == "110.00"  # 100 + GST
    assert items["overdue-invoices"]["items"][0]["id"] == late["id"]
    assert items["bills-due"]["amount"] == "55.00"
    assert items["bank-1000"]["title"] == "5 bank lines to match"
    assert items["drafts-quote"]["title"] == "1 draft quote"
    assert items["tax-return"]["title"] == "Simpler BAS: 1 Apr 2026 to 30 Jun 2026"
    assert "year-end" in items  # the year ended 30 June has entries and isn't locked
    assert next(iter(items)) == "overdue-invoices"
    assert result["cash"]["month"] == {"from": "2026-07-01", "in": "220.00", "out": "22.00"}
    assert result["cash"]["accounts"][0]["balance"] == "198.00"

    # Once the year is locked, neither the year end nor that return is waiting.
    conn = connect(first_book(settings).database_path)
    try:
        conn.execute("UPDATE organisation SET locked_through = '2026-06-30' WHERE id = 1")
        keys = {i["key"] for i in overview.needs_doing(conn, date(2026, 7, 16))["items"]}
    finally:
        conn.close()
    assert "year-end" not in keys and "tax-return" not in keys
    assert client.get("/api/v1/overview/needs-doing", headers=auth).status_code == 200


def test_contact_summary(client: TestClient, auth: Headers) -> None:
    books = Books(client, auth)
    books.call("POST", "/setup", {"name": "Corner Shop", "country": "AU", "tax_registered": True})
    customer = books.contact("Smith J")
    line = [{"description": "Work", "unit_price": "100", "account": "4100"}]
    first = books.document("invoices", customer, "2026-06-01", line)
    books.document("invoices", customer, "2026-06-02", line)
    books.pay("invoices", first, "2026-06-10")
    summary = books.call("GET", f"/contacts/{customer}/summary")
    assert summary["owes_you"] == "110.00" and summary["you_owe"] == "0.00"
    assert len(summary["open_documents"]) == 1 and summary["open_documents"][0]["kind"] == "invoice"
    assert summary["recent_payments"][0]["amount"] == "110.00"
    books.call("GET", "/contacts/ctc_nobody/summary", status=404)
