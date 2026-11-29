"""The audit trail: a record's History link (hidden until clicked), Reports → Audit trail, and
sign-in activity for the owner (run after browser-smoke.py)."""
import os
from playwright.sync_api import sync_playwright, expect
base = os.environ.get("BASE", "http://127.0.0.1:8099"); out = os.environ.get("OUT", "/tmp/ledgerstudio-shots/"); os.makedirs(out, exist_ok=True)

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("CHROME", "/usr/bin/google-chrome"), args=["--no-sandbox"])
    page = b.new_page(viewport={"width": 1280, "height": 900})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: m.type == "error" and errors.append(m.text))

    # One wrong password first, so it shows in sign-in activity.
    page.goto(base)
    page.get_by_label("Email").fill("gavin@example.com"); page.get_by_label("Password").fill("not my password")
    page.get_by_role("button", name="Log in").click()
    page.get_by_role("alert").or_(page.locator(".notice--error")).first.wait_for()
    page.get_by_label("Password").fill("correct horse battery")
    page.get_by_role("button", name="Log in").click()
    page.get_by_role("link", name="Inbox").wait_for()
    errors.clear()  # the 401 from the wrong password was meant

    # A transaction: the history is a link under the main area, and stays hidden until clicked.
    page.goto(base + "/money-in")
    page.get_by_text("Tap repair").first.click()
    page.get_by_text("What it was for").wait_for()
    link = page.get_by_role("button", name="History", exact=True)
    expect(link).to_be_visible()
    expect(page.locator(".history__card")).to_have_count(0)
    page.screenshot(path=out + "a1-link.png", full_page=True)
    link.click()
    card = page.locator(".history__card")
    card.get_by_text("Money in/out recorded (money in)").wait_for()
    card.locator(".audit-entry__what", has_text="Journal entry posted").first.wait_for()
    card.get_by_role("button", name="Changes").first.click()
    card.locator(".audit-changes").first.wait_for()
    page.screenshot(path=out + "a2-history.png", full_page=True)
    page.get_by_role("button", name="Hide history").click()
    expect(page.locator(".history__card")).to_have_count(0)

    # Void it, then the history shows who voided it.
    page.once("dialog", lambda d: d.accept())
    page.get_by_role("button", name="Void").click()
    page.get_by_text("This was voided.").wait_for()
    page.get_by_role("button", name="History", exact=True).click()
    page.locator(".history__card .audit-entry__what", has_text="Money in/out voided").wait_for()

    # Reports → Audit trail, filtered to money.
    page.goto(base + "/reports/audit")
    page.locator(".audit-entry").first.wait_for()
    page.get_by_label("Area").select_option("money")
    page.locator(".audit-entry__what", has_text="Money in/out voided").first.wait_for()
    expect(page.get_by_role("link", name="Download CSV")).to_be_visible()
    page.screenshot(path=out + "a3-report.png", full_page=True)

    # Settings → Logins: sign-in activity, also behind a click.
    page.goto(base + "/settings/users")
    page.get_by_role("button", name="Show sign-in activity").click()
    page.locator(".audit-entry__what", has_text="Sign-in failed").first.wait_for()
    page.locator(".audit-entry__what", has_text="Signed in").first.wait_for()
    page.screenshot(path=out + "a4-signins.png", full_page=True)
    print("errors:", errors)
    b.close()
