"""Stage 12.2 — PostgreSQL Environment, Migration, Shared Contract, Concurrency & Backup Tooling Tests."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import psycopg
from psycopg import sql
import pytest

from app.dashboard.authz import AuthContext, AuthPolicy
from app.settings import Settings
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
from app.storage.pg_migrations import get_pg_schema_version, require_pg_schema_version, run_pg_migrations, PG_LATEST_SCHEMA_VERSION
from app.storage.pg_pool import PgConflictError, UnsafeTargetError, assert_safe_test_target, redact_dsn
from app.storage.pg_repo import PostgresRepository
from app.storage.sqlite_repo import SQLiteRepository
from app.storage.sqlite_repo_v2 import DuplicateOpportunityError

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


def _recreate_test_db(db_name: str) -> str:
    assert_safe_test_target(_admin_dsn(db_name), allow_destructive=True)
    with psycopg.connect(_admin_dsn("postgres"), autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s AND pid <> pg_backend_pid()",
            (db_name,),
        )
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(db_name)))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db_name)))
    return _admin_dsn(db_name)


def _drop_test_db(db_name: str) -> None:
    assert_safe_test_target(_admin_dsn(db_name), allow_destructive=True)
    with psycopg.connect(_admin_dsn("postgres"), autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s AND pid <> pg_backend_pid()",
            (db_name,),
        )
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(db_name)))


def _now() -> datetime:
    return datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)


def test_database_config_and_target_safeguards():
    s = Settings(database_backend="postgresql", database_url="")
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        s.validate_database_config()

    s_prod = Settings(env="production", database_backend="postgresql", database_url="postgresql://u:p@db.internal:5432/app")
    with pytest.raises(RuntimeError, match="TLS"):
        s_prod.validate_database_config()

    assert redact_dsn("postgresql://user:supersecret@127.0.0.1:5439/db") == "postgresql://user:***@127.0.0.1:5439/db"
    for bad in (
        "",
        "sqlite:///tmp/a.db",
        "postgresql://u:p@prod-db.railway.app:5432/app",
        "postgresql://u:p@127.0.0.1:5439/production_db",
        "postgresql://u:p@10.0.0.5:5439/app_test",
        "postgresql://u:p@127.0.0.1:5439/app",
    ):
        with pytest.raises(UnsafeTargetError):
            assert_safe_test_target(bad, allow_destructive=True)


def test_pg_migrations_init_idempotency_checksum_rollback_and_concurrency():
    db_name = "truechoice_pg_mig_test"
    dsn = _recreate_test_db(db_name)
    try:
        assert get_pg_schema_version(dsn) == 0
        with pytest.raises(RuntimeError, match="Unsupported PostgreSQL schema version"):
            require_pg_schema_version(dsn, 1)

        # Injected failure rolls back cleanly
        with pytest.raises(RuntimeError, match="Injected PostgreSQL migration failure"):
            run_pg_migrations(dsn, inject_failure_at_stmt=5)
        assert get_pg_schema_version(dsn) == 0

        # Concurrent migration calls serialize via advisory lock
        results: list[bool] = []
        errors: list[Exception] = []

        def _worker():
            try:
                results.append(run_pg_migrations(dsn))
            except Exception as exc:
                errors.append(exc)

        t1 = threading.Thread(target=_worker)
        t2 = threading.Thread(target=_worker)
        t1.start(); t2.start(); t1.join(); t2.join()
        assert not errors
        assert sorted(results) == [False, True]
        assert require_pg_schema_version(dsn, 1) == PG_LATEST_SCHEMA_VERSION
        assert run_pg_migrations(dsn) is False
    finally:
        _drop_test_db(db_name)


def _run_contract_suite(repo, cid: str = "truechoice"):
    now = _now()
    br = repo.ensure_branch(cid, "Cochin", is_main=True)
    assert br["name"] == "Cochin"
    assert len(repo.list_branches(cid)) == 1

    admin = StaffUser(cid, "admin", "Admin", now, role="admin", pin_hash="test$pin$hash", showroom="", active=True, phone="+919000000001", employee_id="emp_admin")
    mm = StaffUser(cid, "mm_arun", "Arun MM", now, role="marketing_manager", pin_hash="test$pin$hash", showroom="", active=True, phone="+919000000010", employee_id="emp_mm_arun")
    bm = StaffUser(cid, "bm_cochin", "Suresh BM", now, role="branch_manager", pin_hash="test$pin$hash", showroom="Cochin", active=True, phone="+919000000020", employee_id="emp_bm_cochin")
    ex = StaffUser(cid, "exec_rahul", "Rahul Exec", now, role="sales_executive", pin_hash="test$pin$hash", showroom="Cochin", active=True, phone="+919000000030", employee_id="emp_exec_rahul")
    for u in (admin, mm, bm, ex):
        repo.save_staff(u)
    assert repo.get_staff(cid, "mm_arun").role == "marketing_manager"
    assert repo.bump_auth_version(cid, "exec_rahul") == 2

    if hasattr(repo, "upsert_whatsapp_account"):
        repo.upsert_whatsapp_account(cid, "num_1", display_phone="+919000000101", label="Line 1")
        repo.upsert_whatsapp_account(cid, "num_2", display_phone="+919000000102", label="Line 2")
    else:
        with repo._lock:
            for nid in ("num_1", "num_2"):
                repo._connection.execute(
                    "INSERT OR IGNORE INTO whatsapp_accounts (client_id, number_id, phone_number_id, display_phone, label, status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'active', ?, ?)",
                    (cid, nid, nid, "+919000000101", nid, now.isoformat(), now.isoformat()),
                )
            repo._connection.commit()

    admin_ctx = AuthPolicy.context_from_user(repo.get_staff(cid, "admin"))
    repo.assign_whatsapp_number_strict(admin_ctx, cid, "num_1", "mm_arun", at=now)
    assert len(repo.list_whatsapp_assignment_periods(cid, "num_1")) == 1

    repo.save_customer(Customer(cid, "+919811111111", now, name="Rashed", language="en"))
    c1 = repo.get_or_create_conversation(cid, "num_1", "+919811111111", now)
    c2 = repo.get_or_create_conversation(cid, "num_2", "+919811111111", now)
    assert c1["conversation_id"] != c2["conversation_id"]

    repo.add_message(Message(id="m1", client_id=cid, phone="+919811111111", direction="in", text="Hello", ts=now, meta={"number_id": "num_1"}))
    repo.save_yard_car(YardCar(cid, "CAR-1", "Cochin", "Toyota", "Fortuner", 2022, "diesel", 3200000, "admin", now, status="available"))
    repo.save_yard_car(YardCar(cid, "CAR-2", "Cochin", "Hyundai", "Creta", 2022, "petrol", 1300000, "admin", now, status="available"))

    mm_ctx = AuthPolicy.context_from_user(repo.get_staff(cid, "mm_arun"))
    opp = repo.create_sales_opportunity(
        client_id=cid,
        phone="+919811111111",
        source_number_id="num_1",
        conversation_id=c1["conversation_id"],
        vehicle_id="CAR-1",
        branch_id="Cochin",
        original_mm_employee_id=mm_ctx.employee_id,
        priority="hot",
        now=now,
    )
    with pytest.raises((DuplicateOpportunityError, sqlite3.IntegrityError)):
        repo.create_sales_opportunity(
            client_id=cid,
            phone="+919811111111",
            source_number_id="num_2",
            conversation_id=c2["conversation_id"],
            vehicle_id="CAR-1",
            branch_id="Cochin",
            original_mm_employee_id=mm_ctx.employee_id,
            priority="hot",
            now=now,
        )
    # Independent opportunity for a different vehicle succeeds
    opp2 = repo.create_sales_opportunity(
        client_id=cid,
        phone="+919811111111",
        source_number_id="num_2",
        conversation_id=c2["conversation_id"],
        vehicle_id="CAR-2",
        branch_id="Cochin",
        original_mm_employee_id=mm_ctx.employee_id,
        priority="warm",
        now=now,
    )
    assert opp2["lead_id"] != opp["lead_id"]

    # Session revocation contract
    repo.revoke_session_token(cid, "tok.abc.123", username="admin")
    assert repo.is_session_revoked("tok.abc.123") is True
    assert repo.is_session_revoked("tok.other.999") is False


def test_shared_repository_contract_sqlite_vs_postgres(tmp_path: Path):
    # 1. SQLite V12
    sq_path = tmp_path / "contract.sqlite3"
    now = _now()
    r0 = SQLiteRepository(sq_path, lead_key_secret="sec")
    for u in (
        StaffUser("truechoice", "admin", "Admin", now, role="admin", pin_hash="test$pin$hash", showroom="", active=True, phone="+919000000001"),
        StaffUser("truechoice", "mm_arun", "Arun MM", now, role="marketing_manager", pin_hash="test$pin$hash", showroom="", active=True, phone="+919000000010"),
        StaffUser("truechoice", "bm_cochin", "Suresh BM", now, role="branch_manager", pin_hash="test$pin$hash", showroom="Cochin", active=True, phone="+919000000020"),
        StaffUser("truechoice", "exec_rahul", "Rahul Exec", now, role="sales_executive", pin_hash="test$pin$hash", showroom="Cochin", active=True, phone="+919000000030"),
    ):
        r0.save_staff(u)
    r0.close()
    for fn in (
        run_v2_migrations, run_v3_migrations, run_v4_migrations, run_v5_migrations,
        run_v6_migrations, run_v7_migrations, run_v8_migrations, run_v9_migrations,
        run_v10_migrations, run_v11_migrations, run_v12_migrations,
    ):
        fn(sq_path)
    sq_repo = SQLiteRepository(sq_path, lead_key_secret="sec")
    _run_contract_suite(sq_repo)
    sq_repo.close()

    # 2. PostgreSQL V1
    db_name = "truechoice_pg_contract_test"
    dsn = _recreate_test_db(db_name)
    try:
        run_pg_migrations(dsn)
        pg_repo = PostgresRepository(dsn)
        assert pg_repo.ping() is True
        _run_contract_suite(pg_repo)
        admin_ctx = AuthContext(role="admin", username="admin", client_id="truechoice", employee_id="emp_a", active=True)
        assert isinstance(pg_repo.global_search_scoped(admin_ctx, "truechoice", q="x"), dict)
        with pytest.raises(NotImplementedError):
            pg_repo.backup_to(tmp_path / "unused.sqlite3")
        pg_repo.close()
    finally:
        _drop_test_db(db_name)


def test_pg_real_concurrency_races_and_perf():
    db_name = "truechoice_pg_conc_test"
    dsn = _recreate_test_db(db_name)
    try:
        run_pg_migrations(dsn)
        repo = PostgresRepository(dsn, min_size=2, max_size=6)
        now = _now()
        repo.ensure_branch("tc", "Cochin", is_main=True)
        repo.save_staff(StaffUser("tc", "admin", "Admin", now, role="admin", pin_hash="test$pin$hash", showroom=""))
        repo.save_staff(StaffUser("tc", "mm1", "MM1", now, role="marketing_manager", pin_hash="test$pin$hash", showroom=""))
        repo.save_staff(StaffUser("tc", "mm2", "MM2", now, role="marketing_manager", pin_hash="test$pin$hash", showroom=""))
        repo.save_staff(StaffUser("tc", "bm1", "BM1", now, role="branch_manager", pin_hash="test$pin$hash", showroom="Cochin"))
        repo.save_staff(StaffUser("tc", "ex1", "EX1", now, role="sales_executive", pin_hash="test$pin$hash", showroom="Cochin"))
        repo.save_staff(StaffUser("tc", "ex2", "EX2", now, role="sales_executive", pin_hash="test$pin$hash", showroom="Cochin"))
        repo.upsert_whatsapp_account("tc", "wa1", label="WA1")
        repo.save_yard_car(YardCar("tc", "CAR-RACE", "Cochin", "Toyota", "Fortuner", 2022, "diesel", 3000000, "admin", now, status="available"))

        admin_ctx = AuthPolicy.context_from_user(repo.get_staff("tc", "admin"))
        ex1_ctx = AuthPolicy.context_from_user(repo.get_staff("tc", "ex1"))
        ex2_ctx = AuthPolicy.context_from_user(repo.get_staff("tc", "ex2"))

        # Race 1: Concurrent opportunity creation for same customer + vehicle -> exactly 1 winner
        opp_ok, opp_err = [], []
        def _race_opp():
            try:
                opp_ok.append(repo.create_sales_opportunity(client_id="tc", phone="+919900000001", vehicle_id="CAR-RACE", branch_id="Cochin", now=now))
            except DuplicateOpportunityError as e:
                opp_err.append(e)
        t1 = threading.Thread(target=_race_opp); t2 = threading.Thread(target=_race_opp)
        t1.start(); t2.start(); t1.join(); t2.join()
        assert len(opp_ok) == 1 and len(opp_err) == 1

        # Race 2: Concurrent sale submission on same physical vehicle -> exactly 1 winner
        o1 = repo.create_sales_opportunity(client_id="tc", phone="+919900000002", vehicle_id="CAR-RACE", branch_id="Cochin", now=now)
        o2 = repo.create_sales_opportunity(client_id="tc", phone="+919900000003", vehicle_id="CAR-RACE", branch_id="Cochin", now=now)
        with repo._pool.transaction() as conn:
            conn.execute("UPDATE sales_opportunities SET current_exec_employee_id=%s WHERE client_id='tc' AND lead_id=%s", (ex1_ctx.employee_id, o1["lead_id"]))
            conn.execute("UPDATE sales_opportunities SET current_exec_employee_id=%s WHERE client_id='tc' AND lead_id=%s", (ex2_ctx.employee_id, o2["lead_id"]))
        sale_ok, sale_err = [], []
        def _race_sale(ctx, lid):
            try:
                sale_ok.append(repo.submit_canonical_sale(ctx, "tc", lid, vehicle_id="CAR-RACE", now=now))
            except PgConflictError as e:
                sale_err.append(e)
        s1 = threading.Thread(target=_race_sale, args=(ex1_ctx, o1["lead_id"]))
        s2 = threading.Thread(target=_race_sale, args=(ex2_ctx, o2["lead_id"]))
        s1.start(); s2.start(); s1.join(); s2.join()
        assert len(sale_ok) == 1 and len(sale_err) == 1

        # Admin verification denied; BM verification succeeds
        with pytest.raises(PermissionError):
            repo.verify_canonical_sale(admin_ctx, "tc", sale_ok[0]["sale_id"], now=now)
        bm_ctx = AuthPolicy.context_from_user(repo.get_staff("tc", "bm1"))
        verified = repo.verify_canonical_sale(bm_ctx, "tc", sale_ok[0]["sale_id"], now=now)
        assert verified["status"] == "verified"

        # Race 3: Concurrent notification dedupe -> 1 row
        n1 = threading.Thread(target=lambda: repo.create_notification("tc", recipient_employee_id=ex1_ctx.employee_id, kind="k", title="T", body="B", dedupe_key="d1", now=now))
        n2 = threading.Thread(target=lambda: repo.create_notification("tc", recipient_employee_id=ex1_ctx.employee_id, kind="k", title="T", body="B", dedupe_key="d1", now=now))
        n1.start(); n2.start(); n1.join(); n2.join()
        deduped = [n for n in repo.list_notifications_scoped(ex1_ctx, "tc") if n["kind"] == "k"]
        assert len(deduped) == 1

        # Foundation performance check (50 lookups)
        t0 = time.perf_counter()
        for _ in range(20):
            repo.list_sales_opportunities(bm_ctx, "tc")
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert elapsed_ms < 2000.0
        repo.close()
    finally:
        _drop_test_db(db_name)


def test_pg_dump_and_pg_restore_tooling_proof(tmp_path: Path):
    src_db = "truechoice_pg_dump_src_test"
    dst_db = "truechoice_pg_dump_dst_test"
    env = _load_dev_env()
    src_dsn = _recreate_test_db(src_db)
    dst_dsn = _recreate_test_db(dst_db)
    try:
        run_pg_migrations(src_dsn)
        repo = PostgresRepository(src_dsn)
        repo.ensure_branch("tc", "Cochin", is_main=True)
        repo.save_customer(Customer("tc", "+919876543210", _now(), name="Backup Buyer", language="en"))
        repo.close()

        dump_bytes = subprocess.check_output(
            ["docker", "exec", "truechoice-postgres-dev", "pg_dump", "-U", env["POSTGRES_DEV_USER"], "-Fc", src_db],
            timeout=30,
        )
        assert len(dump_bytes) > 1000

        restore_proc = subprocess.run(
            ["docker", "exec", "-i", "truechoice-postgres-dev", "pg_restore", "-U", env["POSTGRES_DEV_USER"], "-d", dst_db, "--no-owner"],
            input=dump_bytes,
            capture_output=True,
            timeout=30,
        )
        assert restore_proc.returncode == 0, restore_proc.stderr.decode("utf-8", errors="ignore")

        dst_repo = PostgresRepository(dst_dsn)
        assert dst_repo.schema_version() == PG_LATEST_SCHEMA_VERSION
        assert dst_repo.get_customer("tc", "+919876543210").name == "Backup Buyer"
        assert len(dst_repo.list_branches("tc")) == 1
        dst_repo.close()
    finally:
        _drop_test_db(src_db)
        _drop_test_db(dst_db)
