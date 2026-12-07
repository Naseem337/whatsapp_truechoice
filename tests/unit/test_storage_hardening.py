from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.dashboard.auth import LOCK_SECONDS, MAX_FAILURES, LoginThrottle
from app.runtime import build_repository
from app.settings import DEFAULT_DATA_DIR, Settings
from app.storage.backup import run_daily_backup, verify_database
from app.storage.models import Rating
from app.storage.sqlite_repo import SQLiteRepository

NOW = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)


def test_login_throttle_persists_across_instances_and_expires(tmp_path: Path):
    db_path = tmp_path / "throttle.sqlite3"
    repo1 = SQLiteRepository(db_path)
    repo2 = SQLiteRepository(db_path)
    clock = [1_700_000_000.0]
    try:
        worker1 = LoginThrottle(repo=repo1, now_fn=lambda: clock[0])
        worker2 = LoginThrottle(repo=repo2, now_fn=lambda: clock[0])
        key = ("10.0.0.5", "admin")

        for _ in range(MAX_FAILURES):
            worker1.failed(key)

        # Second worker process sees the lockout immediately
        assert worker2.locked(key) is True

        # Advance past LOCK_SECONDS -> lockout expires
        clock[0] += LOCK_SECONDS + 1
        assert worker2.locked(key) is False
        assert repo2.get_login_attempt("admin", "10.0.0.5") == (0, 0.0)
    finally:
        repo1.close()
        repo2.close()


def test_daily_backup_creates_valid_db_and_prunes_old_backups(tmp_path: Path):
    data_dir = tmp_path / "persistent"
    data_dir.mkdir(parents=True)
    db_path = data_dir / "app.sqlite3"

    repo = SQLiteRepository(db_path, lead_key_secret="bak-secret")
    try:
        repo.save_rating(Rating("truechoice", "+919800012345", NOW, temp="hot", reason="Creta"))

        backups_dir = data_dir / "backups"
        backups_dir.mkdir(parents=True)
        old_file = backups_dir / f"app-{(NOW - timedelta(days=15)).strftime('%Y-%m-%d')}.sqlite3"
        keep_file = backups_dir / f"app-{(NOW - timedelta(days=5)).strftime('%Y-%m-%d')}.sqlite3"
        old_file.write_text("stale")
        keep_file.write_text("recent")

        created = run_daily_backup(db_path, data_dir, keep_days=14, now=NOW)
        assert created is not None and created.exists()
        assert created.name == f"app-{NOW.strftime('%Y-%m-%d')}.sqlite3"

        # Backup is a valid SQLite DB that opens cleanly and contains the saved rating
        counts = verify_database(created)
        assert counts["ratings"] == 1

        # Old (>14 days) pruned, recent (<14 days) kept
        assert not old_file.exists()
        assert keep_file.exists()
    finally:
        repo.close()


def test_production_startup_refuses_default_or_unwritable_data_dir(tmp_path: Path, monkeypatch):
    # 1. Default DATA_DIR inside app folder is refused in production
    s_default = Settings(env="production", data_dir=DEFAULT_DATA_DIR)
    with pytest.raises(RuntimeError, match="default DATA_DIR"):
        build_repository(s_default)

    # 2. Non-writable DATA_DIR (e.g. a regular file path instead of a directory) is refused
    not_a_dir = tmp_path / "blocked_file"
    not_a_dir.write_text("not a directory")
    s_bad = Settings(env="production", data_dir=not_a_dir)
    with pytest.raises(RuntimeError, match="not writable"):
        build_repository(s_bad)
