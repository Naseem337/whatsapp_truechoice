"""Stage 12.6 Final Closure Tests: AES-256-GCM, least-privilege role, consistency, recovery & security."""

from __future__ import annotations

import hashlib
import io
import json
import os
import secrets
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.dashboard.auth import Sessions
from app.settings import get_settings
from app.storage.pg_backup import (
    BACKUP_ADVISORY_LOCK_ID,
    BACKUP_ENCRYPTION_FORMAT,
    DuplicateBackupError,
    UnsupportedBackupFormatError,
    collect_system_health,
    compute_key_id,
    create_encrypted_pg_backup,
    decrypt_bytes,
    decrypt_stream,
    encrypt_bytes,
    encrypt_stream,
    ensure_backup_role,
    generate_backup_key,
    prune_pg_backups,
    restore_encrypted_pg_backup,
    validate_restore_target,
    verify_encrypted_pg_backup,
)
from app.storage.migrations_v13 import run_v13_migrations
from app.storage.models import Customer, Message
from app.storage.pg_migrations import run_pg_v2_migrations, PG_LATEST_SCHEMA_VERSION
from app.storage.pg_pool import UnsafeTargetError
from app.storage.pg_repo import PostgresRepository
from app.storage.sqlite_repo import SQLiteRepository

REPO_ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = REPO_ROOT / ".env.postgres.dev"


def _load_dev_env() -> dict[str, str]:
    if not ENV_FILE.exists():
        return {}
    out: dict[str, str] = {}
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def _pg_port() -> int:
    env = _load_dev_env()
    return int(env.get("POSTGRES_DEV_PORT") or os.environ.get("PG_DEV_PORT", "55432"))


def _admin_dsn_base() -> str:
    env = _load_dev_env()
    user = env.get("POSTGRES_DEV_USER", "postgres")
    pw = env.get("POSTGRES_DEV_PASSWORD") or os.environ.get("PG_DEV_ADMIN_PW", "tc_dev_admin_pw")
    return f"postgresql://{user}:{pw}@127.0.0.1:{_pg_port()}"


def _pg_available() -> bool:
    try:
        with psycopg.connect(f"{_admin_dsn_base()}/postgres", connect_timeout=2) as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


def _create_db(name: str) -> str:
    base = _admin_dsn_base()
    with psycopg.connect(f"{base}/postgres", autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
        conn.execute(f"CREATE DATABASE {name}")
    return f"{base}/{name}"


def _drop_db(name: str) -> None:
    try:
        base = _admin_dsn_base()
        with psycopg.connect(f"{base}/postgres", autocommit=True) as conn:
            conn.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
    except Exception:
        pass


class _Secrets:
    def get(self, key: str, default: str = "") -> str:
        return default


def test_aes256gcm_streaming_and_tcb1_rejection(tmp_path: Path) -> None:
    key = generate_backup_key()
    wrong_key = generate_backup_key()
    assert len(key) >= 32
    kid = compute_key_id(key)
    assert len(kid) == 12

    payload = b"PGDMP" + (b"0123456789abcdef" * 2048)
    ct = encrypt_bytes(payload, key, aad_metadata={"backup_id": "bak-test-1"})
    assert ct[:4] == b"TCBG"
    assert decrypt_bytes(ct, key) == payload

    # Multi-chunk bounded streaming (< 100 KiB chunk size)
    src = io.BytesIO(payload)
    dst = io.BytesIO()
    stats = encrypt_stream(src, dst, key, chunk_size=8192)
    assert stats["chunks"] >= 4
    assert stats["cipher"] == BACKUP_ENCRYPTION_FORMAT
    out = io.BytesIO()
    dec_stats = decrypt_stream(io.BytesIO(dst.getvalue()), out, key)
    assert dec_stats["chunks"] == stats["chunks"]
    assert out.getvalue() == payload

    # Wrong key, tamper, truncation, trailing bytes, missing key
    with pytest.raises(ValueError, match="authentication failed"):
        decrypt_bytes(ct, wrong_key)
    tampered = bytearray(ct)
    tampered[-20] ^= 0xFF
    with pytest.raises(ValueError, match="authentication failed"):
        decrypt_bytes(bytes(tampered), key)
    with pytest.raises(ValueError):
        decrypt_bytes(ct[:-10], key)
    with pytest.raises(ValueError, match="Trailing"):
        decrypt_bytes(ct + b"\x00", key)
    with pytest.raises(ValueError, match="required"):
        decrypt_bytes(ct, "")

    # Legacy TCB1 must be explicitly rejected, never reinterpreted or deleted
    legacy_file = tmp_path / "legacy.dump.enc"
    legacy_file.write_bytes(b"TCB1" + b"\x00" * 80)
    with pytest.raises(UnsupportedBackupFormatError, match="TCB1"):
        verify_encrypted_pg_backup(legacy_file, encryption_key=key)
    assert legacy_file.exists()


def test_restore_target_safeguards_and_retention_safety(tmp_path: Path) -> None:
    # Target validation checks
    with pytest.raises(UnsafeTargetError):
        validate_restore_target("postgresql://u:p@127.0.0.1:5432/tc_test", allow_destructive=False)
    with pytest.raises(UnsafeTargetError):
        validate_restore_target("postgresql://u:p@127.0.0.1:5432/truechoice_prod", allow_destructive=True)
    with pytest.raises(UnsafeTargetError):
        validate_restore_target("postgresql://u:p@db.internal:5432/tc_test", allow_destructive=True)
    with pytest.raises(UnsafeTargetError):
        validate_restore_target(
            "postgresql://u:p@127.0.0.1:5432/tc_test",
            allow_destructive=True,
            current_app_dsn="postgresql://u:p@127.0.0.1:5432/tc_test",
        )
    validate_restore_target(
        "postgresql://u:p@127.0.0.1:55432/tc_restore_test",
        allow_destructive=True,
        current_app_dsn="postgresql://u:p@127.0.0.1:55432/tc_active_test",
    )

    # Retention safety: protects latest_backup.json, ignores unrelated/sqlite files, supports dry_run
    now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    old_ts = (now - timedelta(days=30)).isoformat()
    for name, ts in [("pg-backup-old", old_ts), ("pg-backup-latest", old_ts)]:
        (tmp_path / f"{name}.dump.enc").write_bytes(b"stub")
        (tmp_path / f"{name}.sha256").write_text("abc", encoding="utf-8")
        (tmp_path / f"{name}.meta.json").write_text(
            json.dumps({"backup_file": f"{name}.dump.enc", "created_at": ts}),
            encoding="utf-8",
        )
    (tmp_path / "latest_backup.json").write_text(
        json.dumps({"backup_file": "pg-backup-latest.dump.enc"}),
        encoding="utf-8",
    )
    (tmp_path / "app.sqlite3").write_bytes(b"keep-me")
    (tmp_path / "unrelated.txt").write_text("keep-me", encoding="utf-8")

    dry = prune_pg_backups(tmp_path, keep_days=14, now=now, dry_run=True)
    assert dry["pruned"] == 0
    assert dry["candidates"] == ["pg-backup-old"]
    assert (tmp_path / "pg-backup-old.dump.enc").exists()

    real = prune_pg_backups(tmp_path, keep_days=14, now=now, dry_run=False)
    assert real["pruned"] == 1
    assert not (tmp_path / "pg-backup-old.dump.enc").exists()
    assert (tmp_path / "pg-backup-latest.dump.enc").exists()
    assert (tmp_path / "app.sqlite3").exists()
    assert (tmp_path / "unrelated.txt").exists()


def test_sqlite_v13_isolated_copy_preservation() -> None:
    """Verify isolated copies of historical 19-table and current 20-table SQLite DBs migrate to V13 safely."""
    src_curr = REPO_ROOT / "data" / "app.sqlite3"
    src_hist = REPO_ROOT / "data" / "backups" / "app-2026-12-10.sqlite3"
    if not src_curr.exists() or not src_hist.exists():
        pytest.skip("Preserved SQLite files not present.")

    import tempfile

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        copy_hist = td_path / "hist_copy.sqlite3"
        copy_curr = td_path / "curr_copy.sqlite3"
        shutil.copy2(src_hist, copy_hist)
        shutil.copy2(src_curr, copy_curr)

        for db_path in (copy_hist, copy_curr):
            run_v13_migrations(db_path)
            repo = SQLiteRepository(db_path, lead_key_secret="test-secret-v13")
            try:
                with repo._lock:
                    assert repo._connection.execute("SELECT 1").fetchone()[0] == 1
                    has_wh = repo._connection.execute(
                        "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='inbound_webhook_events'"
                    ).fetchone()[0]
                assert int(has_wh) == 1
            finally:
                repo.close()


@pytest.mark.skipif(not _pg_available(), reason="PostgreSQL dev container is not running")
def test_pg_backup_role_independent_cli_consistency_and_recovery(tmp_path: Path) -> None:
    """Verify least-privilege backup role, independent CLI, concurrent consistency, webhook/auth recovery & timings."""
    src_db = f"tc_s126_c_src_{secrets.token_hex(3)}_test"
    dst_db = f"tc_s126_c_dst_{secrets.token_hex(3)}_test"
    src_dsn = _create_db(src_db)
    dst_dsn = _create_db(dst_db)
    bak_key = generate_backup_key()
    t0 = datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc)

    try:
        run_pg_v2_migrations(src_dsn)
        role_pw = "tc_bak_pw_s126"
        role_info = ensure_backup_role(src_dsn, role_name="tc_backup_role", password=role_pw)
        assert role_info["role"] == "tc_backup_role"
        bak_dsn = f"postgresql://tc_backup_role:{role_pw}@127.0.0.1:{_pg_port()}/{src_db}"

        repo = PostgresRepository(src_dsn, lead_key_secret="s126-c-lead-sec", min_size=1, max_size=4)
        try:
            # Seed multi-tenant & multi-state data
            for cid in ("truechoice", "tenant_two"):
                repo.save_customer(Customer(cid, "+919847011111", t0, name=f"Cust {cid}"))
                repo.add_message(
                    Message(
                        client_id=cid,
                        id=f"wamid_{cid}_1",
                        phone="+919847011111",
                        direction="in",
                        text="Looking for Creta",
                        ts=t0,
                        source="whatsapp",
                    )
                )
            # Webhook events across statuses
            for idx, st in enumerate(("pending", "processing", "processed", "dead_letter")):
                ev_id = f"ev_{idx}"
                repo.enqueue_inbound_webhook_event(
                    "truechoice",
                    event_id=ev_id,
                    event_kind="message",
                    number_id="pn_1",
                    phone="+919847011111",
                    payload_json=json.dumps({"i": idx}),
                    now=t0,
                )
                if st == "processing":
                    repo.claim_inbound_webhook_event(
                        "truechoice", event_id=ev_id, lease_owner="worker_1", lease_seconds=60, now=t0
                    )
                elif st == "processed":
                    c = repo.claim_inbound_webhook_event(
                        "truechoice", event_id=ev_id, lease_owner="worker_2", lease_seconds=60, now=t0
                    )
                    if c:
                        repo.complete_inbound_webhook_event("truechoice", event_id=ev_id, now=t0)
                elif st == "dead_letter":
                    with repo._lock:
                        repo._connection.execute(
                            "UPDATE inbound_webhook_events SET status='dead_letter' WHERE event_id=?",
                            (ev_id,),
                        )

            # Create a session & revoke it
            auth_src = Sessions("s126-auth-secret")
            tok_revoked = auth_src.make("truechoice", "ex1", auth_version=1)
            repo.revoke_session_token("truechoice", tok_revoked, username="ex1")
            tok_active = auth_src.make("truechoice", "admin", auth_version=1)
        finally:
            repo.close()

        # Verify tc_backup_role cannot mutate data or schema
        with psycopg.connect(bak_dsn) as bconn:
            assert int(bconn.execute("SELECT COUNT(*) FROM customers").fetchone()[0]) == 2
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                bconn.execute("DELETE FROM customers")
            bconn.rollback()
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                bconn.execute("INSERT INTO pg_schema_migrations (version, name, checksum) VALUES (99, 'bad', 'x')")
            bconn.rollback()
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                bconn.execute("CREATE TABLE unauthorized_tbl (id INT)")
            bconn.rollback()

        # Advisory lock prevents duplicate concurrent backup
        with psycopg.connect(src_dsn) as hold_conn:
            assert hold_conn.execute("SELECT pg_try_advisory_lock(%s)", (BACKUP_ADVISORY_LOCK_ID,)).fetchone()[0] is True
            try:
                with pytest.raises(DuplicateBackupError):
                    create_encrypted_pg_backup(bak_dsn, tmp_path / "dup", encryption_key=bak_key)
            finally:
                hold_conn.execute("SELECT pg_advisory_unlock(%s)", (BACKUP_ADVISORY_LOCK_ID,))

        # Run independent CLI backup while FastAPI is NOT running
        env = dict(os.environ)
        env["DATABASE_URL"] = bak_dsn
        env["BACKUP_ENCRYPTION_KEY"] = bak_key
        env["ENV"] = "development"
        t_bak_start = time.perf_counter()
        proc_bak = subprocess.run(
            [sys.executable, "-m", "app.tools.pg_backup", "backup", "--dir", str(tmp_path / "cli_bak")],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        bak_ms = round((time.perf_counter() - t_bak_start) * 1000, 2)
        assert proc_bak.returncode == 0, proc_bak.stderr
        manifest = json.loads(proc_bak.stdout)
        assert manifest["encryption_format"] == BACKUP_ENCRYPTION_FORMAT
        assert bak_key not in proc_bak.stdout
        assert role_pw not in proc_bak.stdout

        # Verify via CLI
        t_ver_start = time.perf_counter()
        proc_ver = subprocess.run(
            [sys.executable, "-m", "app.tools.pg_backup", "verify", manifest["path"]],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        ver_ms = round((time.perf_counter() - t_ver_start) * 1000, 2)
        assert proc_ver.returncode == 0, proc_ver.stderr

        # Restore into isolated dst_db and measure duration
        t_res_start = time.perf_counter()
        res = restore_encrypted_pg_backup(
            manifest["path"],
            dst_dsn,
            encryption_key=bak_key,
            allow_destructive=True,
            current_app_dsn=src_dsn,
        )
        res_ms = round((time.perf_counter() - t_res_start) * 1000, 2)
        assert res["ok"] is True
        assert res["schema_version"] == PG_LATEST_SCHEMA_VERSION

        dst_repo = PostgresRepository(dst_dsn, lead_key_secret="s126-c-lead-sec", min_size=1, max_size=3)
        try:
            # Verify multi-tenant data + new writes after restore
            assert dst_repo.get_customer("truechoice", "+919847011111").name == "Cust truechoice"
            assert dst_repo.get_customer("tenant_two", "+919847011111").name == "Cust tenant_two"
            dst_repo.save_customer(Customer("truechoice", "+919847022222", t0, name="Post Restore Write"))
            assert dst_repo.get_customer("truechoice", "+919847022222").name == "Post Restore Write"

            # Verify revoked session stays revoked after restore; signing-key rotation invalidates old sessions
            auth_dst_same = Sessions("s126-auth-secret")
            assert dst_repo.is_session_revoked(tok_revoked) is True
            assert auth_dst_same.read_session(tok_active, "truechoice") == ("admin", 1)
            auth_dst_rotated = Sessions("s126-rotated-new-secret")
            assert auth_dst_rotated.read_session(tok_active, "truechoice") is None

            # Verify webhook queue counts & tenant isolation in collect_system_health
            h_tc = collect_system_health(dst_repo, get_settings(), client_id="truechoice", include_global=False)
            assert h_tc["pool"] == {}  # Not exposed when include_global=False
            assert h_tc["webhook_queue"]["dead_letter"] == 1
            h_t2 = collect_system_health(dst_repo, get_settings(), client_id="tenant_two", include_global=False)
            assert h_t2["webhook_queue"]["dead_letter"] == 0
        finally:
            dst_repo.close()

        # Record measured timings for documentation
        metrics_out = {
            "measured_at": datetime.now(timezone.utc).isoformat(),
            "backup_duration_ms": bak_ms,
            "verify_duration_ms": ver_ms,
            "restore_duration_ms": res_ms,
            "raw_dump_bytes": manifest["raw_dump_bytes"],
            "archive_size_bytes": manifest["size_bytes"],
            "schema_version": manifest["schema_version"],
            "table_count": manifest["table_count"],
        }
        (REPO_ROOT / "docs" / "phase12_6_measured_recovery.json").write_text(
            json.dumps(metrics_out, indent=2) + "\n",
            encoding="utf-8",
        )
    finally:
        _drop_db(src_db)
        _drop_db(dst_db)
