"""The sample company, from a brand-new install: try it from the setup screen, look around every
part of it, then go back to your own books (run first, on an empty install, with its own data
folder)."""
import os
import re
from playwright.sync_api import sync_playwright, expect
base = os.environ.get("BASE", "http://127.0.0.1:8099"); out = os.environ.get("OUT", "/tmp/ledgerstudio-shots/"); os.makedirs(out, exist_ok=True)

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("CHROME", "/usr/bin/google-chrome"), args=["--no-sandbox"])
    page = b.new_page(viewport={"width": 1440, "height": 900})
    errors = []
    page.on("console", lambda m: m.type == "error" and errors.append(m.text))
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(base)
    page.get_by_label("Your name").fill("Gavin")
    page.get_by_label("Email").fill("gavin@example.com")
    page.get_by_label("Password").fill("correct horse battery")
    page.get_by_role("button", name="Create account").click()
    page.get_by_text("About your books").wait_for()
    page.get_by_text("Just looking?").wait_for()
    page.screenshot(path=out + "s0-welcome.png", full_page=True)
    page.get_by_role("button", name="Try a sample company").click()
    banner = page.locator(".sample-banner")
    banner.wait_for(timeout=60000)
    page.wait_for_load_state("networkidle")
    page.screenshot(path=out + "s1-home.png", full_page=True)

    for path, check, shot in (
        ("/invoices", "Overdue", "s2-invoices"),
        ("/overdue", "Bayview Strata", "s3-overdue"),
        ("/bills", "Harbourside Properties", "s4-bills"),
        ("/bank", "Bank", "s5-bank"),
        ("/inbox", "officeworks-receipt.pdf", "s6-inbox"),
        ("/repeating-invoices", "Bayview Strata maintenance", "s7-repeating"),
        ("/reports", "Profit and loss", "s8-reports"),
        ("/settings/opening-balances", "Brought across", "s9-opening"),
    ):
        page.goto(base + path)
        page.get_by_text(check).first.wait_for()
        expect(banner).to_be_visible()
        page.screenshot(path=out + shot + ".png", full_page=True)

    # Back to your own (still to set up) books.
    page.get_by_role("button", name=re.compile("^Back to")).click()
    page.get_by_text("About your books").wait_for()
    expect(page.get_by_text("Just looking?")).to_have_count(0)
    print("errors:", errors)
    b.close()
