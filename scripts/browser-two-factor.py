"""Two-factor login: turn it on from Your account, log in with the emailed code, remember the
device, then turn it off (run after browser-smoke.py). Catches the emails with a tiny SMTP
server on port 2525."""
import os
import re
import socket
import threading
from playwright.sync_api import sync_playwright, expect
base = os.environ.get("BASE", "http://127.0.0.1:8099"); out = os.environ.get("OUT", "/tmp/ledgerstudio-shots/"); os.makedirs(out, exist_ok=True)
PASSWORD = "correct horse battery"
mail: list[str] = []


def serve_smtp(port=2525):
    """Just enough SMTP to accept messages, without TLS or login."""
    server = socket.socket(); server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", port)); server.listen()
    def talk(conn):
        f = conn.makefile("rb"); send = lambda s: conn.sendall((s + "\r\n").encode())
        send("220 sink")
        while line := f.readline():
            cmd = line.decode(errors="replace").strip().upper()
            if cmd.startswith(("EHLO", "HELO")): send("250 sink")
            elif cmd == "DATA":
                send("354 go"); body = []
                while (l := f.readline()) not in (b".\r\n", b""): body.append(l.decode(errors="replace"))
                mail.append("".join(body)); send("250 ok")
            elif cmd == "QUIT": send("221 bye"); break
            else: send("250 ok")
        conn.close()
    while True:
        c, _ = server.accept(); threading.Thread(target=talk, args=(c,), daemon=True).start()


threading.Thread(target=serve_smtp, daemon=True).start()


def latest_code():
    found = re.search(r"Subject: (\d{6}) is your LedgerStudio code", mail[-1])
    assert found, mail[-1][:300]
    return found.group(1)


def log_in(page):
    page.get_by_label("Email").fill("gavin@example.com"); page.get_by_label("Password").fill(PASSWORD)
    page.get_by_role("button", name="Log in").click()


with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("CHROME", "/usr/bin/google-chrome"), args=["--no-sandbox"])
    ctx = b.new_context(viewport={"width": 1280, "height": 900})
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(base); log_in(page)
    page.get_by_role("link", name="Inbox").wait_for()

    # Email goes through the books' own settings; point them at the catcher.
    page.evaluate("""async () => {
      const me = await (await fetch('/api/v1/auth/me')).json();
      await fetch('/api/v1/settings/email', {method: 'PUT', headers: {'Content-Type': 'application/json', 'X-CSRF-Token': me.csrf_token},
        body: JSON.stringify({host: '127.0.0.1', port: 2525, security: 'none', from_email: 'office@harbour.example', from_name: 'Harbour Plumbing'})});
    }""")

    # Turn it on: a code arrives, and entering it finishes the job.
    page.goto(base + "/account")
    page.get_by_role("button", name="Turn on two-factor login").click()
    page.get_by_text("We've sent a code to").wait_for()
    page.get_by_label("Code").fill(latest_code())
    page.get_by_role("button", name="Turn on", exact=True).click()
    page.get_by_text("Two-factor login is on.").wait_for()
    page.screenshot(path=out + "f1-account.png", full_page=True)

    # Log out and back in: the password alone isn't enough.
    page.get_by_role("button", name="Log out").click()
    log_in(page)
    page.get_by_role("heading", name="Check your email").wait_for()
    page.screenshot(path=out + "f2-code.png")
    page.get_by_label("Code").fill("000000" if latest_code() != "000000" else "111111")
    page.get_by_role("button", name="Log in").click()
    page.get_by_text("That code isn't right").wait_for()
    page.get_by_label("Code").fill(latest_code())
    page.get_by_label("Don't ask again on this device for 30 days").check()
    page.get_by_role("button", name="Log in").click()
    page.get_by_role("link", name="Inbox").wait_for()

    # This device is remembered: straight in next time.
    sent = len(mail)
    page.get_by_role("button", name="Log out").click()
    log_in(page)
    page.get_by_role("link", name="Inbox").wait_for()
    assert len(mail) == sent

    # Turn it off again (needs the password).
    page.goto(base + "/account")
    page.get_by_text("1 device skips the code").wait_for()
    page.get_by_role("button", name="Turn off…").click()
    page.get_by_label("Your password").fill(PASSWORD)
    page.get_by_role("button", name="Turn off", exact=True).click()
    page.get_by_text("Two-factor login is off.").wait_for()

    # The owner's switch on Logins.
    page.goto(base + "/settings/users")
    page.get_by_label("Require it for everyone who uses these books").wait_for()
    page.screenshot(path=out + "f3-logins.png", full_page=True)
    print("errors:", errors)
    b.close()
