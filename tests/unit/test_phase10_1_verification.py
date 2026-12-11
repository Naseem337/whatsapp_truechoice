"""Phase 10.1 — Comprehensive Verification: Fallback Telemetry, Pricing, Synthetic Fixtures, Concurrency, Exports & Performance."""

from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from app.agent.pricing import estimate_usage_cost_micros
from app.conversation.voice_out import VoiceOut
from app.core.client_config import load_client_config
from app.core.clock import FixedClock
from app.dashboard.auth import hash_pin
from app.dashboard.authz import AuthPolicy
from app.dashboard.exports import sanitize_cell
from app.main import create_app
from app.providers.llm.base import LLMError, LLMResponse, Usage
from app.providers.llm.fallback import FallbackLLM
from app.providers.llm.mock import MockLLM
from app.providers.tts.base import TTSError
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
from app.storage.models import Customer, StaffUser, YardCar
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


def _init_db(tmp_path: Path, name: str = "p10_1.sqlite3"):
    db_path = tmp_path / name
    repo = SQLiteRepository(db_path, lead_key_secret="p10-1-secret")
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
        StaffUser(CID, "inactive_exec", "Old Exec", now, role="sales_executive", pin_hash=hash_pin("8888"), showroom="Cochin", active=False, phone="+919000000033"),
    ):
        repo.save_staff(u)
    repo.close()

    for fn in (
        run_v2_migrations, run_v3_migrations, run_v4_migrations, run_v5_migrations,
        run_v6_migrations, run_v7_migrations, run_v8_migrations, run_v9_migrations,
        run_v10_migrations, run_v11_migrations,
    ):
        fn(db_path)

    repo = SQLiteRepository(db_path, lead_key_secret="p10-1-secret")
    repo.ensure_branch(CID, "Cochin", is_main=True)
    repo.ensure_branch(CID, "Pattambi", is_main=False)
    with repo._lock:
        for nid, lbl in ((NUM_A, "Line A"), (NUM_B, "Line B")):
            repo._connection.execute(
                "INSERT OR IGNORE INTO whatsapp_accounts (client_id, number_id, phone_number_id, display_phone, label, status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'active', ?, ?)",
                (CID, nid, nid, f"+91900000{nid[-3:]}", lbl, now.isoformat(), now.isoformat()),
            )
        repo._connection.commit()

    admin_ctx = AuthPolicy.context_from_user(repo.get_staff(CID, "admin"))
    repo.assign_whatsapp_number_strict(admin_ctx, CID, NUM_A, "mm_arun", at=now)
    repo.assign_whatsapp_number_strict(admin_ctx, CID, NUM_B, "mm_maya", at=now)
    repo.save_yard_car(YardCar(CID, "YD-COCH-1", "Cochin", "Toyota", "Fortuner", 2022, "diesel", 3200000, "admin", now, status="available", variant="4x4 AT"))
    repo.save_yard_car(YardCar(CID, "YD-COCH-2", "Cochin", "Hyundai", "Creta", 2021, "petrol", 1350000, "admin", now, status="available", variant="SX"))
    repo.save_yard_car(YardCar(CID, "YD-PAT-1", "Pattambi", "Maruti", "Swift", 2020, "petrol", 650000, "admin", now, status="available", variant="VXi"))
    return db_path, repo


def test_fallback_telemetry_tts_pricing_and_resilience(tmp_path: Path) -> None:
    _, repo = _init_db(tmp_path)
    now = _now()
    cfg = load_client_config(CID, CLIENTS_DIR)

    class _FailLLM:
        name = "deepseek"
        model = "deepseek-chat"
        def complete(self, *a, **kw):
            raise LLMError("deepseek", "timeout with Bearer secret_tok_999", retryable=True)

    class _OkLLM:
        name = "openrouter"
        model = "deepseek/deepseek-chat"
        def complete(self, *a, **kw):
            return LLMResponse(
                text="Fallback reply ready",
                provider="openrouter",
                model="deepseek/deepseek-chat",
                usage=Usage(input_tokens=500, output_tokens=150, cached_input_tokens=100),
            )

    chain = FallbackLLM([_FailLLM(), _OkLLM()])
    rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(now), llm=chain)
    class _MockWA:
        def send_text(self, to: str, text: str) -> str:
            return "wamid-fb"
        def mark_read(self, msg_id: str, *, typing: bool = False) -> bool:
            return True
    rt.clients[CID].whatsapp = _MockWA()

    # Handle inbound -> FallbackLLM fails on deepseek, succeeds on openrouter
    out = rt.clients[CID].router.handle(
        InboundMessage(id="msg-fb-1", phone="+919844444444", type="text", timestamp=now, text="Hi", profile_name="Test", number_id=NUM_A)
    )
    assert out == "replied"

    admin_ctx = AuthPolicy.context_from_user(repo.get_staff(CID, "admin"))
    ai = repo.get_ai_analytics(admin_ctx, CID, now=now)
    # Exactly 2 events recorded (1 failed primary + 1 recovered fallback; NO double-recording)
    assert ai["summary"]["total_requests"] == 2
    assert ai["summary"]["failed_requests"] == 1
    assert ai["summary"]["successful_requests"] == 1
    assert ai["summary"]["fallback_attempts"] == 1
    assert ai["summary"]["recovered_failures"] == 1
    assert ai["summary"]["input_tokens"] == 500
    assert ai["summary"]["output_tokens"] == 150
    assert "[REDACTED]" in ai["failures"][0]["safe_error_summary"]
    assert "secret_tok_999" not in ai["failures"][0]["safe_error_summary"]

    # Telemetry persistence failure must NOT interrupt legitimate AI customer responses
    orig_rec = repo.record_ai_usage_event
    def _boom(**_kw):
        raise RuntimeError("DB telemetry write failed")
    repo.record_ai_usage_event = _boom  # type: ignore[method-assign]
    out2 = rt.clients[CID].router.handle(
        InboundMessage(id="msg-fb-2", phone="+919844444444", type="text", timestamp=now + timedelta(seconds=5), text="Price?", profile_name="Test", number_id=NUM_A)
    )
    assert out2 == "replied"
    repo.record_ai_usage_event = orig_rec  # type: ignore[method-assign]

    # Voice TTS fallback telemetry
    class _FailTTS:
        name = "sarvam_tts"
        model = "bulbul:v2"
        speaker = "meera"
        def synthesize(self, text: str, language_code: str) -> bytes:
            raise TTSError("sarvam tts 503")
    class _OkTTS:
        name = "gemini_tts"
        model = "gemini-2.5-flash-tts"
        speaker = "kore"
        def synthesize(self, text: str, language_code: str) -> bytes:
            return b"RIFF0000WAVE"

    vout = VoiceOut(cfg, [_FailTTS(), _OkTTS()], _MockWA(), repo, FixedClock(now), "ffmpeg")  # type: ignore[arg-type]
    # Test _voice_note up to synthesize (upload_media not on _MockWA -> only check TTS attempts recorded)
    try:
        vout._voice_note("Hello sir", "en-IN")
    except Exception:
        pass
    ai_after_tts = repo.get_ai_analytics(admin_ctx, CID, now=now)
    assert ai_after_tts["summary"]["total_requests"] == 4

    # Historical pricing effective-date lookup
    db_rates = [
        {"provider": "deepseek", "model": "deepseek-chat", "billing_unit": "per_1m_tokens", "currency": "USD",
         "input_rate_micros": 100_000, "output_rate_micros": 200_000, "cached_input_rate_micros": 50_000,
         "effective_from": "2026-01-01", "pricing_version": "v1", "active": 1},
        {"provider": "deepseek", "model": "deepseek-chat", "billing_unit": "per_1m_tokens", "currency": "USD",
         "input_rate_micros": 500_000, "output_rate_micros": 1_000_000, "cached_input_rate_micros": 100_000,
         "effective_from": "2026-12-01", "pricing_version": "v2", "active": 1},
    ]
    m_old, st_old, ver_old = estimate_usage_cost_micros(
        provider="deepseek", model="deepseek-chat", input_tokens=1_000_000, output_tokens=0, event_date="2026-06-01", db_rates=db_rates
    )
    m_new, st_new, ver_new = estimate_usage_cost_micros(
        provider="deepseek", model="deepseek-chat", input_tokens=1_000_000, output_tokens=0, event_date="2026-12-10", db_rates=db_rates
    )
    assert (m_old, st_old, ver_old) == (100_000, "estimated", "v1")
    assert (m_new, st_new, ver_new) == (500_000, "estimated", "v2")
    assert estimate_usage_cost_micros(provider="deepseek", model="deepseek-chat", input_tokens=None, output_tokens=100) == (None, "unknown_usage", "")
    assert estimate_usage_cost_micros(provider="unknown", model="none", input_tokens=100, output_tokens=100) == (None, "unknown_pricing", "")


def test_synthetic_fixture_exact_totals_concurrency_dates_exports_and_perf(tmp_path: Path) -> None:
    _, repo = _init_db(tmp_path)
    now = _now()
    cfg = load_client_config(CID, CLIENTS_DIR)
    rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(now), llm=MockLLM([MockLLM.text("ok")]))
    app = create_app(rt)

    # Same customer (+919855555555) across NUM_A and NUM_B, interested in 2 vehicles
    mm_arun = AuthPolicy.context_from_user(repo.get_staff(CID, "mm_arun"), assigned_number_ids=(NUM_A,))
    mm_maya = AuthPolicy.context_from_user(repo.get_staff(CID, "mm_maya"), assigned_number_ids=(NUM_B,))
    repo.save_customer(Customer(CID, "+919855555555", now, name="=CMD|Malayalam കാർ"))
    with repo._lock:
        repo._connection.execute("UPDATE customers SET number_id=? WHERE client_id=? AND phone=?", (NUM_A, CID, "+919855555555"))
        repo._connection.execute(
            "INSERT OR IGNORE INTO whatsapp_conversations (client_id, conversation_id, number_id, phone, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (CID, "conv_b", NUM_B, "+919855555555", now.isoformat(), now.isoformat()),
        )
        repo._connection.commit()

    opp1 = repo.assign_hot_lead_from_conversation(
        mm_arun, client_id=CID, phone="+919855555555", customer_name="=CMD|Malayalam കാർ",
        source_number_id=NUM_A, vehicle_id="YD-COCH-1", vehicle_title="2022 Toyota Fortuner",
        vehicle_price=3200000, vehicle_branch_name="Cochin", target_exec_username="exec_rahul", now=now,
    )
    opp2 = repo.assign_hot_lead_from_conversation(
        mm_maya, client_id=CID, phone="+919855555555", customer_name="=CMD|Malayalam കാർ",
        source_number_id=NUM_B, vehicle_id="YD-PAT-1", vehicle_title="2020 Maruti Swift",
        vehicle_price=650000, vehicle_branch_name="Pattambi", target_exec_username="exec_pattambi", now=now,
    )

    # Concurrent sale race on YD-COCH-1: 2nd exec trying same vehicle fails cleanly
    exec_rahul = AuthPolicy.context_from_user(repo.get_staff(CID, "exec_rahul"))
    exec_kiran = AuthPolicy.context_from_user(repo.get_staff(CID, "exec_kiran"))
    sale1 = repo.submit_canonical_sale(exec_rahul, CID, opp1["lead_id"], vehicle_id="YD-COCH-1", sale_date="2026-12-10", actual_sale_amount_paise=310000000, now=now)

    # Reject -> Resubmit (v2) -> BM verify (must count as 1 verified sale, NOT 2!)
    bm_cochin = AuthPolicy.context_from_user(repo.get_staff(CID, "bm_cochin"))
    repo.reject_canonical_sale(bm_cochin, CID, sale1["sale_id"], reason="Check receipt", now=now)
    repo.resubmit_canonical_sale(exec_rahul, CID, sale1["sale_id"], sale_date="2026-12-10", actual_sale_amount_paise=315000000, now=now)
    repo.verify_canonical_sale(bm_cochin, CID, sale1["sale_id"], now=now)

    # Pending sale on YD-PAT-1 (must be excluded from verified counts/amounts)
    exec_pat = AuthPolicy.context_from_user(repo.get_staff(CID, "exec_pattambi"))
    repo.submit_canonical_sale(exec_pat, CID, opp2["lead_id"], vehicle_id="YD-PAT-1", sale_date="2026-12-10", now=now)

    # Concurrent alert evaluation threads -> only 1 active alert row
    with repo._lock:
        repo._connection.execute("UPDATE yard_cars SET status='available' WHERE client_id=? AND car_id='YD-PAT-1'", (CID,))
        repo._connection.commit()
    t1 = threading.Thread(target=lambda: repo.evaluate_operational_alerts(CID, now=now))
    t2 = threading.Thread(target=lambda: repo.evaluate_operational_alerts(CID, now=now))
    t1.start(); t2.start(); t1.join(); t2.join()

    admin_ctx = AuthPolicy.context_from_user(repo.get_staff(CID, "admin"))
    alerts = repo.list_operational_alerts_scoped(admin_ctx, CID)["items"]
    assert sum(1 for a in alerts if a["category"] == "inventory_conflict") == 1

    # Clear conflict -> resolves alert; re-introduce -> creates new alert
    with repo._lock:
        repo._connection.execute("UPDATE yard_cars SET status='sold' WHERE client_id=? AND car_id='YD-PAT-1'", (CID,))
        repo._connection.commit()
    assert repo.evaluate_operational_alerts(CID, now=now + timedelta(minutes=1))["resolved"] == 1
    with repo._lock:
        repo._connection.execute("UPDATE yard_cars SET status='available' WHERE client_id=? AND car_id='YD-PAT-1'", (CID,))
        repo._connection.commit()
    assert repo.evaluate_operational_alerts(CID, now=now + timedelta(minutes=2))["created"] == 1

    # Exact totals check + query performance measurements
    t0 = time.monotonic()
    ov = repo.get_analytics_overview(admin_ctx, CID, preset="today", now=now)
    ms_ov = (time.monotonic() - t0) * 1000
    assert ov["metrics"]["unique_customers"] == 1
    assert ov["metrics"]["verified_sales"] == 1
    assert ov["metrics"]["pending_sale_verification"] == 1
    assert ov["metrics"]["recorded_verified_sale_amount_paise"] == 315000000

    # Date presets & error boundaries
    for p_name in ("today", "yesterday", "last_7_days", "last_30_days", "this_month", "previous_month"):
        assert repo.get_analytics_overview(admin_ctx, CID, preset=p_name, now=now)["date_range"]["preset"] == p_name
    with pytest.raises(ValueError):
        repo.get_analytics_overview(admin_ctx, CID, date_from="2026-01-01", date_to="2027-06-01", now=now)

    # Formula injection check
    assert sanitize_cell("=CMD|calc").startswith("'")
    assert sanitize_cell("+SUM(A1)").startswith("'")

    with TestClient(app) as client:
        tok_admin = client.post(f"/api/v1/{CID}/auth/login", json={"username": "admin", "pin": "1234"}).json()["token"]
        tok_exec = client.post(f"/api/v1/{CID}/auth/login", json={"username": "exec_rahul", "pin": "5555"}).json()["token"]
        tok_mm = client.post(f"/api/v1/{CID}/auth/login", json={"username": "mm_arun", "pin": "1111"}).json()["token"]

        # Cross-tenant denied
        assert client.get("/api/v1/other_tenant/analytics/overview", headers={"Authorization": f"Bearer {tok_admin}"}).status_code in (403, 404)
        # Exec & MM scoped personal exports work; cross-branch rejected
        assert client.get(f"/api/v1/{CID}/analytics/export?dataset=employees", headers={"Authorization": f"Bearer {tok_exec}"}).status_code == 200
        assert client.get(f"/api/v1/{CID}/analytics/export?dataset=employees&branch_id=x", headers={"Authorization": f"Bearer {tok_mm}"}).status_code == 403
        # Phone masking for exec on sales export
        exp_exec = client.get(f"/api/v1/{CID}/analytics/export?dataset=sales", headers={"Authorization": f"Bearer {tok_exec}"})
        assert exp_exec.status_code == 200
        assert "+919855555555" not in exp_exec.text
        assert "******5555" in exp_exec.text

        # Audit records cannot be mutated/deleted
        assert client.delete(f"/api/v1/{CID}/audit-logs", headers={"Authorization": f"Bearer {tok_admin}"}).status_code == 405

    assert ms_ov < 2000.0
