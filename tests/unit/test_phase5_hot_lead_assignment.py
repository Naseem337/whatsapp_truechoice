"""Phase 5 direct vehicle-based hot lead assignment & immutable attribution tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.clock import FixedClock
from app.core.client_config import WhatsAppNumber, load_client_config
from app.dashboard.auth import hash_pin
from app.dashboard.authz import AuthPolicy
from app.main import create_app
from app.runtime import Runtime
from app.settings import get_settings
from app.storage.migrations_v2 import run_v2_migrations
from app.storage.migrations_v3 import run_v3_migrations
from app.storage.migrations_v4 import run_v4_migrations
from app.storage.migrations_v5 import run_v5_migrations
from app.storage.models import Customer, Message, StaffUser, YardCar
from app.storage.sqlite_repo import SQLiteRepository

CID = "truechoice"
CLIENTS_DIR = Path("clients")
NUM_A = "num_a_101"
NUM_B = "num_b_102"


class _Secrets:
    def get(self, name: str) -> str:
        return "boss-pass" if "PASSWORD" in name.upper() else "sec"


def _now() -> datetime:
    return datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)


def _setup_v5_db(tmp_path: Path) -> tuple[Path, SQLiteRepository]:
    db_path = tmp_path / "phase5.sqlite3"
    repo = SQLiteRepository(db_path, lead_key_secret="p5-secret")
    now = _now()
    repo.save_staff(StaffUser(CID, "mm_arun", "Arun MM", now, role="marketing_manager", pin_hash=hash_pin("1111"), showroom="Cochin", phone="+919000000101", capabilities=("whatsapp_reply", "view_leads")))
    repo.save_staff(StaffUser(CID, "mm_maya", "Maya MM", now, role="marketing_manager", pin_hash=hash_pin("1112"), showroom="Calicut", phone="+919000000102", capabilities=("whatsapp_reply", "view_leads")))
    repo.save_staff(StaffUser(CID, "bm_cochin", "BM Cochin", now, role="branch_manager", pin_hash=hash_pin("2221"), showroom="Cochin", phone="+919000000201"))
    repo.save_staff(StaffUser(CID, "bm_calicut", "BM Calicut", now, role="branch_manager", pin_hash=hash_pin("2222"), showroom="Calicut", phone="+919000000202"))
    repo.save_staff(StaffUser(CID, "exec_rahul", "Rahul Exec", now, role="sales_executive", pin_hash=hash_pin("3331"), showroom="Cochin", phone="+919000000301"))
    repo.save_staff(StaffUser(CID, "exec_cochin2", "Nikhil Exec", now, role="sales_executive", pin_hash=hash_pin("3332"), showroom="Cochin", phone="+919000000302"))
    repo.save_staff(StaffUser(CID, "exec_calicut", "Faisal Exec", now, role="sales_executive", pin_hash=hash_pin("3333"), showroom="Calicut", phone="+919000000303"))
    repo.save_staff(StaffUser(CID, "exec_inactive", "Inactive Exec", now, role="sales_executive", pin_hash=hash_pin("3334"), showroom="Cochin", active=False))
    repo.close()

    run_v2_migrations(
        db_path,
        configured_branches={
            CID: [
                {"branch_id": "br_cochin", "name": "Cochin", "is_main": True},
                {"branch_id": "br_calicut", "name": "Calicut", "is_main": False},
            ]
        },
        configured_numbers={
            CID: [
                {"number_id": NUM_A, "phone_number_id": NUM_A, "display_phone": "+919645846463", "label": "Cochin WA", "showroom": "Cochin"},
                {"number_id": NUM_B, "phone_number_id": NUM_B, "display_phone": "+919645846491", "label": "Calicut WA", "showroom": "Calicut"},
            ]
        },
    )
    run_v3_migrations(db_path)
    run_v4_migrations(db_path)
    assert run_v5_migrations(db_path) is True
    assert run_v5_migrations(db_path) is False
    return db_path, SQLiteRepository(db_path, lead_key_secret="p5-secret")


def test_v5_requires_v4(tmp_path: Path) -> None:
    raw = tmp_path / "no_v4.sqlite3"
    SQLiteRepository(raw).close()
    with pytest.raises(RuntimeError, match="Migration v4 must be applied"):
        run_v5_migrations(raw)


def test_hot_lead_assignment_workflow_visibility_attribution_and_security(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SESSION_SECRET", "p5-secret")
    get_settings.cache_clear()

    _, repo = _setup_v5_db(tmp_path)
    now = _now()
    try:
        admin_ctx = AuthPolicy.context_from_user(StaffUser(CID, "admin", "Admin", now, role="admin"))
        repo.assign_whatsapp_number_strict(admin_ctx, CID, NUM_A, "mm_arun", at=now)
        repo.assign_whatsapp_number_strict(admin_ctx, CID, NUM_B, "mm_maya", at=now)

        # Inventory: Available Fortuner in Cochin, Available Creta in Calicut, Sold Swift in Cochin
        repo.save_yard_car(YardCar(CID, "YD-FORT-1", "Cochin", "Toyota", "Fortuner", 2022, "diesel", 3200000, "bm_cochin", now, variant="4x4 AT", status="available"))
        repo.save_yard_car(YardCar(CID, "YD-CRETA-2", "Calicut", "Hyundai", "Creta", 2023, "petrol", 1550000, "bm_calicut", now, variant="SX", status="available"))
        repo.save_yard_car(YardCar(CID, "YD-SOLD-3", "Cochin", "Maruti", "Swift", 2020, "petrol", 600000, "bm_cochin", now, status="sold"))

        cust_phone = "+919847012345"
        repo.save_customer(Customer(CID, cust_phone, now, name="Mohammed", number_id=NUM_A, last_inbound_at=now))
        repo.add_message(Message(CID, cust_phone, "in", "Fortuner 2022 undo?", now, id="m1", number_id=NUM_A))

        cfg = load_client_config(CID, CLIENTS_DIR)
        cfg = cfg.model_copy(update={
            "whatsapp": cfg.whatsapp.model_copy(update={
                "phone_number_id": NUM_A,
                "numbers": [
                    WhatsAppNumber(label="Cochin WA", phone_number_id=NUM_A, showroom="Cochin"),
                    WhatsAppNumber(label="Calicut WA", phone_number_id=NUM_B, showroom="Calicut"),
                ],
            })
        })
        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(now))

        with TestClient(create_app(rt)) as client:
            tok_arun = client.post(f"/api/v1/{CID}/auth/login", json={"username": "mm_arun", "pin": "1111"}).json()["token"]
            tok_maya = client.post(f"/api/v1/{CID}/auth/login", json={"username": "mm_maya", "pin": "1112"}).json()["token"]
            tok_bm_cochin = client.post(f"/api/v1/{CID}/auth/login", json={"username": "bm_cochin", "pin": "2221"}).json()["token"]
            tok_bm_calicut = client.post(f"/api/v1/{CID}/auth/login", json={"username": "bm_calicut", "pin": "2222"}).json()["token"]
            tok_rahul = client.post(f"/api/v1/{CID}/auth/login", json={"username": "exec_rahul", "pin": "3331"}).json()["token"]
            tok_cochin2 = client.post(f"/api/v1/{CID}/auth/login", json={"username": "exec_cochin2", "pin": "3332"}).json()["token"]
            tok_admin = client.post(f"/api/v1/{CID}/auth/login", json={"username": "admin", "pin": "boss-pass"}).json()["token"]

            # 1. Eligible inventory returns only available vehicles with physical branch + branch executives
            inv = client.get(f"/api/v1/{CID}/inventory/eligible", headers={"Authorization": f"Bearer {tok_arun}"}).json()["vehicles"]
            inv_ids = {v["vehicle_id"] for v in inv}
            assert "YD-FORT-1" in inv_ids and "YD-CRETA-2" in inv_ids and "YD-SOLD-3" not in inv_ids
            fort = next(v for v in inv if v["vehicle_id"] == "YD-FORT-1")
            assert fort["branch"] == "Cochin"
            assert {e["username"] for e in fort["eligible_executives"]} == {"exec_rahul", "exec_cochin2"}

            # 2. Reject wrong-branch exec, inactive exec, non-exec, sold car, stale expected_branch, and unauthorized source_number_id
            assert client.post(f"/api/v1/{CID}/opportunities/assign-hot", json={"phone": cust_phone, "source_number_id": NUM_A, "vehicle_id": "YD-FORT-1", "target_exec_username": "exec_calicut"}, headers={"Authorization": f"Bearer {tok_arun}"}).status_code == 403
            assert client.post(f"/api/v1/{CID}/opportunities/assign-hot", json={"phone": cust_phone, "source_number_id": NUM_A, "vehicle_id": "YD-FORT-1", "target_exec_username": "exec_inactive"}, headers={"Authorization": f"Bearer {tok_arun}"}).status_code == 403
            assert client.post(f"/api/v1/{CID}/opportunities/assign-hot", json={"phone": cust_phone, "source_number_id": NUM_A, "vehicle_id": "YD-FORT-1", "target_exec_username": "bm_cochin"}, headers={"Authorization": f"Bearer {tok_arun}"}).status_code == 403
            assert client.post(f"/api/v1/{CID}/opportunities/assign-hot", json={"phone": cust_phone, "source_number_id": NUM_A, "vehicle_id": "YD-SOLD-3", "target_exec_username": "exec_rahul"}, headers={"Authorization": f"Bearer {tok_arun}"}).status_code == 400
            assert client.post(f"/api/v1/{CID}/opportunities/assign-hot", json={"phone": cust_phone, "source_number_id": NUM_A, "vehicle_id": "YD-FORT-1", "expected_branch": "Calicut", "target_exec_username": "exec_rahul"}, headers={"Authorization": f"Bearer {tok_arun}"}).status_code == 409
            assert client.post(f"/api/v1/{CID}/opportunities/assign-hot", json={"phone": cust_phone, "source_number_id": NUM_B, "vehicle_id": "YD-FORT-1", "target_exec_username": "exec_rahul"}, headers={"Authorization": f"Bearer {tok_arun}"}).status_code == 403
            # Sales Executive cannot assign leads
            assert client.post(f"/api/v1/{CID}/opportunities/assign-hot", json={"phone": cust_phone, "source_number_id": NUM_A, "vehicle_id": "YD-FORT-1", "target_exec_username": "exec_rahul"}, headers={"Authorization": f"Bearer {tok_rahul}"}).status_code == 403

            # 3. Valid direct hot lead assignment by Arun -> Rahul (Cochin)
            res = client.post(
                f"/api/v1/{CID}/opportunities/assign-hot",
                json={
                    "phone": cust_phone,
                    "customer_name": "Mohammed",
                    "source_number_id": NUM_A,
                    "vehicle_id": "YD-FORT-1",
                    "expected_branch": "Cochin",
                    "target_exec_username": "exec_rahul",
                    "requirements_text": "2022 Fortuner 4x4",
                    "conversation_summary": "Ready to visit this week",
                    "notes": "Hot buyer",
                    "idempotency_key": "idem-fort-1",
                },
                headers={"Authorization": f"Bearer {tok_arun}"},
            )
            assert res.status_code == 200
            opp1 = res.json()["opportunity"]
            assert opp1["priority"] == "hot" and opp1["status"] == "assigned"
            assert opp1["original_mm_username"] == "mm_arun"
            assert opp1["original_mm_phone"] == "+919000000101"

            # Idempotent retry returns same lead_id
            retry = client.post(
                f"/api/v1/{CID}/opportunities/assign-hot",
                json={"phone": cust_phone, "source_number_id": NUM_A, "vehicle_id": "YD-FORT-1", "target_exec_username": "exec_rahul", "idempotency_key": "idem-fort-1"},
                headers={"Authorization": f"Bearer {tok_arun}"},
            )
            assert retry.status_code == 200 and retry.json()["opportunity"]["lead_id"] == opp1["lead_id"]

            # Duplicate active opportunity for same customer + vehicle rejected (409)
            assert client.post(
                f"/api/v1/{CID}/opportunities/assign-hot",
                json={"phone": cust_phone, "source_number_id": NUM_A, "vehicle_id": "YD-FORT-1", "target_exec_username": "exec_rahul", "idempotency_key": "idem-fort-2"},
                headers={"Authorization": f"Bearer {tok_arun}"},
            ).status_code == 409

            # Same customer interested in Calicut Creta -> independent second opportunity (across branches!)
            res2 = client.post(
                f"/api/v1/{CID}/opportunities/assign-hot",
                json={"phone": cust_phone, "source_number_id": NUM_A, "vehicle_id": "YD-CRETA-2", "target_exec_username": "exec_calicut", "idempotency_key": "idem-creta-1"},
                headers={"Authorization": f"Bearer {tok_arun}"},
            )
            assert res2.status_code == 200
            opp2 = res2.json()["opportunity"]
            assert opp2["lead_id"] != opp1["lead_id"]

            # 4. Role visibility & notifications:
            # Rahul sees ONLY opp1 with full phone, MM name/phone, and BM contact info
            rahul_list = client.get(f"/api/v1/{CID}/opportunities", headers={"Authorization": f"Bearer {tok_rahul}"}).json()["opportunities"]
            assert [o["lead_id"] for o in rahul_list] == [opp1["lead_id"]]
            assert rahul_list[0]["phone"] == cust_phone
            assert rahul_list[0]["original_mm_name"] == "Arun MM"
            assert rahul_list[0]["original_mm_phone"] == "+919000000101"
            assert rahul_list[0]["branch_manager"]["phone"] == "+919000000201"
            # Same-branch exec_cochin2 cannot see opp1
            assert client.get(f"/api/v1/{CID}/opportunities", headers={"Authorization": f"Bearer {tok_cochin2}"}).json()["opportunities"] == []
            assert client.get(f"/api/v1/{CID}/opportunities/{opp1['lead_id']}", headers={"Authorization": f"Bearer {tok_cochin2}"}).status_code == 404

            # BM Cochin sees opp1 automatically (and NOT opp2 in Calicut); BM Calicut sees opp2 (and NOT opp1)
            assert [o["lead_id"] for o in client.get(f"/api/v1/{CID}/opportunities", headers={"Authorization": f"Bearer {tok_bm_cochin}"}).json()["opportunities"]] == [opp1["lead_id"]]
            assert [o["lead_id"] for o in client.get(f"/api/v1/{CID}/opportunities", headers={"Authorization": f"Bearer {tok_bm_calicut}"}).json()["opportunities"]] == [opp2["lead_id"]]

            # Notifications delivered to Rahul & BM Cochin (not BM Calicut for opp1)
            assert any(n["entity_id"] == opp1["lead_id"] for n in client.get(f"/api/v1/{CID}/notifications", headers={"Authorization": f"Bearer {tok_rahul}"}).json()["notifications"])
            assert any(n["entity_id"] == opp1["lead_id"] for n in client.get(f"/api/v1/{CID}/notifications", headers={"Authorization": f"Bearer {tok_bm_cochin}"}).json()["notifications"])
            assert not any(n["entity_id"] == opp1["lead_id"] for n in client.get(f"/api/v1/{CID}/notifications", headers={"Authorization": f"Bearer {tok_bm_calicut}"}).json()["notifications"])

            # MM Arun sees both his forwarded leads; MM Maya sees neither
            assert len(client.get(f"/api/v1/{CID}/opportunities", headers={"Authorization": f"Bearer {tok_arun}"}).json()["opportunities"]) == 2
            assert client.get(f"/api/v1/{CID}/opportunities", headers={"Authorization": f"Bearer {tok_maya}"}).json()["opportunities"] == []
            # Admin sees all
            assert len(client.get(f"/api/v1/{CID}/opportunities", headers={"Authorization": f"Bearer {tok_admin}"}).json()["opportunities"]) == 2

            # 5. Reassign opp1 from Rahul -> Nikhil: revokes Rahul, preserves Arun attribution
            assert client.post(
                f"/api/v1/{CID}/opportunities/{opp1['lead_id']}/reassign",
                json={"target_exec_username": "exec_cochin2", "reason": "Rahul on leave"},
                headers={"Authorization": f"Bearer {tok_bm_cochin}"},
            ).status_code == 200
            assert client.get(f"/api/v1/{CID}/opportunities/{opp1['lead_id']}", headers={"Authorization": f"Bearer {tok_rahul}"}).status_code == 404
            detail = client.get(f"/api/v1/{CID}/opportunities/{opp1['lead_id']}", headers={"Authorization": f"Bearer {tok_cochin2}"}).json()
            assert detail["opportunity"]["original_mm_username"] == "mm_arun"
            assert len(detail["assignment_history"]) == 2
    finally:
        repo.close()
