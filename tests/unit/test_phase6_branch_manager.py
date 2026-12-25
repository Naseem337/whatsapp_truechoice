"""Phase 6 — Branch Manager Operational Dashboard, Branch Isolation, Reassignment, Inventory, Reports & Security Tests."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from app.core.client_config import load_client_config
from app.core.clock import FixedClock
from app.dashboard.auth import Sessions, hash_pin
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
from app.storage.models import Customer, Message, Rating, StaffUser, YardCar
from app.storage.sqlite_repo import SQLiteRepository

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
    return datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)


def _setup_phase6(tmp_path: Path):
    db_path = tmp_path / "phase6.sqlite3"
    repo = SQLiteRepository(db_path, lead_key_secret="p6-secret")
    now = _now()
    for u in (
        StaffUser(CID, "admin", "Boss Admin", now, role="admin", pin_hash=hash_pin("1234"), showroom="", active=True, phone="+919000000001"),
        StaffUser(CID, "mm_arun", "Arun MM", now, role="marketing_manager", pin_hash=hash_pin("1111"), showroom="", active=True, phone="+919000000010"),
        StaffUser(CID, "mm_maya", "Maya MM", now, role="marketing_manager", pin_hash=hash_pin("2222"), showroom="", active=True, phone="+919000000011"),
        StaffUser(CID, "bm_cochin", "Suresh BM", now, role="branch_manager", pin_hash=hash_pin("3333"), showroom="Cochin", active=True, phone="+919000000020"),
        StaffUser(CID, "bm_pattambi", "Deepa BM", now, role="branch_manager", pin_hash=hash_pin("4444"), showroom="Pattambi", active=True, phone="+919000000021"),
        StaffUser(CID, "exec_rahul", "Rahul Exec", now, role="sales_executive", pin_hash=hash_pin("5555"), showroom="Cochin", active=True, phone="+919000000030"),
        StaffUser(CID, "exec_kiran", "Kiran Exec", now, role="sales_executive", pin_hash=hash_pin("6666"), showroom="Cochin", active=True, phone="+919000000031"),
        StaffUser(CID, "exec_inactive", "Old Exec", now, role="sales_executive", pin_hash=hash_pin("7777"), showroom="Cochin", active=False, phone="+919000000032"),
        StaffUser(CID, "exec_pattambi", "Nisha Exec", now, role="sales_executive", pin_hash=hash_pin("8888"), showroom="Pattambi", active=True, phone="+919000000040"),
        StaffUser(CID, "bm_inactive", "Inactive BM", now, role="branch_manager", pin_hash=hash_pin("9999"), showroom="Cochin", active=False, phone="+919000000099"),
        StaffUser(CID, "bm_nobranch", "NoBranch BM", now, role="branch_manager", pin_hash=hash_pin("0000"), showroom="", active=True, phone="+919000000098"),
    ):
        repo.save_staff(u)
    repo.close()

    run_v2_migrations(db_path)
    run_v3_migrations(db_path)
    run_v4_migrations(db_path)
    run_v5_migrations(db_path)
    run_v6_migrations(db_path)
    run_v7_migrations(db_path)

    repo = SQLiteRepository(db_path, lead_key_secret="p6-secret")
    cochin = repo.ensure_branch(CID, "Cochin", is_main=True)
    pattambi = repo.ensure_branch(CID, "Pattambi", is_main=False)

    with repo._lock:
        for nid, label in ((NUM_A, "Line A"), (NUM_B, "Line B")):
            repo._connection.execute(
                "INSERT OR IGNORE INTO whatsapp_accounts (client_id, number_id, phone_number_id, display_phone, label, status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'active', ?, ?)",
                (CID, nid, nid, "+919000000101", label, now.isoformat(), now.isoformat()),
            )
        repo._connection.commit()

    admin_ctx = AuthPolicy.context_from_user(repo.get_staff(CID, "admin"))
    repo.assign_whatsapp_number_strict(admin_ctx, CID, NUM_A, "mm_arun", at=now)
    repo.assign_whatsapp_number_strict(admin_ctx, CID, NUM_B, "mm_maya", at=now)

    repo.save_yard_car(YardCar(CID, "YD-COCH-1", "Cochin", "Toyota", "Fortuner", 2022, "diesel", 3200000, "admin", now, status="available", variant="4x4 AT", transmission="AT"))
    repo.save_yard_car(YardCar(CID, "YD-COCH-2", "Cochin", "Hyundai", "Creta", 2021, "petrol", 1350000, "admin", now, status="reserved", variant="SX", transmission="MT"))
    repo.save_yard_car(YardCar(CID, "YD-COCH-3", "Cochin", "Maruti", "Swift", 2020, "petrol", 650000, "admin", now, status="sold", variant="ZXI", transmission="MT"))
    repo.save_yard_car(YardCar(CID, "YD-PAT-1", "Pattambi", "Kia", "Seltos", 2022, "diesel", 1450000, "admin", now, status="available", variant="HTX", transmission="AT"))

    cfg = load_client_config(CID, CLIENTS_DIR)
    rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(now), llm=MockLLM([MockLLM.text("Reply")]))
    app = create_app(rt)
    return db_path, repo, rt, app, cochin, pattambi


def _tok(client: TestClient, username: str, pin: str) -> str:
    r = client.post(f"/api/v1/{CID}/auth/login", json={"username": username, "pin": pin})
    assert r.status_code == 200, f"login failed for {username}: {r.status_code} {r.text}"
    return r.json()["token"]


def _seed_conv(repo: SQLiteRepository, number_id: str, phone: str, name: str, now: datetime) -> None:
    repo.save_customer(Customer(CID, phone, now, name=name, number_id=number_id))
    repo.get_or_create_conversation(CID, number_id, phone, now=now)


def test_branch_overview_scoping_and_fail_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SESSION_SECRET", "p6-secret")
    get_settings.cache_clear()
    _, repo, _, app, _, pattambi = _setup_phase6(tmp_path)
    client = TestClient(app)
    now = _now()

    try:
        mm_arun = AuthPolicy.context_from_user(repo.get_staff(CID, "mm_arun"), assigned_number_ids=[NUM_A])
        mm_maya = AuthPolicy.context_from_user(repo.get_staff(CID, "mm_maya"), assigned_number_ids=[NUM_B])
        _seed_conv(repo, NUM_A, "+919847000001", "Ravi", now)
        _seed_conv(repo, NUM_B, "+919847000002", "Meera", now)
        _seed_conv(repo, NUM_A, "+919847000003", "Pattambi Buyer", now)

        opp1 = repo.assign_hot_lead_from_conversation(
            mm_arun, client_id=CID, phone="+919847000001", customer_name="Ravi",
            source_number_id=NUM_A, vehicle_id="YD-COCH-1", vehicle_title="2022 Toyota Fortuner",
            vehicle_price=3200000, vehicle_branch_name="Cochin", vehicle_status="available",
            target_exec_username="exec_rahul", requirements_text="Diesel SUV",
            conversation_summary="Interested in Fortuner", notes="Call at 4pm", now=now,
        )
        opp2 = repo.assign_hot_lead_from_conversation(
            mm_maya, client_id=CID, phone="+919847000002", customer_name="Meera",
            source_number_id=NUM_B, vehicle_id="YD-COCH-1", vehicle_title="2022 Toyota Fortuner",
            vehicle_price=3200000, vehicle_branch_name="Cochin", vehicle_status="available",
            target_exec_username="exec_kiran", requirements_text="7-seater",
            conversation_summary="Comparing SUVs", notes="", now=now,
        )
        opp_pat = repo.assign_hot_lead_from_conversation(
            mm_arun, client_id=CID, phone="+919847000003", customer_name="Pattambi Buyer",
            source_number_id=NUM_A, vehicle_id="YD-PAT-1", vehicle_title="2022 Kia Seltos",
            vehicle_price=1450000, vehicle_branch_name="Pattambi", vehicle_status="available",
            target_exec_username="exec_pattambi", requirements_text="Seltos",
            conversation_summary="", notes="", now=now,
        )

        bm_tok = _tok(client, "bm_cochin", "3333")
        res = client.get(f"/api/v1/{CID}/branch/overview", headers={"Authorization": f"Bearer {bm_tok}"})
        assert res.status_code == 200
        body = res.json()
        assert body["branch_name"] == "Cochin"
        assert body["counts"]["active_opportunities"] == 2
        assert body["counts"]["hot_opportunities"] == 2
        assert body["counts"]["new_assignments_today"] == 2
        assert body["counts"]["active_executives"] == 2
        assert body["counts"]["available_branch_inventory"] == 1
        assert body["counts"]["pending_followups"] is None
        assert "pending_followups" in body["unsupported_metrics"]

        cross = client.get(f"/api/v1/{CID}/branch/overview?branch_id={pattambi['branch_id']}", headers={"Authorization": f"Bearer {bm_tok}"})
        assert cross.status_code == 403

        assert client.post(f"/api/v1/{CID}/auth/login", json={"username": "bm_inactive", "pin": "9999"}).status_code == 401
        assert client.get(f"/api/v1/{CID}/branch/overview", headers={"Authorization": f"Bearer {_tok(client, 'bm_nobranch', '0000')}"}).status_code == 403

        assert client.get(f"/api/v1/{CID}/branch/overview", headers={"Authorization": f"Bearer {_tok(client, 'exec_rahul', '5555')}"}).status_code == 403
        assert client.get(f"/api/v1/{CID}/branch/overview", headers={"Authorization": f"Bearer {_tok(client, 'mm_arun', '1111')}"}).status_code == 403
        assert client.get("/api/v1/other_client/branch/overview", headers={"Authorization": f"Bearer {bm_tok}"}).status_code in (403, 404)

        assert client.get(f"/api/v1/{CID}/inbox/conversations", headers={"Authorization": f"Bearer {bm_tok}"}).status_code == 403
        assert client.get(f"/api/v1/{CID}/qualifications", headers={"Authorization": f"Bearer {bm_tok}"}).status_code == 403
        assert client.get(f"/api/v1/{CID}/qualifications/summary", headers={"Authorization": f"Bearer {bm_tok}"}).status_code == 403
        assert opp1["lead_id"] != opp2["lead_id"] != opp_pat["lead_id"]
    finally:
        repo.close()


def test_branch_opportunities_filters_detail_reassignment_and_ai_continuation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SESSION_SECRET", "p6-secret")
    get_settings.cache_clear()
    _, repo, _, app, _, _ = _setup_phase6(tmp_path)
    client = TestClient(app)
    now = _now()

    try:
        mm_arun = AuthPolicy.context_from_user(repo.get_staff(CID, "mm_arun"), assigned_number_ids=[NUM_A])
        _seed_conv(repo, NUM_A, "+919847000010", "Anand", now)
        opp_a = repo.assign_hot_lead_from_conversation(
            mm_arun, client_id=CID, phone="+919847000010", customer_name="Anand",
            source_number_id=NUM_A, vehicle_id="YD-COCH-1", vehicle_title="2022 Toyota Fortuner",
            vehicle_price=3200000, vehicle_branch_name="Cochin", vehicle_status="available",
            target_exec_username="exec_rahul", requirements_text="Fortuner 4x4",
            conversation_summary="Wants Fortuner", notes="Urgent", now=now,
        )
        opp_b = repo.assign_hot_lead_from_conversation(
            mm_arun, client_id=CID, phone="+919847000010", customer_name="Anand",
            source_number_id=NUM_A, vehicle_id="YD-COCH-2", vehicle_title="2021 Hyundai Creta",
            vehicle_price=1350000, vehicle_branch_name="Cochin", vehicle_status="available",
            target_exec_username="exec_kiran", requirements_text="Creta SX",
            conversation_summary="Backup car", notes="", now=now,
        )
        repo.add_message(Message(CID, "+919847000010", "in", "Private WhatsApp chat text", now, number_id=NUM_A))

        bm_tok = _tok(client, "bm_cochin", "3333")
        lst = client.get(f"/api/v1/{CID}/branch/opportunities?exec_username=exec_rahul", headers={"Authorization": f"Bearer {bm_tok}"})
        assert lst.status_code == 200
        rows = lst.json()["opportunities"]
        assert len(rows) == 1
        assert rows[0]["lead_id"] == opp_a["lead_id"]
        assert rows[0]["original_mm_name"] == "Arun MM"
        assert rows[0]["original_mm_phone"] == "+919000000010"
        assert rows[0]["current_exec_name"] == "Rahul Exec"
        assert rows[0]["current_exec_phone"] == "+919000000030"

        det = client.get(f"/api/v1/{CID}/opportunities/{opp_a['lead_id']}", headers={"Authorization": f"Bearer {bm_tok}"})
        assert det.status_code == 200
        assert "Private WhatsApp chat text" not in det.text

        assert client.post(
            f"/api/v1/{CID}/opportunities/{opp_a['lead_id']}/reassign",
            headers={"Authorization": f"Bearer {bm_tok}"},
            json={"target_exec_username": "exec_kiran", "reason": "   "},
        ).status_code == 400
        assert client.post(
            f"/api/v1/{CID}/opportunities/{opp_a['lead_id']}/reassign",
            headers={"Authorization": f"Bearer {bm_tok}"},
            json={"target_exec_username": "exec_pattambi", "reason": "Cross branch"},
        ).status_code == 403
        assert client.post(
            f"/api/v1/{CID}/opportunities/{opp_a['lead_id']}/reassign",
            headers={"Authorization": f"Bearer {bm_tok}"},
            json={"target_exec_username": "exec_inactive", "reason": "Inactive exec"},
        ).status_code in (400, 403, 404)

        reas = client.post(
            f"/api/v1/{CID}/opportunities/{opp_a['lead_id']}/reassign",
            headers={"Authorization": f"Bearer {bm_tok}"},
            json={"target_exec_username": "exec_kiran", "reason": "Rahul on leave"},
        )
        assert reas.status_code == 200
        updated = reas.json()["opportunity"]
        mm_emp = repo.get_staff(CID, "mm_arun").employee_id
        rahul_emp = repo.get_staff(CID, "exec_rahul").employee_id
        kiran_emp = repo.get_staff(CID, "exec_kiran").employee_id
        assert updated["original_mm_employee_id"] == mm_emp
        assert updated["initial_exec_employee_id"] == rahul_emp
        assert updated["current_exec_employee_id"] == kiran_emp

        assert client.get(f"/api/v1/{CID}/opportunities/{opp_a['lead_id']}", headers={"Authorization": f"Bearer {_tok(client, 'exec_rahul', '5555')}"}).status_code == 404
        assert client.get(f"/api/v1/{CID}/opportunities/{opp_a['lead_id']}", headers={"Authorization": f"Bearer {_tok(client, 'exec_kiran', '6666')}"}).status_code == 200

        conv = repo.get_or_create_conversation(CID, NUM_A, "+919847000010", now=now)
        assert conv.get("bot_paused", 0) == 0

        act = client.get(f"/api/v1/{CID}/branch/activity", headers={"Authorization": f"Bearer {bm_tok}"})
        assert act.status_code == 200
        events = act.json()["activity"]
        assert any(e["event_type"] == "reassignment" and e["actor_name"] == "Suresh BM" and e["reason"] == "Rahul on leave" for e in events)
        assert opp_a["lead_id"] != opp_b["lead_id"]
    finally:
        repo.close()


def test_branch_inventory_reports_exports_handoff_and_admin_legacy_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SESSION_SECRET", "p6-secret")
    get_settings.cache_clear()
    _, repo, _, app, _, _ = _setup_phase6(tmp_path)
    client = TestClient(app)
    now = _now()

    try:
        mm_arun = AuthPolicy.context_from_user(repo.get_staff(CID, "mm_arun"), assigned_number_ids=[NUM_A])
        _seed_conv(repo, NUM_A, "+919847000020", "Karthik", now)
        opp = repo.assign_hot_lead_from_conversation(
            mm_arun, client_id=CID, phone="+919847000020", customer_name="Karthik",
            source_number_id=NUM_A, vehicle_id="YD-COCH-1", vehicle_title="2022 Toyota Fortuner",
            vehicle_price=3200000, vehicle_branch_name="Cochin", vehicle_status="available",
            target_exec_username="exec_rahul", requirements_text="Fortuner",
            conversation_summary="", notes="", now=now,
        )

        hf = repo.resolve_and_record_handoff(
            client_id=CID, phone="+919847000020", number_id=NUM_A, reason="Customer wants test drive", summary="Call back", now=now,
        )
        bm_emp = repo.get_staff(CID, "bm_cochin").employee_id
        rahul_emp = repo.get_staff(CID, "exec_rahul").employee_id
        rec_ids = [r["employee_id"] for r in hf["recipients"]]
        assert bm_emp in rec_ids
        assert rahul_emp in rec_ids

        bm_ctx = AuthPolicy.context_from_user(repo.get_staff(CID, "bm_cochin"))
        exec_ctx = AuthPolicy.context_from_user(repo.get_staff(CID, "exec_rahul"))
        conv_rec = repo.submit_sale_conversion(
            exec_ctx, client_id=CID, lead_id=opp["lead_id"], vehicle_id="YD-COCH-1", inventory_sale_ref="INV-SALE-1", final_sale_value_paise=315000000, now=now,
        )
        repo.verify_sale_conversion(bm_ctx, client_id=CID, sale_id=conv_rec["sale_id"], now=now)

        bm_tok = _tok(client, "bm_cochin", "3333")
        inv_res = client.get(f"/api/v1/{CID}/branch/inventory", headers={"Authorization": f"Bearer {bm_tok}"})
        assert inv_res.status_code == 200
        inv_data = inv_res.json()
        assert inv_data["available_total"] == 1
        assert inv_data["reserved_total"] == 1
        assert inv_data["sold_total"] == 1
        assert all(it["branch_name"] == "Cochin" for it in inv_data["items"])

        # Since 2026-12-25 branch staff add yard cars for their own showroom (user: "staff will add in dashboard"),
        # and every yard car needs its number plate.
        assert DashboardService.can_manage_stock(repo.get_staff(CID, "bm_cochin")) is True
        assert client.post(
            f"/api/v1/{CID}/stock/add",
            headers={"Authorization": f"Bearer {bm_tok}"},
            json={"branch": "Cochin", "make": "Honda", "model": "City", "year": 2022, "price": 900000},
        ).status_code == 400  # no number plate

        rep = client.get(f"/api/v1/{CID}/branch/reports", headers={"Authorization": f"Bearer {bm_tok}"})
        assert rep.status_code == 200
        assert len(rep.json()["verified_conversions"]) == 1

        exp = client.get(f"/api/v1/{CID}/branch/opportunities/export?format=csv", headers={"Authorization": f"Bearer {bm_tok}"})
        assert exp.status_code == 200
        assert "+919847000020" not in exp.text
        assert "******" in exp.text

        notifs = client.get(f"/api/v1/{CID}/notifications", headers={"Authorization": f"Bearer {bm_tok}"}).json()["notifications"]
        assert len(notifs) >= 1
        nid = notifs[0]["notification_id"]
        assert client.post(f"/api/v1/{CID}/notifications/{nid}/read", headers={"Authorization": f"Bearer {bm_tok}"}).json()["ok"] is True

        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(now), "p6-secret")
        repo.save_rating(Rating(CID, "+919847099999", now, temp="hot", reason="Fortuner", showroom="Cochin", assigned_to="exec_rahul"))
        with pytest.raises(DashboardError, match="canonical conversions"):
            svc.sell_lead(repo.get_staff(CID, "admin"), svc.key("+919847099999"), car_id="YD-COCH-1", sold_price=3100000)
    finally:
        repo.close()
