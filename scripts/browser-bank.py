"""Imports a statement on the Bank screen, records a line, and opens each report (run after browser-bills.py)."""
import os
from playwright.sync_api import sync_playwright
base = os.environ.get("BASE", "http://127.0.0.1:8099"); out = os.environ.get("OUT", "/tmp/ledgerstudio-shots/"); os.makedirs(out, exist_ok=True)
CSV = b"Date,Description,Amount\n16/11/2026,TAP REPAIR,165.00\n16/11/2026,SMITH J,500.00\n17/11/2026,MERCHANT FEE,-2.40\n"
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("CHROME", "/usr/bin/google-chrome"), args=["--no-sandbox"])
    page = b.new_page(viewport={"width": 1280, "height": 900})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: m.type == "error" and errors.append(m.text))
    page.goto(base)
    page.get_by_label("Email").fill("gavin@example.com"); page.get_by_label("Password").fill("correct horse battery")
    page.get_by_role("button", name="Log in").click()
    page.get_by_role("link", name="Bank").wait_for()
    page.goto(base + "/bank")
    page.locator('.import input[type="file"]').set_input_files({"name": "nov.csv", "mimeType": "text/csv", "buffer": CSV})
    page.get_by_role("button", name="Import", exact=True).click()
    page.get_by_text("3 new lines imported").wait_for()
    page.screenshot(path=out + "k1-bank.png", full_page=True)
    page.get_by_role("button", name="Match:").first.click()
    page.get_by_text("Matched.").wait_for()
    page.get_by_role("button", name="Record as money out…").click()
    page.get_by_label("Account", exact=True).select_option(label="6050 · Bank fees")
    page.get_by_role("button", name="Record", exact=True).click()
    page.get_by_text("Recorded.").wait_for()
    page.screenshot(path=out + "k2-bank-after.png", full_page=True)
    for tab in ("profit-loss", "balance-sheet", "tax", "owed", "trial-balance"):
        page.goto(base + "/reports/" + tab); page.wait_for_load_state("networkidle")
        page.screenshot(path=out + f"r-{tab}.png", full_page=True)
    print("errors:", errors)
    b.close()
