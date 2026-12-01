"""Runtime configuration.

Every setting has a working default so `docker run` needs no environment
variables. Override with LEDGER_* variables where needed. The LEDGERSTUDIO_* names
from before the rename to Ledger (0.10) still work, so existing installs need no changes.
"""

from __future__ import annotations

import os
import re
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import overload

_REPO_WEB = Path(__file__).resolve().parents[3] / "web" / "dist"

ENV_PREFIX = "LEDGER_"
LEGACY_ENV_PREFIX = "LEDGERSTUDIO_"
"""Before the rename to Ledger (0.10) every variable started LEDGERSTUDIO_. Those names are
still read when the new name isn't set."""


@overload
def env(name: str, default: str) -> str: ...
@overload
def env(name: str, default: None = None) -> str | None: ...
def env(name: str, default: str | None = None) -> str | None:
    """LEDGER_<name>, else LEDGERSTUDIO_<name>, else the default."""
    value = os.environ.get(ENV_PREFIX + name)
    if value is None:
        value = os.environ.get(LEGACY_ENV_PREFIX + name)
    return default if value is None else value


# Where each entity's books were found, so the folders are only searched once.
_PLACES: dict[tuple[Path, str], Path] = {}

HUB_ACCOUNT_NAMES: dict[str, str] = {}
"""Behind StudioHub: each account's username (its folder name), by account id. Filled from the
main database as accounts are first used (hub.ensure_account, hub.known_name)."""

ACCOUNT_NAME = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
"""StudioHub account usernames: lowercase letters, digits and hyphens, DNS-safe."""

HUB_ACCOUNT: ContextVar[str | None] = ContextVar("ledgerstudio_hub_account", default=None)
"""Behind StudioHub: the account the request in hand is for (the gateway names it). Lists of
books, accounts and access only ever show that account (hub.HubScope sets it)."""

HUB_SLUG = "ledger"
"""Ledger's name in StudioHub: its address (/ledger) and its folder in each account."""


def _valid(kind: str, value: str) -> str:
    if not value.replace("_", "").isalnum():
        raise ValueError(f"Not an {kind} id: {value!r}")
    return value


@dataclass(frozen=True, slots=True)
class Book:
    """One entity's books: its own folder with its own database and attachments."""

    entity_id: str
    folder: Path

    @property
    def database_path(self) -> Path:
        return self.folder / "ledgerstudio.db"

    @property
    def attachments_dir(self) -> Path:
        return self.folder / "attachments"


@dataclass(frozen=True, slots=True)
class Settings:
    data_dir: Path
    """Holds the main database (logins and the list of entities), each entity's books
    under books/, and backups. Mounted as a volume in Docker."""

    base_url: str = "http://localhost:8080"
    """Public address of this install. Set by the installer."""

    web_dir: Path = field(default=_REPO_WEB)
    """The built web app (`web/dist`), served at `/` once it exists."""

    # ------------------------------------------------------------------ behind StudioHub

    hub: bool = False
    """Run behind StudioHub (STUDIO_HUB=on): StudioHub signs people in and says what role they
    have; its accounts are Ledger's accounts. See hub.py."""

    hub_root: Path | None = None
    """Behind StudioHub: the data folder it shares with every app. Each account's books go in
    `<hub_root>/<account>/ledger/books/<entity>/`; data_dir is then `<hub_root>/_apps/ledger/`,
    for the main database (people, accounts, the list of books, API keys) and backups."""

    base_path: str = ""
    """Where the hub serves the app, e.g. /ledger (STUDIO_BASE_PATH)."""

    hub_url: str = ""
    """The hub's internal address (STUDIO_HUB_URL), for its keys and the user list."""

    app_credential: str = ""
    """This install's credential for the hub's API (STUDIO_APP_CREDENTIAL)."""

    gateway_ips: tuple[str, ...] = ()
    """The gateway's addresses (STUDIO_GATEWAY_IPS): the only ones whose X-Studio-* headers,
    and X-Forwarded-For, are believed."""

    @property
    def secure_cookies(self) -> bool:
        return self.base_url.startswith("https://")

    @property
    def database_path(self) -> Path:
        """The main database: logins, sessions, API keys and the list of entities."""
        return self.data_dir / "ledgerstudio.db"

    @property
    def books_dir(self) -> Path:
        """Where books were kept before accounts (0.8 to 0.9.13); moved on upgrade."""
        return self.data_dir / "books"

    @property
    def accounts_dir(self) -> Path:
        return self.data_dir / "accounts"

    def account_folder(self, account_id: str) -> Path:
        if self.hub and self.hub_root is not None:
            # The hub's account folder, by its username: <hub data>/<account>/ledger/.
            return self.hub_root / HUB_ACCOUNT_NAMES[_valid("account", account_id)] / HUB_SLUG
        return self.accounts_dir / _valid("account", account_id)

    def book(self, entity_id: str, account_id: str | None = None) -> Book:
        """An entity's books: data/accounts/<account>/books/<entity>/. Give the account when
        it's known (always, for new books); otherwise the folder is looked up once and then
        remembered."""
        _valid("entity", entity_id)
        key = (self.data_dir, entity_id)
        if account_id:
            folder = self.account_folder(account_id) / "books" / entity_id
            _PLACES[key] = folder
            return Book(entity_id, folder)
        known = _PLACES.get(key)
        if known is not None:
            return Book(entity_id, known)
        if self.hub and self.hub_root is not None:
            for found in self.hub_root.glob(f"*/{HUB_SLUG}/books/{entity_id}"):
                _PLACES[key] = found
                return Book(entity_id, found)
        elif self.accounts_dir.is_dir():
            for found in self.accounts_dir.glob(f"*/books/{entity_id}"):
                _PLACES[key] = found
                return Book(entity_id, found)
        return Book(entity_id, self.books_dir / entity_id)

    def forget_places(self) -> None:
        """After folders are moved or replaced wholesale (a restore)."""
        for key in [k for k in _PLACES if k[0] == self.data_dir]:
            del _PLACES[key]

    backups: Path | None = None
    """Where backups go (default: the data folder's backups/). The installer keeps them
    outside the data folder, in the install's backups folder."""

    scheduler: bool = True
    """Make repeating invoices and bills as they come due (hourly). Off in tests."""

    @property
    def backup_dir(self) -> Path:
        return self.backups or self.data_dir / "backups"

    @classmethod
    def from_env(cls) -> Settings:
        data = Path(env("DATA_DIR", "./data")).resolve()
        hub = os.environ.get("STUDIO_HUB", "off").strip().lower() in ("on", "1", "true", "yes")
        return cls(
            data_dir=data / "_apps" / HUB_SLUG if hub else data,
            hub=hub,
            hub_root=data if hub else None,
            base_path=os.environ.get("STUDIO_BASE_PATH", "").strip().rstrip("/"),
            hub_url=os.environ.get("STUDIO_HUB_URL", "").strip().rstrip("/"),
            app_credential=os.environ.get("STUDIO_APP_CREDENTIAL", "").strip(),
            gateway_ips=tuple(
                ip.strip() for ip in os.environ.get("STUDIO_GATEWAY_IPS", "").split(",") if ip.strip()
            ),
            base_url=env("BASE_URL", "http://localhost:8080").rstrip("/"),
            web_dir=Path(env("WEB_DIR", str(_REPO_WEB))).resolve(),
            backups=Path(env("BACKUP_DIR", "")).resolve() if env("BACKUP_DIR") else None,
            scheduler=env("SCHEDULER", "on") != "off",
        )
