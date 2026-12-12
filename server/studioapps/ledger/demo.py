"""The Demo module's sample business (StudioHub README "Demo accounts"; the format is
studioappsorg/demo docs/formats/ledger.md, format 1).

StudioHub calls `GET /_studio/accounts/{a}/demo` (is the account empty?) and
`POST /_studio/accounts/{a}/demo/load`. Ledger is double-entry, so the sample books aren't written
into the database directly: like the sample company (sample.py), they're built through Ledger's own
API, signed in as the studio's manager on new books, in date order. Everything balances, is in the
audit trail and can be changed. Nothing is emailed. On a reset (`replace`) every set of books in the
account goes first; it's a demo account, so there's nothing real in it.
"""

from __future__ import annotations

import csv
import io
import shutil
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from functools import partial
from typing import Any

from .config import Settings
from .db import connect, transaction

FORMAT = 1

Call = Callable[..., Any]
"""call(method, path, json=None, files=None, data=None) -> the decoded JSON reply (or None)."""


class DemoError(ValueError):
    """The document can't be loaded; the message says why."""


# ---------------------------------------------------------------------------
# Is the account empty? Emptying it for a reset.


def _has_records(settings: Settings, entity_id: str) -> bool:
    path = settings.book(entity_id).database_path
    if not path.exists():
        return False
    conn = connect(path)
    try:
        for table in ("contacts", "documents", "journal_entries", "transactions"):
            if conn.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone():
                return True
        return False
    finally:
        conn.close()


def is_empty(settings: Settings, main: sqlite3.Connection, account_id: str) -> bool:
    """No books with anything in them. Sample companies (made to explore) don't count."""
    rows = main.execute("SELECT id, sample FROM entities WHERE account_id = ?", (account_id,)).fetchall()
    return not any(not r["sample"] and _has_records(settings, r["id"]) for r in rows)


def clear(settings: Settings, main: sqlite3.Connection, account_id: str) -> int:
    """Remove every set of books in the account, for a reset. No final backup: it's sample data,
    and a reset every night would fill the disk with copies of it."""
    ids = [r["id"] for r in main.execute("SELECT id FROM entities WHERE account_id = ?", (account_id,))]
    for entity_id in ids:
        folder = settings.book(entity_id).folder
        with transaction(main):
            main.execute("UPDATE users SET last_entity_id = NULL WHERE last_entity_id = ?", (entity_id,))
            main.execute("DELETE FROM sessions WHERE entity_id = ?", (entity_id,))
            main.execute("DELETE FROM entities WHERE id = ?", (entity_id,))
        shutil.rmtree(folder, ignore_errors=True)
    settings.forget_places()
    return len(ids)


# ---------------------------------------------------------------------------
# Building the books


def _money(value: Decimal) -> str:
    return f"{value.quantize(Decimal('0.01'))}"


@dataclass
class Loader:
    call: Call
    records: dict[str, Any]
    accounts: dict[str, str] = field(default_factory=dict)
    """Account name (lower case) → id."""
    ids: dict[str, str] = field(default_factory=dict)
    balances: dict[str, Decimal] = field(default_factory=dict)
    moves: list[tuple[str, str, Decimal]] = field(default_factory=list)
    """(date, description, signed amount): everything that went through the bank."""
    counts: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    bank_id: str = ""

    def account(self, name: str) -> str:
        if name == "bank":
            return self.bank_id
        found = self.accounts.get(name.lower())
        if found is None:
            raise DemoError(f"No account called {name!r}")
        return found

    def _lines(self, lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for line in lines:
            made: dict[str, Any] = {
                "description": line.get("description", ""),
                "quantity": str(line.get("quantity", "1")),
                "unit_price": line["unit_price"],
            }
            if line.get("item"):
                made["item"] = self.ids[line["item"]]
            if line.get("account"):
                made["account"] = self.account(line["account"])
            if line.get("tax_code") is not None:
                made["tax_code"] = line["tax_code"]
            out.append(made)
        return out

    def _count(self, what: str) -> None:
        self.counts[what] = self.counts.get(what, 0) + 1

    # -- setting up -----------------------------------------------------------------

    def setup(self) -> None:
        org = self.records["organisation"]
        self.call(
            "POST",
            "/setup",
            {"name": org["name"], "country": org["country"],
             "tax_registered": bool(org.get("tax_registered")), "region": org.get("region")},
        )  # fmt: skip
        self.call(
            "PATCH",
            "/organisation",
            {k: org[k] for k in ("address", "business_number", "phone", "email", "payment_details",
                                  "payment_terms_days") if k in org},
        )  # fmt: skip
        listed = self.call("GET", "/accounts")["data"]
        codes = {a["code"] for a in listed}
        for body in self.records.get("accounts", []):
            body = {k: v for k, v in body.items() if v not in (None, "")}
            if body.get("code") in codes:
                body.pop("code")
            if any(a["name"].lower() == body["name"].lower() for a in listed):
                continue
            self.call("POST", "/accounts", body)
        listed = self.call("GET", "/accounts")["data"]
        self.accounts = {a["name"].lower(): a["id"] for a in listed}
        self.bank_id = next(a["id"] for a in listed if a.get("bank"))
        # The tax account goes by its country's name (GST, VAT…): "GST" finds it in Australia.

        for c in self.records.get("contacts", []):
            made = self.call(
                "POST",
                "/contacts",
                {"name": c["name"], "kind": c["kind"], "email": c.get("email") or "",
                 "address": c.get("address", "")},
            )  # fmt: skip
            self.ids[c["key"]] = made["id"]
        self.counts["contacts"] = len(self.records.get("contacts", []))
        for item in self.records.get("items", []):
            body = {k: v for k, v in item.items() if k != "key" and v not in (None, "")}
            for name in ("sale_account", "purchase_account"):
                if name in body:
                    body[name] = self.account(body[name])
            self.ids[item["key"]] = self.call("POST", "/items", body)["id"]
        self.counts["items"] = len(self.records.get("items", []))

        opening = self.records.get("opening")
        if opening:
            lines = []
            for line in opening["lines"]:
                made = {"account": self.account(line["account"])}
                for side in ("debit", "credit"):
                    if line.get(side):
                        made[side] = line[side]
                lines.append(made)
                if line["account"] == "bank" and line.get("debit"):
                    self.moves.append((opening["switch_date"], "Opening balance", Decimal(line["debit"])))
            self.call(
                "POST",
                "/opening-balances",
                {
                    "switch_date": opening["switch_date"],
                    "lines": lines,
                    "invoices": [],
                    "bills": [],
                    "lock": False,
                },
            )

    # -- the year, in date order ----------------------------------------------------

    def events(self) -> list[tuple[str, int, Callable[[], None]]]:
        """(date, order within the day, do it)."""
        out: list[tuple[str, int, Callable[[], None]]] = []
        for kind in ("invoices", "bills"):
            for doc in self.records.get(kind, []):
                out.append((doc["date"], 0, partial(self.document, kind, doc)))
                for payment in doc.get("payments", []):
                    out.append((payment["date"], 2, partial(self.pay, kind, doc["key"], payment)))
        for quote in self.records.get("quotes", []):
            out.append((quote["date"], 0, partial(self.quote, quote)))
            invoice = quote.get("invoice")
            if quote.get("status") == "accepted" and invoice:
                out.append((invoice["date"], 1, partial(self.convert, quote)))
                for payment in invoice.get("payments", []):
                    out.append((payment["date"], 2, partial(self.pay, "invoices", quote["key"], payment)))
        for move in self.records.get("money", []):
            out.append((move["date"], 3, partial(self.money, move)))
        for journal in self.records.get("journals", []):
            out.append((journal["date"], 4, partial(self.journal, journal)))
        return sorted(out, key=lambda e: (e[0], e[1]))

    def document(self, kind: str, doc: dict[str, Any]) -> None:
        body: dict[str, Any] = {
            "contact_id": self.ids[doc["contact"]],
            "date": doc["date"],
            "reference": doc.get("reference", ""),
            "amounts": doc.get("amounts", "inclusive"),
            "lines": self._lines(doc["lines"]),
        }
        if doc.get("due_date"):
            body["due_date"] = doc["due_date"]
        made = self.call("POST", f"/{kind}", body)
        if not doc.get("draft"):
            made = self.call("POST", f"/{kind}/{made['id']}/approve")
            self.balances[doc["key"]] = Decimal(str(made["total"]))
        self.ids[doc["key"]] = made["id"]
        self._count(kind)

    def quote(self, quote: dict[str, Any]) -> None:
        body = {
            "contact_id": self.ids[quote["contact"]],
            "date": quote["date"],
            "reference": quote.get("reference", ""),
            "amounts": quote.get("amounts", "inclusive"),
            "lines": self._lines(quote["lines"]),
        }
        made = self.call("POST", "/quotes", body)
        self.ids[f"{quote['key']}"] = made["id"]
        status = quote.get("status", "sent")
        if status in ("accepted", "declined"):
            self.call("POST", f"/quotes/{made['id']}/{'accept' if status == 'accepted' else 'decline'}")
        self._count("quotes")

    def convert(self, quote: dict[str, Any]) -> None:
        invoice = quote["invoice"]
        made = self.call("POST", f"/quotes/{self.ids[quote['key']]}/convert", {"date": invoice["date"]})
        if invoice.get("due_date"):
            draft = self.call("GET", f"/invoices/{made['id']}")
            self.call(
                "PUT",
                f"/invoices/{made['id']}",
                {"contact_id": draft["contact"]["id"], "date": invoice["date"],
                 "due_date": invoice["due_date"], "reference": quote.get("reference", ""),
                 "amounts": quote.get("amounts", "inclusive"),
                 "lines": self._lines(quote["lines"])},
            )  # fmt: skip
        approved = self.call("POST", f"/invoices/{made['id']}/approve")
        self.ids[quote["key"]] = approved["id"]
        self.balances[quote["key"]] = Decimal(str(approved["total"]))
        self._count("invoices")

    def pay(self, kind: str, key: str, payment: dict[str, Any]) -> None:
        if key not in self.balances:
            self.warnings.append(f"{key} isn't approved, so it can't be paid")
            return
        amount = Decimal(payment["amount"]) if payment.get("amount") else self.balances[key]
        if amount <= 0:
            return
        body: dict[str, Any] = {
            "date": payment["date"],
            "bank_account": self.bank_id,
            "amount": _money(amount),
        }
        self.call("POST", f"/{kind}/{self.ids[key]}/payments", body)
        self.balances[key] -= amount
        doc = next(d for d in self.records.get(kind, []) + self.records.get("quotes", []) if d["key"] == key)
        who = next((c["name"] for c in self.records.get("contacts", []) if c["key"] == doc["contact"]), "")
        if kind == "invoices":
            self.moves.append((payment["date"], f"Deposit {who}", amount))
        else:
            self.moves.append((payment["date"], f"Payment {who}", -amount))
        self._count("payments")

    def money(self, move: dict[str, Any]) -> None:
        line: dict[str, Any] = {
            "account": self.account(move["account"]),
            "amount": move["amount"],
            "description": move["description"],
        }
        if move.get("tax_code") is not None:
            line["tax_code"] = move["tax_code"]
        made = self.call(
            "POST",
            "/transactions",
            {"direction": move["direction"], "date": move["date"], "bank_account": self.bank_id,
             "contact_id": self.ids.get(move.get("contact") or ""), "description": move["description"],
             "lines": [line]},
        )  # fmt: skip
        total = Decimal(str(made["total"]))
        self.moves.append((move["date"], move["description"], total if move["direction"] == "in" else -total))
        self.ids[move["key"]] = made["id"]
        self._count("money")

    def journal(self, journal: dict[str, Any]) -> None:
        lines = []
        for line in journal["lines"]:
            made = {"account": self.account(line["account"])}
            for side in ("debit", "credit"):
                if line.get(side):
                    made[side] = line[side]
            lines.append(made)
        made_journal = self.call(
            "POST", "/journal", {"date": journal["date"], "memo": journal["memo"], "lines": lines}
        )
        self.ids[journal["key"]] = made_journal["id"] if made_journal else ""
        self._count("journals")

    # -- finishing ---------------------------------------------------------------------

    def finish(self) -> None:
        for repeat in self.records.get("repeats", []):
            if repeat["document"] not in self.ids:
                self.warnings.append(f"No document {repeat['document']} to repeat")
                continue
            self.call(
                "POST",
                "/repeats",
                {"document_id": self.ids[repeat["document"]], "name": repeat["name"],
                 "start_date": repeat["start_date"], "action": repeat.get("action", "approve")},
            )  # fmt: skip
        bank = self.records.get("bank")
        if bank:
            self.statement(bank)
        layout = self.records.get("layout")
        if layout:
            made = self.call(
                "POST", "/layouts", {"name": layout["name"], "starter": layout.get("starter", "modern")}
            )
            for kind in ("invoice", "quote", "credit_note"):
                self.call("PUT", f"/layouts/use/{kind}", {"layout_id": made["id"]})
        if self.records.get("lock_through"):
            self.call("PUT", "/organisation/lock", {"locked_through": self.records["lock_through"]})

    def statement(self, bank: dict[str, Any]) -> None:
        since = bank["since"]
        lines = [(d, w, a) for d, w, a in self.moves if d >= since]
        lines += [(e["date"], e["description"], Decimal(e["amount"])) for e in bank.get("extra", [])]
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(["Date", "Description", "Amount"])
        for when, what, amount in sorted(lines):
            writer.writerow([when, what.upper(), _money(amount)])
        self.call(
            "POST",
            f"/bank-accounts/{self.bank_id}/import",
            files={"file": ("statement.csv", buffer.getvalue().encode(), "text/csv")},
        )
        used: set[str] = set()
        matched = 0
        listed = self.call("GET", f"/bank-lines?bank_account={self.bank_id}&status=unmatched&limit=500")[
            "data"
        ]
        for line in listed:
            match = next(
                (s for s in line.get("suggestions", []) if s["action"] == "match" and s["id"] not in used),
                None,
            )
            if match:
                used.add(match["id"])
                self.call(
                    "POST", f"/bank-lines/{line['id']}/match", {"type": match["type"], "id": match["id"]}
                )
                matched += 1
        for rule in bank.get("rules", []):
            body = {k: v for k, v in rule.items() if v not in (None, "")}
            body["account"] = self.account(body["account"])
            if body.get("contact"):
                body["contact_id"] = self.ids[body.pop("contact")]
            self.call("POST", "/bank-rules", body)
        if bank.get("rules"):
            self.call("POST", f"/bank-accounts/{self.bank_id}/apply-rules")
        self.counts["bank_lines"] = len(lines)
        self.counts["bank_matched"] = matched


def build(call: Call, doc: dict[str, Any]) -> dict[str, Any]:
    if doc.get("format") != FORMAT:
        raise DemoError(f"Ledger loads format {FORMAT}, not {doc.get('format')}")
    loader = Loader(call, doc.get("records") or {})
    loader.setup()
    for _when, _order, do in loader.events():
        do()
    loader.finish()
    return {"ids": loader.ids, "counts": loader.counts, "warnings": loader.warnings[:50]}


def make(app: Any, settings: Settings, main: sqlite3.Connection, account_id: str, user_id: str,
         doc: dict[str, Any]) -> tuple[str, dict[str, Any]]:  # fmt: skip
    """New books in the account, owned by `user_id` while they're built, filled from the
    document; returns (entity id, the loader's answer). On failure the half-made books go."""
    from fastapi.testclient import TestClient

    from . import accounts, entities, hubevents
    from .errors import ProblemError

    name = ((doc.get("records") or {}).get("organisation") or {}).get("name") or "Sample business"
    entity_id = entities.create(settings, main, user_id, name, account_id)
    hubevents.quiet_books.add(entity_id)
    with transaction(main):
        token = accounts.start_session(main, user_id)
        session = accounts.load_session(main, token)
        assert session is not None
        accounts.open_entity(main, session.token_hash, user_id, entity_id)
    client = TestClient(app, base_url="https://localhost")
    client.cookies.set(accounts.SESSION_COOKIE, token)
    try:
        headers = {"X-CSRF-Token": client.get("/api/v1/auth/me").json()["csrf_token"], "User-Agent": "Demo"}

        def call(method: str, path: str, json: Any = None, files: Any = None, data: Any = None) -> Any:
            response = client.request(
                method, "/api/v1" + path, json=json, files=files, data=data, headers=headers
            )
            if response.status_code >= 400:
                problem = response.json() if response.content else {}
                raise ProblemError(
                    422,
                    "demo-failed",
                    "The sample books couldn't be made",
                    f"{method} {path}: {problem.get('title', response.status_code)}."
                    f" {problem.get('detail') or ''} {problem.get('errors') or ''}",
                )
            return response.json() if response.content else None

        result = build(call, doc)
    except Exception:
        with transaction(main):
            accounts.end_session(main, token)
        clear_one(settings, main, entity_id)
        raise
    finally:
        hubevents.quiet_books.discard(entity_id)
    with transaction(main):
        accounts.end_session(main, token)
    return entity_id, result


def clear_one(settings: Settings, main: sqlite3.Connection, entity_id: str) -> None:
    folder = settings.book(entity_id).folder
    with transaction(main):
        main.execute("DELETE FROM entities WHERE id = ?", (entity_id,))
    shutil.rmtree(folder, ignore_errors=True)
    settings.forget_places()
