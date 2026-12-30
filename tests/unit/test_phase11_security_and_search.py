"""Phase 11 — Security Hardening, Session Revocation, Global Search, Media & STT Telemetry."""

from __future__ import annotations

import contextlib
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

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
from app.whatsapp.parse import InboundMessage

CLIENTS_DIR = Path(__file__).resolve().parents[2] / "clients"
CID = "truechoice"
NUM_A = "wa-num-a"
NUM_B = "wa-num-b"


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


def _init_v12_db(tmp_path: Path, name: str = "p11.sqlite3"):
    db_path = tmp_path / name
    repo = SQLiteRepository(db_path, lead_key_secret="p11-secret")
    now = _now()
    for u in (
        StaffUser(CID, "admin", "Boss Admin", now, role="admin", pin_hash=hash_pin("1234"), showroom="", active=True, phone="+919000000001"),
        StaffUser(CID, "mm_arun", "Arun MM", now, role="marketing_manager", pin_hash=hash_pin("1111"), showroom="", active=True, phone="+919000000010"),
        StaffUser(CID, "mm_maya", "Maya MM", now, role="marketing_manager", pin_hash=hash_pin("1112"), showroom="", active=True, phone="+919000000011"),
        StaffUser(CID, "bm_cochin", "Suresh BM", now, role="branch_manager", pin_hash=hash_pin("3333"), showroom="Cochin", active=True, phone="+919000000020"),
        StaffUser(CID, "bm_pattambi", "Deepa BM", now, role="branch_manager", pin_hash=hash_pin("4444"), showroom="Pattambi", active=True, phone="+919000000021"),
        StaffUser(CID, "exec_rahul", "Rahul Exec", now, role="sales_executive", pin_hash=hash_pin("5555"), showroom="Cochin", active=True, phone="+919000000030"),
        StaffUser(CID, "exec_kiran", "Kiran Exec", now, role="sales_executive", pin_hash=hash_pin("6666"), showroom="Cochin", active=True, phone="+919000000031"),
        StaffUser(CID, "exec_pattambi", "Meera Exec", now, role="sales_executive", pin_hash=hash_pin("7777"), showroom="Pattambi", active=True, phone="+919000000032"),
    ):
        repo.save_staff(u)
    repo.close()

    for fn in (
        run_v2_migrations, run_v3_migrations, run_v4_migrations, run_v5_migrations,
        run_v6_migrations, run_v7_migrations, run_v8_migrations, run_v9_migrations,
        run_v10_migrations, run_v11_migrations, run_v12_migrations,
    ):
        fn(db_path)

    repo = SQLiteRepository(db_path, lead_key_secret="p11-secret")
    repo.ensure_branch(CID, "Cochin", is_main=True)
    repo.ensure_branch(CID, "Pattambi", is_main=False)
    with repo._lock:
        for nid, lbl in ((NUM_A, "Line A"), (NUM_B, "Line B")):
            repo._connection.execute(
                "INSERT OR IGNORE INTO whatsapp_accounts (client_id, number_id, phone_number_id, display_phone, label, status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'active', ?, ?)",
                (CID, nid, f"pn_{nid}", "+919000000100", lbl, now.isoformat(), now.isoformat()),
            )
        repo._connection.commit()
    admin_ctx = AuthPolicy.context_from_user(repo.get_staff(CID, "admin"))
    repo.assign_whatsapp_number_strict(admin_ctx, CID, NUM_A, "mm_arun", at=now)
    repo.assign_whatsapp_number_strict(admin_ctx, CID, NUM_B, "mm_maya", at=now)

    repo.save_yard_car(YardCar(CID, "CAR-C1", "Cochin", "Hyundai", "Creta", 2022, "petrol", 1250000, "admin", now, status="available", variant="SX"))
    repo.save_yard_car(YardCar(CID, "CAR-P1", "Pattambi", "Maruti", "Swift", 2021, "petrol", 650000, "admin", now, status="available", variant="ZXI"))
    repo.save_yard_car(YardCar(CID, "CAR-SOLD", "Cochin", "Honda", "City", 2020, "petrol", 850000, "admin", now, status="sold", variant="VX"))
    return db_path, repo


def _make_app(tmp_path: Path, repo: SQLiteRepository):
    cfg = load_client_config(CID, CLIENTS_DIR)
    rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(_now()), llm=MockLLM())
    app = create_app(rt)
    return app, rt


def _login(client: TestClient, username: str, pin: str) -> str:
    res = client.post(f"/api/v1/{CID}/auth/login", json={"username": username, "pin": pin})
    assert res.status_code == 200, res.text
    return res.json()["token"]


def test_v12_migration_requires_v11_and_is_idempotent(tmp_path: Path):
    db_path = tmp_path / "m12.sqlite3"
    repo = SQLiteRepository(db_path, lead_key_secret="sec")
    repo.close()
    with pytest.raises(RuntimeError, match="v11"):
        run_v12_migrations(db_path)

    for fn in (
        run_v2_migrations, run_v3_migrations, run_v4_migrations, run_v5_migrations,
        run_v6_migrations, run_v7_migrations, run_v8_migrations, run_v9_migrations,
        run_v10_migrations, run_v11_migrations,
    ):
        fn(db_path)

    assert run_v12_migrations(db_path) is True
    assert run_v12_migrations(db_path) is False

    conn = sqlite3.connect(str(db_path))
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    indexes = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()}
    conn.close()
    assert "revoked_sessions" in tables
    assert "revoked_sessions_exp_idx" in indexes
    assert "customers_name_idx" in indexes


def test_logout_revokes_bearer_token_and_security_headers_present(tmp_path: Path):
    _, repo = _init_v12_db(tmp_path)
    app, _ = _make_app(tmp_path, repo)
    client = TestClient(app)

    tok = _login(client, "mm_arun", "1111")
    hdrs = {"Authorization": f"Bearer {tok}"}

    me_res = client.get(f"/api/v1/{CID}/auth/me", headers=hdrs)
    assert me_res.status_code == 200
    assert me_res.headers.get("x-content-type-options") == "nosniff"
    assert me_res.headers.get("x-frame-options") == "DENY"
    assert me_res.headers.get("referrer-policy") == "strict-origin-when-cross-origin"
    assert me_res.headers.get("cache-control") == "no-store"

    out_res = client.post(f"/api/v1/{CID}/auth/logout", headers=hdrs)
    assert out_res.status_code == 200

    # Replaying revoked token must be rejected across endpoints
    assert client.get(f"/api/v1/{CID}/auth/me", headers=hdrs).status_code == 401
    assert client.get(f"/api/v1/{CID}/search?q=Creta", headers=hdrs).status_code == 401
    assert client.get(f"/api/v1/{CID}/notifications/summary", headers=hdrs).status_code == 401


def test_role_branch_change_invalidates_existing_token(tmp_path: Path):
    _, repo = _init_v12_db(tmp_path)
    app, _ = _make_app(tmp_path, repo)
    client = TestClient(app)

    tok = _login(client, "exec_rahul", "5555")
    hdrs = {"Authorization": f"Bearer {tok}"}
    assert client.get(f"/api/v1/{CID}/auth/me", headers=hdrs).status_code == 200

    repo.bump_auth_version(CID, "exec_rahul")
    assert client.get(f"/api/v1/{CID}/auth/me", headers=hdrs).status_code == 401


def test_global_search_role_scoping_and_wildcard_sqli_safety(tmp_path: Path):
    _, repo = _init_v12_db(tmp_path)
    now = _now()

    # Seed two customers, two WA conversations (NUM_A and NUM_B), two opportunities
    repo.save_customer(Customer(CID, "+919111111111", now, name="Alpha Buyer", language="en"))
    repo.save_customer(Customer(CID, "+919222222222", now, name="Beta Buyer", language="en"))
    conv_a = repo.get_or_create_conversation(CID, NUM_A, "+919111111111", now)
    conv_b = repo.get_or_create_conversation(CID, NUM_B, "+919222222222", now)
    repo.upsert_conversation_qualification(
        client_id=CID,
        number_id=NUM_A,
        phone="+919111111111",
        temperature="hot",
        reason="Alpha Creta buyer",
        now=now,
    )
    repo.upsert_conversation_qualification(
        client_id=CID,
        number_id=NUM_B,
        phone="+919222222222",
        temperature="hot",
        reason="Beta Swift buyer",
        now=now,
    )

    admin_ctx = AuthPolicy.context_from_user(repo.get_staff(CID, "admin"))
    mm_arun_ctx = AuthPolicy.context_from_user(repo.get_staff(CID, "mm_arun"))
    opp_a = repo.create_sales_opportunity(
        client_id=CID,
        phone="+919111111111",
        conversation_id=conv_a["conversation_id"],
        source_number_id=NUM_A,
        vehicle_id="CAR-C1",
        branch_id="Cochin",
        original_mm_employee_id=mm_arun_ctx.employee_id,
        priority="hot",
        requirements_text="Creta SX",
        now=now,
    )
    repo.assign_sales_opportunity(
        mm_arun_ctx,
        client_id=CID,
        lead_id=opp_a["lead_id"],
        vehicle_id="CAR-C1",
        target_exec_username="exec_rahul",
        now=now,
    )
    opp_b = repo.create_sales_opportunity(
        client_id=CID,
        phone="+919222222222",
        conversation_id=conv_b["conversation_id"],
        source_number_id=NUM_B,
        vehicle_id="CAR-P1",
        branch_id="Pattambi",
        original_mm_employee_id=admin_ctx.employee_id,
        priority="warm",
        requirements_text="Swift ZXI",
        now=now,
    )
    repo.assign_sales_opportunity(
        admin_ctx,
        client_id=CID,
        lead_id=opp_b["lead_id"],
        vehicle_id="CAR-P1",
        target_exec_username="exec_pattambi",
        now=now,
    )

    app, _ = _make_app(tmp_path, repo)
    client = TestClient(app)

    # Admin sees all matching vehicles (including sold) and both opportunities
    tok_admin = _login(client, "admin", "1234")
    r_adm = client.get(f"/api/v1/{CID}/search?q=Buyer", headers={"Authorization": f"Bearer {tok_admin}"})
    assert r_adm.status_code == 200
    assert len(r_adm.json()["groups"]["customers"]) == 2
    assert len(r_adm.json()["groups"]["opportunities"]) == 2

    # MM Arun sees NUM_A conversation/qualification, NOT NUM_B, and only available cars
    tok_mm = _login(client, "mm_arun", "1111")
    r_mm = client.get(f"/api/v1/{CID}/search?q=919222222222", headers={"Authorization": f"Bearer {tok_mm}"})
    assert r_mm.status_code == 200
    assert r_mm.json()["groups"]["conversations"] == []
    assert r_mm.json()["groups"]["qualifications"] == []
    r_mm_car = client.get(f"/api/v1/{CID}/search?q=City", headers={"Authorization": f"Bearer {tok_mm}"})
    assert r_mm_car.json()["groups"]["vehicles"] == []

    # BM Cochin sees Cochin lead/car, NOT Pattambi, and NEVER conversations or qualifications
    tok_bm = _login(client, "bm_cochin", "3333")
    r_bm = client.get(f"/api/v1/{CID}/search?q=919222222222", headers={"Authorization": f"Bearer {tok_bm}"})
    assert r_bm.status_code == 200
    assert r_bm.json()["groups"]["opportunities"] == []
    assert r_bm.json()["groups"]["conversations"] == []
    assert r_bm.json()["groups"]["qualifications"] == []
    r_bm_c = client.get(f"/api/v1/{CID}/search?q=Creta", headers={"Authorization": f"Bearer {tok_bm}"})
    assert len(r_bm_c.json()["groups"]["opportunities"]) == 1
    assert len(r_bm_c.json()["groups"]["vehicles"]) == 1

    # Exec Kiran (Cochin) cannot see Exec Rahul's opportunity or Pattambi cars
    tok_kiran = _login(client, "exec_kiran", "6666")
    r_ex = client.get(f"/api/v1/{CID}/search?q=Creta", headers={"Authorization": f"Bearer {tok_kiran}"})
    assert r_ex.status_code == 200
    assert r_ex.json()["groups"]["opportunities"] == []
    assert r_ex.json()["groups"]["conversations"] == []

    # Wildcard and SQLi inputs must not dump all records
    for bad_q in ("%", "' OR 1=1 --"):
        r_bad = client.get(
            f"/api/v1/{CID}/search",
            params={"q": bad_q},
            headers={"Authorization": f"Bearer {tok_admin}"},
        )
        assert r_bad.status_code == 200
        assert r_bad.json()["total"] == 0

    r_underscore = client.get(
        f"/api/v1/{CID}/search",
        params={"q": "_"},
        headers={"Authorization": f"Bearer {tok_admin}"},
    )
    assert r_underscore.status_code == 200
    assert r_underscore.json()["groups"]["customers"] == []
    assert r_underscore.json()["groups"]["vehicles"] == []

    # Cross-tenant isolation
    with pytest.raises(PermissionError):
        repo.global_search_scoped(admin_ctx, "other_client", q="Creta")


def test_media_path_traversal_and_stt_telemetry(tmp_path: Path):
    _, repo = _init_v12_db(tmp_path)
    app, rt = _make_app(tmp_path, repo)
    client = TestClient(app)
    tok = _login(client, "admin", "1234")

    # Path traversal blocked with 400
    r_trav = client.get(f"/api/v1/{CID}/inbox/media/..%5Csecret", headers={"Authorization": f"Bearer {tok}"})
    assert r_trav.status_code == 400

    # Active-content media served as attachment + nosniff
    repo.save_customer(Customer(CID, "+919333333333", _now(), name="Media Tester", language="en"))
    repo.add_message(
        Message(
            id="msg_svg_1",
            client_id=CID,
            phone="+919333333333",
            direction="in",
            source="text",
            text="",
            ts=_now(),
            meta={"media_id": "m123", "number_id": NUM_A, "filename": "evil.svg"},
        )
    )

    class _StubWA:
        def use(self, _nid=None):
            return contextlib.nullcontext()
        def download_media(self, media_id: str, **kwargs):
            return b"<svg onload=alert(1)></svg>", "image/svg+xml"

    rt.clients[CID].whatsapp = _StubWA()
    r_svg = client.get(f"/api/v1/{CID}/inbox/media/m123", headers={"Authorization": f"Bearer {tok}"})
    assert r_svg.status_code == 200
    assert r_svg.headers.get("x-content-type-options") == "nosniff"
    assert "attachment" in (r_svg.headers.get("content-disposition") or "")

    # STT telemetry recorded in ai_usage_events on inbound audio
    from app.conversation.voice_in import VoiceResult

    class _StubVoice:
        def process(self, media_id: str):
            return VoiceResult(text="Need a Creta", language="en", duration_s=4.5)

    rt.clients[CID].router.voice = _StubVoice()
    rt.clients[CID].router.whatsapp = type("_WA", (), {
        "use": lambda self, _n=None: contextlib.nullcontext(),
        "mark_read": lambda *a, **k: None,
        "send_text": lambda *a, **k: "wamid.out.1",
        "send_audio": lambda *a, **k: "wamid.out.a1",
    })()
    rt.clients[CID].router.handle(
        InboundMessage(
            "wamid.in.stt1",
            "+919333333333",
            "audio",
            _now(),
            "",
            media_id="med_audio_1",
            number_id=NUM_A,
        )
    )
    with repo._lock:
        events = [
            dict(r)
            for r in repo._connection.execute(
                "SELECT * FROM ai_usage_events WHERE client_id=? AND request_type='stt'",
                (CID,),
            ).fetchall()
        ]
    assert len(events) >= 1
    assert events[0]["request_type"] == "stt"


def test_global_search_performance_synthetic_250(tmp_path: Path):
    _, repo = _init_v12_db(tmp_path, "perf.sqlite3")
    admin_ctx = AuthPolicy.context_from_user(repo.get_staff(CID, "admin"))
    for i in range(250):
        repo.save_customer(Customer(CID, f"+91980000{i:04d}", _now(), name=f"Perf Customer {i}", language="en"))
        repo.create_sales_opportunity(
            client_id=CID,
            phone=f"+91980000{i:04d}",
            vehicle_id="CAR-C1",
            branch_id="Cochin",
            priority="warm",
            requirements_text=f"Budget 12L item {i}",
            now=_now(),
        )

    t0 = time.perf_counter()
    res = repo.global_search_scoped(admin_ctx, CID, q="Perf Customer 24", limit_per_group=8)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert res["total"] >= 1
    assert elapsed_ms < 500.0, f"Search took {elapsed_ms:.1f}ms"
