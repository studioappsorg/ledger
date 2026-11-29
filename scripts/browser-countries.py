"""Canada (with a province), the UK and another country, set up in the browser (run after browser-smoke.py)."""
import os
from playwright.sync_api import sync_playwright, expect
base = os.environ.get("BASE", "http://127.0.0.1:8099"); out = os.environ.get("OUT", "/tmp/ledgerstudio-shots/"); os.makedirs(out, exist_ok=True)


def new_books(page, name):
    page.get_by_role("link", name="Settings").click()
    page.get_by_role("button", name="New entity").click()
    page.locator(".entity-new input").fill(name)
    page.get_by_role("button", name="Create and set up").click()
    expect(page.get_by_label("Your business name")).to_have_value(name)


def run(page):
    page.goto(base)
    page.get_by_label("Email").fill("gavin@example.com"); page.get_by_label("Password").fill("correct horse battery")
    page.get_by_role("button", name="Log in").click()
    page.get_by_role("link", name="Settings").wait_for()

    # Canada: the province decides the usual tax.
    new_books(page, "Maple Test Ltd")
    page.get_by_label("Country").select_option(label="Canada")
    page.get_by_label("Province or territory").select_option(label="British Columbia")
    page.get_by_label("We're registered for GST/HST").check()
    page.screenshot(path=out + "c1-canada-setup.png", full_page=True)
    page.get_by_role("button", name="Set up my books").click()
    page.get_by_role("link", name="Settings").click()
    page.get_by_text("Canada (British Columbia)").wait_for()
    expect(page.get_by_label("GST/HST number")).to_be_visible()
    page.goto(base + "/reports/tax")
    page.get_by_text("GST/HST collected or collectible").wait_for()
    page.screenshot(path=out + "c2-canada-worksheet.png", full_page=True)

    # The UK.
    new_books(page, "Thames Test Ltd")
    page.get_by_label("Country").select_option(label="United Kingdom")
    page.get_by_label("We're VAT registered").check()
    page.get_by_role("button", name="Set up my books").click()
    page.goto(base + "/reports/tax")
    page.get_by_text("VAT due on sales and other outputs").wait_for()

    # Anywhere else: name the tax and its rate.
    new_books(page, "Safari Test Ltd")
    page.locator("select").filter(has_text="Australia").select_option(label="Another country")
    page.locator(".form-grid input").first.fill("Kenya")
    page.get_by_label("Currency").fill("KES")
    page.get_by_label("Financial year ends").select_option(label="30 June")
    page.get_by_label("We charge a sales tax, VAT or GST").check()
    page.get_by_label("Standard rate (%)").fill("16")
    page.screenshot(path=out + "c3-other-setup.png", full_page=True)
    page.get_by_role("button", name="Set up my books").click()
    page.get_by_role("link", name="Settings").click()
    page.get_by_text("Kenya").first.wait_for()
    page.get_by_role("heading", name="VAT rate").wait_for()
    page.get_by_role("heading", name="VAT rate").scroll_into_view_if_needed()
    page.screenshot(path=out + "c4-other-settings.png", full_page=True)
    page.goto(base + "/money-in/new")
    page.get_by_text("VAT 16%").first.wait_for(state="attached")


with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("CHROME", "/usr/bin/google-chrome"), args=["--no-sandbox"])
    page = b.new_page(viewport={"width": 1280, "height": 900})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: m.type == "error" and "409" not in m.text and errors.append(m.text))
    try:
        run(page)
    except Exception:
        page.screenshot(path=out + "c-failed.png", full_page=True)
        raise
    print("errors:", errors)
    b.close()


