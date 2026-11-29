"""Document names: rename invoices (with the warning when the words the law expects are left
out), and give a design's title block its own words (run after browser-designs.py)."""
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
    page.get_by_role("link", name="Designs").click()

    names = page.locator("form", has=page.get_by_role("heading", name="Document names"))
    invoices = names.get_by_label("Invoice", exact=True)
    expect(invoices).to_have_attribute("placeholder", "Tax Invoice")
    expect(names.get_by_label("Credit note", exact=True)).to_have_attribute("placeholder", "Adjustment Note")
    invoices.fill("Invoice")
    names.get_by_text("Expected to say \"Tax Invoice\" or \"GST Invoice\"").wait_for()
    page.screenshot(path=out + "t1-warning.png", full_page=True)
    invoices.fill("Tax Invoice / Receipt")
    expect(names.locator(".field-warning")).to_have_count(0)
    names.get_by_role("button", name="Save names").click()
    names.get_by_text("Saved.").wait_for()

    # A design's own words for its title.
    page.locator("table a").first.click()
    page.locator(".design-block", has_text="Tax Invoice / Receipt").first.click()
    words = page.get_by_label("Words")
    words.fill("{document.title} - Copy")
    page.locator(".design-block", has_text="Tax Invoice / Receipt - Copy").first.wait_for()
    words.fill("Invoice")
    page.get_by_text("Unless the document says so elsewhere").wait_for()
    words.fill("")
    page.screenshot(path=out + "t2-designer.png", full_page=True)
    page.get_by_role("button", name="Done").click()
    print("errors:", errors)
    b.close()
