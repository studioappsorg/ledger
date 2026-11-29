"""Opening balances: a trial balance, unpaid invoices (one typed, one pasted) and a bill,
brought across and then visible under Sales (run after browser-smoke.py, on fresh books)."""
import os
from playwright.sync_api import sync_playwright, expect
base = os.environ.get("BASE", "http://127.0.0.1:8099"); out = os.environ.get("OUT", "/tmp/ledgerstudio-shots/"); os.makedirs(out, exist_ok=True)

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("CHROME", "/usr/bin/google-chrome"), args=["--no-sandbox"])
    page = b.new_page(viewport={"width": 1280, "height": 900})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: m.type == "error" and errors.append(m.text))
    page.goto(base)
    page.get_by_label("Email").fill("gavin@example.com"); page.get_by_label("Password").fill("correct horse battery")
    page.get_by_role("button", name="Log in").click()
    page.get_by_role("link", name="Settings").click()
    page.get_by_role("link", name="Opening balances").click()
    page.get_by_role("heading", name="1. The day you start").wait_for()

    page.get_by_label("First day in LedgerStudio").fill("2026-11-01")
    page.get_by_label("Bank account debit").fill("5000")
    page.get_by_label("Owner's capital credit").fill("6250")

    invoices = page.locator("section.card", has=page.get_by_role("heading", name="3. Invoices customers still owe"))
    invoices.get_by_role("button", name="Add one").click()
    invoices.get_by_label("Customer").fill("Acme Pty Ltd")
    invoices.get_by_label("Number").fill("1043")
    invoices.get_by_label("Owing").fill("1100")
    invoices.get_by_role("button", name="Paste from a spreadsheet…").click()
    invoices.locator("textarea").fill("Bob's Bakery\t1051\t28/10/2026\t11/11/2026\t$550.00")
    invoices.get_by_role("button", name="Add these").click()
    expect(invoices.get_by_label("Customer")).to_have_count(2)
    expect(invoices.get_by_label("Due").nth(1)).to_have_value("2026-11-11")

    bills = page.locator("section.card", has=page.get_by_role("heading", name="4. Bills you still owe"))
    bills.get_by_role("button", name="Add one").click()
    bills.get_by_label("Supplier").fill("Telstra")
    bills.get_by_label("Owing").fill("400")

    check = page.locator(".opening__check")
    expect(check.locator(".is-ok")).to_have_count(1)
    page.screenshot(path=out + "o1-form.png", full_page=True)
    page.get_by_role("button", name="Bring across").click()
    page.get_by_role("heading", name="Brought across").wait_for()
    page.screenshot(path=out + "o2-done.png", full_page=True)

    page.goto(base + "/invoices")
    page.get_by_role("link", name="1043").wait_for()
    page.get_by_role("link", name="1051").wait_for()
    print("errors:", errors)
    b.close()
