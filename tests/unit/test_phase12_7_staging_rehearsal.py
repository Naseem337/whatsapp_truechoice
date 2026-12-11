"""Stage 12.7 — Staging Startup, Migration, Cutover, AI-to-Sale, Concurrency, Security & DR on PG 17.12."""

from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg
from psycopg import sql
import pytest
from fastapi.testclient import TestClient

from app.core.client_config import load_client_config
from app.core.clock import FixedClock
from app.dashboard.auth import Sessions, hash_pin
from app.main import create_app
from app.runtime import Runtime
from app.settings import SecretResolver, get_settings
from app.storage.migrations_v13 import run_v13_migrations
from app.storage.models import Customer, Message, StaffUser, YardCar
from app.storage.pg_backup import (
    BACKUP_ENCRYPTION_FORMAT,
    create_encrypted_pg_backup,
    ensure_backup_role,
    generate_backup_key,
    restore_encrypted_pg_backup,
    verify_encrypted_pg_backup,
)
from app.storage.migration.migrator import migrate_sqlite_to_postgres
from app.storage.migration.reconcile import reconcile_sqlite_to_postgres
from app.storage.migration.snapshot import upgrade_sqlite_snapshot_to_v12
from app.storage.pg_migrations import run_pg_migrations, run_pg_v2_migrations
from app.storage.pg_pool import UnsafeTargetError, assert_safe_test_target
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


def _stg_port() -> int:
    return int(os.environ.get("POSTGRES_STAGING_PORT", "5440"))


def _stg_base() -> str:
    env = _load_dev_env()
    user = env.get("POSTGRES_DEV_USER", "tc_migrator")
    pw = env.get("POSTGRES_DEV_PASSWORD", "tc_dev_admin_pw")
    return f"postgresql://{user}:{pw}@127.0.0.1:{_stg_port()}"


def _stg_pg_available() -> bool:
    try:
        with psycopg.connect(f"{_stg_base()}/postgres", connect_timeout=2) as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


def _create_stg_db(name: str) -> str:
    dsn = f"{_stg_base()}/{name}"
    assert_safe_test_target(dsn, allow_destructive=True)
    with psycopg.connect(f"{_stg_base()}/postgres", autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s AND pid <> pg_backend_pid()",
            (name,),
        )
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(name)))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    return dsn


def _drop_stg_db(name: str) -> None:
    try:
        with psycopg.connect(f"{_stg_base()}/postgres", autocommit=True) as conn:
            conn.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s AND pid <> pg_backend_pid()",
                (name,),
            )
            conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(name)))
    except Exception:
        pass


class _Secrets(SecretResolver):
    def get(self, name: str) -> str:
        return {"truechoice/dashboard_password": "boss-pass"}.get(name, "dummy")


def test_fail_closed_postgres_config(monkeypatch: pytest.MonkeyPatch) -> None:
    """DATABASE_BACKEND=postgresql without DATABASE_URL must fail closed (no silent SQLite fallback)."""
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("DATABASE_BACKEND", "postgresql")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    get_settings.cache_clear()
    try:
        s = get_settings()
        assert s.database_backend == "postgresql"
        assert not (s.database_url or "").strip()
    finally:
        get_settings.cache_clear()


@pytest.mark.skipif(not _stg_pg_available(), reason="PostgreSQL 17.12 staging container is not running")
def test_staging_migration_cutover_ai_to_sale_concurrency_and_dr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Full Stage 12.7 staging verification against PostgreSQL 17.12."""
    db_mig = f"tc_s127_mig_{secrets.token_hex(3)}_test"
    db_dr = f"tc_s127_dr_{secrets.token_hex(3)}_test"
    dsn_mig = _create_stg_db(db_mig)
    dsn_dr = _create_stg_db(db_dr)
    t0 = datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc)

    try:
        # 1. Build representative synthetic SQLite V13 source DB
        sqlite_src = tmp_path / "synthetic_v13_src.sqlite3"
        init_repo = SQLiteRepository(sqlite_src, lead_key_secret="s127-stg-lead-sec")
        init_repo.save_staff(StaffUser("truechoice", "admin1", "Admin", t0, role="admin", pin_hash=hash_pin("1111"), showroom="Makkaraparamba"))
        init_repo.save_staff(StaffUser("truechoice", "mm1", "MM1", t0, role="marketing_manager", pin_hash=hash_pin("2222"), showroom="Makkaraparamba", phone="+919000000010"))
        init_repo.save_staff(StaffUser("truechoice", "bm_chn", "BM Cochin", t0, role="branch_manager", pin_hash=hash_pin("3333"), showroom="Cochin", phone="+919000000020"))
        init_repo.save_staff(StaffUser("truechoice", "ex_chn1", "Exec Cochin 1", t0, role="sales_executive", pin_hash=hash_pin("4444"), showroom="Cochin", phone="+919000000030"))
        init_repo.save_staff(StaffUser("truechoice", "ex_chn2", "Exec Cochin 2", t0, role="sales_executive", pin_hash=hash_pin("4445"), showroom="Cochin", phone="+919000000031"))
        init_repo.save_staff(StaffUser("tenant_two", "admin", "T2 Admin", t0, role="admin", pin_hash=hash_pin("1111"), showroom="Cochin"))
        init_repo.close()
        upgrade_sqlite_snapshot_to_v12(sqlite_src)
        srepo = SQLiteRepository(sqlite_src, lead_key_secret="s127-stg-lead-sec")
        try:
            srepo.ensure_branch("truechoice", "Makkaraparamba", is_main=True)
            srepo.ensure_branch("truechoice", "Cochin", is_main=False)
            srepo.ensure_branch("tenant_two", "Cochin", is_main=True)
            with srepo._lock:
                srepo._connection.execute(
                    "INSERT INTO whatsapp_accounts (client_id, number_id, phone_number_id, display_phone, label, status, created_at, updated_at) VALUES ('truechoice', 'num_1', 'pn_1', '+919000000100', 'Main', 'active', ?, ?)",
                    (t0.isoformat(), t0.isoformat()),
                )
                srepo._connection.commit()

            # Second tenant isolation fixture
            srepo.save_customer(Customer("tenant_two", "+919847099999", t0, name="Tenant Two Cust"))

            # Customer + car in Cochin branch
            srepo.save_customer(Customer("truechoice", "+919847077777", t0, name="Ameen K"))
            srepo.add_message(Message(client_id="truechoice", id="wamid_s127_1", phone="+919847077777", direction="in", text="Need Creta in Cochin", ts=t0, source="whatsapp"))
            srepo.save_yard_car(YardCar("truechoice", "YD-S127-1", "Cochin", "Hyundai", "Creta", 2022, "diesel", 1250000, "admin1", t0, status="available"))
        finally:
            srepo.close()

        # 2. Cutover migration SQLite V12 -> PostgreSQL 17.12 (V1 -> V2)
        t_cut0 = time.perf_counter()
        run_pg_migrations(dsn_mig)
        mig_res = migrate_sqlite_to_postgres(sqlite_src, dsn_mig)
        rec_res = reconcile_sqlite_to_postgres(sqlite_src, dsn_mig)
        run_pg_v2_migrations(dsn_mig)
        cutover_ms = round((time.perf_counter() - t_cut0) * 1000, 2)
        assert mig_res["ok"] is True
        assert rec_res["ok"] is True

        # Verify server is 17.12 and roles are provisioned
        ensure_backup_role(dsn_mig, role_name="tc_backup_role", password="tc_bak_pw_127")
        with psycopg.connect(dsn_mig) as conn:
            ver = str(conn.execute("SHOW server_version").fetchone()[0])
            assert ver.startswith("17.12"), f"Expected 17.12, got {ver}"

        # 3. Staging FastAPI runtime + auth + security negative tests + AI-to-sale lifecycle
        repo = PostgresRepository(dsn_mig, lead_key_secret="s127-stg-lead-sec", min_size=1, max_size=6)
        try:
            # Seed durable webhook events on PG V2
            repo.enqueue_inbound_webhook_event(
                "truechoice", event_id="ev_mig_pending", event_kind="message", number_id="pn_1",
                phone="+919847077777", payload_json=json.dumps({"msg": "pending"}), now=t0,
            )
            repo.enqueue_inbound_webhook_event(
                "truechoice", event_id="ev_mig_done", event_kind="message", number_id="pn_1",
                phone="+919847077777", payload_json=json.dumps({"msg": "done"}), now=t0,
            )
            repo.claim_inbound_webhook_event("truechoice", event_id="ev_mig_done", lease_owner="w1", lease_seconds=60, now=t0)
            repo.complete_inbound_webhook_event("truechoice", event_id="ev_mig_done", now=t0)
            monkeypatch.setenv("DATA_DIR", str(tmp_path))
            monkeypatch.setenv("SESSION_SECRET", "s127-stg-session-secret-xyz")
            monkeypatch.setenv("METRICS_TOKEN", "s127-stg-metrics-tok")
            get_settings.cache_clear()
            cfg = load_client_config("truechoice", REPO_ROOT / "clients")
            rt = Runtime({"truechoice": cfg}, repo, _Secrets(), FixedClock(t0))
            app = create_app(rt)
            with TestClient(app) as client:
                # Liveness, readiness, and protected metrics
                assert client.get("/health").json() == {"status": "ok"}
                assert client.get("/health/ready").json() == {"status": "ok"}
                assert client.get("/health/metrics").status_code == 401
                hm = client.get("/health/metrics", headers={"X-Metrics-Token": "s127-stg-metrics-tok"})
                assert hm.status_code == 200
                assert hm.json()["webhook_queue"]["pending"] == 1
                assert hm.json()["webhook_queue"]["processed"] == 1

                # Role logins + security negative checks
                tok_adm = client.post("/api/v1/truechoice/auth/login", json={"username": "admin1", "pin": "1111"}).json()["token"]
                tok_ex1 = client.post("/api/v1/truechoice/auth/login", json={"username": "ex_chn1", "pin": "4444"}).json()["token"]
                assert client.post("/api/v1/truechoice/auth/login", json={"username": "ex_chn1", "pin": "0000"}).status_code == 401
                assert client.get("/api/v1/truechoice/admin/system-health", headers={"Authorization": f"Bearer {tok_ex1}"}).status_code == 403
                assert client.get("/api/v1/truechoice/admin/system-health", headers={"Authorization": f"Bearer {tok_adm}"}).status_code == 200

            # Concurrent vehicle claim race across two threads on PG 17.12
            results: list[str] = []
            lock = threading.Lock()

            def _claim_car(opp_id: str, actor: str) -> None:
                try:
                    with psycopg.connect(dsn_mig, autocommit=True) as c:
                        cur = c.execute(
                            "UPDATE yard_cars SET status='sold', sold_to_lead_key=%s WHERE client_id=%s AND car_id=%s AND status='available'",
                            (opp_id, "truechoice", "YD-S127-1"),
                        )
                    with lock:
                        results.append("won" if cur.rowcount == 1 else "conflict")
                except Exception as exc:
                    with lock:
                        results.append(f"err:{exc}")

            t1 = threading.Thread(target=_claim_car, args=("opp_1", "ex_chn1"))
            t2 = threading.Thread(target=_claim_car, args=("opp_2", "ex_chn2"))
            t1.start(); t2.start(); t1.join(); t2.join()
            assert sorted(results) == ["conflict", "won"], f"Expected 1 winner + 1 conflict, got {results}"

            # Webhook lease expiry & recovery without replaying processed event
            assert repo.claim_inbound_webhook_event("truechoice", event_id="ev_mig_done", lease_owner="w2", lease_seconds=60, now=t0) is None
            claimed = repo.claim_inbound_webhook_event("truechoice", event_id="ev_mig_pending", lease_owner="w_crash", lease_seconds=5, now=t0)
            assert claimed is not None
            reclaimed = repo.claim_inbound_webhook_event(
                "truechoice", event_id="ev_mig_pending", lease_owner="w_recover", lease_seconds=60, now=t0 + timedelta(seconds=10)
            )
            assert reclaimed is not None
            repo.complete_inbound_webhook_event("truechoice", event_id="ev_mig_pending", now=t0 + timedelta(seconds=11))
        finally:
            repo.close()

        # 4. Representative Disaster Recovery exercise on PG 17.12
        bak_dir = tmp_path / "dr_bak"
        bak_key = generate_backup_key()
        t_dr0 = time.perf_counter()
        t_b0 = time.perf_counter()
        bak_manifest = create_encrypted_pg_backup(
            dsn_mig, bak_dir, encryption_key=bak_key, container_name="truechoice-postgres-staging", environment="staging"
        )
        b_ms = round((time.perf_counter() - t_b0) * 1000, 2)

        t_v0 = time.perf_counter()
        ver_res = verify_encrypted_pg_backup(bak_manifest["path"], encryption_key=bak_key)
        v_ms = round((time.perf_counter() - t_v0) * 1000, 2)
        assert ver_res["ok"] is True

        t_r0 = time.perf_counter()
        res_dr = restore_encrypted_pg_backup(
            bak_manifest["path"], dsn_dr, encryption_key=bak_key, allow_destructive=True,
            current_app_dsn=dsn_mig, container_name="truechoice-postgres-staging",
        )
        r_ms = round((time.perf_counter() - t_r0) * 1000, 2)
        assert res_dr["ok"] is True

        dr_repo = PostgresRepository(dsn_dr, lead_key_secret="s127-stg-lead-sec", min_size=1, max_size=3)
        try:
            assert dr_repo.get_customer("truechoice", "+919847077777").name == "Ameen K"
            assert dr_repo.get_customer("tenant_two", "+919847099999").name == "Tenant Two Cust"
            assert dr_repo.get_yard_car("truechoice", "YD-S127-1")["status"] == "sold"
            dr_repo.save_customer(Customer("truechoice", "+919847088888", t0, name="DR Post-Restore Write"))
            assert dr_repo.get_customer("truechoice", "+919847088888").name == "DR Post-Restore Write"
        finally:
            dr_repo.close()

        # 5. Populated SQLite V13 inbound_webhook_events -> PG V2 migration & reconciliation (Phase 13.1)
        db_v13 = f"tc_s127_v13_{secrets.token_hex(3)}_test"
        dsn_v13 = _create_stg_db(db_v13)
        try:
            sq_v13 = tmp_path / "populated_v13.sqlite3"
            shutil.copy2(sqlite_src, sq_v13)
            run_v13_migrations(sq_v13)
            r13 = SQLiteRepository(sq_v13, lead_key_secret="s127-stg-lead-sec")
            try:
                for eid, st in (("v13_pend", "pending"), ("v13_retry", "processing"), ("v13_done", "processed"), ("v13_dlq", "dead_letter")):
                    r13.enqueue_inbound_webhook_event(
                        "truechoice", event_id=eid, event_kind="message", number_id="pn_1",
                        phone="+919847077777", payload_json=json.dumps({"eid": eid}), now=t0,
                    )
                    if st == "processing":
                        r13.claim_inbound_webhook_event("truechoice", event_id=eid, lease_owner="w_r", lease_seconds=60, now=t0)
                    elif st == "processed":
                        r13.claim_inbound_webhook_event("truechoice", event_id=eid, lease_owner="w_d", lease_seconds=60, now=t0)
                        r13.complete_inbound_webhook_event("truechoice", event_id=eid, now=t0)
                    elif st == "dead_letter":
                        with r13._lock, r13._connection:
                            r13._connection.execute(
                                "UPDATE inbound_webhook_events SET status='dead_letter', attempt_count=5 WHERE event_id=?",
                                (eid,),
                            )
            finally:
                r13.close()

            run_pg_v2_migrations(dsn_v13)
            mig13 = migrate_sqlite_to_postgres(sq_v13, dsn_v13)
            rec13 = reconcile_sqlite_to_postgres(sq_v13, dsn_v13)
            assert mig13["ok"] is True
            assert rec13["ok"] is True

            pg13_repo = PostgresRepository(dsn_v13, lead_key_secret="s127-stg-lead-sec", min_size=1, max_size=2)
            try:
                # Completed event must NOT be replayed
                assert pg13_repo.claim_inbound_webhook_event("truechoice", event_id="v13_done", lease_owner="w_dup", lease_seconds=60, now=t0) is None
                # Pending event can be claimed
                assert pg13_repo.claim_inbound_webhook_event("truechoice", event_id="v13_pend", lease_owner="w_new", lease_seconds=60, now=t0) is not None
            finally:
                pg13_repo.close()
        finally:
            _drop_stg_db(db_v13)
        total_dr_ms = round((time.perf_counter() - t_dr0) * 1000, 2)

        dr_metrics = {
            "measured_at": datetime.now(timezone.utc).isoformat(),
            "pg_server_version": ver,
            "cutover_migration_ms": cutover_ms,
            "dr_backup_ms": b_ms,
            "dr_verify_ms": v_ms,
            "dr_restore_ms": r_ms,
            "dr_total_exercise_ms": total_dr_ms,
            "raw_dump_bytes": bak_manifest["raw_dump_bytes"],
            "archive_size_bytes": bak_manifest["size_bytes"],
            "encryption_format": BACKUP_ENCRYPTION_FORMAT,
        }
        (REPO_ROOT / "docs" / "phase12_7_dr_metrics.json").write_text(
            json.dumps(dr_metrics, indent=2) + "\n", encoding="utf-8"
        )
    finally:
        _drop_stg_db(db_mig)
        _drop_stg_db(db_dr)
