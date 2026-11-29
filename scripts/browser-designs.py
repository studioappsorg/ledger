"""Designs: make one from a starter, move and add blocks, a logo, preview, use it for invoices (run after browser-sales.py)."""
import os
import struct
import zlib
from playwright.sync_api import sync_playwright, expect
base = os.environ.get("BASE", "http://127.0.0.1:8099"); out = os.environ.get("OUT", "/tmp/ledgerstudio-shots/"); os.makedirs(out, exist_ok=True)


def png(path):
    width, height = 160, 80
    rows = []
    for y in range(height):
        rows.append(b"\x00" + b"".join(bytes((47, 122, 104)) if (x // 20 + y // 20) % 2 else bytes((255, 255, 255)) for x in range(width)))
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
    open(path, "wb").write(data + chunk(b"IDAT", zlib.compress(b"".join(rows))) + chunk(b"IEND", b""))


png("/tmp/logo.png")

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("CHROME", "/usr/bin/google-chrome"), args=["--no-sandbox"])
    page = b.new_page(viewport={"width": 1440, "height": 950})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: m.type == "error" and errors.append(m.text))
    page.goto(base)
    page.get_by_label("Email").fill("gavin@example.com"); page.get_by_label("Password").fill("correct horse battery")
    page.get_by_role("button", name="Log in").click()
    page.get_by_role("link", name="Settings").click()
    page.get_by_role("link", name="Designs").click()
    page.get_by_text("Everything uses the built-in Classic design").wait_for()

    # A new design from the Modern starter opens in the editor.
    page.get_by_label("Name").fill("Our look")
    page.get_by_label("Start from").select_option("modern")
    page.get_by_role("button", name="Create and open").click()
    page.locator(".design-page").wait_for()
    expect(page.get_by_label("Design name")).to_have_value("Our look")

    # Drag the title down a little.
    title = page.locator(".design-block--title")
    box = title.bounding_box()
    page.mouse.move(box["x"] + 10, box["y"] + 5)
    page.mouse.down()
    page.mouse.move(box["x"] + 10, box["y"] + 25, steps=5)
    page.mouse.up()
    expect(page.locator(".designer__right h2")).to_have_text("Title")

    # The logo.
    page.locator(".design-block--image").click()
    page.locator(".designer__right input[type=file]").set_input_files("/tmp/logo.png")
    page.locator(".design-block--image img").wait_for()

    # A line of text with a field in it.
    page.get_by_role("button", name="Text", exact=True).click()
    page.get_by_label("Text", exact=True).fill("Please pay by ")
    page.get_by_label("Insert a field").select_option("document.due_date")
    expect(page.get_by_label("Text", exact=True)).to_have_value("Please pay by {document.due_date}")
    page.get_by_label("Position").select_option("after_items")

    # The page: a serif font.
    page.locator(".designer__canvas").click(position={"x": 5, "y": 5})
    page.get_by_label("Font").select_option("Times")
    page.locator(".designer__state", has_text="Saved").wait_for()
    page.screenshot(path=out + "d1-designer.png")

    # Preview the PDF.
    page.get_by_role("button", name="Preview PDF").click()
    page.get_by_role("dialog", name="Preview").locator("iframe").wait_for()
    page.screenshot(path=out + "d2-preview.png")
    page.get_by_role("button", name="Close").click()

    # Done: back to the list, and use it for invoices.
    page.get_by_role("button", name="Done").click()
    page.get_by_role("link", name="Our look").wait_for()
    page.get_by_label("Invoices").select_option(label="Our look")
    page.locator("tr", has_text="Our look").get_by_text("Invoices").wait_for()
    page.screenshot(path=out + "d3-designs.png", full_page=True)

    # An invoice's PDF now uses it.
    page.goto(base + "/invoices")
    page.locator("table a").first.click()
    with page.expect_popup() as popup:
        page.get_by_role("link", name="PDF").click()
    pdf = popup.value
    pdf.wait_for_load_state()
    print("pdf:", pdf.url)
    print("errors:", errors)
    b.close()
