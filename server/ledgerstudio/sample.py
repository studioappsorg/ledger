"""A sample company: six months of a small plumbing business, in every part of the app, so a new
user can see how things are set up and used before entering their own.

It's built through the app's own API (the same calls the web app makes), so everything in it
is ordinary data: it balances, it's in the audit trail, and it can be changed or deleted. The
dates are relative to the day it's made, so it always looks current: an opening balance six
months back, invoices and bills each month (most paid, a few late), quotes, a credit, direct
receipts and spending, a bank statement partly reconciled with a rule, inbox items waiting, a
repeating invoice and bill, depreciation journals, its own invoice design, and the GST period
before last locked as if filed.
"""

from __future__ import annotations

import calendar
import csv
import io
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date as Date
from datetime import timedelta
from decimal import Decimal
from typing import Any

from fpdf import FPDF

Call = Callable[..., Any]
"""call(method, path, json=None, files=None, data=None) -> the decoded JSON reply (or None)."""

COUNTRIES = ("AU", "NZ", "GB", "US", "CA")


@dataclass(frozen=True)
class Locale:
    name: str
    address: str
    number: str
    phone: str
    payment: str
    region: str | None = None
    city: str = "Fremantle"


LOCALES = {
    "AU": Locale(
        "Harbour Plumbing (sample)",
        "12 Wharf Street\nFremantle WA 6160",
        "51 824 753 556",
        "08 9335 0000",
        "BSB 016-002  Account 1234 5678\nPlease use the invoice number as the reference.",
    ),
    "NZ": Locale(
        "Harbour Plumbing (sample)",
        "12 Quay Street\nAuckland 1010",
        "123-456-789",
        "09 300 0000",
        "Bank account 12-3456-0123456-00\nPlease use the invoice number as the reference.",
        city="Auckland",
    ),
    "GB": Locale(
        "Harbour Plumbing (sample)",
        "12 Dock Road\nBristol BS1 4RW",
        "GB 123 4567 89",
        "0117 900 0000",
        "Sort code 12-34-56  Account 12345678\nPlease use the invoice number as the reference.",
        city="Bristol",
    ),
    "US": Locale(
        "Harbor Plumbing (sample)",
        "12 Pier Street\nGalveston TX 77550",
        "12-3456789",
        "(409) 555-0100",
        "ACH: routing 111000025, account 123456789\nPlease use the invoice number as the reference.",
        region="TX",
        city="Galveston",
    ),
    "CA": Locale(
        "Harbour Plumbing (sample)",
        "12 Front Street\nToronto ON M5J 2N1",
        "123456789 RT0001",
        "416-555-0100",
        "E-transfer to accounts@harbour.example\nPlease use the invoice number as the reference.",
        region="ON",
        city="Toronto",
    ),
}

CUSTOMERS = [
    ("Coastal Cafe", "accounts@coastalcafe.example", "4 Marine Parade"),
    ("Jenny Nguyen", "jenny.nguyen@example.com", "27 Banksia Street"),
    ("Bayview Strata", "manager@bayviewstrata.example", "Level 1, 88 Ocean Drive"),
    ("Riverside Dental", "admin@riversidedental.example", "3/150 River Road"),
    ("Tom and Ana Rossi", "rossi.family@example.com", "9 Gull Court"),
    ("Seaside Bowls Club", "treasurer@seasidebowls.example", "1 Green Lane"),
]
SUPPLIERS = [
    ("Coastline Plumbing Supplies", "orders@coastlinesupplies.example"),
    ("Metro Fuel", ""),
    ("TelcoOne", "billing@telcoone.example"),
    ("Harbourside Properties", "rent@harbourside.example"),
    ("Anchor Insurance", "policies@anchorinsurance.example"),
]


ITEMS = {
    "CALLOUT": ("Call-out fee", "95.00"),
    "LABOUR": ("Labour (per hour)", "110.00"),
    "HWS": ("Hot water system, 250L electric", "1450.00"),
    "TAP": ("Mixer tap, chrome", "180.00"),
}


def priced(lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Lines for items: the item's price, and its name when there's no description."""
    out = []
    for line in lines:
        if line.get("item"):
            name, price = ITEMS[line["item"]]
            line = {"unit_price": price, **line, "description": line.get("description") or name}
        out.append(line)
    return out


def _money(value: Decimal) -> str:
    return f"{value.quantize(Decimal('0.01'))}"


def add_months(day: Date, months: int) -> Date:
    year, month = divmod(day.month - 1 + months, 12)
    year += day.year
    return Date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def receipt_pdf(title: str, lines: list[tuple[str, str]], total: str) -> bytes:
    """A small receipt, as if photographed or downloaded from a supplier."""
    doc = FPDF(format=(80, 140))
    doc.set_margins(6, 6, 6)
    doc.add_page()
    doc.set_font("Helvetica", "B", 12)
    doc.multi_cell(0, 6, title, align="C", new_x="LMARGIN", new_y="NEXT")
    doc.set_font("Helvetica", "", 8)
    doc.cell(0, 5, "TAX INVOICE / RECEIPT", align="C", new_x="LMARGIN", new_y="NEXT")
    doc.ln(3)
    for what, amount in lines:
        doc.cell(48, 5, what)
        doc.cell(0, 5, amount, align="R", new_x="LMARGIN", new_y="NEXT")
    doc.ln(2)
    doc.set_font("Helvetica", "B", 9)
    doc.cell(48, 6, "TOTAL")
    doc.cell(0, 6, total, align="R", new_x="LMARGIN", new_y="NEXT")
    doc.set_font("Helvetica", "", 7)
    doc.ln(3)
    doc.multi_cell(0, 4, "Paid by card. Thank you!", align="C")
    return bytes(doc.output())


@dataclass
class Builder:
    call: Call
    country: str
    today: Date
    accounts: dict[str, dict[str, Any]] = field(default_factory=dict)
    contacts: dict[str, str] = field(default_factory=dict)
    bank_moves: list[tuple[str, str, Decimal]] = field(default_factory=list)
    """(date, description, signed amount) for everything that went through the bank."""
    insurance: dict[str, Any] = field(default_factory=dict)

    # -- helpers -------------------------------------------------------------------------

    def day(self, back: int) -> str:
        return (self.today - timedelta(days=back)).isoformat()

    def account(self, *names: str) -> str:
        for name in names:
            found = self.accounts.get(name.lower())
            if found:
                return str(found["id"])
        raise LookupError(f"No account named any of {names}")

    def bank(self) -> str:
        return str(next(a for a in self.accounts.values() if a["bank"])["id"])

    def moved(self, when: str, what: str, amount: Decimal) -> None:
        self.bank_moves.append((when, what, amount))

    def invoice(
        self, who: str, when: str, lines: list[dict[str, Any]], *, approve: bool = True, reference: str = ""
    ) -> dict[str, Any]:
        draft = self.call(
            "POST",
            "/invoices",
            {"contact_id": self.contacts[who], "date": when, "reference": reference, "lines": priced(lines)},
        )
        return dict(self.call("POST", f"/invoices/{draft['id']}/approve")) if approve else dict(draft)

    def bill(self, who: str, when: str, lines: list[dict[str, Any]], reference: str = "") -> dict[str, Any]:
        draft = self.call(
            "POST",
            "/bills",
            {"contact_id": self.contacts[who], "date": when, "reference": reference, "lines": lines},
        )
        return dict(self.call("POST", f"/bills/{draft['id']}/approve"))

    def pay(self, kind: str, doc: dict[str, Any], when: str, amount: str | None = None) -> None:
        body: dict[str, Any] = {"date": when, "bank_account": self.bank()}
        if amount:
            body["amount"] = amount
        self.call("POST", f"/{kind}/{doc['id']}/payments", body)
        paid = Decimal(amount or doc["balance"])
        who = doc["contact"]["name"]
        self.moved(
            when,
            f"{'Deposit' if kind == 'invoices' else 'Payment'} {who}",
            paid if kind == "invoices" else -paid,
        )

    def money(
        self,
        direction: str,
        when: str,
        account: str,
        amount: str,
        description: str,
        contact: str | None = None,
        tax_code: str | None = None,
    ) -> dict[str, Any]:
        line: dict[str, Any] = {"account": account, "amount": amount, "description": description}
        if tax_code is not None:
            line["tax_code"] = tax_code
        made = self.call(
            "POST",
            "/transactions",
            {
                "direction": direction,
                "date": when,
                "bank_account": self.bank(),
                "contact_id": self.contacts.get(contact) if contact else None,
                "description": description,
                "lines": [line],
            },
        )
        signed = Decimal(made["total"])
        self.moved(when, description, signed if direction == "in" else -signed)
        return dict(made)

    # -- the story ------------------------------------------------------------------------

    def build(self) -> None:
        here = LOCALES[self.country]
        self.call(
            "POST",
            "/setup",
            {"name": here.name, "country": self.country, "tax_registered": True, "region": here.region},
        )
        self.call(
            "PATCH",
            "/organisation",
            {
                "address": here.address,
                "business_number": here.number,
                "phone": here.phone,
                "email": "office@harbourplumbing.example",
                "payment_details": here.payment,
                "payment_terms_days": 14,
            },
        )
        self._accounts()
        self._contacts_and_items(here)
        start = add_months(self.today.replace(day=1), -6)
        self._opening(start)
        self._months(start)
        self._quotes_and_credits()
        self._journals(start)
        self._repeats()
        self._bank()
        self._inbox_and_attachments()
        self._design()
        self._lock()

    def _accounts(self) -> None:
        listed = self.call("GET", "/accounts")["data"]
        codes = {a["code"] for a in listed}

        def free(*options: str) -> str:
            return next(c for c in options if c not in codes)

        for body in (
            {"code": free("6900", "6950", "6990"), "name": "Depreciation", "type": "expense"},
            {
                "code": free("1550", "1590", "1599"),
                "name": "Accumulated depreciation",
                "type": "asset",
                "description": "Wear and tear on the equipment so far (a negative asset).",
            },
        ):
            self.call("POST", "/accounts", body)
        self.accounts = {a["name"].lower(): a for a in self.call("GET", "/accounts")["data"]}

    def _contacts_and_items(self, here: Locale) -> None:
        for name, email, street in CUSTOMERS:
            made = self.call(
                "POST",
                "/contacts",
                {"name": name, "kind": "customer", "email": email, "address": f"{street}\n{here.city}"},
            )
            self.contacts[name] = made["id"]
        for name, email in SUPPLIERS:
            made = self.call("POST", "/contacts", {"name": name, "kind": "supplier", "email": email})
            self.contacts[name] = made["id"]
        services = self.account("Services income")
        sales = self.account("Sales")
        cost = self.account("Cost of goods sold")
        for body in (
            {"code": "CALLOUT", "name": "Call-out fee", "sale_price": "95.00", "sale_account": services},
            {"code": "LABOUR", "name": "Labour (per hour)", "sale_price": "110.00", "sale_account": services},
            {
                "code": "HWS",
                "name": "Hot water system, 250L electric",
                "kind": "product",
                "sale_price": "1450.00",
                "sale_account": sales,
                "purchase_price": "980.00",
                "purchase_account": cost,
            },
            {
                "code": "TAP",
                "name": "Mixer tap, chrome",
                "kind": "product",
                "sale_price": "180.00",
                "sale_account": sales,
                "purchase_price": "95.00",
                "purchase_account": cost,
            },
        ):
            self.call("POST", "/items", body)

    def _opening(self, start: Date) -> None:
        """Switched over from a spreadsheet at the start: bank, van and tools, a loan, tax owed,
        two invoices still unpaid and a bill still to pay."""
        self.call(
            "POST",
            "/opening-balances",
            {
                "switch_date": start.isoformat(),
                "lines": [
                    {"account": self.bank(), "debit": "15000.00"},
                    {"account": self.account("Equipment"), "debit": "18000.00"},
                    {"account": self.account("Loans"), "credit": "9000.00"},
                    {"account": self._tax_account(), "credit": "1150.00"},
                    {"account": self.account("Owner's capital"), "credit": "26280.00"},
                ],
                "invoices": [
                    {
                        "contact": "Coastal Cafe",
                        "number": "1187",
                        "date": (start - timedelta(days=20)).isoformat(),
                        "due_date": (start - timedelta(days=6)).isoformat(),
                        "amount": "1320.00",
                    },
                    {
                        "contact": "Bayview Strata",
                        "number": "1191",
                        "date": (start - timedelta(days=9)).isoformat(),
                        "due_date": (start + timedelta(days=5)).isoformat(),
                        "amount": "2750.00",
                    },
                ],
                "bills": [
                    {
                        "contact": "Coastline Plumbing Supplies",
                        "number": "CS-4410",
                        "date": (start - timedelta(days=12)).isoformat(),
                        "due_date": (start + timedelta(days=18)).isoformat(),
                        "amount": "640.00",
                    }
                ],
                "lock": False,
            },
        )
        # The cafe paid soon after; the supplier got paid too. Bayview's is still unpaid.
        coastal = self._find("invoices", "1187")
        self.pay("invoices", coastal, (start + timedelta(days=8)).isoformat())
        supplies = self._find("bills", "CS-4410")
        self.pay("bills", supplies, (start + timedelta(days=15)).isoformat())
        # Last period's tax, paid to the tax office.
        self.money(
            "out",
            (start + timedelta(days=24)).isoformat(),
            self._tax_account(),
            "1150.00",
            "Tax payment for last period",
            tax_code="",
        )

    def _tax_account(self) -> str:
        return self.account("GST", "VAT", "Sales tax payable", "GST/HST payable")

    def _find(self, path: str, number: str) -> dict[str, Any]:
        """An invoice or bill by its number, or its supplier's reference."""
        for doc in self.call("GET", f"/{path}?limit=200")["data"]:
            if number in (doc["number"], doc.get("reference")):
                return dict(doc)
        raise LookupError(f"No {path} numbered {number}")

    def _months(self, start: Date) -> None:
        jobs = [
            ("Coastal Cafe", [("CALLOUT", 1), ("LABOUR", 3)], "Blocked grease trap"),
            ("Jenny Nguyen", [("CALLOUT", 1), ("HWS", 1), ("LABOUR", 4)], "Hot water system replaced"),
            ("Riverside Dental", [("LABOUR", 6), ("TAP", 2)], "Surgery taps replaced"),
            (
                "Tom and Ana Rossi",
                [("CALLOUT", 1), ("LABOUR", 5), ("TAP", 1)],
                "Kitchen and laundry plumbing",
            ),
            ("Seaside Bowls Club", [("LABOUR", 14)], "Clubhouse bathroom refit, stage 1"),
            ("Bayview Strata", [("CALLOUT", 1), ("LABOUR", 6), ("TAP", 1)], "Unit 4 burst pipe"),
            ("Coastal Cafe", [("LABOUR", 8)], "New bar sink and grease arrestor"),
        ]
        rent = self.account("Rent")
        phone = self.account("Telephone and internet")
        motor = self.account("Motor vehicle", "Car and truck expenses")
        fees = self.account("Bank fees")
        interest = self.account("Interest income", "Other income")
        drawings = self.account("Owner's drawings", "Owner's draws")
        cost = self.account("Cost of goods sold")
        n = 0
        for month in range(7):  # six full months and this one so far
            first = add_months(start, month)
            for job in range(3):
                who, items, what = jobs[n % len(jobs)]
                n += 1
                when = first + timedelta(days=4 + job * 9)
                if when >= self.today:
                    continue
                lines = [{"item": code, "quantity": str(qty), "description": ""} for code, qty in items]
                lines[0]["description"] = what
                doc = self.invoice(who, when.isoformat(), lines)
                age = (self.today - when).days
                late_payer = who in ("Riverside Dental",) and age < 75
                if age > 18 and not late_payer:
                    self.pay("invoices", doc, (when + timedelta(days=8 + n % 9)).isoformat())
                elif 6 < age <= 18 and not late_payer and who != "Seaside Bowls Club":
                    self.pay("invoices", doc, self.day(2))  # paid this week
                elif age > 20 and who == "Seaside Bowls Club":
                    half = _money(Decimal(doc["total"]) / 2)
                    self.pay("invoices", doc, (when + timedelta(days=14)).isoformat(), half)
                if any(code == "HWS" for code, _ in items):
                    supply = self.bill(
                        "Coastline Plumbing Supplies",
                        (when - timedelta(days=2)).isoformat(),
                        [{"description": "Hot water system, 250L", "unit_price": "980.00", "account": cost}],
                        reference=f"CS-{4500 + n}",
                    )
                    if age > 25:
                        self.pay("bills", supply, (when + timedelta(days=20)).isoformat())
            if month == 1:  # the van's insurance, once a year
                self.insurance = self.money(
                    "out",
                    (first + timedelta(days=9)).isoformat(),
                    self.account("Insurance"),
                    "1386.00",
                    "Anchor Insurance: van and public liability",
                    "Anchor Insurance",
                )
            # The month's overheads.
            rent_bill = self.bill(
                "Harbourside Properties",
                first.isoformat(),
                [
                    {
                        "description": "Workshop rent for {month}".replace(
                            "{month}", first.strftime("%B %Y")
                        ),
                        "unit_price": "1500.00",
                        "account": rent,
                    }
                ],
                reference=f"R-{first.strftime('%y%m')}",
            )
            if first + timedelta(days=7) < self.today - timedelta(days=14):  # this month's still to pay
                self.pay("bills", rent_bill, (first + timedelta(days=7)).isoformat())
            telco_day = first + timedelta(days=19)
            if telco_day < self.today:
                telco = self.bill(
                    "TelcoOne",
                    telco_day.isoformat(),
                    [{"description": "Mobile and internet", "unit_price": "109.09", "account": phone}],
                    reference=f"T{first.strftime('%y%m')}88",
                )
                if telco_day + timedelta(days=14) < self.today - timedelta(days=30):
                    self.pay("bills", telco, (telco_day + timedelta(days=14)).isoformat())
            for week in (3, 17):
                fuel_day = first + timedelta(days=week)
                if fuel_day < self.today - timedelta(days=50):  # recent fuel comes from the bank feed's rule
                    self.money(
                        "out",
                        fuel_day.isoformat(),
                        motor,
                        str(Decimal("88.40") + week),
                        "Metro Fuel",
                        "Metro Fuel",
                    )
            month_end = add_months(first, 1) - timedelta(days=1)
            if month_end < self.today:
                self.money("out", month_end.isoformat(), fees, "15.00", "Account keeping fee", tax_code="")
                self.money("in", month_end.isoformat(), interest, "3.85", "Interest", tax_code="")
                self.money(
                    "out",
                    (month_end - timedelta(days=1)).isoformat(),
                    drawings,
                    "1500.00",
                    "Owner's drawings",
                    tax_code="",
                )

    def _quotes_and_credits(self) -> None:
        def quote(who: str, back: int, lines: list[dict[str, Any]]) -> dict[str, Any]:
            draft = self.call(
                "POST",
                "/quotes",
                {"contact_id": self.contacts[who], "date": self.day(back), "lines": priced(lines)},
            )
            return dict(draft)

        refit = quote(
            "Seaside Bowls Club",
            12,
            [
                {"description": "Clubhouse bathroom refit, stage 2", "item": "LABOUR", "quantity": "16"},
                {"item": "TAP", "quantity": "4"},
            ],
        )
        self.call("POST", f"/quotes/{refit['id']}/accept")
        made = self.call("POST", f"/quotes/{refit['id']}/convert", {"date": self.day(10)})
        self.call("POST", f"/invoices/{made['id']}/approve")
        quote(
            "Riverside Dental",
            5,
            [{"description": "Annual backflow testing", "item": "LABOUR", "quantity": "3"}],
        )
        declined = quote(
            "Tom and Ana Rossi", 40, [{"description": "Second bathroom", "item": "LABOUR", "quantity": "20"}]
        )
        self.call("POST", f"/quotes/{declined['id']}/decline")
        # A goodwill credit for Jenny, used against an unpaid invoice.
        draft = self.call(
            "POST",
            "/invoices",
            {
                "contact_id": self.contacts["Jenny Nguyen"],
                "date": self.day(9),
                "lines": priced(
                    [{"item": "CALLOUT", "description": "Pressure relief valve dripping"}, {"item": "LABOUR"}]
                ),
            },
        )
        invoice = self.call("POST", f"/invoices/{draft['id']}/approve")
        credit = self.call(
            "POST",
            "/credit-notes",
            {
                "contact_id": self.contacts["Jenny Nguyen"],
                "date": self.day(8),
                "lines": [
                    {
                        "description": "Call-out fee waived (return visit)",
                        "unit_price": "95.00",
                        "account": self.account("Services income"),
                    }
                ],
            },
        )
        credit = self.call("POST", f"/credit-notes/{credit['id']}/approve")
        self.call("POST", f"/credit-notes/{credit['id']}/apply", {"document_id": invoice["id"]})
        # One left as a draft to finish.
        self.invoice(
            "Coastal Cafe",
            self.day(1),
            [{"item": "CALLOUT", "description": "Dishwasher not draining"}],
            approve=False,
        )

    def _journals(self, start: Date) -> None:
        for quarter_end in (add_months(start, 2), add_months(start, 5)):
            end = add_months(quarter_end.replace(day=1), 1) - timedelta(days=1)
            if end >= self.today:
                continue
            self.call(
                "POST",
                "/journal",
                {
                    "date": end.isoformat(),
                    "memo": "Depreciation for the quarter (van and tools)",
                    "lines": [
                        {"account": self.account("Depreciation"), "debit": "750.00"},
                        {"account": self.account("Accumulated depreciation"), "credit": "750.00"},
                    ],
                },
            )

    def _repeats(self) -> None:
        next_month = add_months(self.today.replace(day=1), 1)
        maintenance = self.invoice(
            "Bayview Strata",
            self.day(16),
            [
                {
                    "description": "Monthly maintenance contract, {month}",
                    "unit_price": "385.00",
                    "account": self.account("Services income"),
                }
            ],
        )
        self.call(
            "POST",
            "/repeats",
            {
                "document_id": maintenance["id"],
                "name": "Bayview Strata maintenance",
                "start_date": next_month.isoformat(),
                "action": "approve",
            },
        )
        rent = self._find("bills", f"R-{add_months(self.today.replace(day=1), 0).strftime('%y%m')}")
        self.call(
            "POST",
            "/repeats",
            {
                "document_id": rent["id"],
                "name": "Workshop rent",
                "start_date": next_month.isoformat(),
                "action": "approve",
            },
        )

    def _bank(self) -> None:
        """The last seven weeks of the bank statement: most lines match what's recorded, fuel is
        picked up by a rule, and two are left to sort out."""
        since = self.day(49)
        lines = [(d, w, a) for d, w, a in self.bank_moves if d >= since]
        extra = [
            (self.day(30), "METRO FUEL 0412 FREMANTLE", Decimal("-92.15")),
            (self.day(16), "METRO FUEL 0412 FREMANTLE", Decimal("-87.60")),
            (self.day(6), "OFFICEWORKS 0391", Decimal("-64.90")),
            (self.day(3), "TRANSFER FROM J NGUYEN", Decimal("100.00")),
        ]
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(["Date", "Description", "Amount"])
        for when, what, amount in sorted(lines + extra):
            writer.writerow([when, what.upper(), _money(amount)])
        bank = self.bank()
        self.call(
            "POST",
            f"/bank-accounts/{bank}/import",
            files={"file": ("statement.csv", buffer.getvalue().encode(), "text/csv")},
        )
        self.call(
            "POST",
            "/bank-rules",
            {
                "contains": "METRO FUEL",
                "direction": "out",
                "account": self.account("Motor vehicle", "Car and truck expenses"),
                "contact_id": self.contacts["Metro Fuel"],
                "description": "Fuel",
            },
        )
        used: set[str] = set()
        for line in self.call("GET", f"/bank-lines?bank_account={bank}&status=unmatched&limit=500")["data"]:
            suggested = line.get("suggestions", [])
            match = next((s for s in suggested if s["action"] == "match" and s["id"] not in used), None)
            if match:
                used.add(match["id"])
                self.call(
                    "POST", f"/bank-lines/{line['id']}/match", {"type": match["type"], "id": match["id"]}
                )
        self.call("POST", f"/bank-accounts/{bank}/apply-rules")

    def _inbox_and_attachments(self) -> None:
        receipt = receipt_pdf(
            "OFFICEWORKS", [("Printer paper A4", "12.90"), ("Ink cartridges", "52.00")], "64.90"
        )
        self.call(
            "POST",
            "/inbox",
            files={"files": ("officeworks-receipt.pdf", receipt, "application/pdf")},
            data={"note": "Receipt from the bank statement, still to record"},
        )
        quote_pdf = receipt_pdf(
            "COASTLINE PLUMBING SUPPLIES", [("Gas HWS 26L (quote)", "1,690.00")], "1,690.00"
        )
        self.call(
            "POST",
            "/inbox",
            files={"files": ("coastline-quote.pdf", quote_pdf, "application/pdf")},
            data={"note": "Supplier's price for the Rossi job"},
        )
        policy = receipt_pdf("ANCHOR INSURANCE", [("Van and public liability", "1,386.00")], "1,386.00")
        self.call(
            "POST",
            "/attachments",
            files={"file": ("insurance-policy.pdf", policy, "application/pdf")},
            data={"object_type": "transaction", "object_id": self.insurance["id"]},
        )

    def _design(self) -> None:
        made = self.call("POST", "/layouts", {"name": "Harbour look", "starter": "modern"})
        for kind in ("invoice", "quote", "credit_note"):
            self.call("PUT", f"/layouts/use/{kind}", {"layout_id": made["id"]})

    def _lock(self) -> None:
        """Lock the tax quarter before last, as if its return had been filed."""
        quarter_start = Date(self.today.year, ((self.today.month - 1) // 3) * 3 + 1, 1)
        locked = add_months(quarter_start, -3) - timedelta(days=1)
        self.call("PUT", "/organisation/lock", {"locked_through": locked.isoformat()})


def build(call: Call, country: str, today: Date | None = None) -> None:
    if country not in COUNTRIES:
        raise ValueError(f"Sample companies are available for {', '.join(COUNTRIES)}")
    Builder(call, country, today or Date.today()).build()


def make(app: Any, settings: Any, main: Any, user_id: str, country: str) -> str:
    """A new set of books, owned by `user_id`, filled with the sample company; returns its id.
    Built through the app's own API, signed in as that person on the new books."""
    from fastapi.testclient import TestClient

    from . import accounts, audit, entities
    from .db import transaction
    from .errors import ProblemError

    entity_id = entities.create(settings, main, user_id, LOCALES[country].name)
    with transaction(main):
        main.execute("UPDATE entities SET sample = 1 WHERE id = ?", (entity_id,))
        token = accounts.start_session(main, user_id)
        session = accounts.load_session(main, token)
        assert session is not None
        accounts.open_entity(main, session.token_hash, user_id, entity_id)
    client = TestClient(app, base_url="https://localhost")
    client.cookies.set(accounts.SESSION_COOKIE, token)
    try:
        headers = {
            "X-CSRF-Token": client.get("/api/v1/auth/me").json()["csrf_token"],
            "User-Agent": "Sample company",
        }

        def call(method: str, path: str, json: Any = None, files: Any = None, data: Any = None) -> Any:
            response = client.request(
                method, "/api/v1" + path, json=json, files=files, data=data, headers=headers
            )
            if response.status_code >= 400:
                problem = response.json() if response.content else {}
                raise ProblemError(
                    500,
                    "sample-failed",
                    "The sample company couldn't be made",
                    f"{method} {path}: {problem.get('title', response.status_code)}."
                    f" {problem.get('detail') or ''} {problem.get('errors') or ''}",
                )
            return response.json() if response.content else None

        build(call, country)
    except Exception:
        with transaction(main):
            accounts.end_session(main, token)
        entities.delete(settings, main, entity_id)
        raise
    with transaction(main):
        accounts.end_session(main, token)
        audit.record_main(
            main,
            None,
            "entity.sample",
            "entity",
            entity_id,
            entity_id=entity_id,
            who="LedgerStudio",
            after={"country": country},
        )
    return entity_id
