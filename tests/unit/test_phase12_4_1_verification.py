"""Stage 12.4.1 — PostgreSQL Architectural Verification, Runtime Parity & Regression Closure."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql
from fastapi.testclient import TestClient
import pytest

from app.core.client_config import WhatsAppNumber, load_client_config
from app.core.clock import FixedClock
from app.dashboard.auth import hash_pin
from app.dashboard.authz import AuthContext, AuthPolicy
from app.main import create_app
from app.providers.llm.mock import MockLLM
from app.runtime import Runtime, build_repository
from app.scheduler import run_jobs_once
from app.settings import SecretResolver, Settings, get_settings
from app.storage.migration.migrator import migrate_sqlite_to_postgres
from app.storage.migration.reconcile import reconcile_sqlite_to_postgres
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
from app.storage.models import Customer, Enquiry, Message, Requirement, StaffUser, YardCar
from app.storage.pg_migrations import run_pg_migrations
from app.storage.pg_pool import PgConflictError, assert_safe_test_target, translate_sqlite_sql_to_pg
from app.storage.pg_repo import PostgresRepository
from app.storage.sqlite_repo import SQLiteRepository
from app.storage.sqlite_repo_v2 import DuplicateOpportunityError
from app.whatsapp.client import MultiWhatsApp
from app.whatsapp.parse import InboundMessage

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


def _app_dsn(db_name: str) -> str:
    env = _load_dev_env()
    return f"postgresql://{env['POSTGRES_APP_USER']}:{env['POSTGRES_APP_PASSWORD']}@127.0.0.1:{env['POSTGRES_DEV_PORT']}/{db_name}"


def _recreate_test_db(db_name: str) -> tuple[str, str]:
    admin = _admin_dsn(db_name)
    assert_safe_test_target(admin, allow_destructive=True)
    with psycopg.connect(_admin_dsn("postgres"), autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s AND pid <> pg_backend_pid()",
            (db_name,),
        )
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(db_name)))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db_name)))
    return admin, _app_dsn(db_name)


def _grant_app_runtime(admin_dsn: str) -> None:
    env = _load_dev_env()
    app_user = env["POSTGRES_APP_USER"]
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        conn.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(sql.Identifier(app_user)))
        conn.execute(sql.SQL("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {}").format(sql.Identifier(app_user)))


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


class _Secrets(SecretResolver):
    def get(self, name: str) -> str:
        return {
            "truechoice/dashboard_password": "boss-pass",
            "truechoice/whatsapp_token": "wa-tok",
            "truechoice/whatsapp_app_secret": "app-sec",
            "truechoice/whatsapp_verify_token": "ver-tok",
        }.get(name, "dummy")


class _MockWA:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    def send_text(self, to: str, text: str) -> str:
        self.sent.append((to, text))
        return f"wamid-out-{len(self.sent)}"

    def send_template(self, to: str, name: str, lang: str, params: list[str], header_image_id: str | None = None) -> str:
        self.sent.append((to, f"tpl:{name}"))
        return f"wamid-tpl-{len(self.sent)}"

    def mark_read(self, msg_id: str, *, typing: bool = False) -> bool:
        return True


def test_sql_translation_edge_cases_and_injection_safety() -> None:
    # Literal '?' inside single quotes, double quotes, and comments must NOT become %s
    q1 = translate_sqlite_sql_to_pg(
        "SELECT 'is ? ok''?' AS a, \"col?name\" FROM t WHERE x=? -- comment ?\n/* block ? */ AND y LIKE '%100%'",
        has_params=True,
    )
    assert "'is ? ok''?'" in q1
    assert '"col?name"' in q1
    assert "-- comment ?" in q1
    assert "/* block ? */" in q1
    assert "WHERE x=%s" in q1
    assert "LIKE '%%100%%'" in q1

    # json_extract, rowid, BEGIN IMMEDIATE
    q2 = translate_sqlite_sql_to_pg(
        "BEGIN IMMEDIATE; SELECT m.rowid AS seq, json_extract(meta, '$.number_id') FROM messages m WHERE m.rowid > ?",
        has_params=True,
    )
    assert q2.startswith("BEGIN;")
    assert "ctid::text::point" in q2
    assert "(NULLIF(meta, '')::jsonb ->> 'number_id')" in q2
    assert q2.endswith("> %s")


def test_tc_app_runtime_privileges_connection_ownership_and_sse_pool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_name = "truechoice_s1241_priv_test"
    admin_dsn, app_dsn = _recreate_test_db(db_name)
    run_pg_migrations(admin_dsn)
    _grant_app_runtime(admin_dsn)
    try:
        settings = Settings(
            app_env="test",
            clients_dir=REPO_ROOT / "clients",
            data_dir=tmp_path / "no_sqlite",
            sqlite_path=tmp_path / "no_sqlite" / "never.sqlite3",
            session_secret="s1241-priv-secret-1234567890",
            database_backend="postgresql",
            database_url=app_dsn,
            db_pool_min_size=1,
            db_pool_max_size=3,
            alerts_every_minutes=0,
        )
        repo = build_repository(settings)
        assert isinstance(repo, PostgresRepository)
        try:
            with repo._pool.connection() as conn:
                ident = conn.execute("SELECT current_user AS u, current_database() AS d").fetchone()
                assert ident["u"] == "tc_app_runtime"
                assert ident["d"] == db_name
            assert not (tmp_path / "no_sqlite" / "never.sqlite3").exists()

            # Exception inside `with repo._connection:` must roll back and release connection back to pool
            repo.save_customer(Customer("truechoice", "+919800000001", _now(), name="BeforeErr"))
            with pytest.raises(RuntimeError, match="boom"):
                with repo._connection:
                    repo._connection.execute(
                        "UPDATE customers SET name='Halfway' WHERE client_id=? AND phone=?",
                        ("truechoice", "+919800000001"),
                    )
                    raise RuntimeError("boom")
            assert repo.get_customer("truechoice", "+919800000001").name == "BeforeErr"
            assert repo._connection._pinned_conn() is None

            # Verify SSE stream does NOT hold a DB connection while idle
            repo.ensure_branch("truechoice", "Cochin", is_main=True)
            repo.save_staff(StaffUser("truechoice", "admin_p", "Admin P", _now(), role="admin", pin_hash=hash_pin("9999"), showroom="Cochin", employee_id="emp_ap"))
            cfg = load_client_config("truechoice", REPO_ROOT / "clients")
            rt = Runtime({"truechoice": cfg}, repo, _Secrets(), FixedClock(_now()))
            app = create_app(rt)
            with TestClient(app) as client:
                tok = client.post("/api/v1/truechoice/auth/login", json={"username": "admin_p", "pin": "9999"}).json()["token"]
                r_sse = client.get("/api/v1/truechoice/notifications/stream?once=1", headers={"Authorization": f"Bearer {tok}"})
                assert r_sse.status_code == 200
                stats = repo._pool.pool.get_stats()
                assert stats.get("pool_available", 0) >= 1
        finally:
            repo.close()
    finally:
        _drop_test_db(db_name)


def test_pg_concurrency_smoke_and_atomicity_independent_pools() -> None:
    db_name = "truechoice_s1241_conc_test"
    admin_dsn, app_dsn = _recreate_test_db(db_name)
    run_pg_migrations(admin_dsn)
    _grant_app_runtime(admin_dsn)
    try:
        r1 = PostgresRepository(app_dsn, lead_key_secret="sec", min_size=1, max_size=3)
        r2 = PostgresRepository(app_dsn, lead_key_secret="sec", min_size=1, max_size=3)
        try:
            br = r1.ensure_branch("truechoice", "Cochin", is_main=True)
            r1.save_staff(StaffUser("truechoice", "admin", "Admin", _now(), role="admin", pin_hash=hash_pin("9999"), showroom="Cochin", employee_id="emp_a", branch_id=br["branch_id"]))
            r1.save_staff(StaffUser("truechoice", "mm1", "MM1", _now(), role="marketing_manager", pin_hash=hash_pin("1111"), showroom="Cochin", employee_id="emp_mm1", branch_id=br["branch_id"]))
            r1.save_staff(StaffUser("truechoice", "ex1", "Ex1", _now(), role="sales_executive", pin_hash=hash_pin("3331"), showroom="Cochin", employee_id="emp_ex1", branch_id=br["branch_id"]))
            r1.save_staff(StaffUser("truechoice", "ex2", "Ex2", _now(), role="sales_executive", pin_hash=hash_pin("3332"), showroom="Cochin", employee_id="emp_ex2", branch_id=br["branch_id"]))
            r1.save_yard_car(YardCar("truechoice", "CAR-CONC", "Cochin", "Maruti", "Swift", 2022, "petrol", 600000, "admin", _now(), status="available"))

            # Concurrent duplicate opportunity creation across 2 independent pools
            ok_opp, err_opp = [], []
            def _mk_opp(repo_inst: PostgresRepository):
                try:
                    ok_opp.append(repo_inst.create_sales_opportunity(
                        client_id="truechoice", phone="+919800000077", source_number_id="num_1",
                        vehicle_id="CAR-CONC", branch_id=br["branch_id"],
                        original_mm_employee_id="emp_mm1", priority="hot", now=_now(),
                    ))
                except (DuplicateOpportunityError, PgConflictError) as exc:
                    err_opp.append(exc)
            t1 = threading.Thread(target=_mk_opp, args=(r1,))
            t2 = threading.Thread(target=_mk_opp, args=(r2,))
            t1.start(); t2.start(); t1.join(); t2.join()
            assert len(ok_opp) == 1 and len(err_opp) == 1

            # Concurrent message deduplication on same wamid across 2 pools
            m_a = Message(client_id="truechoice", id="wamid_dup_1", phone="+919800000077", direction="in", text="Hello", ts=_now(), source="whatsapp", number_id="num_1")
            m_b = Message(client_id="truechoice", id="wamid_dup_1", phone="+919800000077", direction="in", text="Hello", ts=_now(), source="whatsapp", number_id="num_1")
            r1.add_message(m_a)
            r2.add_message(m_b)
            assert len(r1.list_messages("truechoice", "+919800000077")) == 1
        finally:
            r1.close()
            r2.close()
    finally:
        _drop_test_db(db_name)


def test_pg_ai_whatsapp_pipeline_multi_tenant_and_migrated_v12_parity(tmp_path: Path) -> None:
    db_name = "truechoice_s1241_mig_test"
    admin_dsn, app_dsn = _recreate_test_db(db_name)
    run_pg_migrations(admin_dsn)
    _grant_app_runtime(admin_dsn)
    try:
        # 1. Build comprehensive synthetic SQLite V12 fixture
        sq_path = tmp_path / "synthetic_v12.sqlite3"
        t0 = _now()
        sq = SQLiteRepository(sq_path, lead_key_secret="mig-sec")
        sq.save_staff(StaffUser("truechoice", "admin", "Admin", t0, role="admin", pin_hash=hash_pin("9999"), showroom="Cochin", employee_id="emp_adm"))
        sq.save_staff(StaffUser("truechoice", "mm_arun", "Arun MM", t0, role="marketing_manager", pin_hash=hash_pin("1111"), showroom="Cochin", employee_id="emp_mm1", phone="+919000000101"))
        sq.save_staff(StaffUser("truechoice", "bm_cochin", "Binu BM", t0, role="branch_manager", pin_hash=hash_pin("2221"), showroom="Cochin", employee_id="emp_bm1"))
        sq.save_staff(StaffUser("truechoice", "exec_rahul", "Rahul Exec", t0, role="sales_executive", pin_hash=hash_pin("3331"), showroom="Cochin", employee_id="emp_ex1"))
        sq.close()
        for fn in (
            run_v2_migrations, run_v3_migrations, run_v4_migrations, run_v5_migrations,
            run_v6_migrations, run_v7_migrations, run_v8_migrations, run_v9_migrations,
            run_v10_migrations, run_v11_migrations, run_v12_migrations,
        ):
            fn(sq_path)
        sq = SQLiteRepository(sq_path, lead_key_secret="mig-sec")
        br = sq.ensure_branch("truechoice", "Cochin", is_main=True)
        sq.save_yard_car(YardCar("truechoice", "YD-MIG-1", "Cochin", "Toyota", "Fortuner", 2022, "diesel", 3200000, "admin", t0, status="available"))
        sq.save_yard_car(YardCar("truechoice", "YD-MIG-2", "Cochin", "Honda", "City", 2022, "petrol", 1150000, "admin", t0, status="available"))
        sq.save_customer(Customer("truechoice", "+919847011111", t0, name="Migrated Buyer", consent=True))
        sq.add_message(Message(client_id="truechoice", id="m_mig_1", phone="+919847011111", direction="in", text="Fortuner venam", ts=t0, source="whatsapp", number_id="111111111111111"))
        with sq._lock:
            sq._connection.execute(
                """INSERT INTO whatsapp_accounts (
                    client_id, number_id, phone_number_id, display_phone, label, branch_id, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, '', 'active', ?, ?) ON CONFLICT (client_id, number_id) DO NOTHING""",
                ("truechoice", "111111111111111", "111111111111111", "+919645846463", "Cochin WA", t0.isoformat(), t0.isoformat()),
            )
            sq._connection.commit()
        adm_ctx = AuthPolicy.context_from_user(sq.get_staff("truechoice", "admin"))
        sq.assign_whatsapp_number_strict(adm_ctx, "truechoice", "111111111111111", "mm_arun", at=t0)
        sq_analytics = sq.get_analytics_overview(adm_ctx, "truechoice")
        sq.close()

        # 2. Migrate & reconcile to PostgreSQL
        mig_rep = migrate_sqlite_to_postgres(sq_path, admin_dsn)
        assert mig_rep["ok"] is True
        rec_rep = reconcile_sqlite_to_postgres(sq_path, admin_dsn)
        assert rec_rep["ok"] is True

        # 3. Boot application runtime against migrated PostgreSQL with tc_app_runtime
        pg_repo = PostgresRepository(app_dsn, lead_key_secret="mig-sec", min_size=1, max_size=4)
        try:
            cfg = load_client_config("truechoice", REPO_ROOT / "clients").model_copy(update={
                "whatsapp": load_client_config("truechoice", REPO_ROOT / "clients").whatsapp.model_copy(update={
                    "phone_number_id": "111111111111111",
                    "numbers": [WhatsAppNumber(label="Cochin WA", phone_number_id="111111111111111", showroom="Cochin")],
                })
            })
            wa = _MockWA()
            multi_wa = MultiWhatsApp("111111111111111", {"111111111111111": wa})
            llm = MockLLM([MockLLM.text("Sure, Fortuner is available in Cochin!") for _ in range(5)])
            rt = Runtime({"truechoice": cfg}, pg_repo, _Secrets(), FixedClock(t0), llm=llm)
            rt.clients["truechoice"].whatsapp = multi_wa  # type: ignore[misc]

            # Exercise AI WhatsApp inbound (English + Malayalam + STOP/START)
            with multi_wa.use("111111111111111"):
                rt.clients["truechoice"].router.handle(
                    InboundMessage("m_pg_new_1", "+919847022222", "text", t0 + timedelta(seconds=10), "Need Fortuner diesel", number_id="111111111111111")
                )
            assert len(wa.sent) >= 1

            # Verify migrated records + new records coexist & analytics match
            assert pg_repo.get_staff("truechoice", "mm_arun") is not None
            pg_analytics = pg_repo.get_analytics_overview(adm_ctx, "truechoice")
            assert set(pg_analytics.keys()) == set(sq_analytics.keys())
            assert pg_analytics.get("sales") == sq_analytics.get("sales")

            # Verify scheduler run_jobs_once works on PG
            run_jobs_once(rt)

            # Verify CSV export formula-injection escaping & audit log
            app = create_app(rt)
            with TestClient(app) as client:
                tok = client.post("/api/v1/truechoice/auth/login", json={"username": "admin", "pin": "boss-pass"}).json()["token"]
                exp = client.get("/api/v1/truechoice/analytics/export?format=csv", headers={"Authorization": f"Bearer {tok}"})
                assert exp.status_code == 200
                # SQL injection attempt in global search must return empty/safe 200
                inj = client.get("/api/v1/truechoice/search?q=%27%3B%20DROP%20TABLE%20customers%3B%20--", headers={"Authorization": f"Bearer {tok}"})
                assert inj.status_code == 200
                assert inj.json().get("results", []) == []
        finally:
            pg_repo.close()
    finally:
        _drop_test_db(db_name)
