"""Entities: create a second set of books, switch between them, delete one (run after browser-smoke.py)."""
import os
from playwright.sync_api import sync_playwright, expect
base = os.environ.get("BASE", "http://127.0.0.1:8099"); out = os.environ.get("OUT", "/tmp/ledgerstudio-shots/"); os.makedirs(out, exist_ok=True)
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("CHROME", "/usr/bin/google-chrome"), args=["--no-sandbox"])
    page = b.new_page(viewport={"width": 1280, "height": 900})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: m.type == "error" and "409" not in m.text and errors.append(m.text))
    page.goto(base)
    page.get_by_label("Email").fill("gavin@example.com"); page.get_by_label("Password").fill("correct horse battery")
    page.get_by_role("button", name="Log in").click()
    page.locator(".app-bar, h1:has-text('About your books')").first.wait_for()
    if page.get_by_role("heading", name="About your books").count():
        # Left in unfinished books by an earlier run: the setup screen links back.
        page.get_by_role("button", name="Harbour Plumbing").click()
    page.get_by_role("link", name="Settings").click()
    for leftover in page.locator(".entity-list > li", has_text="New books").all():
        leftover.get_by_role("button", name="Delete…").click()
        page.get_by_label("Type New books to confirm").fill("New books")
        page.get_by_role("button", name="Delete permanently").click()
        page.get_by_role("heading", name="Entities").wait_for()

    # One set of books: no switcher yet. Start another from Settings.
    expect(page.get_by_label("Books")).to_have_count(0)
    page.get_by_role("heading", name="Entities").scroll_into_view_if_needed()
    page.get_by_role("button", name="New entity").click()
    page.locator(".entity-new input").fill("Kiwi Test Ltd")
    page.screenshot(path=out + "e1-new-entity.png", full_page=True)
    page.get_by_role("button", name="Create and set up").click()

    # The setup questions, with the name filled in.
    expect(page.get_by_label("Your business name")).to_have_value("Kiwi Test Ltd")
    page.screenshot(path=out + "e2-setup.png", full_page=True)
    page.get_by_label("Country").select_option("NZ")
    page.get_by_role("button", name="Set up my books").click()
    switch = page.get_by_label("Books")
    expect(switch.locator("option:checked")).to_have_text("Kiwi Test Ltd")
    page.screenshot(path=out + "e3-switcher.png")

    # Switch back with the top bar.
    switch.select_option(label="Harbour Plumbing")
    expect(page.get_by_label("Books").locator("option:checked")).to_have_text("Harbour Plumbing")
    page.get_by_role("link", name="Settings").click()

    # Delete the test books: warned, and only with the name typed.
    row = page.locator(".entity-list > li", has_text="Kiwi Test Ltd")
    row.get_by_role("button", name="Delete…").click()
    page.get_by_text("Deleting Kiwi Test Ltd is permanent.").wait_for()
    delete = page.get_by_role("button", name="Delete permanently")
    expect(delete).to_be_disabled()
    page.get_by_label("Type Kiwi Test Ltd to confirm").fill("Kiwi")
    expect(delete).to_be_disabled()
    page.get_by_label("Type Kiwi Test Ltd to confirm").fill("Kiwi Test Ltd")
    expect(delete).to_be_enabled()
    row.scroll_into_view_if_needed()
    page.screenshot(path=out + "e4-delete.png", full_page=True)
    delete.click()
    page.get_by_role("heading", name="Entities").wait_for()
    expect(page.locator(".entity-list > li", has_text="Kiwi Test Ltd")).to_have_count(0)
    expect(page.get_by_label("Books")).to_have_count(0)
    page.screenshot(path=out + "e5-after-delete.png", full_page=True)
    print("errors:", errors)
    b.close()
