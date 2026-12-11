"""Phase 10 — Carry-Forward Verification, Admin BI, Employee Performance, AI Telemetry, Costs, Alerts & Exports."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from app.agent.pricing import estimate_usage_cost_micros, sanitize_error_summary
from app.core.client_config import load_client_config
from app.core.clock import FixedClock
from app.dashboard.auth import hash_pin
from app.dashboard.authz import AuthPolicy
from app.inventory.base import Car, InventoryAdapter
from app.inventory.composite_adapter import CompositeInventoryAdapter
from app.main import create_app
from app.providers.llm.mock import MockLLM
from app.runtime import Runtime
from app.scheduler import run_jobs_once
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


class _MockExternalInv(InventoryAdapter):
    def __init__(self, cars: list[Car]) -> None:
        self._cars = {c.id: c for c in cars}

    def list_all_cars(self) -> list[Car]:
        return list(self._cars.values())

    def get_car(self, car_id: str) -> Car | None:
        return self._cars.get(car_id)

    def search_cars(self, **_kwargs) -> list[Car]:
        return list(self._cars.values())


def _now() -> datetime:
    return datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc)


def _setup_v11(tmp_path: Path):
    db_path = tmp_path / "phase10.sqlite3"
    repo = SQLiteRepository(db_path, lead_key_secret="p10-secret")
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

    run_v2_migrations(db_path)
    run_v3_migrations(db_path)
    run_v4_migrations(db_path)
    run_v5_migrations(db_path)
    run_v6_migrations(db_path)
    run_v7_migrations(db_path)
    run_v8_migrations(db_path)
    run_v9_migrations(db_path)
    run_v10_migrations(db_path)
    assert run_v11_migrations(db_path) is True
    assert run_v11_migrations(db_path) is False

    repo = SQLiteRepository(db_path, lead_key_secret="p10-secret")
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

    cfg = load_client_config(CID, CLIENTS_DIR)
    rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(now), llm=MockLLM([MockLLM.text("AI reply") for _ in range(4)]))
    ext_car = Car(id="EXT-SHEET-1", source_id="EXT-SHEET-1", source="sheet", make="Kia", model="Seltos", variant="HTX", year=2023, fuel="petrol", transmission="automatic", price=1650000, km=12000, color="White", location="Cochin", status="available")
    rt.clients[CID].inventory = CompositeInventoryAdapter(_MockExternalInv([ext_car]), repo, CID)
    class _MockWA:
        def send_text(self, to: str, text: str) -> str:
            return "wamid-p10"
        def mark_read(self, msg_id: str, *, typing: bool = False) -> bool:
            return True
    rt.clients[CID].whatsapp = _MockWA()
    app = create_app(rt)
    return db_path, repo, rt, app


def _login(client: TestClient, username: str, pin: str) -> str:
    r = client.post(f"/api/v1/{CID}/auth/login", json={"username": username, "pin": pin})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _hdr(tok: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {tok}"}


def test_phase9a_carry_forward_and_external_exclusion(tmp_path: Path) -> None:
    _, repo, rt, app = _setup_v11(tmp_path)
    now = _now()
    mm_ctx = AuthPolicy.context_from_user(repo.get_staff(CID, "mm_arun"), assigned_number_ids=(NUM_A,))
    repo.save_customer(Customer(CID, "+919811111111", now, name="=CMD|Customer"))
    with repo._lock:
        repo._connection.execute("UPDATE customers SET number_id=? WHERE client_id=? AND phone=?", (NUM_A, CID, "+919811111111"))
        repo._connection.commit()

    opp = repo.assign_hot_lead_from_conversation(
        mm_ctx,
        client_id=CID,
        phone="+919811111111",
        customer_name="=CMD|Customer",
        source_number_id=NUM_A,
        vehicle_id="EXT-SHEET-1",
        vehicle_title="2023 Kia Seltos",
        vehicle_price=1650000,
        vehicle_branch_name="Cochin",
        target_exec_username="exec_rahul",
        now=now,
    )

    # Legacy submit_sale_conversion & verify_sale_conversion cannot bypass V10
    exec_ctx = AuthPolicy.context_from_user(repo.get_staff(CID, "exec_rahul"))
    with pytest.raises(ValueError):
        repo.submit_sale_conversion(exec_ctx, client_id=CID, lead_id=opp["lead_id"], vehicle_id="EXT-SHEET-1", inventory_sale_ref="ref1", final_sale_value_paise=160000000)

    # Canonical sale submission on external sheet car excludes it from CompositeInventoryAdapter
    sale = repo.submit_canonical_sale(
        exec_ctx, CID, opp["lead_id"],
        vehicle_id="EXT-SHEET-1", sale_date="2026-12-10",
        runtime_inventory=rt.clients[CID].inventory, now=now,
    )
    assert sale["external_sync_status"] == "pending_external_sync"
    assert rt.clients[CID].inventory.get_car("EXT-SHEET-1") is None
    assert all(c.source_id != "EXT-SHEET-1" for c in rt.clients[CID].inventory.list_all_cars())

    # Admin cannot verify; BM verifies; zero financial incentive tables/records
    admin_ctx = AuthPolicy.context_from_user(repo.get_staff(CID, "admin"))
    with pytest.raises(PermissionError):
        repo.verify_canonical_sale(admin_ctx, CID, sale["sale_id"], now=now)
    bm_ctx = AuthPolicy.context_from_user(repo.get_staff(CID, "bm_cochin"))
    ver = repo.verify_canonical_sale(bm_ctx, CID, sale["sale_id"], now=now)
    assert ver["status"] == "verified"
    assert ver["actual_sale_amount_paise"] is None


def test_phase10_analytics_rbac_ai_costs_alerts_and_exports(tmp_path: Path) -> None:
    _, repo, rt, app = _setup_v11(tmp_path)
    now = _now()

    # Record AI usage events: 1) deepseek with cached tokens, 2) unknown pricing model, 3) failed event with secret
    repo.record_ai_usage_event(
        client_id=CID, provider="deepseek", model="deepseek-chat", number_id=NUM_A,
        status="success", input_tokens=1000, output_tokens=500, cached_input_tokens=200, latency_ms=320, now=now,
    )
    repo.record_ai_usage_event(
        client_id=CID, provider="custom-llm", model="unlisted-model", number_id=NUM_B,
        status="success", input_tokens=400, output_tokens=100, latency_ms=210, now=now,
    )
    repo.record_ai_usage_event(
        client_id=CID, provider="deepseek", model="deepseek-chat", number_id=NUM_A,
        status="failed", error="429 rate limit with sk-secret1234567890", latency_ms=150, now=now,
    )

    # Verify deterministic cost math (no double-counting cached tokens)
    micros, c_status, p_ver = estimate_usage_cost_micros(
        provider="deepseek", model="deepseek-chat",
        input_tokens=1000, output_tokens=500, cached_input_tokens=200, event_date="2026-12-10",
    )
    assert c_status == "estimated" and p_ver == "v2026.12"
    # 800 * 270000 + 200 * 70000 + 500 * 1100000 = 216000000 + 14000000 + 550000000 = 780000000 / 1e6 = 780 micros
    assert micros == 780

    # Create an active sale claim & simulate yard_cars conflict -> operational alert deduplication
    mm_ctx = AuthPolicy.context_from_user(repo.get_staff(CID, "mm_arun"), assigned_number_ids=(NUM_A,))
    repo.save_customer(Customer(CID, "+919822222222", now, name="=SUM(A1:A2)"))
    with repo._lock:
        repo._connection.execute("UPDATE customers SET number_id=? WHERE client_id=? AND phone=?", (NUM_A, CID, "+919822222222"))
        repo._connection.commit()
    opp = repo.assign_hot_lead_from_conversation(
        mm_ctx, client_id=CID, phone="+919822222222", customer_name="=SUM(A1:A2)",
        source_number_id=NUM_A, vehicle_id="YD-COCH-1", vehicle_title="2022 Toyota Fortuner",
        vehicle_price=3200000, vehicle_branch_name="Cochin", target_exec_username="exec_rahul", now=now,
    )
    exec_ctx = AuthPolicy.context_from_user(repo.get_staff(CID, "exec_rahul"))
    sale = repo.submit_canonical_sale(exec_ctx, CID, opp["lead_id"], vehicle_id="YD-COCH-1", sale_date="2026-12-10", now=now)

    # Inject yard_cars mismatch to trigger deterministic inventory_conflict alert
    with repo._lock:
        repo._connection.execute("UPDATE yard_cars SET status='available' WHERE client_id=? AND car_id='YD-COCH-1'", (CID,))
        repo._connection.commit()

    # Run scheduler twice -> alert created once, deduplicated on second run
    run_jobs_once(rt)
    run_jobs_once(rt)

    # Trigger threshold-configured alerts (overdue verification + AI failure)
    res_ai_al = repo.evaluate_operational_alerts(
        CID, now=now + timedelta(minutes=10), ai_failure_threshold=1, ai_failure_window_minutes=120,
    )
    assert res_ai_al["created"] == 1
    res_ver_al = repo.evaluate_operational_alerts(
        CID, now=now + timedelta(hours=25), overdue_verification_hours=24,
    )
    assert res_ver_al["created"] == 1

    with TestClient(app) as client:
        tok_admin = _login(client, "admin", "1234")
        tok_bm = _login(client, "bm_cochin", "3333")
        tok_mm = _login(client, "mm_arun", "1111")
        tok_exec = _login(client, "exec_rahul", "5555")

        # Admin overview + WhatsApp monitoring + invalid date rejected
        assert client.get(f"/api/v1/{CID}/analytics/overview", headers=_hdr(tok_admin)).status_code == 200
        assert client.get(f"/api/v1/{CID}/analytics/whatsapp", headers=_hdr(tok_admin)).status_code == 200
        assert client.get(f"/api/v1/{CID}/analytics/overview?date_from=2026-12-15&date_to=2026-12-01", headers=_hdr(tok_admin)).status_code == 400

        # Role isolation
        assert client.get(f"/api/v1/{CID}/analytics/overview", headers=_hdr(tok_mm)).status_code == 403
        assert client.get(f"/api/v1/{CID}/analytics/overview", headers=_hdr(tok_exec)).status_code == 403
        assert client.get(f"/api/v1/{CID}/analytics/ai", headers=_hdr(tok_bm)).status_code == 403
        assert client.get(f"/api/v1/{CID}/analytics/whatsapp", headers=_hdr(tok_bm)).status_code == 403
        assert client.get(f"/api/v1/{CID}/audit-logs", headers=_hdr(tok_bm)).status_code == 403

        # BM cannot view Pattambi branch
        branches_res = client.get(f"/api/v1/{CID}/analytics/branches", headers=_hdr(tok_admin)).json()["items"]
        pattambi_id = next(b["branch_id"] for b in branches_res if b["branch_name"] == "Pattambi")
        assert client.get(f"/api/v1/{CID}/analytics/branches/{pattambi_id}", headers=_hdr(tok_bm)).status_code == 403

        # MM AI analytics only sees NUM_A (not NUM_B)
        r_ai_mm = client.get(f"/api/v1/{CID}/analytics/ai", headers=_hdr(tok_mm))
        assert r_ai_mm.status_code == 200
        assert r_ai_mm.json()["summary"]["total_requests"] == 2
        assert all("[REDACTED]" in f["safe_error_summary"] for f in r_ai_mm.json()["failures"])

        # Admin AI analytics sees all 3 requests, disclaimer, and unknown pricing count
        r_ai_admin = client.get(f"/api/v1/{CID}/analytics/ai", headers=_hdr(tok_admin))
        assert r_ai_admin.status_code == 200
        assert r_ai_admin.json()["summary"]["total_requests"] == 3
        assert r_ai_admin.json()["summary"]["cost_unknown_pricing_count"] == 1
        assert "not an invoice" in r_ai_admin.json()["cost_disclaimer"]

        # Employee independent rankings (no combined score)
        r_emp = client.get(f"/api/v1/{CID}/analytics/employees?role_filter=sales_executive", headers=_hdr(tok_admin))
        assert r_emp.status_code == 200
        assert "sales_executive_verified_sales" in r_emp.json()["rankings"]
        assert "combined_score" not in r_emp.json()["rankings"]

        # Personal analytics works for MM & Exec; Exec cannot view another exec
        assert client.get(f"/api/v1/{CID}/analytics/me", headers=_hdr(tok_exec)).status_code == 200
        kiran_emp_id = repo.get_staff(CID, "exec_kiran").employee_id
        assert client.get(f"/api/v1/{CID}/analytics/employees/{kiran_emp_id}", headers=_hdr(tok_exec)).status_code == 403

        # Operational alerts + acknowledge + audit log
        r_al = client.get(f"/api/v1/{CID}/operational-alerts", headers=_hdr(tok_admin))
        assert r_al.status_code == 200 and len(r_al.json()["items"]) >= 1
        aid = r_al.json()["items"][0]["alert_id"]
        assert client.post(f"/api/v1/{CID}/operational-alerts/{aid}/acknowledge", headers=_hdr(tok_admin)).status_code == 200

        # Audit logs & CSV export
        r_exp = client.get(f"/api/v1/{CID}/analytics/export?dataset=branches&format=csv", headers=_hdr(tok_admin))
        assert r_exp.status_code == 200
        assert client.get(f"/api/v1/{CID}/audit-logs?action=export", headers=_hdr(tok_admin)).status_code == 200
