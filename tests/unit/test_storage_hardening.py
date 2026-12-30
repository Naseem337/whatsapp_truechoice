from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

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


def test_daily_backup_is_skipped_when_the_disk_is_nearly_full(tmp_path: Path, monkeypatch, caplog):
    import app.storage.backup as backup_module

    db_path = tmp_path / "app.sqlite3"
    SQLiteRepository(db_path).close()
    monkeypatch.setattr(backup_module, "disk_usage", lambda path: SimpleNamespace(free=10 * 2**20))  # 10 MB
    with caplog.at_level("ERROR"):
        assert run_daily_backup(db_path, tmp_path, now=NOW) is None
    assert list((tmp_path / "backups").glob("app-*.sqlite3")) == []  # the live database's disk is never filled
    assert "backup skipped" in caplog.text


def test_manual_backup_goes_next_to_the_database(tmp_path: Path):
    from app.tools.backup import main

    db_path = tmp_path / "volume" / "app.sqlite3"  # Railway: /data/app.sqlite3 on the volume, DATA_DIR unset
    db_path.parent.mkdir()
    SQLiteRepository(db_path).close()
    assert main(["--source", str(db_path)]) == 0
    assert len(list((db_path.parent / "backups").glob("app-*.sqlite3"))) == 1


def test_production_startup_refuses_default_or_unwritable_data_dir(tmp_path: Path, monkeypatch):
    # 1. Omitted DATA_DIR (defaulting inside app folder) is refused in production
    monkeypatch.delenv("DATA_DIR", raising=False)
    s_default = Settings(env="production")
    with pytest.raises(RuntimeError, match="without explicit DATA_DIR"):
        build_repository(s_default)

    # 2. Explicit DATA_DIR=/app/data even when it matches DEFAULT_DATA_DIR IS allowed if writable
    import app.settings as settings_mod
    app_data = tmp_path / "app" / "data"
    app_data.mkdir(parents=True)
    monkeypatch.setattr(settings_mod, "DEFAULT_DATA_DIR", app_data)
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("DATA_DIR", str(app_data))
    monkeypatch.setenv("SQLITE_PATH", str(app_data / "app.sqlite3"))
    s_explicit = Settings()
    repo_ok = build_repository(s_explicit)
    repo_ok.close()

    # 3. Non-writable DATA_DIR (e.g. a regular file path instead of a directory) is refused
    not_a_dir = tmp_path / "blocked_file"
    not_a_dir.write_text("not a directory")
    s_bad = Settings(env="production", data_dir=not_a_dir)
    with pytest.raises(RuntimeError, match="not writable"):
        build_repository(s_bad)


def test_login_throttle_uses_x_forwarded_for_per_client_ip(tmp_path: Path, monkeypatch):
    from fastapi.testclient import TestClient
    from app.core.client_config import load_client_config
    from app.core.clock import FixedClock
    from app.main import create_app
    from app.runtime import Runtime
    from app.settings import SecretNotFound, get_settings

    monkeypatch.setenv("SESSION_SECRET", "xff-secret")
    get_settings.cache_clear()

    class _Secrets:
        def get(self, name: str) -> str:
            if name == "truechoice/dashboard_password":
                return "boss-pass"
            raise SecretNotFound(name)

    repo = SQLiteRepository(tmp_path / "xff.sqlite3", lead_key_secret="xff-secret")
    try:
        cfg = load_client_config("truechoice", Path(__file__).resolve().parents[2] / "clients")
        rt = Runtime({"truechoice": cfg}, repo, _Secrets(), FixedClock(NOW))
        with TestClient(create_app(rt), follow_redirects=False) as client:
            # Spoofed leftmost X-Forwarded-For with changing fake IPs still shares the rightmost proxy-appended IP and gets locked
            for idx in range(MAX_FAILURES):
                client.post(
                    "/api/v1/truechoice/auth/login",
                    json={"username": "admin", "pin": "0000"},
                    headers={"X-Forwarded-For": f"10.0.0.{idx + 1}, 203.0.113.10"},
                )
            locked_res = client.post(
                "/api/v1/truechoice/auth/login",
                json={"username": "admin", "pin": "boss-pass"},
                headers={"X-Forwarded-For": "192.168.99.99, 203.0.113.10"},
            )
            assert locked_res.status_code == 429 and "Too many attempts, try later." in locked_res.text

            # Different real IP behind the same proxy is NOT per-IP locked out yet
            other_res = client.post(
                "/api/v1/truechoice/auth/login",
                json={"username": "admin", "pin": "boss-pass"},
                headers={"X-Forwarded-For": "10.0.0.1, 203.0.113.20"},
            )
            assert other_res.status_code == 200

            # Same username failing from 5 different real IPs (2 failures each = 10 total) triggers account lockout
            for ip_idx in range(5):
                for _ in range(2):
                    client.post(
                        "/api/v1/truechoice/auth/login",
                        json={"username": "fariz", "pin": "0000"},
                        headers={"X-Forwarded-For": f"198.51.100.{ip_idx + 1}"},
                    )
            acct_locked = client.post(
                "/api/v1/truechoice/auth/login",
                json={"username": "fariz", "pin": "1111"},
                headers={"X-Forwarded-For": "198.51.100.99"},
            )
            assert acct_locked.status_code == 429 and "Too many attempts, try later." in acct_locked.text
    finally:
        repo.close()
