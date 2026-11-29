"""Money in and Money out are drop-downs: Sales and Receive money, Purchases and Spend money
(run after browser-smoke.py)."""
import os
from playwright.sync_api import sync_playwright, expect
base = os.environ.get("BASE", "http://127.0.0.1:8099"); out = os.environ.get("OUT", "/tmp/ledgerstudio-shots/"); os.makedirs(out, exist_ok=True)

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("CHROME", "/usr/bin/google-chrome"), args=["--no-sandbox"])
    page = b.new_page(viewport={"width": 1280, "height": 800})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: m.type == "error" and errors.append(m.text))
    page.goto(base)
    page.get_by_label("Email").fill("gavin@example.com"); page.get_by_label("Password").fill("correct horse battery")
    page.get_by_role("button", name="Log in").click()
    money_in = page.get_by_role("button", name="Money in")
    money_in.wait_for()
    expect(page.get_by_role("link", name="Sales")).to_have_count(0)  # closed until asked

    # Hover opens it; Sales leads to invoices, and Money in shows as the current section.
    money_in.hover()
    page.get_by_role("link", name="Sales").wait_for()
    page.screenshot(path=out + "m1-money-in.png")
    page.get_by_role("link", name="Sales").click()
    page.wait_for_url("**/invoices")
    expect(money_in).to_have_class("app-bar__link app-bar__button app-menu__button is-active")
    page.mouse.move(640, 600)

    # Click (as on a tablet) opens it too; Escape closes it.
    page.get_by_role("button", name="Money out").click()
    page.get_by_role("link", name="Spend money").wait_for()
    page.keyboard.press("Escape")
    expect(page.get_by_role("link", name="Spend money")).to_have_count(0)
    page.get_by_role("button", name="Money out").click()
    page.get_by_role("link", name="Purchases").click()
    page.wait_for_url("**/bills")

    # Receive money: the page and its form say so.
    page.get_by_role("button", name="Money in").hover()
    page.get_by_role("link", name="Receive money").click()
    page.get_by_role("heading", name="Receive money").wait_for()
    page.mouse.move(640, 600)
    page.screenshot(path=out + "m2-receive.png")
    print("errors:", errors)
    b.close()
