"""Settings → Accounts: switching between the account types, paging through the longest and
resizing the window must never freeze the page (0.19.3: the kit's paged list looped when rows
were taller than it guessed). Run after browser-sample.py, at two window sizes."""
import os
from playwright.sync_api import sync_playwright
base = os.environ.get("BASE", "http://127.0.0.1:8099")

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("CHROME", "/usr/bin/google-chrome"), args=["--no-sandbox"])
    for width, height in [(1600, 900), (1280, 800)]:
        page = b.new_page(viewport={"width": width, "height": height})
        page.set_default_timeout(5000)  # a frozen page times out rather than hanging the run
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(base)
        page.get_by_label("Email").fill("gavin@example.com"); page.get_by_label("Password").fill("correct horse battery")
        page.get_by_role("button", name="Log in").click()
        page.get_by_role("link", name="Settings").wait_for()
        page.goto(base + "/settings/accounts")
        for kind in ["Asset", "Liability", "Equity", "Income", "Expense", "Income", "Expense"]:
            page.locator(".segmented button", has_text=kind).click()
            page.locator(".account-group tbody tr").first.wait_for()
        pager = page.locator(".ui-pager")
        while pager.count() and pager.get_by_role("button", name="Next ›").is_enabled():
            pager.get_by_role("button", name="Next ›").click()
        page.set_viewport_size({"width": width, "height": height - 300})
        page.set_viewport_size({"width": width, "height": height})
        over = page.evaluate("(() => { const c = document.querySelector('.content'); return c.scrollHeight - c.clientHeight })()")
        assert over <= 1, f"the list scrolls by {over}px at {width}×{height}"
        assert not errors, errors
        page.close()
    print("account types: ok")
    b.close()
