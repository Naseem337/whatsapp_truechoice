"""Stage 12.3 — SQLite-to-PostgreSQL Migration, Preflight, Reconciliation, Recovery & Performance Tests."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg
from psycopg import sql
import pytest

from app.dashboard.authz import AuthPolicy
from app.storage.migration.inspector import inspect_sqlite_source
from app.storage.migration.mapping import detect_schema_drift
from app.storage.migration.migrator import get_migration_status, migrate_sqlite_to_postgres
from app.storage.migration.preflight import run_preflight_validation
from app.storage.migration.reconcile import reconcile_sqlite_to_postgres
from app.storage.migration.snapshot import create_sqlite_snapshot, upgrade_sqlite_snapshot_to_v12
from app.storage.migrations_v2 import run_v2_migrations
from app.storage.migrations_v3 import run_v3_migrations
from app.storage.migrations_v4 import run_v4_migrations
from app.storage.migrations_v5 import run_v5_migrations
from app.storage.migrations_v6 import run_v6_migrations
from app.storage.migrations_v7 import run_v7_migrations
from app.storage.migrations_v8 import run_v8_migrations
from app.storage.migrations_v9 import run_v9_migrations
from app.storage.migrations_v10 import run_v10_migrations
from app.storage.migrations_v11 import run_v11_migrations
from app.storage.migrations_v12 import run_v12_migrations
from app.storage.models import Customer, Message, StaffUser, YardCar
from app.storage.pg_migrations import run_pg_migrations
from app.storage.pg_repo import PostgresRepository
from app.storage.sqlite_repo import SQLiteRepository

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


def _dsn(db_name: str = "postgres", *, runtime: bool = False) -> str:
    env = _load_dev_env()
    u = env["POSTGRES_APP_USER"] if runtime else env["POSTGRES_DEV_USER"]
    pw = env["POSTGRES_APP_PASSWORD"] if runtime else env["POSTGRES_DEV_PASSWORD"]
    return f"postgresql://{u}:{pw}@127.0.0.1:{env['POSTGRES_DEV_PORT']}/{db_name}"


def _recreate_db(db_name: str) -> str:
    with psycopg.connect(_dsn("postgres"), autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s AND pid <> pg_backend_pid()",
            (db_name,),
        )
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(db_name)))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db_name)))
    return _dsn(db_name)


def _drop_db(db_name: str) -> None:
    with psycopg.connect(_dsn("postgres"), autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s AND pid <> pg_backend_pid()",
            (db_name,),
        )
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(db_name)))


def _now() -> datetime:
    return datetime(2026, 12, 10, 14, 0, tzinfo=timezone.utc)


def test_wal_snapshot_and_v1_to_v12_rehearsal_without_modifying_source(tmp_path: Path):
    src_path = tmp_path / "wal_v1.sqlite3"
    repo = SQLiteRepository(src_path, lead_key_secret="sec")
    repo.save_customer(Customer("tc", "+919800000001", _now(), name="Base Row"))
    repo.close()

    # Write a committed row in WAL mode without checkpointing
    c = sqlite3.connect(str(src_path))
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA wal_autocheckpoint=0")
    c.execute(
        "INSERT INTO client_settings (client_id, key, value, updated_at) VALUES ('tc', 'wal_key', 'wal_val', '2026-12-10T14:00:00+00:00')"
    )
    c.commit()
    c.close()

    before_sha = inspect_sqlite_source(src_path)["sha256"]
    snap_path = tmp_path / "snap.sqlite3"
    snap_info = create_sqlite_snapshot(src_path, snap_path)
    assert snap_info["integrity"] == "ok"
    assert snap_info["row_counts"]["client_settings"] == 1
    assert inspect_sqlite_source(src_path)["sha256"] == before_sha

    # Upgrade snapshot V1 -> V12 cleanly
    upg = upgrade_sqlite_snapshot_to_v12(snap_path)
    assert upg["final_schema_version"] == 12
    assert upg["table_count"] == 55
    assert upg["foreign_key_issues"] == []
    assert upg["integrity"] == "ok"

    # Also rehearse isolated snapshot + V12 upgrade on local data/app.sqlite3 without touching it
    local_db = REPO_ROOT / "data" / "app.sqlite3"
    if local_db.exists():
        orig_sha = inspect_sqlite_source(local_db)["sha256"]
        local_snap = tmp_path / "local_snap.sqlite3"
        create_sqlite_snapshot(local_db, local_snap)
        local_upg = upgrade_sqlite_snapshot_to_v12(local_snap)
        assert local_upg["final_schema_version"] == 12
        assert inspect_sqlite_source(local_db)["sha256"] == orig_sha


def test_schema_drift_and_preflight_invalid_fixtures_rejected(tmp_path: Path):
    sq_path = tmp_path / "invalid.sqlite3"
    now = _now()
    r = SQLiteRepository(sq_path, lead_key_secret="sec")
    r.save_staff(StaffUser("tc", "admin", "Admin", now, role="admin", pin_hash="h", showroom=""))
    r.close()
    for fn in (
        run_v2_migrations, run_v3_migrations, run_v4_migrations, run_v5_migrations,
        run_v6_migrations, run_v7_migrations, run_v8_migrations, run_v9_migrations,
        run_v10_migrations, run_v11_migrations, run_v12_migrations,
    ):
        fn(sq_path)

    # Inject multiple invalid records
    c = sqlite3.connect(str(sq_path))
    c.execute(
        "INSERT INTO whatsapp_conversations (client_id, conversation_id, number_id, customer_id, phone, created_at) VALUES ('tc', 'conv_orphan', 'missing_num', 'c1', '+919111', 'bad-ts')"
    )
    c.execute(
        "INSERT INTO messages (client_id, id, phone, direction, source, text, ts, meta) VALUES ('tc', 'm_bad', '+919111', 'in', 'text', 'hi', 'not-a-ts', '{bad_json')"
    )
    c.commit()
    c.close()

    pre = run_preflight_validation(sq_path)
    assert pre["ok"] is False
    codes = {e["code"] for e in pre["blocking_errors"]}
    assert {"ORPHANED_CONVERSATION", "INVALID_TIMESTAMP", "MALFORMED_JSON"}.issubset(codes)

    # Schema drift detection on PG target
    db_name = "truechoice_p12_3_drift_test"
    dsn = _recreate_db(db_name)
    try:
        run_pg_migrations(dsn)
        with psycopg.connect(dsn, autocommit=True) as pg:
            pg.execute("ALTER TABLE customers DROP COLUMN language")
        drift = detect_schema_drift(sq_path, dsn)
        assert drift["ok"] is False
        assert any(m["table"] == "customers" and m["column"] == "language" for m in drift["missing_columns"])
    finally:
        _drop_db(db_name)


def test_comprehensive_multitenant_migration_reconcile_resume_restore_and_privs(tmp_path: Path):
    sq_path = tmp_path / "comprehensive.sqlite3"
    now = _now()
    r = SQLiteRepository(sq_path, lead_key_secret="sec")
    for cid in ("truechoice", "partner_motors"):
        r.save_staff(StaffUser(cid, "admin", f"{cid} Admin", now, role="admin", pin_hash="hash_adm", showroom=""))
        r.save_staff(StaffUser(cid, "mm_1", f"{cid} MM", now, role="marketing_manager", pin_hash="hash_mm", showroom="", phone="+919000000010"))
        r.save_staff(StaffUser(cid, "bm_1", f"{cid} BM", now, role="branch_manager", pin_hash="hash_bm", showroom="Cochin", phone="+919000000020"))
        r.save_staff(StaffUser(cid, "exec_1", f"{cid} Exec", now, role="sales_executive", pin_hash="hash_ex", showroom="Cochin", phone="+919000000030"))
        r.save_staff(StaffUser(cid, "old_exec", "Inactive Exec", now, role="sales_executive", pin_hash="hash_old", showroom="Cochin", active=False))
    r.close()
    for fn in (
        run_v2_migrations, run_v3_migrations, run_v4_migrations, run_v5_migrations,
        run_v6_migrations, run_v7_migrations, run_v8_migrations, run_v9_migrations,
        run_v10_migrations, run_v11_migrations, run_v12_migrations,
    ):
        fn(sq_path)

    repo = SQLiteRepository(sq_path, lead_key_secret="sec")
    for cid in ("truechoice", "partner_motors"):
        repo.ensure_branch(cid, "Cochin", is_main=True)
        with repo._lock:
            repo._connection.execute(
                "INSERT INTO client_settings (client_id, key, value, updated_at) VALUES (?, 'brand', ?, ?)",
                (cid, cid, now.isoformat()),
            )
            for nid in ("num_a", "num_b"):
                repo._connection.execute(
                    "INSERT INTO whatsapp_accounts (client_id, number_id, phone_number_id, display_phone, label, status, created_at, updated_at) VALUES (?, ?, ?, '+919000000100', ?, 'active', ?, ?)",
                    (cid, nid, f"pn_{nid}", nid, now.isoformat(), now.isoformat()),
                )
            repo._connection.commit()
        adm_ctx = AuthPolicy.context_from_user(repo.get_staff(cid, "admin"))
        mm_ctx = AuthPolicy.context_from_user(repo.get_staff(cid, "mm_1"))
        bm_ctx = AuthPolicy.context_from_user(repo.get_staff(cid, "bm_1"))
        ex_ctx = AuthPolicy.context_from_user(repo.get_staff(cid, "exec_1"))
        repo.assign_whatsapp_number_strict(adm_ctx, cid, "num_a", "mm_1", at=now)
        # Overlapping customer phone across both tenants and two numbers
        repo.save_customer(Customer(cid, "+919847011111", now, name=f"രാജു {cid} 🚗", language="ml"))
        ca = repo.get_or_create_conversation(cid, "num_a", "+919847011111", now)
        cb = repo.get_or_create_conversation(cid, "num_b", "+919847011111", now)
        repo.add_message(Message(id=f"m1_{cid}", client_id=cid, phone="+919847011111", direction="in", text="മലയാളം Creta വേണം", ts=now, meta={"number_id": "num_a", "tags": ["suv"]}))
        # Unresolved message
        repo.add_message(Message(id=f"munres_{cid}", client_id=cid, phone="+919847099999", direction="in", text="Orphaned msg", ts=now, meta={}))
        repo.save_yard_car(YardCar(cid, f"CAR-{cid}-1", "Cochin", "Hyundai", "Creta", 2022, "petrol", 1250000, "admin", now, status="available"))
        opp = repo.create_sales_opportunity(
            client_id=cid, phone="+919847011111", source_number_id="num_a",
            conversation_id=ca["conversation_id"], vehicle_id=f"CAR-{cid}-1", branch_id="Cochin",
            original_mm_employee_id=mm_ctx.employee_id, priority="hot", now=now,
        )
        repo.assign_sales_opportunity(mm_ctx, client_id=cid, lead_id=opp["lead_id"], vehicle_id=f"CAR-{cid}-1", target_exec_username="exec_1", now=now)
        sale = repo.submit_canonical_sale(ex_ctx, cid, opp["lead_id"], vehicle_id=f"CAR-{cid}-1", sale_date="2026-12-10", actual_sale_amount_paise=(125000000 if cid == "truechoice" else None), now=now)
        if cid == "truechoice":
            repo.verify_canonical_sale(bm_ctx, cid, sale["sale_id"], now=now)
        repo.revoke_session_token(cid, f"revoked_tok_{cid}", username="admin")
        # Binary media cache row
        with repo._lock:
            repo._connection.execute(
                "INSERT INTO cached_media (client_id, key, media_id, expires_at) VALUES (?, ?, ?, ?)",
                (cid, "k1", "med_bin_1", now.isoformat()),
            )
            repo._connection.commit()
    repo.close()

    assert run_preflight_validation(sq_path)["ok"] is True

    mig_db = "truechoice_p12_3_mig_test"
    res_db = "truechoice_p12_3_restore_test"
    mig_dsn = _recreate_db(mig_db)
    res_dsn = _recreate_db(res_db)
    env = _load_dev_env()
    try:
        run_pg_migrations(mig_dsn)
        dry = migrate_sqlite_to_postgres(sq_path, mig_dsn, dry_run=True)
        assert dry["ok"] is True and dry["source_rows"] > 0

        # Failure injection mid-migration -> fails cleanly, then resumes from checkpoint
        with pytest.raises(RuntimeError, match="Injected migration failure"):
            migrate_sqlite_to_postgres(sq_path, mig_dsn, run_id="run_rehearsal_1", inject_failure_at_table="sales_opportunities")
        st = get_migration_status(mig_dsn)
        assert st[0]["status"] == "failed"

        resumed = migrate_sqlite_to_postgres(sq_path, mig_dsn, run_id="run_rehearsal_1", resume=True)
        assert resumed["ok"] is True
        # Idempotent re-run after completion
        again = migrate_sqlite_to_postgres(sq_path, mig_dsn, run_id="run_rehearsal_1", resume=True)
        assert again["already_completed"] is True

        rec = reconcile_sqlite_to_postgres(sq_path, mig_dsn)
        assert rec["ok"] is True, f"Reconciliation mismatches: {rec['table_mismatches']} {rec['invariant_diffs']}"
        assert rec["invariants"]["tenants"] == 2
        assert rec["invariants"]["verified_sales"] == 1
        assert rec["invariants"]["pending_sales"] == 1
        assert rec["invariants"]["unknown_sale_amount_count"] == 1

        # Backup and restore into separate disposable DB + reconcile against source before post-migration writes
        dump_bytes = subprocess.check_output(
            ["docker", "exec", "truechoice-postgres-dev", "pg_dump", "-U", env["POSTGRES_DEV_USER"], "-Fc", mig_db],
            timeout=30,
        )
        rp = subprocess.run(
            ["docker", "exec", "-i", "truechoice-postgres-dev", "pg_restore", "-U", env["POSTGRES_DEV_USER"], "-d", res_db, "--no-owner"],
            input=dump_bytes, capture_output=True, timeout=30,
        )
        assert rp.returncode == 0, rp.stderr.decode("utf-8", errors="ignore")
        rec_restored = reconcile_sqlite_to_postgres(sq_path, res_dsn)
        assert rec_restored["ok"] is True

        # Grant runtime role on mig_db and verify least privilege + repository reads + post-migration sequence
        u = env["POSTGRES_APP_USER"]
        with psycopg.connect(mig_dsn, autocommit=True) as conn:
            conn.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(mig_db), sql.Identifier(u)))
            conn.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(sql.Identifier(u)))
            conn.execute(sql.SQL("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {}").format(sql.Identifier(u)))
            conn.execute(sql.SQL("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {}").format(sql.Identifier(u)))
        rt_repo = PostgresRepository(_dsn(mig_db, runtime=True))
        assert rt_repo.is_session_revoked("revoked_tok_truechoice") is True
        assert rt_repo.get_customer("truechoice", "+919847011111").name == "രാജു truechoice 🚗"
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with rt_repo._pool.connection() as c:
                c.execute("CREATE TABLE illegal_tbl (x int)")
        # Sequence reset check: inserting a new message must not collide with migrated seq
        rt_repo.add_message(Message(id="m_post_mig", client_id="truechoice", phone="+919847011111", direction="out", text="Post-mig", ts=now, meta={"number_id": "num_a"}))
        rt_repo.close()
    finally:
        _drop_db(mig_db)
        _drop_db(res_db)


def test_migration_performance_10k_messages(tmp_path: Path):
    sq_path = tmp_path / "perf10k.sqlite3"
    now = _now()
    r = SQLiteRepository(sq_path, lead_key_secret="sec")
    r.save_customer(Customer("tc", "+919800000000", now, name="Perf Customer"))
    r.close()
    for fn in (
        run_v2_migrations, run_v3_migrations, run_v4_migrations, run_v5_migrations,
        run_v6_migrations, run_v7_migrations, run_v8_migrations, run_v9_migrations,
        run_v10_migrations, run_v11_migrations, run_v12_migrations,
    ):
        fn(sq_path)

    c = sqlite3.connect(str(sq_path))
    rows = [
        ("tc", f"m_perf_{i}", "+919800000000", "in", "text", f"Message {i}", now.isoformat(), "{}")
        for i in range(10000)
    ]
    c.executemany(
        "INSERT INTO messages (client_id, id, phone, direction, source, text, ts, meta) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        rows,
    )
    c.commit()
    c.close()

    perf_db = "truechoice_p12_3_perf_test"
    dsn = _recreate_db(perf_db)
    try:
        run_pg_migrations(dsn)
        t0 = time.perf_counter()
        res = migrate_sqlite_to_postgres(sq_path, dsn, batch_size=1000)
        mig_ms = (time.perf_counter() - t0) * 1000.0
        t1 = time.perf_counter()
        rec = reconcile_sqlite_to_postgres(sq_path, dsn)
        rec_ms = (time.perf_counter() - t1) * 1000.0
        assert res["total_rows_migrated"] >= 10001
        assert rec["ok"] is True
        assert mig_ms < 30000.0 and rec_ms < 30000.0
    finally:
        _drop_db(perf_db)
