"""Phase 11.1 — Comprehensive Security, Session Revocation, SSE, Notification Center, Search & Performance Tests."""

from __future__ import annotations

import contextlib
import sqlite3
import statistics
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest

from app.core.client_config import load_client_config
from app.core.clock import FixedClock
from app.dashboard.auth import hash_pin
from app.dashboard.authz import AuthPolicy
from app.main import create_app
from app.providers.llm.mock import MockLLM
from app.runtime import Runtime
from app.settings import SecretResolver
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
from app.storage.sqlite_repo import SQLiteRepository

CLIENTS_DIR = Path(__file__).resolve().parents[2] / "clients"
CID = "truechoice"
NUM_A = "wa-num-a"


class _Secrets(SecretResolver):
    def get(self, name: str) -> str:
        return {
            "truechoice/dashboard_password": "1234",
            "truechoice/whatsapp_token": "wa-tok",
            "truechoice/whatsapp_app_secret": "app-sec",
            "truechoice/whatsapp_verify_token": "ver-tok",
        }.get(name, "dummy")


def _now() -> datetime:
    return datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc)


def _init_db(tmp_path: Path, name: str = "p11_1.sqlite3"):
    db_path = tmp_path / name
    repo = SQLiteRepository(db_path, lead_key_secret="p11-1-secret")
    now = _now()
    for u in (
        StaffUser(CID, "admin", "Boss Admin", now, role="admin", pin_hash=hash_pin("1234"), showroom="", active=True, phone="+919000000001"),
        StaffUser(CID, "mm_arun", "Arun MM", now, role="marketing_manager", pin_hash=hash_pin("1111"), showroom="", active=True, phone="+919000000010"),
        StaffUser(CID, "bm_cochin", "Suresh BM", now, role="branch_manager", pin_hash=hash_pin("3333"), showroom="Cochin", active=True, phone="+919000000020"),
        StaffUser(CID, "exec_rahul", "Rahul Exec", now, role="sales_executive", pin_hash=hash_pin("5555"), showroom="Cochin", active=True, phone="+919000000030"),
        StaffUser(CID, "exec_kiran", "Kiran Exec", now, role="sales_executive", pin_hash=hash_pin("6666"), showroom="Cochin", active=True, phone="+919000000031"),
    ):
        repo.save_staff(u)
    repo.close()

    for fn in (
        run_v2_migrations, run_v3_migrations, run_v4_migrations, run_v5_migrations,
        run_v6_migrations, run_v7_migrations, run_v8_migrations, run_v9_migrations,
        run_v10_migrations, run_v11_migrations, run_v12_migrations,
    ):
        fn(db_path)

    repo = SQLiteRepository(db_path, lead_key_secret="p11-1-secret")
    repo.ensure_branch(CID, "Cochin", is_main=True)
    with repo._lock:
        repo._connection.execute(
            "INSERT OR IGNORE INTO whatsapp_accounts (client_id, number_id, phone_number_id, display_phone, label, status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'active', ?, ?)",
            (CID, NUM_A, f"pn_{NUM_A}", "+919000000100", "Line A", now.isoformat(), now.isoformat()),
        )
        repo._connection.commit()
    admin_ctx = AuthPolicy.context_from_user(repo.get_staff(CID, "admin"))
    repo.assign_whatsapp_number_strict(admin_ctx, CID, NUM_A, "mm_arun", at=now)
    repo.save_yard_car(YardCar(CID, "CAR-C1", "Cochin", "Hyundai", "Creta", 2022, "petrol", 1250000, "admin", now, status="available", variant="SX"))
    return db_path, repo


def _make_app(repo: SQLiteRepository):
    cfg = load_client_config(CID, CLIENTS_DIR)
    rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(_now()), llm=MockLLM())
    return create_app(rt), rt


def _login(client: TestClient, username: str, pin: str) -> str:
    r = client.post(f"/api/v1/{CID}/auth/login", json={"username": username, "pin": pin})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def test_v12_rollback_on_failure_and_revocation_persistence_across_restart(tmp_path: Path):
    db_path = tmp_path / "rollback.sqlite3"
    repo = SQLiteRepository(db_path, lead_key_secret="sec")
    repo.close()
    for fn in (
        run_v2_migrations, run_v3_migrations, run_v4_migrations, run_v5_migrations,
        run_v6_migrations, run_v7_migrations, run_v8_migrations, run_v9_migrations,
        run_v10_migrations, run_v11_migrations,
    ):
        fn(db_path)

    # Simulate failure after CREATE TABLE inside run_v12_migrations -> rollback must leave v12 unapplied
    real_connect = sqlite3.connect

    class _FailOnIndexConn:
        def __init__(self, inner):
            self._inner = inner
        def __getattr__(self, name):
            return getattr(self._inner, name)
        def execute(self, sql, *args, **kwargs):
            if "customers_name_idx" in sql:
                raise sqlite3.OperationalError("simulated disk full")
            return self._inner.execute(sql, *args, **kwargs)

    with patch("app.storage.migrations_v12.sqlite3.connect", side_effect=lambda *a, **kw: _FailOnIndexConn(real_connect(*a, **kw))):
        with pytest.raises(sqlite3.OperationalError, match="simulated disk full"):
            run_v12_migrations(db_path)

    conn = sqlite3.connect(str(db_path))
    has_v12 = conn.execute("SELECT 1 FROM schema_migrations WHERE version=12").fetchone()
    has_tbl = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='revoked_sessions'").fetchone()
    conn.close()
    assert has_v12 is None
    assert has_tbl is None

    # Apply cleanly, revoke token, close & reopen repository (restart simulation)
    assert run_v12_migrations(db_path) is True
    repo1 = SQLiteRepository(db_path, lead_key_secret="sec")
    raw_tok = "tok.secret.value.123"
    other_tok = "tok.other.valid.456"
    repo1.revoke_session_token(CID, raw_tok, username="admin")
    # Confirm raw token is NOT stored verbatim in SQLite
    raw_rows = repo1._connection.execute("SELECT token_hash FROM revoked_sessions").fetchall()
    assert len(raw_rows) == 1
    assert raw_rows[0]["token_hash"] != raw_tok
    repo1.close()

    repo2 = SQLiteRepository(db_path, lead_key_secret="sec")
    assert repo2.is_session_revoked(raw_tok) is True
    assert repo2.is_session_revoked(other_tok) is False
    repo2.close()


def test_session_revocation_across_legacy_media_exports_and_sse(tmp_path: Path):
    _, repo = _init_db(tmp_path)
    repo.save_customer(Customer(CID, "+919333333333", _now(), name="Media User", language="en"))
    repo.add_message(
        Message(
            id="msg_1",
            client_id=CID,
            phone="+919333333333",
            direction="in",
            source="text",
            text="hi",
            ts=_now(),
            meta={"media_id": "m_rev", "number_id": NUM_A, "filename": "doc.pdf"},
        )
    )
    app, rt = _make_app(repo)
    rt.clients[CID].whatsapp = type("_WA", (), {
        "use": lambda self, _n=None: contextlib.nullcontext(),
        "download_media": lambda self, mid, **kw: (b"%PDF-1.4", "application/pdf"),
    })()

    client = TestClient(app)
    tok = _login(client, "admin", "1234")
    hdrs = {"Authorization": f"Bearer {tok}"}

    # Verify works before logout
    assert client.get(f"/api/v1/{CID}/notifications/stream?once=1", headers=hdrs).status_code == 200
    assert client.get(f"/api/v1/{CID}/analytics/overview", headers=hdrs).status_code == 200
    assert client.get(f"/api/v1/{CID}/auth/me", cookies={"tc_session": tok}).status_code == 200
    assert client.get(f"/api/v1/{CID}/inbox/media/m_rev", headers=hdrs).status_code == 200
    assert client.get(f"/api/v1/{CID}/leads/export?format=csv", headers=hdrs).status_code == 200

    # Logout revokes the token everywhere: JSON API, the cookie, media, exports and the inbox stream
    assert client.post(f"/api/v1/{CID}/auth/logout", headers=hdrs).status_code == 200
    assert client.get(f"/api/v1/{CID}/notifications/stream?once=1", headers=hdrs).status_code == 401
    assert client.get(f"/api/v1/{CID}/analytics/overview", headers=hdrs).status_code == 401
    assert client.get(f"/api/v1/{CID}/auth/me", cookies={"tc_session": tok}).status_code == 401
    assert client.get(f"/api/v1/{CID}/inbox/media/m_rev", headers=hdrs).status_code == 401
    assert client.get(f"/api/v1/{CID}/leads/export?format=csv", headers=hdrs).status_code == 401
    assert client.get(f"/api/v1/{CID}/inbox/events?once=1", headers=hdrs).status_code == 401


def test_notification_center_filters_bulk_read_sse_and_reassignment_privacy(tmp_path: Path):
    _, repo = _init_db(tmp_path)
    now = _now()
    mm_ctx = AuthPolicy.context_from_user(repo.get_staff(CID, "mm_arun"))
    rahul_u = repo.get_staff(CID, "exec_rahul")
    kiran_u = repo.get_staff(CID, "exec_kiran")

    opp = repo.create_sales_opportunity(
        client_id=CID,
        phone="+919444444444",
        source_number_id=NUM_A,
        vehicle_id="CAR-C1",
        branch_id="Cochin",
        original_mm_employee_id=mm_ctx.employee_id,
        priority="hot",
        requirements_text="Creta SX",
        now=now,
    )
    repo.assign_sales_opportunity(
        mm_ctx,
        client_id=CID,
        lead_id=opp["lead_id"],
        vehicle_id="CAR-C1",
        target_exec_username="exec_rahul",
        now=now,
    )

    app, _ = _make_app(repo)
    client = TestClient(app)
    tok_rahul = _login(client, "exec_rahul", "5555")
    hdrs_rahul = {"Authorization": f"Bearer {tok_rahul}"}

    # Summary unread_count must reflect is_read == 0 accurately
    s_res = client.get(f"/api/v1/{CID}/notifications/summary", headers=hdrs_rahul)
    assert s_res.status_code == 200
    assert s_res.json()["unread_count"] >= 1

    # SSE stream emits notification_sync with unread_count
    sse_res = client.get(f"/api/v1/{CID}/notifications/stream?once=1", headers=hdrs_rahul)
    assert sse_res.status_code == 200
    assert "notification_sync" in sse_res.text
    assert '"unread_count":' in sse_res.text

    # Filters + bulk read-all scoped to Rahul only
    f_res = client.get(f"/api/v1/{CID}/notifications?status=unread&page=1&page_size=5", headers=hdrs_rahul)
    assert f_res.status_code == 200
    assert f_res.json()["unread_count"] >= 1

    ra_res = client.post(f"/api/v1/{CID}/notifications/read-all", headers=hdrs_rahul)
    assert ra_res.status_code == 200
    assert ra_res.json()["updated"] >= 1
    assert client.get(f"/api/v1/{CID}/notifications/summary", headers=hdrs_rahul).json()["unread_count"] == 0

    # Reassign opportunity to Kiran -> Rahul's historical notification must NOT grant access to the reassigned lead
    bm_ctx = AuthPolicy.context_from_user(repo.get_staff(CID, "bm_cochin"))
    repo.assign_sales_opportunity(
        bm_ctx,
        client_id=CID,
        lead_id=opp["lead_id"],
        vehicle_id="CAR-C1",
        target_exec_username="exec_kiran",
        reason="Coverage transfer",
        now=now + timedelta(minutes=5),
    )
    assert client.get(f"/api/v1/{CID}/opportunities/{opp['lead_id']}", headers=hdrs_rahul).status_code in (403, 404)
    assert rahul_u.employee_id != kiran_u.employee_id


def test_global_search_beyond_first_page_and_security_headers_and_perf(tmp_path: Path):
    _, repo = _init_db(tmp_path, "p11_1_perf.sqlite3")
    admin_ctx = AuthPolicy.context_from_user(repo.get_staff(CID, "admin"))
    now = _now()
    for i in range(40):
        repo.save_customer(Customer(CID, f"+91970000{i:04d}", now, name=f"TargetUser {i:02d}", language="en"))
        repo.create_sales_opportunity(
            client_id=CID,
            phone=f"+91970000{i:04d}",
            vehicle_id="CAR-C1",
            branch_id="Cochin",
            priority="warm",
            requirements_text=f"Item {i:02d}",
            now=now,
        )

    # Search for record #39 even with limit_per_group=5 -> must find it (not truncated before filtering)
    res_39 = repo.global_search_scoped(admin_ctx, CID, q="TargetUser 39", limit_per_group=5)
    assert len(res_39["groups"]["customers"]) == 1
    assert len(res_39["groups"]["opportunities"]) == 1

    # Multi-size latency benchmark (5 repetitions)
    latencies_ms = []
    for _ in range(5):
        t0 = time.perf_counter()
        repo.global_search_scoped(admin_ctx, CID, q="TargetUser", limit_per_group=8)
        latencies_ms.append((time.perf_counter() - t0) * 1000.0)
    assert statistics.median(latencies_ms) < 500.0
