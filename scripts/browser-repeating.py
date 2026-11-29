"""Repeating invoices: set one up from an invoice, let it make one, change the price, pause and
resume (run after browser-sales.py)."""
import datetime
import os
import re
from playwright.sync_api import sync_playwright, expect
base = os.environ.get("BASE", "http://127.0.0.1:8099"); out = os.environ.get("OUT", "/tmp/ledgerstudio-shots/"); os.makedirs(out, exist_ok=True)
yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("CHROME", "/usr/bin/google-chrome"), args=["--no-sandbox"])
    page = b.new_page(viewport={"width": 1280, "height": 900})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: m.type == "error" and errors.append(m.text))
    page.goto(base)
    page.get_by_label("Email").fill("gavin@example.com"); page.get_by_label("Password").fill("correct horse battery")
    page.get_by_role("button", name="Log in").click()
    page.get_by_role("link", name="Inbox").wait_for()

    page.goto(base + "/invoices")
    page.get_by_role("link", name="INV-0001").click()
    page.get_by_role("button", name="Repeat…").click()
    panel = page.locator(".repeat-panel")
    panel.get_by_label("Name").fill("Monthly service")
    panel.get_by_label("First one on").fill(yesterday)
    panel.get_by_label("Each time").select_option("approve")
    panel.get_by_label("Ends").select_option("after")
    panel.get_by_label("Times", exact=True).fill("6")
    page.screenshot(path=out + "r1-panel.png", full_page=True)
    panel.get_by_role("button", name="Set it up").click()
    page.get_by_role("heading", name="Monthly service").wait_for()
    page.get_by_text("Coming up").wait_for()

    # The server makes it within the hour; don't wait.
    page.evaluate("""async () => {
      const me = await (await fetch('/api/v1/auth/me')).json();
      await fetch('/api/v1/repeats/run', {method: 'POST', headers: {'X-CSRF-Token': me.csrf_token}});
    }""")
    page.reload()
    page.get_by_role("heading", name="Made so far (1)").wait_for()
    page.locator(".card", has_text="Made so far").get_by_role("link", name=re.compile("INV-")).wait_for()

    # A price rise.
    page.get_by_role("button", name="Change").click()
    page.get_by_label("Unit price").first.fill("200.00")
    page.get_by_role("button", name="Save").click()
    page.get_by_text("Saved.").wait_for()
    page.get_by_role("button", name="Pause").click()
    page.get_by_text("Paused: nothing is made").wait_for()
    page.get_by_role("button", name="Resume").click()
    page.get_by_text("Resumed.").wait_for()
    page.screenshot(path=out + "r2-detail.png", full_page=True)

    # It's listed under Sales → Repeating.
    page.goto(base + "/invoices")
    page.get_by_role("link", name="Repeating").click()
    page.get_by_role("link", name="Monthly service").wait_for()
    page.screenshot(path=out + "r3-list.png", full_page=True)
    print("errors:", errors)
    b.close()
