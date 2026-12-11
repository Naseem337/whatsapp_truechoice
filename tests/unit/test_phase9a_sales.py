"""Phase 9A — Canonical Sale Submission, Immediate Sold Status, BM Verification & Conversion Attribution."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from app.core.client_config import load_client_config
from app.core.clock import FixedClock
from app.dashboard.auth import hash_pin
from app.dashboard.authz import AuthPolicy
from app.inventory.composite_adapter import CompositeInventoryAdapter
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
    return datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc)


def _setup_v10(tmp_path: Path):
    db_path = tmp_path / "phase9a.sqlite3"
    repo = SQLiteRepository(db_path, lead_key_secret="p9a-secret")
    now = _now()
    for u in (
        StaffUser(CID, "admin", "Boss Admin", now, role="admin", pin_hash=hash_pin("1234"), showroom="", active=True, phone="+919000000001"),
        StaffUser(CID, "mm_arun", "Arun MM", now, role="marketing_manager", pin_hash=hash_pin("1111"), showroom="", active=True, phone="+919000000010"),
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
    assert run_v10_migrations(db_path) is True
    assert run_v10_migrations(db_path) is False

    repo = SQLiteRepository(db_path, lead_key_secret="p9a-secret")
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
    repo.save_yard_car(YardCar(CID, "YD-PAT-1", "Pattambi", "Maruti", "Swift", 2020, "petrol", 650000, "admin", now, status="available", variant="VXi"))

    cfg = load_client_config(CID, CLIENTS_DIR)
    rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(now), llm=MockLLM([MockLLM.text("AI continues normally.") for _ in range(6)]))
    class _MockWA:
        def send_text(self, to: str, text: str) -> str:
            return "wamid-mock-1"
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


def _assign_opp(repo: SQLiteRepository, *, phone: str, name: str, vehicle_id: str, exec_user: str) -> dict:
    now = _now()
    mm_ctx = AuthPolicy.context_from_user(repo.get_staff(CID, "mm_arun"), assigned_number_ids=(NUM_A,))
    repo.save_customer(Customer(CID, phone, now, name=name))
    with repo._lock:
        repo._connection.execute(
            "UPDATE customers SET number_id=? WHERE client_id=? AND phone=?",
            (NUM_A, CID, phone),
        )
        repo._connection.commit()
    return repo.assign_hot_lead_from_conversation(
        mm_ctx,
        client_id=CID,
        phone=phone,
        customer_name=name,
        source_number_id=NUM_A,
        vehicle_id=vehicle_id,
        vehicle_title=vehicle_id,
        vehicle_price=1500000,
        vehicle_branch_name="Cochin",
        target_exec_username=exec_user,
        requirements_text="Ready to buy",
        conversation_summary="Hot buyer",
        now=now,
    )


def test_phase9a_sale_submit_immediate_sold_and_bm_only_verify(tmp_path: Path) -> None:
    _, repo, rt, app = _setup_v10(tmp_path)
    opp = _assign_opp(repo, phone="+919800000001", name="Rajan", vehicle_id="YD-COCH-1", exec_user="exec_rahul")
    lead_id = opp["lead_id"]

    with TestClient(app) as client:
        tok_exec = _login(client, "exec_rahul", "5555")
        tok_other_exec = _login(client, "exec_kiran", "6666")
        tok_bm = _login(client, "bm_cochin", "3333")
        tok_other_bm = _login(client, "bm_pattambi", "4444")
        tok_admin = _login(client, "admin", "1234")
        tok_mm = _login(client, "mm_arun", "1111")

        # Non-assigned exec, MM, Admin cannot submit
        assert client.post(
            f"/api/v1/{CID}/opportunities/{lead_id}/sales/submit",
            headers=_hdr(tok_other_exec),
            json={"vehicle_id": "YD-COCH-1", "sale_date": "2026-12-10"},
        ).status_code == 403
        assert client.post(
            f"/api/v1/{CID}/opportunities/{lead_id}/sales/submit",
            headers=_hdr(tok_admin),
            json={"vehicle_id": "YD-COCH-1", "sale_date": "2026-12-10"},
        ).status_code == 403

        # Assigned exec submits with ONLY mandatory fields (no amount -> NULL)
        r_sub = client.post(
            f"/api/v1/{CID}/opportunities/{lead_id}/sales/submit",
            headers=_hdr(tok_exec),
            json={"vehicle_id": "YD-COCH-1", "sale_date": "2026-12-10", "notes": "Delivered"},
        )
        assert r_sub.status_code == 200, r_sub.text
        sale = r_sub.json()["sale"]
        sale_id = sale["sale_id"]
        assert sale["status"] == "pending_verification"
        assert sale["actual_sale_amount_paise"] is None
        assert sale["amount_known"] is False
        assert sale["original_mm_employee_id"]

        # Inventory is IMMEDIATELY sold across yard_cars, CompositeInventoryAdapter & branch inventory
        yc = repo.get_yard_car(CID, "YD-COCH-1")
        assert yc.status == "sold"
        inv = rt.clients[CID].inventory
        assert inv.get_car("YD-COCH-1") is None
        assert all(c.source_id != "YD-COCH-1" for c in inv.list_all_cars())

        # Reassignment and closure are blocked while pending_verification
        assert client.post(
            f"/api/v1/{CID}/opportunities/{lead_id}/reassign",
            headers=_hdr(tok_bm),
            json={"target_exec_username": "exec_kiran", "reason": "test"},
        ).status_code == 403
        assert client.post(
            f"/api/v1/{CID}/opportunities/{lead_id}/closure-request",
            headers=_hdr(tok_exec),
            json={"requested_outcome": "lost", "reason": "test"},
        ).status_code == 400

        # Decision #16: Admin, MM, Exec, and other-branch BM CANNOT verify or reject
        for bad_tok in (tok_admin, tok_mm, tok_exec, tok_other_bm):
            assert client.post(f"/api/v1/{CID}/sales/{sale_id}/verify", headers=_hdr(bad_tok), json={}).status_code == 403
            assert client.post(f"/api/v1/{CID}/sales/{sale_id}/reject", headers=_hdr(bad_tok), json={"reason": "no"}).status_code == 403

        # Responsible BM verifies
        r_ver = client.post(f"/api/v1/{CID}/sales/{sale_id}/verify", headers=_hdr(tok_bm), json={"note": "Checked docs"})
        assert r_ver.status_code == 200, r_ver.text
        ver = r_ver.json()["sale"]
        assert ver["status"] == "verified"
        assert ver["verified_version"] == 1
        assert ver["actual_sale_amount_paise"] is None

        # Decision #20: Verified sale is immutable (cannot re-verify, reject, resubmit, or reopen)
        assert client.post(f"/api/v1/{CID}/sales/{sale_id}/verify", headers=_hdr(tok_bm), json={}).status_code == 400
        assert client.post(f"/api/v1/{CID}/sales/{sale_id}/reject", headers=_hdr(tok_bm), json={"reason": "undo"}).status_code == 400
        assert client.post(f"/api/v1/{CID}/sales/{sale_id}/resubmit", headers=_hdr(tok_exec), json={"sale_date": "2026-12-10"}).status_code == 400
        assert client.post(f"/api/v1/{CID}/opportunities/{lead_id}/reopen", headers=_hdr(tok_admin), json={"reason": "undo"}).status_code == 400


def test_phase9a_replacement_vehicle_other_opps_and_rejection_resubmit(tmp_path: Path) -> None:
    _, repo, rt, app = _setup_v10(tmp_path)
    opp1 = _assign_opp(repo, phone="+919800000011", name="Anitha", vehicle_id="YD-COCH-1", exec_user="exec_rahul")
    opp2 = _assign_opp(repo, phone="+919800000012", name="Binu", vehicle_id="YD-COCH-2", exec_user="exec_kiran")

    with TestClient(app) as client:
        tok_rahul = _login(client, "exec_rahul", "5555")
        tok_kiran = _login(client, "exec_kiran", "6666")
        tok_bm = _login(client, "bm_cochin", "3333")

        # Eligible replacement vehicles only includes Cochin available vehicles (excludes YD-PAT-1)
        r_elig = client.get(f"/api/v1/{CID}/opportunities/{opp1['lead_id']}/eligible-vehicles", headers=_hdr(tok_rahul))
        assert r_elig.status_code == 200
        elig_ids = {v["vehicle_id"] for v in r_elig.json()["items"]}
        assert "YD-COCH-2" in elig_ids
        assert "YD-PAT-1" not in elig_ids

        # Cross-branch replacement fails closed
        assert client.post(
            f"/api/v1/{CID}/opportunities/{opp1['lead_id']}/sales/submit",
            headers=_hdr(tok_rahul),
            json={"vehicle_id": "YD-PAT-1", "sale_date": "2026-12-10"},
        ).status_code == 403

        # Replace YD-COCH-1 -> YD-COCH-2 during sale submission
        r_sub = client.post(
            f"/api/v1/{CID}/opportunities/{opp1['lead_id']}/sales/submit",
            headers=_hdr(tok_rahul),
            json={
                "vehicle_id": "YD-COCH-2",
                "sale_date": "2026-12-10",
                "actual_sale_amount_paise": 132500000,
                "replacement_reason": "Customer preferred Creta",
                "idempotency_key": "idem-rep-1",
            },
        )
        assert r_sub.status_code == 200, r_sub.text
        sale = r_sub.json()["sale"]
        sale_id = sale["sale_id"]
        assert sale["original_vehicle_id"] == "YD-COCH-1"
        assert sale["vehicle_id"] == "YD-COCH-2"
        assert len(sale["vehicle_changes"]) == 1

        # Idempotent retry returns the same sale_id
        r_idem = client.post(
            f"/api/v1/{CID}/opportunities/{opp1['lead_id']}/sales/submit",
            headers=_hdr(tok_rahul),
            json={"vehicle_id": "YD-COCH-2", "sale_date": "2026-12-10", "idempotency_key": "idem-rep-1"},
        )
        assert r_idem.status_code == 200
        assert r_idem.json()["sale"]["sale_id"] == sale_id

        # Decision #19: opp2 (for YD-COCH-2) is flagged vehicle_unavailable=1, NOT closed, and Kiran notified
        r_opp2 = client.get(f"/api/v1/{CID}/opportunities/{opp2['lead_id']}", headers=_hdr(tok_kiran))
        assert r_opp2.status_code == 200
        assert r_opp2.json()["opportunity"]["vehicle_unavailable"] == 1
        assert r_opp2.json()["opportunity"]["status"] not in ("lost", "cancelled", "sold", "converted_sold")

        # Duplicate sale on YD-COCH-2 by Kiran fails closed
        assert client.post(
            f"/api/v1/{CID}/opportunities/{opp2['lead_id']}/sales/submit",
            headers=_hdr(tok_kiran),
            json={"vehicle_id": "YD-COCH-2", "sale_date": "2026-12-10"},
        ).status_code == 400

        # Rejection requires mandatory reason
        assert client.post(
            f"/api/v1/{CID}/sales/{sale_id}/reject",
            headers=_hdr(tok_bm),
            json={"reason": "   "},
        ).status_code == 400

        # BM rejects -> vehicle stays sold; exec cannot change vehicle on resubmit
        r_rej = client.post(
            f"/api/v1/{CID}/sales/{sale_id}/reject",
            headers=_hdr(tok_bm),
            json={"reason": "Check invoice date"},
        )
        assert r_rej.status_code == 200
        assert r_rej.json()["sale"]["status"] == "rejected"
        assert repo.get_yard_car(CID, "YD-COCH-2").status == "sold"

        assert client.post(
            f"/api/v1/{CID}/sales/{sale_id}/resubmit",
            headers=_hdr(tok_rahul),
            json={"sale_date": "2026-12-09", "vehicle_id": "YD-COCH-1"},
        ).status_code == 400

        # Exec corrects & resubmits -> same sale_id, version 2
        r_resub = client.post(
            f"/api/v1/{CID}/sales/{sale_id}/resubmit",
            headers=_hdr(tok_rahul),
            json={"sale_date": "2026-12-09", "actual_sale_amount_paise": 133000000, "notes": "Fixed date"},
        )
        assert r_resub.status_code == 200
        resub = r_resub.json()["sale"]
        assert resub["sale_id"] == sale_id
        assert resub["current_version"] == 2
        assert len(resub["versions"]) == 2
        assert resub["status"] == "pending_verification"

        # BM verifies v2
        r_ver = client.post(f"/api/v1/{CID}/sales/{sale_id}/verify", headers=_hdr(tok_bm), json={})
        assert r_ver.status_code == 200
        assert r_ver.json()["sale"]["verified_version"] == 2

    # AI continues normally for opp2 customer & sees unavailable fact
    facts = repo.get_customer_facing_opportunity_facts(CID, "+919800000012", number_id=NUM_A)
    assert "unavailable" in facts.lower()
    outcome = rt.clients[CID].router.handle(
        InboundMessage(
            id="msg-p9a-1",
            phone="+919800000012",
            type="text",
            timestamp=_now(),
            text="Is the Creta still available?",
            profile_name="Binu",
            number_id=NUM_A,
        )
    )
    assert outcome == "replied"
    msgs = repo.list_messages(CID, "+919800000012", limit=10)
    assert any("AI continues normally" in (m.text or "") for m in msgs)
