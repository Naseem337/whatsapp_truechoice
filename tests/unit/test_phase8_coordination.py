"""Phase 8 — Sales Support, Follow-up Transfer, Appointment Responsibility, Closure, Reopening, WA Assistance & AI Coordination."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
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
from app.scheduler import run_jobs_once
from app.settings import SecretResolver, get_settings
from app.storage.migrations_v2 import run_v2_migrations
from app.storage.migrations_v3 import run_v3_migrations
from app.storage.migrations_v4 import run_v4_migrations
from app.storage.migrations_v5 import run_v5_migrations
from app.storage.migrations_v6 import run_v6_migrations
from app.storage.migrations_v7 import run_v7_migrations
from app.storage.migrations_v8 import run_v8_migrations
from app.storage.migrations_v9 import run_v9_migrations
from app.storage.models import Customer, StaffUser, YardCar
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


def _setup_v9(tmp_path: Path):
    db_path = tmp_path / "phase8.sqlite3"
    repo = SQLiteRepository(db_path, lead_key_secret="p8-secret")
    now = _now()
    for u in (
        StaffUser(CID, "admin", "Boss Admin", now, role="admin", pin_hash=hash_pin("1234"), showroom="", active=True, phone="+919000000001"),
        StaffUser(CID, "mm_arun", "Arun MM", now, role="marketing_manager", pin_hash=hash_pin("1111"), showroom="", active=True, phone="+919000000010"),
        StaffUser(CID, "bm_cochin", "Suresh BM", now, role="branch_manager", pin_hash=hash_pin("3333"), showroom="Cochin", active=True, phone="+919000000020"),
        StaffUser(CID, "bm_pattambi", "Deepa BM", now, role="branch_manager", pin_hash=hash_pin("4444"), showroom="Pattambi", active=True, phone="+919000000021"),
        StaffUser(CID, "exec_rahul", "Rahul Exec", now, role="sales_executive", pin_hash=hash_pin("5555"), showroom="Cochin", active=True, phone="+919000000030"),
        StaffUser(CID, "exec_kiran", "Kiran Exec", now, role="sales_executive", pin_hash=hash_pin("6666"), showroom="Cochin", active=True, phone="+919000000031"),
        StaffUser(CID, "exec_nikhil", "Nikhil Exec", now, role="sales_executive", pin_hash=hash_pin("7777"), showroom="Cochin", active=True, phone="+919000000032"),
    ):
        repo.save_staff(u)
    repo.close()

    run_v2_migrations(db_path)
    run_v3_migrations(db_path)
    run_v4_migrations(db_path)
    run_v5_migrations(db_path)
    run_v6_migrations(db_path)
    run_v7_migrations(db_path)
    run_v8_migrations(db_path)
    assert run_v9_migrations(db_path) is True
    assert run_v9_migrations(db_path) is False

    repo = SQLiteRepository(db_path, lead_key_secret="p8-secret")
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
    repo.save_yard_car(YardCar(CID, "YD-COCH-2", "Cochin", "Hyundai", "Creta", 2021, "petrol", 1350000, "admin", now, status="available", variant="SX"))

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


def test_v9_requires_v8(tmp_path: Path) -> None:
    db = tmp_path / "no_v8.sqlite3"
    SQLiteRepository(db, lead_key_secret="sec").close()
    with pytest.raises(RuntimeError, match="v8"):
        run_v9_migrations(db)


def test_support_lifecycle_followup_transfer_and_appointment_confirmation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SESSION_SECRET", "p8-secret")
    get_settings.cache_clear()
    _, repo, rt, app = _setup_v9(tmp_path)
    client = TestClient(app)
    now = _now()

    try:
        mm_arun = AuthPolicy.context_from_user(repo.get_staff(CID, "mm_arun"), assigned_number_ids=[NUM_A])
        _seed_conv(repo, "+919847300001", "Sanjay", now)
        opp = repo.assign_hot_lead_from_conversation(
            mm_arun, client_id=CID, phone="+919847300001", customer_name="Sanjay",
            source_number_id=NUM_A, vehicle_id="YD-COCH-1", vehicle_title="2022 Toyota Fortuner",
            vehicle_price=3200000, vehicle_branch_name="Cochin", vehicle_status="available",
            target_exec_username="exec_rahul", requirements_text="Fortuner",
            conversation_summary="", notes="", now=now,
        )

        rahul_tok = _login(client, "exec_rahul", "5555")
        kiran_tok = _login(client, "exec_kiran", "6666")
        bm_tok = _login(client, "bm_cochin", "3333")
        bm_pat_tok = _login(client, "bm_pattambi", "4444")
        admin_tok = _login(client, "admin", "1234")

        # 1. Support request creation (idempotent), unrelated exec & other BM denied
        sr1 = client.post(
            f"/api/v1/{CID}/opportunities/{opp['lead_id']}/support",
            headers={"Authorization": f"Bearer {rahul_tok}"},
            json={"category": "price_negotiation", "subject": "Price match", "description": "Asking 31L", "priority": "high", "idempotency_key": "sr-1"},
        )
        sr1_dup = client.post(
            f"/api/v1/{CID}/opportunities/{opp['lead_id']}/support",
            headers={"Authorization": f"Bearer {rahul_tok}"},
            json={"category": "price_negotiation", "subject": "Price match", "description": "Asking 31L", "priority": "high", "idempotency_key": "sr-1"},
        )
        assert sr1.status_code == 200
        req_id = sr1.json()["request"]["request_id"]
        assert req_id == sr1_dup.json()["request"]["request_id"]
        assert client.get(f"/api/v1/{CID}/support/{req_id}", headers={"Authorization": f"Bearer {kiran_tok}"}).status_code == 404
        assert client.post(
            f"/api/v1/{CID}/support/{req_id}/respond",
            headers={"Authorization": f"Bearer {bm_pat_tok}"},
            json={"message": "Cross branch", "response_type": "response"},
        ).status_code == 403

        # Clarification & resolution + escalation
        assert client.post(
            f"/api/v1/{CID}/support/{req_id}/respond",
            headers={"Authorization": f"Bearer {bm_tok}"},
            json={"message": "Any exchange car?", "response_type": "clarification_request"},
        ).json()["request"]["status"] == "awaiting_clarification"
        assert client.post(
            f"/api/v1/{CID}/support/{req_id}/respond",
            headers={"Authorization": f"Bearer {rahul_tok}"},
            json={"message": "Yes, 2019 Creta", "response_type": "clarification_reply"},
        ).json()["request"]["status"] == "in_progress"
        assert client.post(
            f"/api/v1/{CID}/support/{req_id}/respond",
            headers={"Authorization": f"Bearer {bm_tok}"},
            json={"message": "Escalate exchange valuation", "response_type": "escalation"},
        ).json()["request"]["status"] == "escalated"
        assert client.post(
            f"/api/v1/{CID}/support/{req_id}/respond",
            headers={"Authorization": f"Bearer {admin_tok}"},
            json={"message": "Guidance provided", "response_type": "resolution"},
        ).json()["request"]["status"] == "resolved"

        # 2. Pending + completed follow-ups and scheduled appointment before reassignment
        fu_pend = client.post(
            f"/api/v1/{CID}/opportunities/{opp['lead_id']}/followups",
            headers={"Authorization": f"Bearer {rahul_tok}"},
            json={"due_at": (now + timedelta(minutes=30)).isoformat(), "followup_type": "call", "purpose": "Call Sanjay"},
        ).json()["followup"]
        fu_done = client.post(
            f"/api/v1/{CID}/opportunities/{opp['lead_id']}/followups",
            headers={"Authorization": f"Bearer {rahul_tok}"},
            json={"due_at": (now + timedelta(hours=1)).isoformat(), "followup_type": "call", "purpose": "Done call"},
        ).json()["followup"]
        assert client.post(f"/api/v1/{CID}/followups/{fu_done['followup_id']}/complete", headers={"Authorization": f"Bearer {rahul_tok}"}, json={}).status_code == 200

        ap = client.post(
            f"/api/v1/{CID}/opportunities/{opp['lead_id']}/appointments",
            headers={"Authorization": f"Bearer {rahul_tok}"},
            json={"appointment_type": "test_drive", "scheduled_at": (now + timedelta(hours=1)).isoformat(), "vehicle_id": "YD-COCH-1"},
        ).json()["appointment"]

        # Reassign rahul -> kiran: pending follow-up transfers automatically, completed stays historical, appt awaits BM confirmation
        assert client.post(
            f"/api/v1/{CID}/opportunities/{opp['lead_id']}/reassign",
            headers={"Authorization": f"Bearer {bm_tok}"},
            json={"target_exec_username": "exec_kiran", "reason": "Rahul off"},
        ).status_code == 200

        # Rahul lost access; Kiran sees transferred pending follow-up
        assert client.get(f"/api/v1/{CID}/followups", headers={"Authorization": f"Bearer {rahul_tok}"}).json()["total"] == 0
        kiran_fus = client.get(f"/api/v1/{CID}/followups", headers={"Authorization": f"Bearer {kiran_tok}"}).json()["followups"]
        assert [f["followup_id"] for f in kiran_fus] == [fu_pend["followup_id"]]

        # Appointment cannot be mutated by kiran until BM confirms responsibility
        assert client.post(
            f"/api/v1/{CID}/appointments/{ap['appointment_id']}/action",
            headers={"Authorization": f"Bearer {kiran_tok}"},
            json={"action": "complete"},
        ).status_code == 403

        # Scheduler run_jobs_once sends reminder for transferred follow-up, skips unconfirmed appointment, and deduplicates
        run_jobs_once(rt)
        kiran_notifs = client.get(f"/api/v1/{CID}/notifications", headers={"Authorization": f"Bearer {kiran_tok}"}).json()["notifications"]
        assert any(n["kind"] == "followup_due" for n in kiran_notifs)
        assert not any(n["kind"] == "appointment_upcoming" for n in kiran_notifs)

        # Stale confirmation rejected if wrong expected_exec_employee_id; valid confirmation succeeds
        revs = client.get(f"/api/v1/{CID}/appointments/pending-review", headers={"Authorization": f"Bearer {bm_tok}"}).json()["appointments"]
        assert len(revs) == 1
        assert client.post(
            f"/api/v1/{CID}/appointments/{ap['appointment_id']}/confirm-responsibility",
            headers={"Authorization": f"Bearer {bm_tok}"},
            json={"expected_exec_employee_id": "wrong-emp", "notes": "Stale"},
        ).status_code == 400
        assert client.post(
            f"/api/v1/{CID}/appointments/{ap['appointment_id']}/confirm-responsibility",
            headers={"Authorization": f"Bearer {bm_tok}"},
            json={"expected_exec_employee_id": revs[0]["current_exec_employee_id"], "notes": "Confirmed"},
        ).status_code == 200

        # Now kiran can complete appointment
        assert client.post(
            f"/api/v1/{CID}/appointments/{ap['appointment_id']}/action",
            headers={"Authorization": f"Bearer {kiran_tok}"},
            json={"action": "complete", "outcome_notes": "Drive went well"},
        ).status_code == 200
    finally:
        repo.close()


def test_closure_reopening_wa_assistance_and_ai_facts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SESSION_SECRET", "p8-secret")
    get_settings.cache_clear()
    _, repo, rt, app = _setup_v9(tmp_path)
    client = TestClient(app)
    now = _now()

    try:
        mm_arun = AuthPolicy.context_from_user(repo.get_staff(CID, "mm_arun"), assigned_number_ids=[NUM_A])
        _seed_conv(repo, "+919847400001", "Meena", now)
        opp1 = repo.assign_hot_lead_from_conversation(
            mm_arun, client_id=CID, phone="+919847400001", customer_name="Meena",
            source_number_id=NUM_A, vehicle_id="YD-COCH-1", vehicle_title="2022 Toyota Fortuner",
            vehicle_price=3200000, vehicle_branch_name="Cochin", vehicle_status="available",
            target_exec_username="exec_rahul", requirements_text="Fortuner",
            conversation_summary="", notes="", now=now,
        )
        opp2 = repo.assign_hot_lead_from_conversation(
            mm_arun, client_id=CID, phone="+919847400001", customer_name="Meena",
            source_number_id=NUM_A, vehicle_id="YD-COCH-2", vehicle_title="2021 Hyundai Creta",
            vehicle_price=1350000, vehicle_branch_name="Cochin", vehicle_status="available",
            target_exec_username="exec_kiran", requirements_text="Creta",
            conversation_summary="", notes="", now=now,
        )

        rahul_tok = _login(client, "exec_rahul", "5555")
        bm_tok = _login(client, "bm_cochin", "3333")
        mm_tok = _login(client, "mm_arun", "1111")

        # Exec requests closure; duplicate prevented; exec & MM cannot approve
        cr1 = client.post(
            f"/api/v1/{CID}/opportunities/{opp1['lead_id']}/closure-request",
            headers={"Authorization": f"Bearer {rahul_tok}"},
            json={"requested_outcome": "lost", "reason": "No budget"},
        )
        assert cr1.status_code == 200
        cid1 = cr1.json()["closure"]["closure_id"]
        assert client.post(
            f"/api/v1/{CID}/opportunities/{opp1['lead_id']}/closure-request",
            headers={"Authorization": f"Bearer {rahul_tok}"},
            json={"requested_outcome": "lost", "reason": "Dup"},
        ).status_code == 400
        assert client.post(f"/api/v1/{CID}/closures/{cid1}/decide", headers={"Authorization": f"Bearer {rahul_tok}"}, json={"decision": "approve", "reason": "Self"}).status_code == 403
        assert client.post(f"/api/v1/{CID}/closures/{cid1}/decide", headers={"Authorization": f"Bearer {mm_tok}"}, json={"decision": "approve", "reason": "MM"}).status_code == 403

        # BM rejects -> active preserved; then exec submits new request -> BM approves -> opp1 lost, opp2 unaffected
        assert client.post(f"/api/v1/{CID}/closures/{cid1}/decide", headers={"Authorization": f"Bearer {bm_tok}"}, json={"decision": "reject", "reason": "Offer EMI"}).status_code == 200
        assert repo.get_sales_opportunity(CID, opp1["lead_id"])["status"] == "assigned"

        cid2 = client.post(
            f"/api/v1/{CID}/opportunities/{opp1['lead_id']}/closure-request",
            headers={"Authorization": f"Bearer {rahul_tok}"},
            json={"requested_outcome": "lost", "reason": "Confirmed bought elsewhere"},
        ).json()["closure"]["closure_id"]
        assert client.post(f"/api/v1/{CID}/closures/{cid2}/decide", headers={"Authorization": f"Bearer {bm_tok}"}, json={"decision": "approve", "reason": "Verified lost"}).status_code == 200
        assert repo.get_sales_opportunity(CID, opp1["lead_id"])["status"] == "lost"
        assert repo.get_sales_opportunity(CID, opp2["lead_id"])["status"] == "assigned"

        # AI facts exclude closed opp1 and include active opp2; WA conversation remains unpaused
        facts = repo.get_customer_facing_opportunity_facts(CID, "+919847400001", number_id=NUM_A)
        assert "Fortuner" not in facts and "Creta" in facts
        assert repo.get_or_create_conversation(CID, NUM_A, "+919847400001", now=now).get("bot_paused", 0) == 0

        # Exec & MM cannot reopen; BM reopens with reason
        assert client.post(f"/api/v1/{CID}/opportunities/{opp1['lead_id']}/reopen", headers={"Authorization": f"Bearer {rahul_tok}"}, json={"reason": "Exec"}).status_code == 403
        assert client.post(f"/api/v1/{CID}/opportunities/{opp1['lead_id']}/reopen", headers={"Authorization": f"Bearer {mm_tok}"}, json={"reason": "MM"}).status_code == 403
        assert client.post(f"/api/v1/{CID}/opportunities/{opp1['lead_id']}/reopen", headers={"Authorization": f"Bearer {bm_tok}"}, json={"reason": "Customer returned"}).status_code == 200
        assert repo.get_sales_opportunity(CID, opp1["lead_id"])["status"] == "negotiation"

        # WhatsApp assistance request -> MM sees & resolves; exec/BM cannot access inbox
        waa = client.post(
            f"/api/v1/{CID}/opportunities/{opp1['lead_id']}/whatsapp-assistance",
            headers={"Authorization": f"Bearer {rahul_tok}"},
            json={"reason": "Customer prefers WhatsApp reply", "requested_action": "Send updated quote"},
        )
        assert waa.status_code == 200
        aid = waa.json()["assistance_request"]["assistance_id"]
        assert len(client.get(f"/api/v1/{CID}/whatsapp-assistance", headers={"Authorization": f"Bearer {mm_tok}"}).json()["assistance_requests"]) == 1
        assert client.post(f"/api/v1/{CID}/whatsapp-assistance/{aid}/status", headers={"Authorization": f"Bearer {mm_tok}"}, json={"status": "resolved", "resolution_notes": "Sent"}).json()["assistance_request"]["status"] == "resolved"
        assert client.get(f"/api/v1/{CID}/inbox/conversations", headers={"Authorization": f"Bearer {rahul_tok}"}).status_code == 403
        assert client.get(f"/api/v1/{CID}/inbox/conversations", headers={"Authorization": f"Bearer {bm_tok}"}).status_code == 403

        # AI continues responding normally
        rt.clients[CID].router.handle(InboundMessage("m-p8", "+919847400001", "text", now + timedelta(minutes=2), "Hello", number_id=NUM_A))
        assert repo.get_or_create_conversation(CID, NUM_A, "+919847400001", now=now).get("bot_paused", 0) == 0
    finally:
        repo.close()
