"""Phase 4 multi-number WhatsApp inbox management, handover, and conversation-state isolation tests."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from app.agent.tools import ToolContext, save_enquiry, save_requirement
from app.core.clock import FixedClock
from app.core.client_config import WhatsAppNumber, load_client_config
from app.dashboard.auth import hash_pin
from app.dashboard.authz import UNRESOLVED_NUMBER_ID, AuthPolicy
from app.main import create_app
from app.runtime import Runtime
from app.settings import get_settings
from app.storage.migrations_v2 import run_v2_migrations
from app.storage.migrations_v3 import run_v3_migrations
from app.storage.migrations_v4 import run_v4_migrations
from app.storage.models import AlertLog, Customer, Message, StaffUser
from app.storage.sqlite_repo import SQLiteRepository

CID = "truechoice"
CLIENTS_DIR = Path("clients")
NUM_A = "num_a_101"
NUM_B = "num_b_102"


class _Secrets:
    def get(self, name: str) -> str:
        return {
            "TRUECHOICE_DASHBOARD_PASSWORD": "boss-pass",
            "TRUECHOICE_WHATSAPP_TOKEN": "tok",
            "TRUECHOICE_WHATSAPP_APP_SECRET": "appsec",
            "TRUECHOICE_WHATSAPP_VERIFY_TOKEN": "ver",
        }.get(name.upper(), "boss-pass" if "PASSWORD" in name.upper() else "sec")


def _now() -> datetime:
    return datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)


def _setup_v4_db(tmp_path: Path) -> tuple[Path, SQLiteRepository]:
    db_path = tmp_path / "phase4.sqlite3"
    repo = SQLiteRepository(db_path, lead_key_secret="p4-secret")
    now = _now()
    repo.save_staff(StaffUser(CID, "mm_a", "MM A", now, role="marketing_manager", pin_hash=hash_pin("1111"), showroom="Cochin", capabilities=("whatsapp_reply", "view_leads")))
    repo.save_staff(StaffUser(CID, "mm_b", "MM B", now, role="marketing_manager", pin_hash=hash_pin("2222"), showroom="Pattambi", capabilities=("whatsapp_reply", "view_leads")))
    repo.save_staff(StaffUser(CID, "mm_c", "MM C", now, role="marketing_manager", pin_hash=hash_pin("3333"), showroom="Cochin", capabilities=("whatsapp_reply", "view_leads")))
    repo.save_staff(StaffUser(CID, "bm_a", "BM A", now, role="branch_manager", pin_hash=hash_pin("4444"), showroom="Cochin"))
    repo.save_staff(StaffUser(CID, "exec_a", "Exec A", now, role="sales_executive", pin_hash=hash_pin("5555"), showroom="Cochin"))
    repo.save_staff(StaffUser(CID, "mm_inactive", "MM Inactive", now, role="marketing_manager", pin_hash=hash_pin("6666"), showroom="Cochin", active=False))
    repo.close()

    run_v2_migrations(
        db_path,
        configured_branches={CID: [{"branch_id": "br_c", "name": "Cochin", "is_main": True}, {"branch_id": "br_p", "name": "Pattambi", "is_main": False}]},
        configured_numbers={
            CID: [
                {"number_id": NUM_A, "phone_number_id": NUM_A, "display_phone": "+919645846463", "label": "Cochin WA", "showroom": "Cochin"},
                {"number_id": NUM_B, "phone_number_id": NUM_B, "display_phone": "+919645846491", "label": "Pattambi WA", "showroom": "Pattambi"},
            ]
        },
    )
    run_v3_migrations(db_path)
    assert run_v4_migrations(db_path) is True
    assert run_v4_migrations(db_path) is False  # idempotent
    return db_path, SQLiteRepository(db_path, lead_key_secret="p4-secret")


def test_v4_requires_v3_and_account_assignment_rules(tmp_path: Path) -> None:
    raw = tmp_path / "no_v3.sqlite3"
    SQLiteRepository(raw).close()
    with pytest.raises(RuntimeError, match="Migration v3 must be applied"):
        run_v4_migrations(raw)

    _, repo = _setup_v4_db(tmp_path)
    now = _now()
    try:
        admin_ctx = AuthPolicy.context_from_user(StaffUser(CID, "admin", "Admin", now, role="admin"))
        mm_a_ctx = AuthPolicy.context_from_user(repo.get_staff(CID, "mm_a"))

        # Non-admin cannot list accounts with stats or assign
        with pytest.raises(PermissionError):
            repo.list_whatsapp_accounts_with_stats(mm_a_ctx, CID)
        # Cross-tenant admin cannot view
        other_admin = AuthPolicy.context_from_user(StaffUser("other_t", "admin", "Admin", now, role="admin"))
        with pytest.raises(PermissionError):
            repo.list_whatsapp_accounts_with_stats(other_admin, CID)

        # Reject assignment to BM, Exec, Inactive, or unknown
        with pytest.raises(PermissionError):
            repo.assign_whatsapp_number_strict(admin_ctx, CID, NUM_A, "bm_a", at=now)
        with pytest.raises(PermissionError):
            repo.assign_whatsapp_number_strict(admin_ctx, CID, NUM_A, "exec_a", at=now)
        with pytest.raises(PermissionError):
            repo.assign_whatsapp_number_strict(admin_ctx, CID, NUM_A, "mm_inactive", at=now)

        # Assign NUM_A -> mm_a succeeds
        repo.assign_whatsapp_number_strict(admin_ctx, CID, NUM_A, "mm_a", reason="Initial", at=now)
        # Cannot assign a second number to mm_a while NUM_A is active
        with pytest.raises(ValueError, match="already has active number"):
            repo.assign_whatsapp_number_strict(admin_ctx, CID, NUM_B, "mm_a", at=now)

        accounts = repo.list_whatsapp_accounts_with_stats(admin_ctx, CID)
        assert len(accounts) == 2
        by_id = {a["number_id"]: a for a in accounts}
        assert by_id[NUM_A]["assigned_username"] == "mm_a"
        assert by_id[NUM_B]["assigned_username"] == ""
        # Tokens are never exposed
        assert all("token" not in str(k).lower() for a in accounts for k in a.keys())
    finally:
        repo.close()


def test_conversation_state_isolation_requirements_enquiries_alerts(tmp_path: Path) -> None:
    _, repo = _setup_v4_db(tmp_path)
    now = _now()
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        phone = "+919800012345"
        ctx_a = ToolContext(cfg, repo, MagicMock(), phone, now, number_id=NUM_A)
        ctx_b = ToolContext(cfg, repo, MagicMock(), phone, now, number_id=NUM_B)

        save_requirement(ctx_a, {"consent": True, "make": "Toyota", "model": "Fortuner", "budget_max": 3500000})
        save_requirement(ctx_b, {"consent": True, "make": "Hyundai", "model": "Creta", "budget_max": 1500000})
        save_enquiry(ctx_a, {"interest": "Fortuner 4x4", "name": "Rafi"})
        save_enquiry(ctx_b, {"interest": "Creta SX", "name": "Rafi"})

        reqs_a = repo.list_requirements(CID, "active", phone, number_id=NUM_A)
        reqs_b = repo.list_requirements(CID, "active", phone, number_id=NUM_B)
        assert [r.model for r in reqs_a] == ["Fortuner"]
        assert [r.model for r in reqs_b] == ["Creta"]

        enqs_a = repo.list_enquiries(CID, phone=phone, number_id=NUM_A)
        enqs_b = repo.list_enquiries(CID, phone=phone, number_id=NUM_B)
        assert [e.interest for e in enqs_a] == ["Fortuner 4x4"]
        assert [e.interest for e in enqs_b] == ["Creta SX"]

        # AlertLog records number_id
        assert repo.claim_alert(AlertLog(CID, phone, "CAR-1", reqs_a[0].id, "match", now, number_id=NUM_A)) is True
        alerts = repo.list_alerts(CID, phone=phone)
        assert len(alerts) == 1 and alerts[0].number_id == NUM_A
    finally:
        repo.close()


def test_multi_number_api_isolation_handover_revocation_and_unresolved_reconcile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SESSION_SECRET", "p4-secret")
    get_settings.cache_clear()

    _, repo = _setup_v4_db(tmp_path)
    t0 = _now()
    t1 = t0 + timedelta(hours=1)
    t2 = t0 + timedelta(hours=2)
    try:
        admin_ctx = AuthPolicy.context_from_user(StaffUser(CID, "admin", "Admin", t0, role="admin"))
        repo.assign_whatsapp_number_strict(admin_ctx, CID, NUM_A, "mm_a", at=t0)
        repo.assign_whatsapp_number_strict(admin_ctx, CID, NUM_B, "mm_b", at=t0)

        p_a = "+919811100001"
        p_b = "+919811100002"
        repo.save_customer(Customer(CID, p_a, t0, name="CustA", number_id=NUM_A, last_inbound_at=t0 + timedelta(minutes=10)))
        repo.save_customer(Customer(CID, p_b, t0, name="CustB", number_id=NUM_B, last_inbound_at=t0 + timedelta(minutes=10)))
        repo.add_message(Message(CID, p_a, "in", "Secret Period 1 A", t0 + timedelta(minutes=10), id="m_a1", number_id=NUM_A))
        repo.add_message(Message(CID, p_b, "in", "Secret B", t0 + timedelta(minutes=10), id="m_b1", number_id=NUM_B))
        repo.add_message(Message(CID, p_a, "in", "Ambiguous historical", t0 + timedelta(minutes=5), id="m_unres", number_id=UNRESOLVED_NUMBER_ID, number_attribution_status="unresolved"))

        cfg = load_client_config(CID, CLIENTS_DIR)
        cfg = cfg.model_copy(update={
            "whatsapp": cfg.whatsapp.model_copy(update={
                "phone_number_id": NUM_A,
                "numbers": [
                    WhatsAppNumber(label="Cochin WA", phone_number_id=NUM_A, showroom="Cochin"),
                    WhatsAppNumber(label="Pattambi WA", phone_number_id=NUM_B, showroom="Pattambi"),
                ],
            })
        })
        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(t2))
        with TestClient(create_app(rt), follow_redirects=False) as client:
            # 1. mm_c (unassigned) sees account_unassigned and empty inbox
            tok_c = client.post(f"/api/v1/{CID}/auth/login", json={"username": "mm_c", "pin": "3333"}).json()["token"]
            acc_c = client.get(f"/api/v1/{CID}/whatsapp/accounts", headers={"Authorization": f"Bearer {tok_c}"}).json()
            assert acc_c["account_unassigned"] is True
            assert client.get(f"/api/v1/{CID}/inbox/conversations", headers={"Authorization": f"Bearer {tok_c}"}).json()["conversations"] == []

            # 2. mm_a sees only CustA, cannot query NUM_B or CustB
            tok_a = client.post(f"/api/v1/{CID}/auth/login", json={"username": "mm_a", "pin": "1111"}).json()["token"]
            convs_a = client.get(f"/api/v1/{CID}/inbox/conversations", headers={"Authorization": f"Bearer {tok_a}"}).json()
            assert [c["name"] for c in convs_a["conversations"]] == ["CustA"]
            assert client.get(f"/api/v1/{CID}/inbox/conversations?number_id={NUM_B}", headers={"Authorization": f"Bearer {tok_a}"}).status_code == 403

            # 3. Admin switches between NUM_A and NUM_B individually; unresolved visible to Admin only
            tok_admin = client.post(f"/api/v1/{CID}/auth/login", json={"username": "admin", "pin": "boss-pass"}).json()["token"]
            adm_a = client.get(f"/api/v1/{CID}/inbox/conversations?number_id={NUM_A}", headers={"Authorization": f"Bearer {tok_admin}"}).json()
            adm_b = client.get(f"/api/v1/{CID}/inbox/conversations?number_id={NUM_B}", headers={"Authorization": f"Bearer {tok_admin}"}).json()
            assert [c["name"] for c in adm_a["conversations"]] == ["CustA"]
            assert [c["name"] for c in adm_b["conversations"]] == ["CustB"]

            unres = client.get(f"/api/v1/{CID}/whatsapp/unresolved", headers={"Authorization": f"Bearer {tok_admin}"}).json()
            assert len(unres["messages"]) == 1 and unres["messages"][0]["id"] == "m_unres"
            assert client.get(f"/api/v1/{CID}/whatsapp/unresolved", headers={"Authorization": f"Bearer {tok_a}"}).status_code == 403

            # Reconcile unresolved message -> NUM_A
            assert client.post(
                f"/api/v1/{CID}/whatsapp/unresolved/m_unres/reconcile",
                json={"target_number_id": NUM_A, "reason": "Verified from webhook log"},
                headers={"Authorization": f"Bearer {tok_admin}"},
            ).status_code == 200
            assert client.get(f"/api/v1/{CID}/whatsapp/unresolved", headers={"Authorization": f"Bearer {tok_admin}"}).json()["messages"] == []

            # 4. Reassign NUM_A from mm_a -> mm_c at t1:
            # mm_a's old token is invalidated (401); mm_c sees new t2 msg but NOT Period 1 msg!
            assert client.post(
                f"/api/v1/{CID}/whatsapp/accounts/{NUM_A}/assign",
                json={"username": "mm_c", "reason": "Shift change"},
                headers={"Authorization": f"Bearer {tok_admin}"},
            ).status_code == 200
            assert client.get(f"/api/v1/{CID}/inbox/conversations", headers={"Authorization": f"Bearer {tok_a}"}).status_code == 401

            repo.add_message(Message(CID, p_a, "in", "New Period 2 A", t2, id="m_a2", number_id=NUM_A))
            tok_c2 = client.post(f"/api/v1/{CID}/auth/login", json={"username": "mm_c", "pin": "3333"}).json()["token"]
            msgs_c = client.get(f"/api/v1/{CID}/inbox/{convs_a['conversations'][0]['key']}/messages", headers={"Authorization": f"Bearer {tok_c2}"}).json()
            assert [m["text"] for m in msgs_c["messages"]] == ["New Period 2 A"]

            # 5. Admin grants historical handover for CustA -> mm_c now sees Period 1; then revokes it -> blocked again
            ho = client.post(
                f"/api/v1/{CID}/whatsapp/accounts/{NUM_A}/handovers",
                json={"to_username": "mm_c", "scope_type": "conversation", "phone": p_a, "reason": "Follow up"},
                headers={"Authorization": f"Bearer {tok_admin}"},
            ).json()
            msgs_c_ho = client.get(f"/api/v1/{CID}/inbox/{convs_a['conversations'][0]['key']}/messages", headers={"Authorization": f"Bearer {tok_c2}"}).json()
            assert "Secret Period 1 A" in [m["text"] for m in msgs_c_ho["messages"]]

            assert client.post(
                f"/api/v1/{CID}/whatsapp/handovers/{ho['handover_id']}/revoke",
                json={"reason": "Done"},
                headers={"Authorization": f"Bearer {tok_admin}"},
            ).status_code == 200
            msgs_c_rev = client.get(f"/api/v1/{CID}/inbox/{convs_a['conversations'][0]['key']}/messages", headers={"Authorization": f"Bearer {tok_c2}"}).json()
            assert [m["text"] for m in msgs_c_rev["messages"]] == ["New Period 2 A"]
    finally:
        repo.close()


def test_sse_revocation_and_ai_summary_isolation_after_reassignment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SESSION_SECRET", "p4-secret")
    get_settings.cache_clear()

    _, repo = _setup_v4_db(tmp_path)
    t0 = _now()
    t1 = t0 + timedelta(hours=1)
    t2 = t0 + timedelta(hours=2)
    try:
        admin_ctx = AuthPolicy.context_from_user(StaffUser(CID, "admin", "Admin", t0, role="admin"))
        repo.assign_whatsapp_number_strict(admin_ctx, CID, NUM_A, "mm_a", at=t0)

        p_a = "+919811100099"
        repo.save_customer(Customer(CID, p_a, t0, name="CustSSE", number_id=NUM_A, last_inbound_at=t0 + timedelta(minutes=10)))
        repo.add_message(Message(
            CID, p_a, "out", "Handoff summary secret", t0 + timedelta(minutes=10),
            id="m_hs1", number_id=NUM_A, meta={"number_id": NUM_A, "handoff_summary": "Secret P1 summary"},
        ))

        cfg = load_client_config(CID, CLIENTS_DIR)
        cfg = cfg.model_copy(update={
            "whatsapp": cfg.whatsapp.model_copy(update={
                "phone_number_id": NUM_A,
                "numbers": [
                    WhatsAppNumber(label="Cochin WA", phone_number_id=NUM_A, showroom="Cochin"),
                    WhatsAppNumber(label="Pattambi WA", phone_number_id=NUM_B, showroom="Pattambi"),
                ],
            })
        })
        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(t1))

        # Reassign NUM_A from mm_a -> mm_c at t1
        repo.assign_whatsapp_number_strict(admin_ctx, CID, NUM_A, "mm_c", at=t1)

        with TestClient(create_app(rt), follow_redirects=False) as client:
            # mm_c logs in; derived handoff_summary from Period 1 must NOT leak in conversation header
            assert client.post(f"/d/{CID}/login", data={"username": "mm_c", "pin": "3333"}).status_code == 303
            inbox_c = client.get(f"/d/{CID}/api/conversations").json()
            assert len(inbox_c["conversations"]) == 1
            key_a = inbox_c["conversations"][0]["key"]
            hdr = client.get(f"/d/{CID}/api/conversations/{key_a}/messages").json()["conversation"]
            assert hdr.get("handoff_summary") != "Secret P1 summary"

            # Publish an event for NUM_A while mm_c is connected -> mm_c receives it;
            # then reassign NUM_A away from mm_c -> mm_c's SSE stream must reject/stop!
            rt.events.publish(CID, "message.created", {"phone": p_a, "number_id": NUM_A, "message_id": "m_ev1"})
            ev_ok = client.get(f"/d/{CID}/api/events?last_event_id=0&once=1")
            assert ev_ok.status_code == 200
            assert "m_ev1" in ev_ok.text

            repo.assign_whatsapp_number_strict(admin_ctx, CID, NUM_A, "mm_b", at=t2)
            # Reusing mm_c's cookie on /api/events now fails 401 because auth_version bumped
            ev_revoked = client.get(f"/d/{CID}/api/events?once=1")
            assert ev_revoked.status_code == 401
    finally:
        repo.close()
