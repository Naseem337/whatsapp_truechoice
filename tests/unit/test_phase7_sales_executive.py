"""Phase 7 — Sales Executive CRM, Follow-ups, Appointments, Activity, Lifecycle, Concurrency & Security Tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from app.core.client_config import load_client_config
from app.core.clock import FixedClock
from app.dashboard.auth import hash_pin
from app.dashboard.authz import AuthPolicy
from app.dashboard.service import DashboardError, DashboardService
from app.main import create_app
from app.providers.llm.mock import MockLLM
from app.runtime import Runtime
from app.settings import SecretResolver, get_settings
from app.storage.migrations_v2 import run_v2_migrations
from app.storage.migrations_v3 import run_v3_migrations
from app.storage.migrations_v4 import run_v4_migrations
from app.storage.migrations_v5 import run_v5_migrations
from app.storage.migrations_v6 import run_v6_migrations
from app.storage.migrations_v7 import run_v7_migrations
from app.storage.migrations_v8 import run_v8_migrations
from app.storage.models import Customer, Message, Rating, StaffUser, YardCar
from app.storage.sqlite_repo import SQLiteRepository
from app.whatsapp.parse import InboundMessage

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
    return datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)


def _setup_v8(tmp_path: Path):
    db_path = tmp_path / "phase7.sqlite3"
    repo = SQLiteRepository(db_path, lead_key_secret="p7-secret")
    now = _now()
    for u in (
        StaffUser(CID, "admin", "Boss Admin", now, role="admin", pin_hash=hash_pin("1234"), showroom="", active=True, phone="+919000000001"),
        StaffUser(CID, "mm_arun", "Arun MM", now, role="marketing_manager", pin_hash=hash_pin("1111"), showroom="", active=True, phone="+919000000010"),
        StaffUser(CID, "bm_cochin", "Suresh BM", now, role="branch_manager", pin_hash=hash_pin("3333"), showroom="Cochin", active=True, phone="+919000000020"),
        StaffUser(CID, "exec_rahul", "Rahul Exec", now, role="sales_executive", pin_hash=hash_pin("5555"), showroom="Cochin", active=True, phone="+919000000030"),
        StaffUser(CID, "exec_kiran", "Kiran Exec", now, role="sales_executive", pin_hash=hash_pin("6666"), showroom="Cochin", active=True, phone="+919000000031"),
        StaffUser(CID, "exec_inactive", "Old Exec", now, role="sales_executive", pin_hash=hash_pin("7777"), showroom="Cochin", active=False, phone="+919000000032"),
        StaffUser(CID, "exec_pat", "Nisha Exec", now, role="sales_executive", pin_hash=hash_pin("8888"), showroom="Pattambi", active=True, phone="+919000000040"),
    ):
        repo.save_staff(u)
    repo.close()

    run_v2_migrations(db_path)
    run_v3_migrations(db_path)
    run_v4_migrations(db_path)
    run_v5_migrations(db_path)
    run_v6_migrations(db_path)
    run_v7_migrations(db_path)
    assert run_v8_migrations(db_path) is True
    assert run_v8_migrations(db_path) is False

    repo = SQLiteRepository(db_path, lead_key_secret="p7-secret")
    repo.ensure_branch(CID, "Cochin", is_main=True)
    repo.ensure_branch(CID, "Pattambi", is_main=False)

    with repo._lock:
        repo._connection.execute(
            "INSERT OR IGNORE INTO whatsapp_accounts (client_id, number_id, phone_number_id, display_phone, label, status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'active', ?, ?)",
            (CID, NUM_A, NUM_A, "+919000000101", "Line A", now.isoformat(), now.isoformat()),
        )
        repo._connection.commit()

    admin_ctx = AuthPolicy.context_from_user(repo.get_staff(CID, "admin"))
    repo.assign_whatsapp_number_strict(admin_ctx, CID, NUM_A, "mm_arun", at=now)

    repo.save_yard_car(YardCar(CID, "YD-COCH-1", "Cochin", "Toyota", "Fortuner", 2022, "diesel", 3200000, "admin", now, status="available", variant="4x4 AT"))
    repo.save_yard_car(YardCar(CID, "YD-COCH-SOLD", "Cochin", "Maruti", "Swift", 2020, "petrol", 650000, "admin", now, status="sold", variant="ZXI"))
    repo.save_yard_car(YardCar(CID, "YD-PAT-1", "Pattambi", "Kia", "Seltos", 2022, "diesel", 1450000, "admin", now, status="available", variant="HTX"))

    cfg = load_client_config(CID, CLIENTS_DIR)
    rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(now), llm=MockLLM([MockLLM.text("AI continues normally.") for _ in range(5)]))
    app = create_app(rt)
    return db_path, repo, rt, app


def _login(client: TestClient, username: str, pin: str) -> str:
    r = client.post(f"/api/v1/{CID}/auth/login", json={"username": username, "pin": pin})
    assert r.status_code == 200
    return r.json()["token"]


def _seed_conv(repo: SQLiteRepository, phone: str, name: str, now: datetime) -> None:
    repo.save_customer(Customer(CID, phone, now, name=name, number_id=NUM_A, consent=True))
    repo.get_or_create_conversation(CID, NUM_A, phone, now=now)


def test_v8_requires_v7(tmp_path: Path) -> None:
    db = tmp_path / "no_v7.sqlite3"
    SQLiteRepository(db, lead_key_secret="sec").close()
    with pytest.raises(RuntimeError, match="v7"):
        run_v8_migrations(db)


def test_exec_scoping_contact_logging_notes_lifecycle_and_legacy_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SESSION_SECRET", "p7-secret")
    get_settings.cache_clear()
    _, repo, _, app = _setup_v8(tmp_path)
    client = TestClient(app)
    now = _now()

    try:
        mm_arun = AuthPolicy.context_from_user(repo.get_staff(CID, "mm_arun"), assigned_number_ids=[NUM_A])
        _seed_conv(repo, "+919847100001", "Arjun", now)
        _seed_conv(repo, "+919847100002", "Deepak", now)
        repo.add_message(Message(CID, "+919847100001", "in", "Secret MM WhatsApp message", now, number_id=NUM_A))

        opp1 = repo.assign_hot_lead_from_conversation(
            mm_arun, client_id=CID, phone="+919847100001", customer_name="Arjun",
            source_number_id=NUM_A, vehicle_id="YD-COCH-1", vehicle_title="2022 Toyota Fortuner",
            vehicle_price=3200000, vehicle_branch_name="Cochin", vehicle_status="available",
            target_exec_username="exec_rahul", requirements_text="Fortuner 4x4",
            conversation_summary="Wants Fortuner", notes="", now=now,
        )
        opp2 = repo.assign_hot_lead_from_conversation(
            mm_arun, client_id=CID, phone="+919847100002", customer_name="Deepak",
            source_number_id=NUM_A, vehicle_id="YD-COCH-1", vehicle_title="2022 Toyota Fortuner",
            vehicle_price=3200000, vehicle_branch_name="Cochin", vehicle_status="available",
            target_exec_username="exec_kiran", requirements_text="Fortuner",
            conversation_summary="", notes="", now=now,
        )

        # Inactive exec rejected
        assert client.post(f"/api/v1/{CID}/auth/login", json={"username": "exec_inactive", "pin": "7777"}).status_code == 401

        rahul_tok = _login(client, "exec_rahul", "5555")
        kiran_tok = _login(client, "exec_kiran", "6666")

        # Private inbox & AI queue inaccessible
        assert client.get(f"/api/v1/{CID}/inbox/conversations", headers={"Authorization": f"Bearer {rahul_tok}"}).status_code == 403
        assert client.get(f"/api/v1/{CID}/qualifications", headers={"Authorization": f"Bearer {rahul_tok}"}).status_code == 403

        # Exec sees ONLY own opportunities (same-branch kiran excluded)
        lst = client.get(f"/api/v1/{CID}/exec/opportunities", headers={"Authorization": f"Bearer {rahul_tok}"})
        assert lst.status_code == 200
        assert [o["lead_id"] for o in lst.json()["opportunities"]] == [opp1["lead_id"]]

        # Cannot open kiran's opportunity or log contact on it
        assert client.get(f"/api/v1/{CID}/opportunities/{opp2['lead_id']}", headers={"Authorization": f"Bearer {rahul_tok}"}).status_code == 404
        assert client.post(
            f"/api/v1/{CID}/opportunities/{opp2['lead_id']}/contact",
            headers={"Authorization": f"Bearer {rahul_tok}"},
            json={"contact_method": "phone_call", "contact_outcome": "customer_contacted"},
        ).status_code == 403

        # Detail hides private WhatsApp message & shows BM + MM contacts
        det = client.get(f"/api/v1/{CID}/opportunities/{opp1['lead_id']}", headers={"Authorization": f"Bearer {rahul_tok}"})
        assert det.status_code == 200
        assert "Secret MM WhatsApp message" not in det.text
        assert det.json()["opportunity"]["original_mm_name"] == "Arun MM"
        assert det.json()["opportunity"]["branch_manager"]["name"] == "Suresh BM"

        # Contact logging with idempotency key deduplicates
        c1 = client.post(
            f"/api/v1/{CID}/opportunities/{opp1['lead_id']}/contact",
            headers={"Authorization": f"Bearer {rahul_tok}"},
            json={"contact_method": "phone_call", "contact_outcome": "customer_contacted", "notes": "Spoke with Arjun", "idempotency_key": "c-1"},
        )
        c2 = client.post(
            f"/api/v1/{CID}/opportunities/{opp1['lead_id']}/contact",
            headers={"Authorization": f"Bearer {rahul_tok}"},
            json={"contact_method": "phone_call", "contact_outcome": "customer_contacted", "notes": "Spoke with Arjun", "idempotency_key": "c-1"},
        )
        assert c1.status_code == 200 and c2.status_code == 200
        assert c1.json()["activity"]["activity_id"] == c2.json()["activity"]["activity_id"]

        # Negotiation note + closure recommendation (does not silently close)
        n1 = client.post(
            f"/api/v1/{CID}/opportunities/{opp1['lead_id']}/notes",
            headers={"Authorization": f"Bearer {rahul_tok}"},
            json={"activity_type": "negotiation", "summary": "Expecting 31L + exchange"},
        )
        assert n1.status_code == 200
        cr = client.post(
            f"/api/v1/{CID}/opportunities/{opp1['lead_id']}/notes",
            headers={"Authorization": f"Bearer {rahul_tok}"},
            json={"activity_type": "closure_request", "summary": "Customer bought elsewhere"},
        )
        assert cr.status_code == 200

        # Direct sold/lost via lifecycle blocked for exec
        assert client.post(
            f"/api/v1/{CID}/opportunities/{opp1['lead_id']}/lifecycle",
            headers={"Authorization": f"Bearer {rahul_tok}"},
            json={"status": "sold"},
        ).status_code == 403
        assert client.post(
            f"/api/v1/{CID}/opportunities/{opp1['lead_id']}/lifecycle",
            headers={"Authorization": f"Bearer {rahul_tok}"},
            json={"status": "negotiation"},
        ).status_code == 200

        # Legacy Jinja2 _owned() cannot bypass canonical ownership on v2+ DB
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(now), "p7-secret")
        repo.save_rating(Rating(CID, "+919847100002", now, temp="hot", reason="Fortuner", showroom="Cochin", assigned_to="exec_rahul"))
        with pytest.raises(DashboardError, match="Lead not found"):
            svc._owned(repo.get_staff(CID, "exec_rahul"), svc.key("+919847100002"))
        assert kiran_tok
    finally:
        repo.close()


def test_followups_appointments_branch_integration_reassignment_and_ai_continuation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SESSION_SECRET", "p7-secret")
    get_settings.cache_clear()
    _, repo, rt, app = _setup_v8(tmp_path)
    client = TestClient(app)
    now = _now()

    try:
        mm_arun = AuthPolicy.context_from_user(repo.get_staff(CID, "mm_arun"), assigned_number_ids=[NUM_A])
        _seed_conv(repo, "+919847200001", "Vikram", now)
        opp = repo.assign_hot_lead_from_conversation(
            mm_arun, client_id=CID, phone="+919847200001", customer_name="Vikram",
            source_number_id=NUM_A, vehicle_id="YD-COCH-1", vehicle_title="2022 Toyota Fortuner",
            vehicle_price=3200000, vehicle_branch_name="Cochin", vehicle_status="available",
            target_exec_username="exec_rahul", requirements_text="Fortuner",
            conversation_summary="", notes="", now=now,
        )

        rahul_tok = _login(client, "exec_rahul", "5555")
        bm_tok = _login(client, "bm_cochin", "3333")

        # Create overdue follow-up + due-today follow-up (with idempotency)
        fu_over = client.post(
            f"/api/v1/{CID}/opportunities/{opp['lead_id']}/followups",
            headers={"Authorization": f"Bearer {rahul_tok}"},
            json={"due_at": (now - timedelta(hours=2)).isoformat(), "followup_type": "call", "purpose": "Initial call", "idempotency_key": "fu-1"},
        )
        fu_over_dup = client.post(
            f"/api/v1/{CID}/opportunities/{opp['lead_id']}/followups",
            headers={"Authorization": f"Bearer {rahul_tok}"},
            json={"due_at": (now - timedelta(hours=2)).isoformat(), "followup_type": "call", "purpose": "Initial call", "idempotency_key": "fu-1"},
        )
        assert fu_over.status_code == 200
        assert fu_over.json()["followup"]["followup_id"] == fu_over_dup.json()["followup"]["followup_id"]

        fu_today = client.post(
            f"/api/v1/{CID}/opportunities/{opp['lead_id']}/followups",
            headers={"Authorization": f"Bearer {rahul_tok}"},
            json={"due_at": (now + timedelta(hours=1)).isoformat(), "followup_type": "whatsapp_followup", "purpose": "Send brochure"},
        )
        assert fu_today.status_code == 200
        fu_today_id = fu_today.json()["followup"]["followup_id"]

        # Reschedule & complete follow-up
        resched = client.post(
            f"/api/v1/{CID}/followups/{fu_today_id}/reschedule",
            headers={"Authorization": f"Bearer {rahul_tok}"},
            json={"new_due_at": (now + timedelta(hours=3)).isoformat(), "reason": "Customer busy"},
        )
        assert resched.status_code == 200
        new_fu_id = resched.json()["followup"]["followup_id"]
        assert client.post(
            f"/api/v1/{CID}/followups/{new_fu_id}/complete",
            headers={"Authorization": f"Bearer {rahul_tok}"},
            json={"outcome_notes": "Brochure sent"},
        ).status_code == 200

        # Schedule showroom visit & test drive; sold vehicle rejected; yard car stays available
        assert client.post(
            f"/api/v1/{CID}/opportunities/{opp['lead_id']}/appointments",
            headers={"Authorization": f"Bearer {rahul_tok}"},
            json={"appointment_type": "test_drive", "scheduled_at": (now + timedelta(hours=2)).isoformat(), "vehicle_id": "YD-COCH-SOLD"},
        ).status_code == 400

        ap = client.post(
            f"/api/v1/{CID}/opportunities/{opp['lead_id']}/appointments",
            headers={"Authorization": f"Bearer {rahul_tok}"},
            json={"appointment_type": "test_drive", "scheduled_at": (now + timedelta(hours=2)).isoformat(), "vehicle_id": "YD-COCH-1"},
        )
        assert ap.status_code == 200
        assert repo.get_yard_car(CID, "YD-COCH-1").status == "available"

        # Exec dashboard & Branch Manager overview reflect actual V8 follow-up & appointment counts
        ex_dash = client.get(f"/api/v1/{CID}/exec/dashboard", headers={"Authorization": f"Bearer {rahul_tok}"}).json()
        assert ex_dash["counts"]["overdue_followups"] == 1
        assert ex_dash["counts"]["upcoming_test_drives"] == 1

        bm_ov = client.get(f"/api/v1/{CID}/branch/overview", headers={"Authorization": f"Bearer {bm_tok}"}).json()
        assert bm_ov["counts"]["pending_followups"] == 1
        assert bm_ov["counts"]["overdue_followups"] == 1
        assert bm_ov["counts"]["scheduled_visits_test_drives"] == 1
        assert bm_ov["unsupported_metrics"] == []

        # Deduplicated internal reminders
        assert repo.generate_due_internal_reminders(CID, now=now) >= 1
        assert repo.generate_due_internal_reminders(CID, now=now) == 0

        # Reassignment preserves pending tasks flagged needs_bm_review=1 & revokes rahul's access
        assert client.post(
            f"/api/v1/{CID}/opportunities/{opp['lead_id']}/reassign",
            headers={"Authorization": f"Bearer {bm_tok}"},
            json={"target_exec_username": "exec_kiran", "reason": "Shift change"},
        ).status_code == 200
        assert client.get(f"/api/v1/{CID}/opportunities/{opp['lead_id']}", headers={"Authorization": f"Bearer {rahul_tok}"}).status_code == 404
        assert client.post(
            f"/api/v1/{CID}/followups/{fu_over.json()['followup']['followup_id']}/complete",
            headers={"Authorization": f"Bearer {rahul_tok}"},
            json={"outcome_notes": "Late"},
        ).status_code == 403

        kiran_tok = _login(client, "exec_kiran", "6666")
        kiran_det = client.get(f"/api/v1/{CID}/opportunities/{opp['lead_id']}", headers={"Authorization": f"Bearer {kiran_tok}"})
        assert kiran_det.status_code == 200
        assert any(f["needs_bm_review"] == 1 for f in kiran_det.json()["followups"])

        # AI continues responding after all CRM actions & reassignment
        rt.clients[CID].router.handle(InboundMessage("m-ai-1", "+919847200001", "text", now + timedelta(minutes=5), "Is Fortuner still available?", number_id=NUM_A))
        conv = repo.get_or_create_conversation(CID, NUM_A, "+919847200001", now=now)
        assert conv.get("bot_paused", 0) == 0
    finally:
        repo.close()
