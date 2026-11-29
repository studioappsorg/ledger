"""The side panels (run after browser-sales.py and browser-bank.py)."""
import os
from playwright.sync_api import sync_playwright, expect
base = os.environ.get("BASE", "http://127.0.0.1:8099"); out = os.environ.get("OUT", "/tmp/ledgerstudio-shots/"); os.makedirs(out, exist_ok=True)
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("CHROME", "/usr/bin/google-chrome"), args=["--no-sandbox"])
    page = b.new_page(viewport={"width": 1920, "height": 1080})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: m.type == "error" and errors.append(m.text))
    page.goto(base)
    page.get_by_label("Email").fill("gavin@example.com"); page.get_by_label("Password").fill("correct horse battery")
    page.get_by_role("button", name="Log in").click()

    # Wide screen: needs doing on the left, the calculator and help on the right.
    left = page.get_by_role("complementary", name="Needs doing")
    left.get_by_role("heading", name="Cash").wait_for()
    expect(page.locator(".home-needs")).to_be_hidden()
    page.screenshot(path=out + "p1-home-wide.png")

    # Recording money out: recent entries and the calculator.
    page.goto(base + "/money-out/new")
    right = page.get_by_role("complementary", name="Handy")
    right.get_by_label("Amount").fill("110")
    right.get_by_text("Total").wait_for()
    expect(right.locator(".is-total dd")).to_have_text("$110.00")
    page.screenshot(path=out + "p2-calculator.png")

    # An invoice: its customer at a glance.
    page.goto(base + "/invoices")
    page.locator("table a").first.click()
    contact_panel = page.get_by_role("complementary", name="Contact")
    contact_panel.locator("h3 a").wait_for()
    page.screenshot(path=out + "p3-invoice.png")

    # Folding a panel away is remembered.
    left.get_by_role("button", name="Hide needs doing").click()
    page.reload()
    page.get_by_role("button", name="Show needs doing").wait_for()
    page.get_by_role("button", name="Show needs doing").click()

    # Narrower screens: no panels, needs doing on the home screen instead.
    page.set_viewport_size({"width": 1280, "height": 900})
    page.goto(base + "/")
    page.locator(".home-needs").get_by_text("Needs doing").wait_for()
    expect(page.get_by_role("complementary", name="Needs doing")).to_be_hidden()
    page.screenshot(path=out + "p4-home-narrow.png")
    print("errors:", errors)
    b.close()

# 0.9.6: the panels sit against the window edges and are resized by dragging their handles.
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("CHROME", "/usr/bin/google-chrome"), args=["--no-sandbox"])
    page = b.new_page(viewport={"width": 1920, "height": 1000})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(base)
    page.get_by_label("Email").fill("gavin@example.com"); page.get_by_label("Password").fill("correct horse battery")
    page.get_by_role("button", name="Log in").click()
    left = page.locator(".side-panel--left")
    left.wait_for()
    box = left.bounding_box(); right = page.locator(".side-panel--right").bounding_box()
    assert box["x"] == 0 and abs(right["x"] + right["width"] - 1920) < 1, (box, right)
    handle = page.get_by_role("separator", name="Resize the needs doing panel")
    h = handle.bounding_box()
    page.mouse.move(h["x"] + 3, h["y"] + 200); page.mouse.down()
    page.mouse.move(h["x"] + 103, h["y"] + 200, steps=5)
    page.screenshot(path=out + "p5-dragging.png")
    page.mouse.up()
    width = left.bounding_box()["width"]
    assert 385 <= width <= 395, width
    page.reload(); left.wait_for()
    assert abs(left.bounding_box()["width"] - width) < 2  # remembered
    handle.dblclick()
    page.wait_for_timeout(200)
    assert abs(left.bounding_box()["width"] - 290) < 2  # back to the usual width
    page.screenshot(path=out + "p6-edges.png")
    print("errors:", errors)
    b.close()
