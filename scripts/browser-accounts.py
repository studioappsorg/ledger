"""Accounts: the Account card in Settings (renaming it), and the administrator's list of every
account on the install (run after browser-smoke.py)."""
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
    card = page.locator("#account")
    card.get_by_role("button", name="Rename").click()
    card.get_by_label("Account name").fill("Gavin's businesses")
    card.get_by_role("button", name="Save").click()
    card.get_by_text("Gavin's businesses").wait_for()
    expect(card.get_by_role("cell", name="Owner", exact=True)).to_be_visible()
    every = page.locator(".card", has=page.get_by_role("heading", name="Accounts on this install"))
    every.get_by_text("Gavin's businesses").wait_for()
    every.scroll_into_view_if_needed()
    page.screenshot(path=out + "a1-accounts.png", full_page=True)
    print("errors:", errors)
    b.close()
