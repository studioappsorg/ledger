"""Runtime configuration.

Every setting has a working default so `docker run` needs no environment
variables. Override with LEDGERSTUDIO_* variables where needed.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

_REPO_WEB = Path(__file__).resolve().parents[2] / "web" / "dist"

# Where each entity's books were found, so the folders are only searched once.
_PLACES: dict[tuple[Path, str], Path] = {}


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
        if self.accounts_dir.is_dir():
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
        return cls(
            data_dir=Path(os.environ.get("LEDGERSTUDIO_DATA_DIR", "./data")).resolve(),
            base_url=os.environ.get("LEDGERSTUDIO_BASE_URL", "http://localhost:8080").rstrip("/"),
            web_dir=Path(os.environ.get("LEDGERSTUDIO_WEB_DIR", str(_REPO_WEB))).resolve(),
            backups=Path(os.environ["LEDGERSTUDIO_BACKUP_DIR"]).resolve()
            if os.environ.get("LEDGERSTUDIO_BACKUP_DIR")
            else None,
            scheduler=os.environ.get("LEDGERSTUDIO_SCHEDULER", "on") != "off",
        )
