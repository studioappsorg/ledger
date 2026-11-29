"""Gate 2: a full year of books for an Australian business, a New Zealand business, a US
business and an Australian club, entered through the API the way a person would.

Each year ends with figures worked out by hand (shown in the comments), and the trial
balance must match them to the cent. Later versions check their reports against the
same years.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from fastapi.testclient import TestClient

from .conftest import Headers


@dataclass
class Books:
    client: TestClient
    headers: Headers
    contacts: dict[str, str] = field(default_factory=dict)

    def call(self, method: str, path: str, body: Any = None, status: int = 0) -> Any:
        response = self.client.request(method, f"/api/v1{path}", json=body, headers=self.headers)
        assert response.status_code < 300 if not status else response.status_code == status, (
            method,
            path,
            response.text,
        )
        return response.json() if response.content else None

    def contact(self, name: str, kind: str = "customer", **extra: Any) -> str:
        if name not in self.contacts:
            self.contacts[name] = self.call("POST", "/contacts", {"name": name, "kind": kind, **extra})["id"]
        return self.contacts[name]

    def money(
        self, direction: str, date: str, account: str, amount: str, bank: str = "1000", **extra: Any
    ) -> Any:
        line = {"account": account, "amount": amount}
        if "tax_code" in extra:
            line["tax_code"] = extra.pop("tax_code")
        return self.call(
            "POST",
            "/transactions",
            {"direction": direction, "date": date, "bank_account": bank, "lines": [line], **extra},
        )

    def document(self, path: str, contact: str, date: str, lines: list[dict[str, Any]], **extra: Any) -> Any:
        draft = self.call("POST", f"/{path}", {"contact_id": contact, "date": date, "lines": lines, **extra})
        return self.call("POST", f"/{path}/{draft['id']}/approve")

    def pay(self, path: str, document: Any, date: str, amount: str | None = None) -> Any:
        body = {"date": date, "bank_account": "1000", **({"amount": amount} if amount else {})}
        return self.call("POST", f"/{path}/{document['id']}/payments", body)

    def trial_balance(self, as_at: str) -> dict[str, str]:
        report = self.call("GET", f"/reports/trial-balance?as_at={as_at}")
        assert report["balanced"] and report["total_debit"] == report["total_credit"]
        return {
            row["account"]["code"]: row["debit"] if row["debit"] else f"-{row['credit']}"
            for row in report["accounts"]
        }

    def sound(self) -> None:
        assert self.call("GET", "/integrity") == {"ok": True, "problems": []}


def months(start_year: int, start_month: int) -> list[tuple[int, int]]:
    out = []
    year, month = start_year, start_month
    for _ in range(12):
        out.append((year, month))
        month += 1
        if month == 13:
            year, month = year + 1, 1
    return out


def test_australian_business_year(client: TestClient, auth: Headers) -> None:
    """Harbour Plumbing, GST-registered, July 2025 to June 2026.

    Owner puts in 5,000. Buys a van fit-out for 2,200 incl GST. Each month: invoices 1,000 + GST
    for services (paid on the 20th, except June), a subcontractor bills 300 + GST (paid on the
    25th, except June), bank fees 10 (input-taxed). March: a 100 + GST credit note before payment.

        Sales 4100        12 x 1,000 - 100                       = 11,900.00 credit
        GST 2100          collected 1,200 - 10; paid 360 + 200    =    630.00 credit
        Contractors 6650  12 x 300                                =  3,600.00 debit
        Bank fees 6050    12 x 10                                 =    120.00 debit
        Equipment 1500                                            =  2,000.00 debit
        Capital 3000                                              =  5,000.00 credit
        Receivable 1100   June invoice                            =  1,100.00 debit
        Payable 2000      June bill                               =    330.00 credit
        Bank 1000         5,000 - 2,200 + 11,990 - 3,630 - 120    = 11,040.00 debit
    """
    books = Books(client, auth)
    books.call("POST", "/setup", {"name": "Harbour Plumbing", "country": "AU", "tax_registered": True})
    customer = books.contact("Mrs Smith")
    supplier = books.contact("Joe's Electrical", "supplier")
    books.money("in", "2025-07-01", "3000", "5000.00", description="Owner's contribution")
    books.money("out", "2025-07-02", "1500", "2200.00", description="Van fit-out")
    for year, month in months(2025, 7):
        day = f"{year}-{month:02d}"
        invoice = books.document(
            "invoices",
            customer,
            f"{day}-05",
            [{"description": "Maintenance", "unit_price": "1000", "account": "4100"}],
        )
        if month == 3:
            books.document(
                "credit-notes",
                customer,
                f"{day}-06",
                [{"description": "Discount", "unit_price": "100", "account": "4100"}],
                related_id=invoice["id"],
            )
        bill = books.document(
            "bills",
            supplier,
            f"{day}-10",
            [{"description": "Subcontract", "unit_price": "300", "account": "6650"}],
            reference=f"JE-{day}",
        )
        if month != 6:
            paid = books.pay("invoices", invoice, f"{day}-20")
            assert paid["status"] == "paid"
            books.pay("bills", bill, f"{day}-25")
        books.money("out", f"{day}-28", "6050", "10.00", description="Bank fees")

    assert books.trial_balance("2026-06-30") == {
        "1000": "11040.00",
        "1100": "1100.00",
        "1500": "2000.00",
        "2000": "-330.00",
        "2100": "-630.00",
        "3000": "-5000.00",
        "4100": "-11900.00",
        "6050": "120.00",
        "6650": "3600.00",
    }
    owed = books.call("GET", "/reports/aged-receivables?as_at=2026-06-30")
    assert owed["totals"]["total"] == "1100.00" and owed["totals"]["1-30"] == "1100.00"
    owing = books.call("GET", "/reports/aged-payables?as_at=2026-06-30")
    assert owing["totals"]["total"] == "330.00" and owing["totals"]["1-30"] == "330.00"
    numbers = [d["number"] for d in books.call("GET", "/invoices?limit=200")["data"]]
    assert sorted(numbers) == [f"INV-{n:04d}" for n in range(1, 13)]
    books.sound()


def test_new_zealand_business_year(client: TestClient, auth: Headers) -> None:
    """Kowhai Cafe, GST-registered, April 2025 to March 2026. Prices include GST.

    Each month: cash sales of 575 incl GST, and rent billed at 230 incl GST, paid. December's
    rent comes with a 23 incl GST supplier credit, so 207 is paid. Interest of 15 twice (exempt).

        Sales 4000      12 x 500                        = 6,000.00 credit
        Interest 4200   2 x 15                          =    30.00 credit
        Rent 6300       12 x 200 - 20                   = 2,380.00 debit
        GST 2100        900 collected - (360 - 3) paid  =   543.00 credit
        Bank 1000       6,900 + 30 - (11 x 230 + 207)   = 4,193.00 debit
    """
    books = Books(client, auth)
    books.call("POST", "/setup", {"name": "Kowhai Cafe", "country": "NZ", "tax_registered": True})
    landlord = books.contact("Harbour Properties", "supplier")
    for year, month in months(2025, 4):
        day = f"{year}-{month:02d}"
        books.money("in", f"{day}-15", "4000", "575.00", description="Cash sales")
        bill = books.document(
            "bills",
            landlord,
            f"{day}-01",
            [{"description": "Rent", "unit_price": "230", "account": "6300"}],
            amounts="inclusive",
            reference=f"R-{day}",
        )
        if month == 12:
            credit = books.document(
                "supplier-credits",
                landlord,
                f"{day}-02",
                [{"description": "Rent reduction", "unit_price": "23", "account": "6300"}],
                amounts="inclusive",
                related_id=bill["id"],
            )
            assert credit["status"] == "used"
        books.pay("bills", bill, f"{day}-05")
    books.money("in", "2025-09-30", "4200", "15.00", description="Interest")
    books.money("in", "2026-03-31", "4200", "15.00", description="Interest")

    assert books.trial_balance("2026-03-31") == {
        "1000": "4193.00",
        "2100": "-543.00",
        "4000": "-6000.00",
        "4200": "-30.00",
        "6300": "2380.00",
    }
    books.sound()


def test_us_business_year(client: TestClient, auth: Headers) -> None:
    """Prairie Widgets, collecting sales tax at 6.25% state + 1% county, calendar 2026.

    Owner puts in 5,000. Each month: 2 widgets at 50 (taxable), paid. One 500 service job
    (not taxable). Supplies of 200 with sales tax paid (not claimable: 214.50 of cost). A
    contractor (1099) billed 2,500. The year's sales tax (12 x 7.25 = 87.00) is paid to the state.

        Sales 4000              12 x 100                          = 1,200.00 credit
        Services 4100                                             =   500.00 credit
        Supplies 6450           200 + 12.50 + 2.00                =   214.50 debit
        Contract labor 6150                                       = 2,500.00 debit
        Sales tax payable 2100  87.00 collected - 87.00 paid      =      nil
        Bank 1000               5,000 + 1,287 + 500 - 214.50 - 2,500 - 87 = 3,985.50 debit
    """
    books = Books(client, auth)
    books.call("POST", "/setup", {"name": "Prairie Widgets", "country": "US", "tax_registered": True})
    for code, rate in (("STATE", "6.25"), ("COUNTY", "1")):
        books.call("PUT", f"/tax/components/{code}/rates/2026-01-01", {"rate": rate})
    customer = books.contact("Main Street Hardware")
    supplier = books.contact("Office Depot", "supplier")
    contractor = books.contact("Sam Builder", "supplier", is_1099=True, tax_id="12-3456789")
    books.money("in", "2026-01-01", "3000", "5000.00", description="Owner's contribution", tax_code="NT")
    for year, month in months(2026, 1):
        invoice = books.document(
            "invoices",
            customer,
            f"{year}-{month:02d}-05",
            [{"description": "Widget", "quantity": "2", "unit_price": "50", "account": "4000"}],
        )
        assert invoice["total"] == "107.25"
        books.pay("invoices", invoice, f"{year}-{month:02d}-15")
    service = books.document(
        "invoices",
        customer,
        "2026-06-01",
        [{"description": "Installation", "unit_price": "500", "account": "4100"}],
    )
    books.pay("invoices", service, "2026-06-10")
    supplies = books.document(
        "bills",
        supplier,
        "2026-03-01",
        [{"description": "Supplies", "unit_price": "200", "account": "6450", "tax_code": "TAX"}],
        reference="OD-1",
    )
    assert supplies["total"] == "214.50" and supplies["tax"] == "0.00"  # sales tax paid is part of the cost
    books.pay("bills", supplies, "2026-03-05")
    labor = books.document(
        "bills",
        contractor,
        "2026-08-01",
        [{"description": "Shelving", "unit_price": "2500", "account": "6150"}],
        reference="SB-7",
    )
    books.pay("bills", labor, "2026-08-10")
    books.money("out", "2026-12-31", "2100", "87.00", description="Sales tax to the state", tax_code="NT")

    assert books.trial_balance("2026-12-31") == {
        "1000": "3985.50",
        "3000": "-5000.00",
        "4000": "-1200.00",
        "4100": "-500.00",
        "6150": "2500.00",
        "6450": "214.50",
    }
    books.sound()


def test_australian_club_year(client: TestClient, auth: Headers) -> None:
    """Harbour Tennis Club, not registered for GST, July 2025 to June 2026.

    30 memberships at 120; three 100 donations; a raffle raising 850; a 2,000 council grant
    (invoiced and paid). Court hire 1,200, balls 345.60, insurance 480.

        Income       3,600 + 300 + 850 + 2,000 = 6,750.00 credit
        Expenditure  1,200 + 345.60 + 480      = 2,025.60 debit
        Bank 1000    6,750 - 2,025.60          = 4,724.40 debit
    """
    books = Books(client, auth)
    books.call("POST", "/setup", {"name": "Harbour Tennis Club", "entity_type": "club", "country": "AU"})
    council = books.contact("City Council")
    for member in range(30):
        books.money(
            "in", f"2025-07-{1 + member % 28:02d}", "4400", "120.00", description=f"Membership {member + 1}"
        )
    for month in (8, 12, 4):
        year = 2025 if month > 6 else 2026
        books.money("in", f"{year}-{month:02d}-10", "4500", "100.00", description="Donation")
    books.money("in", "2025-11-20", "4600", "850.00", description="Raffle")
    grant = books.document(
        "invoices",
        council,
        "2025-09-01",
        [{"description": "Community grant", "unit_price": "2000", "account": "4700"}],
    )
    assert grant["tax"] == "0.00"
    books.pay("invoices", grant, "2025-10-01")
    books.money("out", "2025-07-15", "6300", "1200.00", description="Court hire")
    books.money("out", "2025-08-02", "6250", "345.60", description="Tennis balls")
    books.money("out", "2025-07-20", "6150", "480.00", description="Insurance")

    assert books.trial_balance("2026-06-30") == {
        "1000": "4724.40",
        "4400": "-3600.00",
        "4500": "-300.00",
        "4600": "-850.00",
        "4700": "-2000.00",
        "6150": "480.00",
        "6250": "345.60",
        "6300": "1200.00",
    }
    books.sound()


def test_duplicate_supplier_bill_is_caught(client: TestClient, auth: Headers) -> None:
    books = Books(client, auth)
    books.call("POST", "/setup", {"name": "X", "country": "AU", "tax_registered": True})
    supplier = books.contact("Joe's Electrical", "supplier")
    body = {
        "contact_id": supplier,
        "date": "2026-07-01",
        "reference": "JE-100",
        "lines": [{"unit_price": "10", "account": "6250"}],
    }
    books.call("POST", "/bills", body)
    duplicate = books.call("POST", "/bills", body, status=409)
    assert duplicate["type"].endswith("duplicate-bill")
