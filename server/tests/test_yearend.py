"""0.7 part 2: closing stock, the accountant's exports, and backups with restore."""

from __future__ import annotations

import csv
import io
import json
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from studioapps.ledger import backup
from studioapps.ledger.cli import main
from studioapps.ledger.config import Settings

from .conftest import Headers, first_book
from .test_api import set_up
from .test_years import Books


def au_shop(client: TestClient, auth: Headers) -> Books:
    """A small shop: 3,000 + GST of stock bought in the year, all expensed to cost of sales."""
    books = Books(client, auth)
    books.call("POST", "/setup", {"name": "Corner Shop", "country": "AU", "tax_registered": True})
    books.money("in", "2025-07-01", "3000", "5000.00")
    books.money("out", "2025-08-01", "5000", "3300.00")
    books.money("in", "2025-09-01", "4000", "4400.00")
    return books


def tb(books: Books, as_at: str) -> dict[str, str]:
    return books.trial_balance(as_at)


def test_closing_stock(client: TestClient, auth: Headers) -> None:
    books = au_shop(client, auth)
    status = books.call("GET", "/year-end?year_end=2026-06-30")
    assert status["year_start"] == "2025-07-01" and status["stock"]["opening"] == "0.00"
    assert status["help"]["stock_rule"].startswith("Small businesses")
    assert "2026-06-30" in status["year_ends"]

    # Counted 1,200 of stock: cost of sales for the year is 3,000 - 1,200 = 1,800.
    first = books.call("POST", "/year-end/closing-stock", {"year_end": "2026-06-30", "value": "1200"})
    assert first["change"] == "1200.00" and first["stock"]["closing"] == "1200.00"
    assert tb(books, "2026-06-30")["1200"] == "1200.00" and tb(books, "2026-06-30")["5000"] == "1800.00"
    pl = books.call("GET", "/reports/profit-loss?from=2025-07-01&to=2026-06-30")
    assert pl["net_profit"] == "2200.00"  # 4,000 - 1,800

    # A recount posts only the difference; the same figure again posts nothing.
    second = books.call("POST", "/year-end/closing-stock", {"year_end": "2026-06-30", "value": "1000.00"})
    assert second["change"] == "-200.00" and tb(books, "2026-06-30")["5000"] == "2000.00"
    again = books.call("POST", "/year-end/closing-stock", {"year_end": "2026-06-30", "value": "1000.00"})
    assert again["change"] == "0.00" and again["entry"] is None
    assert len(again["stock"]["entries"]) == 2

    # Next year opens at 1,000; closing at 1,500 adds 500 to stock.
    books.money("out", "2026-08-01", "5000", "1100.00")
    nxt = books.call("GET", "/year-end?year_end=2027-06-30")
    assert nxt["stock"]["opening"] == "1000.00"
    books.call("POST", "/year-end/closing-stock", {"year_end": "2027-06-30", "value": "1500"})
    assert tb(books, "2027-06-30")["1200"] == "1500.00"
    pl2 = books.call("GET", "/reports/profit-loss?from=2026-07-01&to=2027-06-30")
    assert pl2["total_expenses"] == "500.00"  # opening 1,000 + 1,000 bought - closing 1,500

    refused = books.call(
        "POST", "/year-end/closing-stock", {"year_end": "2026-06-29", "value": "1"}, status=422
    )
    assert refused["type"].endswith("not-year-end")
    books.call("POST", "/year-end/closing-stock", {"year_end": "2026-06-30", "value": "-1"}, status=422)
    books.sound()


def test_closing_stock_respects_the_lock(client: TestClient, auth: Headers) -> None:
    csrf = set_up(client)
    books = Books(client, csrf)
    books.call("POST", "/setup", {"name": "Corner Shop", "country": "AU", "tax_registered": True})
    books.call("PUT", "/organisation/lock", {"locked_through": "2026-06-30"})
    assert books.call("GET", "/year-end?year_end=2026-06-30")["locked"] is True
    refused = books.call(
        "POST", "/year-end/closing-stock", {"year_end": "2026-06-30", "value": "100"}, status=409
    )
    assert refused["type"].endswith("period-locked")


def rows(text: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(text.lstrip("﻿"))))


def test_accountant_exports(client: TestClient, auth: Headers) -> None:
    books = au_shop(client, auth)
    books.contact('=HYPERLINK("http://example.com")', "supplier")
    q = "?from=2025-07-01&to=2026-06-30"

    response = client.get(f"/api/v1/export/accountant.zip{q}", headers=auth)
    assert response.status_code == 200 and response.headers["content-type"] == "application/zip"
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    assert set(archive.namelist()) == {
        "README.txt",
        "profit-and-loss.csv",
        "balance-sheet.csv",
        "trial-balance.csv",
        "general-ledger.csv",
        "journal.csv",
        "tax-summary.csv",
        "tax-detail.csv",
        "contacts.csv",
        "audit-trail.csv",
    }
    trial = rows(archive.read("trial-balance.csv").decode())
    assert trial[-1] == ["", "Total", "", "9100.00", "9100.00"]  # bank 6,100 + COGS 3,000

    ledger_rows = rows(archive.read("general-ledger.csv").decode())
    bank = [r for r in ledger_rows if r[0] == "1000"]
    assert bank[0][4] == "Opening balance" and bank[-1][4] == "Closing balance"
    assert bank[-1][8] == "6100.00"  # 5,000 - 3,300 + 4,400

    journal = rows(archive.read("journal.csv").decode())
    debits = sum(float(r[7] or 0) for r in journal[1:])
    credits = sum(float(r[8] or 0) for r in journal[1:])
    assert round(debits, 2) == round(credits, 2) == 12700.00

    summary = {(r[0], r[1]): r[3] for r in rows(archive.read("tax-summary.csv").decode())[1:]}
    assert summary[("Box", "1A")] == "400.00" and summary[("Box", "1B")] == "300.00"
    assert summary[("Net", "")] == "100.00"

    contacts = rows(archive.read("contacts.csv").decode())
    assert contacts[1][0].startswith("'=HYPERLINK")  # a spreadsheet won't run it

    single = client.get(f"/api/v1/export/general-ledger.csv{q}", headers=auth)
    assert single.status_code == 200 and "attachment" in single.headers["content-disposition"]
    assert "corner-shop-general-ledger-2025-07-01-to-2026-06-30.csv" in single.headers["content-disposition"]
    for path in ("journal", "trial-balance", "profit-loss", "balance-sheet", "tax", "tax-detail", "contacts"):
        assert client.get(f"/api/v1/export/{path}.csv", headers=auth).status_code == 200, path


def test_backup_and_restore(client: TestClient, auth: Headers, settings: Settings) -> None:
    books = au_shop(client, auth)
    first_book(settings).attachments_dir.mkdir(parents=True, exist_ok=True)
    (first_book(settings).attachments_dir / "att_receipt").write_bytes(b"receipt")

    path = backup.create(settings)
    manifest = backup.inspect(path)
    assert manifest["kind"] == "install"
    assert (
        manifest["entities"][0]["organisation"] == "Corner Shop"
        and manifest["entities"][0]["attachments"] == 1
    )
    assert books.call("GET", "/backups/status")["last_backup"]["file"] == path.name

    # Later changes...
    books.money("out", "2025-10-01", "6050", "50.00")
    (first_book(settings).attachments_dir / "att_receipt").unlink()
    assert tb(books, "2026-06-30")["1000"] == "6050.00"

    # ...are undone by restoring, and what was there is kept in a safety backup.
    _, safety, _ = backup.restore(settings, path)
    assert safety is not None and safety.exists()
    assert (first_book(settings).attachments_dir / "att_receipt").read_bytes() == b"receipt"
    assert tb(books, "2026-06-30")["1000"] == "6100.00"
    books.sound()

    # Retention keeps the newest.
    for _ in range(3):
        backup.create(settings, keep=2)
    nightly = [p for p in settings.backup_dir.glob("ledger-*.zip") if "before-restore" not in p.name]
    assert len(nightly) == 2


def test_bad_backups_are_refused(
    tmp_path: Path, client: TestClient, auth: Headers, settings: Settings
) -> None:
    au_shop(client, auth)
    good = backup.create(settings)

    not_zip = tmp_path / "x.zip"
    not_zip.write_text("hello")
    with pytest.raises(backup.BackupError, match="isn't a zip"):
        backup.inspect(not_zip)

    sneaky = tmp_path / "sneaky.zip"
    with zipfile.ZipFile(good) as src, zipfile.ZipFile(sneaky, "w") as out:
        for name in src.namelist():
            out.writestr(name, src.read(name))
        out.writestr("../../etc/cron.d/evil", "boom")
    with pytest.raises(backup.BackupError, match="unexpected file"):
        backup.inspect(sneaky)

    newer = tmp_path / "newer.zip"
    with zipfile.ZipFile(good) as src, zipfile.ZipFile(newer, "w") as out:
        for name in src.namelist():
            data = src.read(name)
            if name == backup.MANIFEST:
                info = json.loads(data)
                info["migrations"].append(999)
                data = json.dumps(info).encode()
            out.writestr(name, data)
    with pytest.raises(backup.BackupError, match="newer Ledger"):
        backup.inspect(newer)


def test_cli_backup_restore_and_check(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    settings: Settings,
    client: TestClient,
    auth: Headers,
) -> None:
    au_shop(client, auth)
    monkeypatch.setenv("LEDGERSTUDIO_DATA_DIR", str(settings.data_dir))
    assert main(["backup", "--keep", "5"]) == 0
    made = Path(capsys.readouterr().out.strip())
    assert made.exists() and made.parent == settings.backup_dir
    assert main(["restore", str(made), "--yes"]) == 0
    assert "Restored." in capsys.readouterr().out
    assert main(["check"]) == 0
    status = client.get("/api/v1/backups/status", headers=auth).json()
    assert status["last_check"]["ok"] is True


def test_backup_download_is_for_the_owner(client: TestClient, auth: Headers) -> None:
    assert client.get("/api/v1/backups/download", headers=auth).status_code == 401  # a key isn't enough
    set_up(client)
    response = client.get("/api/v1/backups/download")
    assert response.status_code == 200
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    assert {backup.MANIFEST, backup.DATABASE} <= set(archive.namelist())
