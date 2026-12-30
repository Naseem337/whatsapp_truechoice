"""Stage 12.6 — Encrypted PostgreSQL Backup, Isolated Restore, Observability & Admin Command Center Tests."""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg
from psycopg import sql
from fastapi.testclient import TestClient
import pytest

from app.core.client_config import load_client_config
from app.core.clock import FixedClock
from app.dashboard.auth import hash_pin
from app.main import create_app
from app.runtime import Runtime
from app.settings import SecretResolver, get_settings
from app.storage.models import Customer, Message, StaffUser, YardCar
from app.storage.pg_backup import (
    create_encrypted_pg_backup,
    restore_encrypted_pg_backup,
    verify_encrypted_pg_backup,
)
from app.storage.pg_migrations import run_pg_v2_migrations, PG_LATEST_SCHEMA_VERSION
from app.storage.pg_pool import UnsafeTargetError, assert_safe_test_target
from app.storage.pg_repo import PostgresRepository
from app.tools import pg_backup as pg_backup_cli

REPO_ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = REPO_ROOT / ".env.postgres.dev"


def _load_dev_env() -> dict[str, str]:
    if not ENV_FILE.exists():
        pytest.skip(".env.postgres.dev not present")
    out: dict[str, str] = {}
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def _admin_dsn(db_name: str = "postgres") -> str:
    env = _load_dev_env()
    return f"postgresql://{env['POSTGRES_DEV_USER']}:{env['POSTGRES_DEV_PASSWORD']}@127.0.0.1:{env['POSTGRES_DEV_PORT']}/{db_name}"


def _recreate_empty_db(db_name: str) -> str:
    dsn = _admin_dsn(db_name)
    assert_safe_test_target(dsn, allow_destructive=True)
    with psycopg.connect(_admin_dsn("postgres"), autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s AND pid <> pg_backend_pid()",
            (db_name,),
        )
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(db_name)))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db_name)))
    return dsn


def _drop_db(db_name: str) -> None:
    assert_safe_test_target(_admin_dsn(db_name), allow_destructive=True)
    with psycopg.connect(_admin_dsn("postgres"), autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s AND pid <> pg_backend_pid()",
            (db_name,),
        )
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(db_name)))


def _now() -> datetime:
    return datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc)


class _Secrets(SecretResolver):
    def get(self, name: str) -> str:
        return {"truechoice/dashboard_password": "boss-pass"}.get(name, "dummy")


def test_pg_encrypted_backup_verify_tamper_retention_and_isolated_restore(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src_db = "truechoice_s126_bak_src_test"
    dst_db = "truechoice_s126_bak_dst_test"
    src_dsn = _recreate_empty_db(src_db)
    dst_dsn = _recreate_empty_db(dst_db)
    run_pg_v2_migrations(src_dsn)

    try:
        t0 = _now()
        src_repo = PostgresRepository(src_dsn, lead_key_secret="bak-sec-1234567890", min_size=1, max_size=3)
        try:
            br = src_repo.ensure_branch("truechoice", "Cochin", is_main=True)
            src_repo.save_staff(StaffUser("truechoice", "admin", "Admin", t0, role="admin", pin_hash=hash_pin("boss-pass"), showroom="Cochin", employee_id="emp_adm", branch_id=br["branch_id"]))
            src_repo.save_staff(StaffUser("truechoice", "ex1", "Ex1", t0, role="sales_executive", pin_hash=hash_pin("3331"), showroom="Cochin", employee_id="emp_ex1", branch_id=br["branch_id"]))
            src_repo.save_customer(Customer("truechoice", "+919847055555", t0, name="Backup Secret Customer"))
            src_repo.add_message(Message(client_id="truechoice", id="wamid_bak_1", phone="+919847055555", direction="in", text="Need Swift", ts=t0, source="whatsapp"))
            src_repo.save_yard_car(YardCar("truechoice", "YD-BAK-1", "Cochin", "Maruti", "Swift", 2022, "petrol", 600000, "admin", t0, status="available"))

            bak_dir = tmp_path / "pg_backups"
            # Seed an expired 20-day-old dummy backup to verify retention pruning
            old_prefix = bak_dir / "pg-backup-20261120-000000"
            bak_dir.mkdir(parents=True, exist_ok=True)
            (bak_dir / f"{old_prefix.name}.dump.enc").write_bytes(b"old")
            (bak_dir / f"{old_prefix.name}.sha256").write_text("000", encoding="utf-8")
            (bak_dir / f"{old_prefix.name}.meta.json").write_text(
                json.dumps({"created_at": (t0 - timedelta(days=20)).isoformat()}),
                encoding="utf-8",
            )

            enc_key = "stage12-6-backup-encryption-key"
            manifest = create_encrypted_pg_backup(src_dsn, bak_dir, encryption_key=enc_key, keep_days=14, now=t0)
            enc_path = Path(manifest["path"])
            assert manifest["encrypted"] is True
            assert manifest["pruned"] == 1
            assert not (bak_dir / f"{old_prefix.name}.dump.enc").exists()

            # Encrypted artifact must NOT contain plaintext dump header or customer name
            raw_enc = enc_path.read_bytes()
            assert not raw_enc.startswith(b"PGDMP")
            assert b"Backup Secret Customer" not in raw_enc

            # Verify valid backup + CLI verify
            ver = verify_encrypted_pg_backup(enc_path, encryption_key=enc_key)
            assert ver["ok"] is True
            monkeypatch.setenv("BACKUP_ENCRYPTION_KEY", enc_key)
            get_settings.cache_clear()
            assert pg_backup_cli.main(["verify", str(enc_path)]) == 0

            # Wrong key & tampered artifact must fail authentication
            with pytest.raises(ValueError, match="authentication failed|HMAC verification failed"):
                verify_encrypted_pg_backup(enc_path, encryption_key="wrong-key")
            tampered = bytearray(raw_enc)
            tampered[-50] ^= 0xFF
            tampered_path = tmp_path / "tampered.dump.enc"
            tampered_path.write_bytes(bytes(tampered))
            with pytest.raises(ValueError):
                verify_encrypted_pg_backup(tampered_path, encryption_key=enc_key)

            # Production-labelled restore target must be refused
            with pytest.raises(UnsafeTargetError):
                restore_encrypted_pg_backup(enc_path, "postgresql://u:p@prod.db.example.com/app", encryption_key=enc_key)

            # Restore into isolated destination DB & verify contents
            res = restore_encrypted_pg_backup(enc_path, dst_dsn, encryption_key=enc_key)
            assert res["ok"] is True
            assert res["schema_version"] == PG_LATEST_SCHEMA_VERSION
        finally:
            src_repo.close()

        dst_repo = PostgresRepository(dst_dsn, lead_key_secret="bak-sec-1234567890", min_size=1, max_size=3)
        try:
            assert dst_repo.get_customer("truechoice", "+919847055555").name == "Backup Secret Customer"
            assert len(dst_repo.list_messages("truechoice", "+919847055555")) == 1
            assert dst_repo.get_yard_car("truechoice", "YD-BAK-1").model == "Swift"

            # Observability & Admin /admin/system-health authorization
            monkeypatch.setenv("DATA_DIR", str(tmp_path))
            monkeypatch.setenv("SESSION_SECRET", "s126-obs-secret-1234567890")
            monkeypatch.setenv("METRICS_TOKEN", "s126-metrics-tok-xyz")
            get_settings.cache_clear()
            cfg = load_client_config("truechoice", REPO_ROOT / "clients")
            rt = Runtime({"truechoice": cfg}, dst_repo, _Secrets(), FixedClock(t0))
            app = create_app(rt)
            with TestClient(app) as client:
                # Unauthenticated /health/metrics must be rejected
                assert client.get("/health/metrics").status_code == 401
                # Log injection in X-Request-ID must be replaced
                bad_req = client.get("/health", headers={"X-Request-ID": "bad\r\ninject"})
                assert bad_req.status_code == 200
                assert "\r" not in bad_req.headers["X-Request-ID"] and "\n" not in bad_req.headers["X-Request-ID"]

                hm = client.get("/health/metrics", headers={"X-Metrics-Token": "s126-metrics-tok-xyz"})
                assert hm.status_code == 200
                assert "X-Request-ID" in hm.headers
                hm_json = hm.json()
                assert hm_json["backend"] == "postgresql"
                assert hm_json["schema_version"] == PG_LATEST_SCHEMA_VERSION
                assert hm_json["last_backup"]["encrypted"] is True
                assert hm_json["last_backup"]["encryption_format"] == "AES-256-GCM-CHUNKED-V2"
                # Never expose DSN/password
                assert "postgresql://" not in json.dumps(hm_json)

                adm_tok = client.post("/api/v1/truechoice/auth/login", json={"username": "admin", "pin": "boss-pass"}).json()["token"]
                ex_tok = client.post("/api/v1/truechoice/auth/login", json={"username": "ex1", "pin": "3331"}).json()["token"]

                assert client.get("/api/v1/truechoice/admin/system-health", headers={"Authorization": f"Bearer {ex_tok}"}).status_code == 403
                sh = client.get("/api/v1/truechoice/admin/system-health", headers={"Authorization": f"Bearer {adm_tok}"})
                assert sh.status_code == 200
                assert sh.json()["last_backup"]["backup_file"] == manifest["backup_file"]
        finally:
            dst_repo.close()
    finally:
        _drop_db(src_db)
        _drop_db(dst_db)
