"""Installs and backups from before the rename to Ledger (0.10) keep working."""

from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

import pytest

from studioapps.ledger import backup
from studioapps.ledger.config import Settings, env


def test_the_new_variable_names_win_and_the_old_ones_still_work(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LEDGER_BASE_URL", raising=False)
    monkeypatch.setenv("LEDGERSTUDIO_BASE_URL", "https://old.example")
    assert env("BASE_URL") == "https://old.example"
    assert Settings.from_env().base_url == "https://old.example"
    monkeypatch.setenv("LEDGER_BASE_URL", "https://new.example")
    assert Settings.from_env().base_url == "https://new.example"
    monkeypatch.delenv("LEDGER_BASE_URL")
    monkeypatch.delenv("LEDGERSTUDIO_BASE_URL")
    assert env("BASE_URL", "fallback") == "fallback"


def test_the_backup_folder_setting_still_works_under_its_old_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("LEDGER_BACKUP_DIR", raising=False)
    monkeypatch.setenv("LEDGERSTUDIO_BACKUP_DIR", str(tmp_path / "old-backups"))
    assert Settings.from_env().backup_dir == (tmp_path / "old-backups").resolve()


def test_pruning_counts_backups_from_before_the_rename(
    tmp_path: Path, settings: Settings, client: object
) -> None:
    folder = settings.backup_dir
    folder.mkdir(parents=True, exist_ok=True)
    made = backup.create(settings)
    old = []
    for day in (1, 2, 3):
        path = folder / f"ledgerstudio-2026-11-0{day}-000000.zip"
        shutil.copyfile(made, path)
        os.utime(path, (time.time() - 86400 * (10 - day),) * 2)
        old.append(path)
    made.unlink()
    newest = backup.create(settings, keep=2)
    left = sorted(p.name for p in folder.glob("*.zip") if "before-restore" not in p.name)
    assert newest.name.startswith("ledger-2") and newest.name in left
    assert left == sorted([newest.name, old[-1].name])
    # A backup from before the rename still restores.
    assert backup.inspect(old[-1])["kind"] == "install"
