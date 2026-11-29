"""Getting paid: the Overdue tab with reminders, a reminder from an invoice, and a customer's
statement (run after browser-sales.py). Catches the emails on port 2526."""
import os
import re
import socket
import threading
from playwright.sync_api import sync_playwright, expect
base = os.environ.get("BASE", "http://127.0.0.1:8099"); out = os.environ.get("OUT", "/tmp/ledgerstudio-shots/"); os.makedirs(out, exist_ok=True)
mail: list[str] = []


def serve_smtp(port=2526):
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

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("CHROME", "/usr/bin/google-chrome"), args=["--no-sandbox"])
    page = b.new_page(viewport={"width": 1280, "height": 900})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: m.type == "error" and errors.append(m.text))
    page.goto(base)
    page.get_by_label("Email").fill("gavin@example.com"); page.get_by_label("Password").fill("correct horse battery")
    page.get_by_role("button", name="Log in").click()
    page.get_by_role("link", name="Inbox").wait_for()

    # Email through the catcher; an old invoice for a customer with an email address.
    page.evaluate("""async () => {
      const me = await (await fetch('/api/v1/auth/me')).json();
      const h = {'Content-Type': 'application/json', 'X-CSRF-Token': me.csrf_token};
      const call = async (method, path, body) => (await fetch('/api/v1' + path, {method, headers: h, body: JSON.stringify(body)})).json();
      await call('PUT', '/settings/email', {host: '127.0.0.1', port: 2526, security: 'none', from_email: 'office@harbour.example'});
      const who = await call('POST', '/contacts', {name: 'Late Payers Ltd', email: 'accounts@late.example'});
      const day = (n) => new Date(Date.now() - n * 86400000).toISOString().slice(0, 10);
      const inv = await call('POST', '/invoices', {contact_id: who.id, date: day(10), due_date: day(5), lines: [{description: 'Hot water service', unit_price: '400.00', account: '4100'}]});
      await call('POST', '/invoices/' + inv.id + '/approve');
    }""")

    # Money in → Overdue: everyone late, ticked if they have an email address.
    page.get_by_role("button", name="Money in").hover()
    page.locator(".app-menu__list").get_by_role("link", name=re.compile("^Overdue")).click()
    row = page.locator("tr", has_text="Late Payers Ltd")
    row.wait_for()
    expect(row.get_by_role("checkbox")).to_be_checked()
    page.screenshot(path=out + "c1-overdue.png", full_page=True)
    page.once("dialog", lambda d: d.accept())
    page.get_by_role("button", name=re.compile(r"Send reminders")).click()
    page.get_by_text("Reminders sent to Late Payers Ltd").wait_for()
    assert any("accounts@late.example" in m and "Statement-Late-Payers-Ltd" in m for m in mail), mail[-1][:400] if mail else "no mail"
    row.get_by_text("Never").wait_for(state="detached")

    # From the invoice: an editable reminder.
    row.get_by_role("link", name=re.compile(r"INV-")).click()
    page.get_by_role("button", name="Send a reminder").click()
    page.get_by_label("Message").wait_for()
    expect(page.get_by_label("Message")).to_have_value(re.compile("is still owing"))
    page.get_by_text(re.compile(r"Reminded (once|\d+ times)")).wait_for()
    page.screenshot(path=out + "c2-reminder.png", full_page=True)
    page.get_by_role("button", name="Send reminder", exact=True).click()
    page.get_by_text("Reminder emailed to accounts@late.example").wait_for()

    # The customer's statement: activity for a period, emailed.
    page.goto(base + "/contacts")
    page.get_by_text("Late Payers Ltd").first.click()
    card = page.locator(".statement-card")
    card.get_by_role("button", name="Activity for a period").click()
    import datetime
    card.get_by_label("From").fill((datetime.date.today() - datetime.timedelta(days=30)).isoformat())
    card.get_by_label("To").fill(datetime.date.today().isoformat())
    expect(card.locator("strong")).to_contain_text("440.00")
    card.get_by_role("button", name="Email it").click()
    card.get_by_text("Statement emailed to accounts@late.example").wait_for()
    page.screenshot(path=out + "c3-statement.png", full_page=True)
    print("errors:", errors)
    b.close()
