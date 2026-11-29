"""The inbox: drop receipts in, record one as money out, file one with a bill (run after browser-bills.py)."""
import os
import struct
import zlib
from playwright.sync_api import sync_playwright, expect
base = os.environ.get("BASE", "http://127.0.0.1:8099"); out = os.environ.get("OUT", "/tmp/ledgerstudio-shots/"); os.makedirs(out, exist_ok=True)


def png(path, colour):
    """A small solid-colour PNG, standing in for a photographed receipt."""
    width, height = 120, 160
    raw = b"".join(b"\x00" + bytes(colour) * width for _ in range(height))
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
    data += chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
    open(path, "wb").write(data)


png("/tmp/cafe-receipt.png", (230, 220, 200))
png("/tmp/fuel-receipt.png", (200, 220, 240))

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("CHROME", "/usr/bin/google-chrome"), args=["--no-sandbox"])
    page = b.new_page(viewport={"width": 1280, "height": 900})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: m.type == "error" and errors.append(m.text))
    page.goto(base)
    page.get_by_label("Email").fill("gavin@example.com"); page.get_by_label("Password").fill("correct horse battery")
    page.get_by_role("button", name="Log in").click()
    page.get_by_role("link", name="Inbox").click()
    page.get_by_text("Nothing waiting").wait_for()

    # Two receipts in at once.
    page.locator(".inbox-drop input[type=file]").set_input_files(["/tmp/cafe-receipt.png", "/tmp/fuel-receipt.png"])
    page.get_by_role("heading", name="cafe-receipt.png").wait_for()
    expect(page.locator(".app-bar__count")).to_have_text("2")
    page.screenshot(path=out + "i1-inbox.png", full_page=True)

    # Record the first as money out: the receipt is shown above the form, and attached on saving.
    page.locator(".inbox-card", has_text="cafe-receipt.png").get_by_role("button", name="Record as money out").click()
    page.get_by_text("From your inbox: cafe-receipt.png").wait_for()
    page.get_by_label("Account", exact=True).select_option(label="6250 · Office supplies")
    page.get_by_label("Amount", exact=True).fill("11")
    page.screenshot(path=out + "i2-record.png", full_page=True)
    page.get_by_role("button", name="Save").click()
    page.get_by_text("What it was for").wait_for()
    page.get_by_text("cafe-receipt.png").wait_for()  # now an attachment of the transaction
    expect(page.locator(".app-bar__count")).to_have_text("1")

    # File the second with a bill that's already entered.
    page.get_by_role("link", name="Inbox").click()
    card = page.locator(".inbox-card", has_text="fuel-receipt.png")
    card.get_by_role("button", name="File with…").click()
    choice = card.get_by_label("Recorded as")
    choice.locator("option").nth(1).wait_for(state="attached")
    choice.select_option(index=1)
    card.get_by_role("button", name="File it there").click()
    page.get_by_text("Nothing waiting").wait_for()
    expect(page.locator(".app-bar__count")).to_have_count(0)
    page.get_by_role("button", name="Recorded").click()
    page.get_by_role("link", name="open the record").first.wait_for()
    page.screenshot(path=out + "i3-recorded.png", full_page=True)
    print("errors:", errors)
    b.close()
