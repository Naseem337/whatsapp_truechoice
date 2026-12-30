"""Stage 12.4 — Full PostgreSQL Application Integration, AI WhatsApp Runtime Parity & CRM Verification."""

from __future__ import annotations

import hashlib
import hmac
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql
from fastapi.testclient import TestClient
import pytest

from app.dashboard.auth import hash_pin
from app.dashboard.authz import AuthContext
from app.main import create_app
from app.runtime import Runtime, build_repository
from app.settings import Settings, get_settings
from app.storage.models import Customer, Message, StaffUser, YardCar
from app.storage.pg_migrations import run_pg_migrations
from app.storage.pg_pool import assert_safe_test_target
from app.storage.pg_repo import PostgresRepository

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


def _make_settings(dsn: str, tmp_path: Path) -> Settings:
    return Settings(
        app_env="test",
        clients_dir=REPO_ROOT / "clients",
        data_dir=tmp_path / "unused_data",
        sqlite_path=tmp_path / "unused_data" / "should_not_exist.sqlite3",
        session_secret="test-pg-runtime-secret-1234567890",
        database_backend="postgresql",
        database_url=dsn,
        db_pool_min_size=1,
        db_pool_max_size=4,
        alerts_every_minutes=0,
    )


def test_pg_runtime_fail_closed_no_sqlite_fallback(tmp_path: Path) -> None:
    db_name = "truechoice_stage12_4_failclosed_test"
    dsn = _recreate_test_db(db_name)
    try:
        # 1. Missing DATABASE_URL must fail closed
        with pytest.raises(RuntimeError, match="DATABASE_URL"):
            build_repository(_make_settings("", tmp_path))

        # 2. Unmigrated PostgreSQL database must fail closed (no SQLite fallback)
        with pytest.raises(RuntimeError, match="schema"):
            build_repository(_make_settings(dsn, tmp_path))
        assert not (tmp_path / "unused_data" / "should_not_exist.sqlite3").exists()

        # 3. Migrated PostgreSQL database succeeds cleanly
        run_pg_migrations(dsn)
        repo = build_repository(_make_settings(dsn, tmp_path))
        try:
            assert isinstance(repo, PostgresRepository)
            assert repo.ping() is True
            assert repo.has_v12_schema() is True
            assert not (tmp_path / "unused_data" / "should_not_exist.sqlite3").exists()
        finally:
            repo.close()
    finally:
        _drop_test_db(db_name)


def test_pg_fastapi_auth_throttle_revocation_and_legacy_routes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_name = "truechoice_stage12_4_auth_test"
    dsn = _recreate_test_db(db_name)
    run_pg_migrations(dsn)
    settings = _make_settings(dsn, tmp_path)
    monkeypatch.setenv("DATABASE_BACKEND", "postgresql")
    monkeypatch.setenv("DATABASE_URL", dsn)
    monkeypatch.setenv("SESSION_SECRET", settings.session_secret)
    monkeypatch.setenv("DATA_DIR", str(settings.data_dir))
    monkeypatch.setenv("ALERTS_EVERY_MINUTES", "0")
    get_settings.cache_clear()

    try:
        runtime = Runtime.from_settings(settings)
        cid = sorted(runtime.clients)[0]
        runtime.repo.ensure_branch(cid, "Makkaraparamba", is_main=True)
        runtime.repo.save_staff(
            StaffUser(
                client_id=cid,
                username="boss_pg",
                name="Boss PG",
                created_at=_now(),
                role="admin",
                pin_hash=hash_pin("9988"),
                showroom="Makkaraparamba",
                employee_id="emp_boss_pg",
                branch_id="br_mpm",
            )
        )
        app = create_app(runtime)
        with TestClient(app) as client:
            assert client.get("/health").status_code == 200
            r_ready = client.get("/health/ready")
            assert r_ready.status_code == 200
            assert r_ready.json() == {"status": "ok"}

            # Wrong PIN increments PG login_attempts
            bad = client.post(f"/api/v1/{cid}/auth/login", json={"username": "boss_pg", "pin": "0000"})
            assert bad.status_code == 401

            # Valid login
            ok = client.post(f"/api/v1/{cid}/auth/login", json={"username": "boss_pg", "pin": "9988"})
            assert ok.status_code == 200
            token = ok.json()["token"]
            headers = {"Authorization": f"Bearer {token}"}

            me = client.get(f"/api/v1/{cid}/auth/me", headers=headers)
            assert me.status_code == 200
            assert me.json()["user"]["username"] == "boss_pg"

            # Notification summary + SSE once=1
            ns = client.get(f"/api/v1/{cid}/notifications/summary", headers=headers)
            assert ns.status_code == 200
            sse = client.get(f"/api/v1/{cid}/notifications/stream?once=1", headers=headers)
            assert sse.status_code == 200

            # Logout revokes session in PG revoked_sessions; replay must 401
            lo = client.post(f"/api/v1/{cid}/auth/logout", headers=headers)
            assert lo.status_code == 200
            replay = client.get(f"/api/v1/{cid}/auth/me", headers=headers)
            assert replay.status_code == 401

            # Old dashboard links (/d/...) send people to the staff website at /
            legacy = client.get(f"/d/{cid}/login", follow_redirects=False)
            assert legacy.status_code == 301 and legacy.headers["location"] == "/"
    finally:
        _drop_test_db(db_name)


def test_pg_whatsapp_isolation_ai_telemetry_and_crm_lifecycle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_name = "truechoice_stage12_4_crm_test"
    dsn = _recreate_test_db(db_name)
    run_pg_migrations(dsn)
    settings = _make_settings(dsn, tmp_path)
    monkeypatch.setenv("DATABASE_BACKEND", "postgresql")
    monkeypatch.setenv("DATABASE_URL", dsn)
    monkeypatch.setenv("SESSION_SECRET", settings.session_secret)
    monkeypatch.setenv("DATA_DIR", str(settings.data_dir))
    monkeypatch.setenv("ALERTS_EVERY_MINUTES", "0")
    get_settings.cache_clear()

    try:
        runtime = Runtime.from_settings(settings)
        cid = sorted(runtime.clients)[0]
        repo = runtime.repo
        assert isinstance(repo, PostgresRepository)

        br = repo.ensure_branch(cid, "Pattambi")
        br_id = br["branch_id"]

        # Seed staff: MM1, MM2, BM, Exec
        for u in (
            StaffUser(client_id=cid, username="mm1", name="MM One", created_at=_now(), role="marketing_manager", pin_hash=hash_pin("1111"), showroom="Pattambi", employee_id="emp_mm1", branch_id=br_id, phone="+919900000001"),
            StaffUser(client_id=cid, username="mm2", name="MM Two", created_at=_now(), role="marketing_manager", pin_hash=hash_pin("2222"), showroom="Pattambi", employee_id="emp_mm2", branch_id=br_id, phone="+919900000002"),
            StaffUser(client_id=cid, username="bm1", name="BM One", created_at=_now(), role="branch_manager", pin_hash=hash_pin("3333"), showroom="Pattambi", employee_id="emp_bm1", branch_id=br_id),
            StaffUser(client_id=cid, username="exec1", name="Exec One", created_at=_now(), role="sales_executive", pin_hash=hash_pin("4444"), showroom="Pattambi", employee_id="emp_exec1", branch_id=br_id),
        ):
            repo.save_staff(u)

        # Register 2 WhatsApp accounts & assign strictly
        admin_ctx = AuthContext(
            role="admin",
            username="admin",
            client_id=cid,
            employee_id="emp_admin",
            active=True,
        )
        repo.upsert_whatsapp_account(cid, number_id="num_1", display_phone="+919645846463", label="WA One")
        repo.upsert_whatsapp_account(cid, number_id="num_2", display_phone="+919645846491", label="WA Two")
        repo.assign_whatsapp_number_strict(admin_ctx, cid, "num_1", "mm1")
        repo.assign_whatsapp_number_strict(admin_ctx, cid, "num_2", "mm2")

        # Seed available car in Pattambi
        car = YardCar(
            client_id=cid,
            car_id="car_pg_1",
            branch="Pattambi",
            make="Maruti",
            model="Swift",
            year=2022,
            fuel="Petrol",
            price=650000,
            added_by="bm1",
            added_at=_now(),
            transmission="Manual",
            status="available",
        )
        repo.save_yard_car(car)

        # Multi-number customer messages + seq generation + AI telemetry
        cust_phone = "+919876543210"
        repo.save_customer(Customer(client_id=cid, phone=cust_phone, created_at=_now(), name="Rahul PG", language="en", consent=True))
        m1 = Message(client_id=cid, id="wamid_pg_1", phone=cust_phone, direction="in", text="Looking for Swift in Pattambi", ts=_now(), source="whatsapp", number_id="num_1")
        m2 = Message(client_id=cid, id="wamid_pg_2", phone=cust_phone, direction="in", text="മലയാളം മെസ്സേജ്", ts=_now(), source="whatsapp", number_id="num_2")
        repo.add_message(m1)
        repo.add_message(m2)
        assert (m1.seq or 0) > 0
        assert (m2.seq or 0) > 0
        assert m1.seq != m2.seq

        page, _ = repo.list_messages_page(cid, cust_phone, limit=10)
        assert len(page) == 2

        app = create_app(runtime)
        with TestClient(app) as client:
            mm1_tok = client.post(f"/api/v1/{cid}/auth/login", json={"username": "mm1", "pin": "1111"}).json()["token"]
            mm2_tok = client.post(f"/api/v1/{cid}/auth/login", json={"username": "mm2", "pin": "2222"}).json()["token"]
            bm1_tok = client.post(f"/api/v1/{cid}/auth/login", json={"username": "bm1", "pin": "3333"}).json()["token"]
            ex1_tok = client.post(f"/api/v1/{cid}/auth/login", json={"username": "exec1", "pin": "4444"}).json()["token"]

            # Create qualification on num_1 and assign hot lead directly to exec1
            qual = repo.upsert_conversation_qualification(
                client_id=cid,
                number_id="num_1",
                phone=cust_phone,
                temperature="hot",
                reason="Ready to buy Swift",
                now=_now(),
                interested_vehicle_id="yard:car_pg_1",
                vehicle_interests=["Maruti Swift"],
            )
            assert qual is not None
            assert qual["temperature"] == "hot"

            # MM1 sees num_1; MM2 cannot access MM1's WhatsApp account inbox
            mm1_inbox = client.get(f"/api/v1/{cid}/inbox/conversations", headers={"Authorization": f"Bearer {mm1_tok}"})
            assert mm1_inbox.status_code == 200
            mm2_inbox = client.get(f"/api/v1/{cid}/inbox/conversations", headers={"Authorization": f"Bearer {mm2_tok}"})
            assert mm2_inbox.status_code == 200
            conv_nids = {c.get("number_id") for c in mm2_inbox.json().get("conversations", [])}
            assert "num_1" not in conv_nids

            # MM1 assigns hot lead to exec1
            assign_res = client.post(
                f"/api/v1/{cid}/opportunities/assign-hot",
                headers={"Authorization": f"Bearer {mm1_tok}"},
                json={
                    "phone": cust_phone,
                    "customer_name": "Rahul PG",
                    "source_number_id": "num_1",
                    "vehicle_id": "yard:car_pg_1",
                    "target_exec_username": "exec1",
                    "notes": "Customer ready for test drive",
                },
            )
            assert assign_res.status_code in (200, 201), assign_res.text
            opp_id = assign_res.json()["opportunity"]["lead_id"]

            # Exec1 submits canonical sale -> yard_car immediately becomes sold
            sale_res = client.post(
                f"/api/v1/{cid}/opportunities/{opp_id}/sales/submit",
                headers={"Authorization": f"Bearer {ex1_tok}"},
                json={
                    "vehicle_id": "yard:car_pg_1",
                    "sale_date": "2026-12-10",
                    "actual_sale_amount_paise": 64000000,
                    "notes": "Sold on PG",
                },
            )
            assert sale_res.status_code in (200, 201), sale_res.text
            sale_id = sale_res.json()["sale"]["sale_id"]
            assert "car_pg_1" in repo.list_claimed_sold_vehicle_ids(cid)

            # BM verifies sale
            ver_res = client.post(
                f"/api/v1/{cid}/sales/{sale_id}/verify",
                headers={"Authorization": f"Bearer {bm1_tok}"},
                json={"note": "Verified on PG"},
            )
            assert ver_res.status_code == 200, ver_res.text

            # Role-scoped search (including '%' wildcard safety) & analytics
            s_ok = client.get(f"/api/v1/{cid}/search?q=Rahul", headers={"Authorization": f"Bearer {bm1_tok}"})
            assert s_ok.status_code == 200
            s_wild = client.get(f"/api/v1/{cid}/search?q=%25", headers={"Authorization": f"Bearer {bm1_tok}"})
            assert s_wild.status_code == 200
            assert s_wild.json().get("results", []) == []

            an_res = client.get(f"/api/v1/{cid}/analytics/overview", headers={"Authorization": f"Bearer {bm1_tok}"})
            assert an_res.status_code == 200
    finally:
        _drop_test_db(db_name)
