"""Year end, the accountant's exports, backups and help (run after browser-bank.py)."""
import os
from playwright.sync_api import sync_playwright
base = os.environ.get("BASE", "http://127.0.0.1:8099"); out = os.environ.get("OUT", "/tmp/ledgerstudio-shots/"); os.makedirs(out, exist_ok=True)
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("CHROME", "/usr/bin/google-chrome"), args=["--no-sandbox"])
    page = b.new_page(viewport={"width": 1280, "height": 900}, accept_downloads=True)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: m.type == "error" and errors.append(m.text))
    page.goto(base)
    page.get_by_label("Email").fill("gavin@example.com"); page.get_by_label("Password").fill("correct horse battery")
    page.get_by_role("button", name="Log in").click()
    page.get_by_role("link", name="Reports").wait_for()

    # Closing stock for the year that ends next (the current, open year).
    page.goto(base + "/reports/year-end")
    page.get_by_label("Financial year ending").wait_for()
    select = page.get_by_label("Financial year ending")
    select.select_option(index=0)
    page.get_by_label("Closing stock value").fill("850.00")
    page.get_by_text("This will add").wait_for()
    page.get_by_role("button", name="Record closing stock").click()
    page.get_by_text("Recorded: stock went up").wait_for()
    page.screenshot(path=out + "y1-year-end.png", full_page=True)

    # The accountant's zip downloads.
    page.goto(base + "/reports/export")
    with page.expect_download() as download:
        page.get_by_role("link", name="Download everything (zip)").click()
    assert download.value.suggested_filename.endswith(".zip"), download.value.suggested_filename
    page.screenshot(path=out + "y2-export.png", full_page=True)

    # A backup downloads from Settings.
    page.goto(base + "/settings")
    page.get_by_role("heading", name="Backups").wait_for()
    with page.expect_download() as download:
        page.get_by_role("link", name="Download a backup now").click()
    assert download.value.suggested_filename.startswith("ledgerstudio-"), download.value.suggested_filename
    page.get_by_role("heading", name="Backups").scroll_into_view_if_needed()
    page.screenshot(path=out + "y3-settings-backups.png", full_page=True)

    page.get_by_role("link", name="Help", exact=True).first.click()
    page.get_by_text("At the end of the year").click()
    page.get_by_text("Send your accountant the files").wait_for()
    page.screenshot(path=out + "y4-help.png", full_page=True)
    print("errors:", errors)
    b.close()
