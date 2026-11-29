"""Sign-up, invitations and forgotten passwords (run after browser-smoke.py). The
administrator sets up the install email and opens sign-up; someone signs up and confirms
their address; a bookkeeper accepts an invitation to the books; someone else is invited to
start an account of their own; the administrator resets a forgotten password. Catches the
emails with a tiny SMTP server on port 2526."""
import email
import email.policy
import os
import re
import socket
import threading
from playwright.sync_api import sync_playwright
base = os.environ.get("BASE", "http://127.0.0.1:8099"); out = os.environ.get("OUT", "/tmp/ledgerstudio-shots/"); os.makedirs(out, exist_ok=True)
PASSWORD = "correct horse battery"
mail: list[email.message.EmailMessage] = []


def serve_smtp(port=2526):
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
                send("354 go"); body = b""
                while (l := f.readline()) not in (b".\r\n", b""): body += l
                mail.append(email.message_from_bytes(body, policy=email.policy.default)); send("250 ok")
            elif cmd == "QUIT": send("221 bye"); break
            else: send("250 ok")
        conn.close()
    while True:
        c, _ = server.accept(); threading.Thread(target=talk, args=(c,), daemon=True).start()


threading.Thread(target=serve_smtp, daemon=True).start()


def wait_mail(page, count):
    for _ in range(50):
        if len(mail) >= count: return mail[count - 1]
        page.wait_for_timeout(100)
    raise AssertionError(f"expected {count} emails, have {len(mail)}")


def link_in(message, path):
    text = message.get_body(preferencelist=("plain",)).get_content()
    found = re.search(rf"https?://\S+{path}\?token=[\w-]+", text)
    assert found, text[:500]
    return found.group(0)


def log_in(page, who, password=PASSWORD):
    page.get_by_label("Email").fill(who); page.get_by_label("Password").fill(password)
    page.get_by_role("button", name="Log in").click()


with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("CHROME", "/usr/bin/google-chrome"), args=["--no-sandbox"])
    ctx = b.new_context(viewport={"width": 1280, "height": 900})
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))

    # No install email yet: the login page has no reset or sign-up links.
    page.goto(base)
    page.get_by_role("button", name="Log in").wait_for()
    assert page.get_by_role("link", name="Forgot password?").count() == 0
    log_in(page, "gavin@example.com")
    page.get_by_role("link", name="Inbox").wait_for()

    # Settings: the install email, a test, then open sign-up.
    page.goto(base + "/settings")
    card = page.locator("form", has=page.get_by_role("heading", name="Install email"))
    card.get_by_label("Server", exact=True).fill("127.0.0.1"); card.get_by_label("Port", exact=True).fill("2526")
    card.get_by_label("Security").select_option("none")
    card.get_by_label("Send from (email)").fill("hello@install.example")
    card.get_by_label("Send from (name)").fill("LedgerStudio")
    card.get_by_role("button", name="Save").click()
    card.get_by_text("Saved.").wait_for()
    card.get_by_label("Send a test to").fill("gavin@example.com")
    card.get_by_role("button", name="Send test").click()
    card.get_by_text("Test email sent").wait_for()
    assert wait_mail(page, 1)["Subject"] == "LedgerStudio test email"

    signup_card = page.locator("form", has=page.get_by_role("heading", name="Sign-up"))
    signup_card.get_by_label("Sign-up").select_option("open")
    signup_card.get_by_role("button", name="Save").click()
    signup_card.get_by_text("Saved.").wait_for()

    invite_card = page.locator("form", has=page.get_by_role("heading", name="Invite someone to start an account"))
    invite_card.get_by_label("Name").fill("Cara"); invite_card.get_by_label("Email").fill("cara@example.com")
    invite_card.get_by_role("button", name="Send invitation").click()
    invite_card.get_by_text("Invitation sent to cara@example.com").wait_for()
    cara_link = link_in(wait_mail(page, 2), "/invite")
    page.screenshot(path=out + "s1-install.png", full_page=True)

    # Logins: invite a bookkeeper by email.
    page.goto(base + "/settings/users")
    page.get_by_label("Name", exact=True).fill("Bea")
    page.get_by_label("Email", exact=True).fill("bea@example.com")
    page.get_by_label("How they get in").select_option("invite")
    page.get_by_role("button", name="Send invitation").click()
    page.get_by_text("Invitation sent to bea@example.com").wait_for()
    bea_link = link_in(wait_mail(page, 3), "/invite")
    page.screenshot(path=out + "s2-logins.png", full_page=True)
    page.get_by_role("button", name="Log out").click()

    # The login page now offers both.
    page.get_by_role("link", name="Forgot password?").wait_for()
    page.screenshot(path=out + "s3-login.png")

    # Someone signs up and confirms their address.
    page.get_by_role("link", name="Create an account").click()
    page.get_by_label("Your name").fill("Dan")
    page.get_by_label("Email").fill("dan@example.com")
    page.get_by_label("Password").fill(PASSWORD)
    page.get_by_label("Business or club name").fill("Dan's Bikes")
    page.screenshot(path=out + "s4-signup.png")
    page.get_by_role("button", name="Create account").click()
    page.get_by_role("heading", name="Check your email").wait_for()
    page.goto(link_in(wait_mail(page, 4), "/verify"))
    page.get_by_text("About your books").wait_for()  # their own, empty books: the welcome questions
    assert page.get_by_label("Your business name").input_value() == "Dan's Bikes"
    page.screenshot(path=out + "s5-verified.png", full_page=True)
    page.get_by_role("button", name="Log out").click()

    # Bea accepts the invitation to Harbour Plumbing.
    page.goto(bea_link)
    page.get_by_role("heading", name="Join Harbour Plumbing").wait_for()
    page.get_by_text("as a bookkeeper").wait_for()
    page.screenshot(path=out + "s6-accept.png")
    page.get_by_label("Password").fill(PASSWORD)
    page.get_by_role("button", name="Accept and log in").click()
    page.get_by_role("link", name="Inbox").wait_for()
    page.get_by_role("button", name="Log out").click()

    # Cara starts an account of her own.
    page.goto(cara_link)
    page.get_by_role("heading", name="Start your account").wait_for()
    page.get_by_label("Password").fill(PASSWORD)
    page.get_by_role("button", name="Accept and log in").click()
    page.get_by_text("About your books").wait_for()
    page.get_by_role("button", name="Log out").click()

    # An invitation only works once.
    page.goto(bea_link)
    page.get_by_role("heading", name="That invitation didn't work").wait_for()

    # Gavin forgets his password.
    page.goto(base)
    page.get_by_role("link", name="Forgot password?").click()
    page.get_by_label("Email").fill("gavin@example.com")
    page.get_by_role("button", name="Send the link").click()
    page.get_by_role("heading", name="Check your email").wait_for()
    page.goto(link_in(wait_mail(page, 5), "/reset"))
    page.get_by_label("New password").fill("a brand new password")
    page.get_by_role("button", name="Change password").click()
    page.get_by_role("heading", name="Password changed").wait_for()
    page.get_by_role("link", name="Log in").click()
    log_in(page, "gavin@example.com", "a brand new password")
    page.get_by_role("link", name="Inbox").wait_for()

    # The administrator sees the new accounts.
    page.goto(base + "/settings")
    page.get_by_role("cell", name="Dan's Bikes").wait_for()
    page.screenshot(path=out + "s7-accounts.png", full_page=True)
    print("emails:", [m["Subject"] for m in mail])
    print("errors:", errors)
    assert not errors
    b.close()
