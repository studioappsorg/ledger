"""SQLite access, transactions and schema migrations (the shared studioapps.common.db).

Repositories never open transactions themselves. Each API write runs inside a
single `transaction()`, so a request either fully applies or not at all.
"""

from __future__ import annotations

from studioapps.common.db import connect, migrate_database, migrations, now, statements, transaction

from .config import Settings

__all__ = [
    "BOOK_MIGRATIONS",
    "MAIN_MIGRATIONS",
    "connect",
    "migrate",
    "migrate_book",
    "migrate_database",
    "migrations",
    "now",
    "statements",
    "transaction",
]

BOOK_MIGRATIONS = "studioapps.ledger.migrations"
MAIN_MIGRATIONS = "studioapps.ledger.migrations_main"


def migrate_book(settings: Settings, entity_id: str) -> list[str]:
    book = settings.book(entity_id)
    return migrate_database(book.database_path, BOOK_MIGRATIONS, settings.backup_dir, entity_id)


def migrate(settings: Settings) -> list[str]:
    """Bring the main database and every entity's books up to date (upgrading a 0.7
    install, which kept one set of books in the main database, on the way)."""
    from .entities import entity_ids, upgrade_single_book

    settings.data_dir.mkdir(parents=True, exist_ok=True)
    done = upgrade_single_book(settings)
    done += [
        f"main/{name}"
        for name in migrate_database(settings.database_path, MAIN_MIGRATIONS, settings.backup_dir, "main")
    ]
    conn = connect(settings.database_path)
    try:
        from .tenancy import upgrade as into_accounts

        done += into_accounts(settings, conn)
        ids = entity_ids(conn)
    finally:
        conn.close()
    for entity_id in ids:
        done += [f"{entity_id}/{name}" for name in migrate_book(settings, entity_id)]
    return done
