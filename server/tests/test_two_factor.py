"""0.9.8: two-factor login with a 6-digit code sent by email."""

from __future__ import annotations

import re
from email.message import EmailMessage

import pytest
from fastapi.testclient import TestClient

from studioapps.ledger.cli import main
from studioapps.ledger.config import Settings

from .conftest import OWNER
from .test_entities import V1, books, call, login
from .test_sales import smtp

__all__ = ["smtp"]


def setup_with_email(client: TestClient) -> dict[str, str]:
    csrf = {"X-CSRF-Token": client.post(f"{V1}/auth/setup", json=OWNER).json()["csrf_token"]}
    books(client, csrf, "Corner Shop", "AU")
    call(
        client,
        csrf,
        "PUT",
        "/settings/email",
        {"host": "mail.example.com", "from_email": "office@shop.example"},
    )
    return csrf


def code_in(message: EmailMessage) -> str:
    found = re.search(r"\b(\d{6})\b", str(message["Subject"]))
    assert found, message["Subject"]
    return found.group(1)


def turn_on(client: TestClient, csrf: dict[str, str], smtp: list[EmailMessage]) -> None:
    started = call(client, csrf, "POST", "/auth/two-factor/start")
    assert started["sent_to"].endswith("@example.com") and "•" in started["sent_to"]
    assert smtp[-1]["To"] == OWNER["email"].lower()
    call(
        client,
        csrf,
        "POST",
        "/auth/two-factor/confirm",
        {"challenge": started["challenge"], "code": "000000x"},
        422,
    )
    done = call(
        client,
        csrf,
        "POST",
        "/auth/two-factor/confirm",
        {"challenge": started["challenge"], "code": code_in(smtp[-1])},
    )
    assert done["on"] is True


def test_turning_it_on_and_logging_in_with_a_code(client: TestClient, smtp: list[EmailMessage]) -> None:
    csrf = setup_with_email(client)
    assert call(client, csrf, "GET", "/auth/two-factor")["can_send"] is True
    turn_on(client, csrf, smtp)

    other = TestClient(client.app)
    first = other.post(
        f"{V1}/auth/login", json={"email": OWNER["email"], "password": OWNER["password"]}
    ).json()
    assert "user" not in first and first["two_factor"]["challenge"]
    assert other.get(f"{V1}/auth/me").status_code == 401  # no session yet
    challenge = first["two_factor"]["challenge"]

    bad = "123456" if code_in(smtp[-1]) != "123456" else "654321"
    wrong = other.post(f"{V1}/auth/login/code", json={"challenge": challenge, "code": bad})
    assert wrong.status_code == 401
    right = other.post(
        f"{V1}/auth/login/code", json={"challenge": challenge, "code": code_in(smtp[-1]), "remember": True}
    )
    assert right.status_code == 200, right.text
    assert other.get(f"{V1}/auth/me").json()["user"]["two_factor"]["on"] is True
    # The code is used up.
    again = other.post(f"{V1}/auth/login/code", json={"challenge": challenge, "code": code_in(smtp[-1])})
    assert again.status_code == 410

    # "Don't ask again on this device": the next login there needs no code.
    sent = len(smtp)
    trusted = other.post(f"{V1}/auth/login", json={"email": OWNER["email"], "password": OWNER["password"]})
    assert "user" in trusted.json() and len(smtp) == sent

    # The sign-in activity shows it.
    actions = [e["action"] for e in call(client, csrf, "GET", "/users/activity")["data"]]
    assert {"two_factor.on", "login.code_sent", "login.code_failed", "login.success"} <= set(actions)


def test_codes_run_out(client: TestClient, smtp: list[EmailMessage]) -> None:
    csrf = setup_with_email(client)
    turn_on(client, csrf, smtp)
    other = TestClient(client.app)
    challenge = other.post(
        f"{V1}/auth/login", json={"email": OWNER["email"], "password": OWNER["password"]}
    ).json()["two_factor"]["challenge"]
    right = code_in(smtp[-1])
    wrong = "000000" if right != "000000" else "111111"
    for _ in range(5):
        assert (
            other.post(f"{V1}/auth/login/code", json={"challenge": challenge, "code": wrong}).status_code
            == 401
        )
    # Five wrong tries and even the right code no longer works.
    assert (
        other.post(f"{V1}/auth/login/code", json={"challenge": challenge, "code": right}).status_code == 429
    )
    # Asking for another code straight away is refused.
    fresh = other.post(
        f"{V1}/auth/login", json={"email": OWNER["email"], "password": OWNER["password"]}
    ).json()
    resend = {"challenge": fresh["two_factor"]["challenge"]}
    assert other.post(f"{V1}/auth/login/resend", json=resend).status_code == 429


def test_needs_email_and_password_to_turn_off(client: TestClient, smtp: list[EmailMessage]) -> None:
    csrf = {"X-CSRF-Token": client.post(f"{V1}/auth/setup", json=OWNER).json()["csrf_token"]}
    books(client, csrf, "Corner Shop", "AU")
    assert call(client, csrf, "GET", "/auth/two-factor")["can_send"] is False
    call(client, csrf, "POST", "/auth/two-factor/start", status=409)
    call(
        client,
        csrf,
        "PUT",
        "/settings/email",
        {"host": "mail.example.com", "from_email": "office@shop.example"},
    )
    turn_on(client, csrf, smtp)
    call(client, csrf, "POST", "/auth/two-factor/off", {"password": "not it"}, 422)
    assert call(client, csrf, "POST", "/auth/two-factor/off", {"password": OWNER["password"]})["on"] is False
    fresh, _ = login(client, OWNER["email"], OWNER["password"])  # straight in again
    assert fresh.get(f"{V1}/auth/me").status_code == 200


def test_owner_can_require_it(client: TestClient, smtp: list[EmailMessage]) -> None:
    csrf = setup_with_email(client)
    made = call(
        client, csrf, "POST", "/users", {"name": "Bea", "email": "bea@example.com", "role": "bookkeeper"}, 201
    )
    password = made["temporary_password"]
    rule = call(client, csrf, "PUT", "/users/two-factor", {"required": True})
    assert rule["required"] is True and len(rule["on"]) == 2

    bea = TestClient(client.app)
    first = bea.post(f"{V1}/auth/login", json={"email": "bea@example.com", "password": password}).json()
    assert first["two_factor"]["sent_to"].startswith("b")
    assert smtp[-1]["To"] == "bea@example.com"
    ok = bea.post(
        f"{V1}/auth/login/code",
        json={"challenge": first["two_factor"]["challenge"], "code": code_in(smtp[-1])},
    )
    assert ok.status_code == 200
    bea_csrf = {"X-CSRF-Token": ok.json()["csrf_token"]}
    assert bea.get(f"{V1}/auth/two-factor").json()["required_by"]
    # Can't be switched off while the books require it.
    response = bea.post(f"{V1}/auth/two-factor/off", json={"password": password}, headers=bea_csrf)
    assert response.status_code == 409

    # Only the owner sets the rule.
    assert bea.put(f"{V1}/users/two-factor", json={"required": False}, headers=bea_csrf).status_code == 403


def test_locked_out_command(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    client: TestClient,
    settings: Settings,
    smtp: list[EmailMessage],
) -> None:
    csrf = setup_with_email(client)
    turn_on(client, csrf, smtp)
    call(client, csrf, "PUT", "/users/two-factor", {"required": True})
    monkeypatch.setenv("LEDGERSTUDIO_DATA_DIR", str(settings.data_dir))
    assert main(["two-factor-off", "--email", OWNER["email"]]) == 0
    assert "still require it" in capsys.readouterr().out
    assert main(["two-factor-off", "--email", OWNER["email"], "--books"]) == 0
    fresh, _ = login(client, OWNER["email"], OWNER["password"])
    assert fresh.get(f"{V1}/auth/me").status_code == 200
