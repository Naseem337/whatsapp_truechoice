"""Phase 5.1: Marketing Manager AI-Generated Lead Dashboard & Direct Assignment Integration tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.client_config import WhatsAppNumber, load_client_config
from app.core.clock import FixedClock
from app.dashboard.auth import hash_pin
from app.dashboard.authz import AuthPolicy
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
from app.storage.models import Customer, Enquiry, Requirement, StaffUser, YardCar
from app.storage.sqlite_repo import SQLiteRepository
from app.whatsapp.client import MultiWhatsApp
from app.whatsapp.parse import InboundMessage

CID = "truechoice"
CLIENTS_DIR = Path("clients")
NUM_A = "111111111111111"
NUM_B = "222222222222222"


class _Secrets(SecretResolver):
    def get(self, name: str) -> str:
        return {
            "truechoice/dashboard_password": "boss-pass",
            "truechoice/whatsapp_token": "wa-tok",
            "truechoice/whatsapp_app_secret": "app-sec",
            "truechoice/whatsapp_verify_token": "ver-tok",
        }.get(name, "dummy")


class _MockWA:
    def __init__(self, nid: str, log_list: list[tuple[str, str, str]]) -> None:
        self.nid = nid
        self.log = log_list

    def send_text(self, to: str, text: str) -> str:
        self.log.append((self.nid, to, text[:40]))
        return f"wamid-{self.nid}-{len(self.log)}"

    def send_template(self, to: str, name: str, lang: str, params: list[str], header_image_id: str | None = None) -> str:
        self.log.append((self.nid, to, f"tpl:{name}"))
        return f"wamid-{self.nid}-{len(self.log)}"

    def mark_read(self, msg_id: str, *, typing: bool = False) -> bool:
        return True


def _now() -> datetime:
    return datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)


def _setup_v7(tmp_path: Path) -> tuple[Path, SQLiteRepository]:
    db_path = tmp_path / "p51.sqlite3"
    now = _now()
    repo = SQLiteRepository(db_path, lead_key_secret="p51-secret")
    repo.save_staff(StaffUser(CID, "admin", "Admin", now, role="admin", pin_hash=hash_pin("boss-pass"), showroom="Makkaraparamba"))
    repo.save_staff(StaffUser(CID, "mm_arun", "Arun MM", now, role="marketing_manager", pin_hash=hash_pin("1111"), showroom="Makkaraparamba", phone="+919000000101"))
    repo.save_staff(StaffUser(CID, "mm_maya", "Maya MM", now, role="marketing_manager", pin_hash=hash_pin("1112"), showroom="Makkaraparamba", phone="+919000000102"))
    repo.save_staff(StaffUser(CID, "mm_unassigned", "Unassigned MM", now, role="marketing_manager", pin_hash=hash_pin("1113"), showroom="Makkaraparamba", phone="+919000000103"))
    repo.save_staff(StaffUser(CID, "bm_cochin", "Binu BM", now, role="branch_manager", pin_hash=hash_pin("2221"), showroom="Cochin", phone="+919000000201"))
    repo.save_staff(StaffUser(CID, "exec_rahul", "Rahul Exec", now, role="sales_executive", pin_hash=hash_pin("3331"), showroom="Cochin", phone="+919000000301"))
    repo.close()

    run_v2_migrations(db_path)
    run_v3_migrations(db_path)
    run_v4_migrations(db_path)
    run_v5_migrations(db_path)
    run_v6_migrations(db_path)
    run_v7_migrations(db_path)
    assert run_v7_migrations(db_path) is False

    repo2 = SQLiteRepository(db_path, lead_key_secret="p51-secret")
    with repo2._lock:
        for nid, label in ((NUM_A, "Cochin WA"), (NUM_B, "Calicut WA")):
            repo2._connection.execute(
                """INSERT OR IGNORE INTO whatsapp_accounts (
                    client_id, number_id, phone_number_id, display_phone, label, branch_id, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, '', 'active', ?, ?)""",
                (CID, nid, nid, nid, label, now.isoformat(), now.isoformat()),
            )
        repo2._connection.commit()
    return db_path, repo2


def test_v7_requires_v6(tmp_path: Path) -> None:
    db = tmp_path / "no_v6.sqlite3"
    SQLiteRepository(db, lead_key_secret="sec").close()
    with pytest.raises(RuntimeError, match="v6"):
        run_v7_migrations(db)


def test_mm_ai_dashboard_summary_queue_review_override_assign_and_notifications(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SESSION_SECRET", "p51-secret")
    get_settings.cache_clear()

    _, repo = _setup_v7(tmp_path)
    now = _now()
    try:
        admin_ctx = AuthPolicy.context_from_user(StaffUser(CID, "admin", "Admin", now, role="admin"))
        repo.assign_whatsapp_number_strict(admin_ctx, CID, NUM_A, "mm_arun", at=now)
        repo.assign_whatsapp_number_strict(admin_ctx, CID, NUM_B, "mm_maya", at=now)
        repo.save_yard_car(YardCar(CID, "YD-FORT-1", "Cochin", "Toyota", "Fortuner", 2022, "diesel", 3200000, "bm_cochin", now, status="available"))

        p1 = "+919847011111"
        p2 = "+919847022222"
        repo.save_customer(Customer(CID, p1, now, name="Rashed", consent=True, last_inbound_at=now))
        repo.save_customer(Customer(CID, p2, now, name="Anitha", consent=True, last_inbound_at=now))
        repo.create_requirement(Requirement(CID, p1, now, now + timedelta(days=30), make="Toyota", model="Fortuner", budget_max=3500000, fuel="diesel", number_id=NUM_A))
        repo.create_enquiry(Enquiry(CID, p1, now, name="Rashed", interest="callback for Fortuner", budget=3500000, number_id=NUM_A))

        cfg = load_client_config(CID, CLIENTS_DIR).model_copy(update={
            "whatsapp": load_client_config(CID, CLIENTS_DIR).whatsapp.model_copy(update={
                "phone_number_id": NUM_A,
                "numbers": [
                    WhatsAppNumber(label="Cochin WA", phone_number_id=NUM_A, showroom="Cochin"),
                    WhatsAppNumber(label="Calicut WA", phone_number_id=NUM_B, showroom="Calicut"),
                ],
            })
        })
        wa_log: list[tuple[str, str, str]] = []
        multi_wa = MultiWhatsApp(NUM_A, {NUM_A: _MockWA(NUM_A, wa_log), NUM_B: _MockWA(NUM_B, wa_log)})
        llm = MockLLM([MockLLM.text("Reply") for _ in range(4)])
        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(now), llm=llm)
        rt.clients[CID].whatsapp = multi_wa  # type: ignore[misc]
        router = rt.clients[CID].router

        with multi_wa.use(NUM_A):
            assert router.handle(InboundMessage("m1", p1, "text", now, "Need Fortuner today urgent", number_id=NUM_A)) == "replied"
        with multi_wa.use(NUM_B):
            assert router.handle(InboundMessage("m2", p2, "text", now + timedelta(seconds=5), "Checking Swift next month", number_id=NUM_B)) == "replied"

        with TestClient(create_app(rt)) as client:
            tok_arun = client.post(f"/api/v1/{CID}/auth/login", json={"username": "mm_arun", "pin": "1111"}).json()["token"]
            tok_maya = client.post(f"/api/v1/{CID}/auth/login", json={"username": "mm_maya", "pin": "1112"}).json()["token"]
            tok_un = client.post(f"/api/v1/{CID}/auth/login", json={"username": "mm_unassigned", "pin": "1113"}).json()["token"]
            tok_bm = client.post(f"/api/v1/{CID}/auth/login", json={"username": "bm_cochin", "pin": "2221"}).json()["token"]
            tok_exec = client.post(f"/api/v1/{CID}/auth/login", json={"username": "exec_rahul", "pin": "3331"}).json()["token"]

            # 1. Summary counts are role-scoped and distinguish qualifications vs opportunities
            sum_arun = client.get(f"/api/v1/{CID}/qualifications/summary", headers={"Authorization": f"Bearer {tok_arun}"}).json()
            assert sum_arun["assigned_account"]["number_id"] == NUM_A
            assert sum_arun["counts"]["hot_qualifications"] == 1
            assert sum_arun["counts"]["pending_review"] == 1
            assert sum_arun["counts"]["forwarded_opportunities"] == 0

            # Unassigned MM sees account_unassigned=True and 0 qualifications
            sum_un = client.get(f"/api/v1/{CID}/qualifications/summary", headers={"Authorization": f"Bearer {tok_un}"}).json()
            assert sum_un["account_unassigned"] is True
            assert sum_un["counts"]["total_qualifications"] == 0

            # BM & Exec blocked (403)
            assert client.get(f"/api/v1/{CID}/qualifications/summary", headers={"Authorization": f"Bearer {tok_bm}"}).status_code == 403
            assert client.get(f"/api/v1/{CID}/qualifications/summary", headers={"Authorization": f"Bearer {tok_exec}"}).status_code == 403

            # 2. Paginated, filtered queue shows only Arun's authorized records with enriched requirements
            q_res = client.get(f"/api/v1/{CID}/qualifications?temperature=hot&search=Rashed", headers={"Authorization": f"Bearer {tok_arun}"}).json()
            assert q_res["total"] == 1
            q_item = q_res["qualifications"][0]
            assert q_item["phone"] == p1 and q_item["budget_max"] == 3500000 and q_item["callback_requested"] is True
            qid = q_item["qualification_id"]

            # Maya cannot open Arun's qualification detail (404)
            assert client.get(f"/api/v1/{CID}/qualifications/{qid}", headers={"Authorization": f"Bearer {tok_maya}"}).status_code == 404

            # 3. Review state workflow + empty override reason rejected (400)
            rev = client.post(
                f"/api/v1/{CID}/qualifications/{qid}/review",
                json={"review_state": "reviewed"},
                headers={"Authorization": f"Bearer {tok_arun}"},
            )
            assert rev.status_code == 200 and rev.json()["qualification"]["review_state"] == "reviewed"
            assert client.post(
                f"/api/v1/{CID}/qualifications/override",
                json={"number_id": NUM_A, "phone": p1, "temperature": "warm", "reason": "  "},
                headers={"Authorization": f"Bearer {tok_arun}"},
            ).status_code == 400

            # 4. Direct hot lead assignment updates qualification review_state -> forwarded
            assign = client.post(
                f"/api/v1/{CID}/opportunities/assign-hot",
                json={"phone": p1, "source_number_id": NUM_A, "vehicle_id": "YD-FORT-1", "target_exec_username": "exec_rahul", "idempotency_key": "p51-1"},
                headers={"Authorization": f"Bearer {tok_arun}"},
            )
            assert assign.status_code == 200
            # Idempotent retry does NOT double-increment forwarded_opportunity_count
            retry = client.post(
                f"/api/v1/{CID}/opportunities/assign-hot",
                json={"phone": p1, "source_number_id": NUM_A, "vehicle_id": "YD-FORT-1", "target_exec_username": "exec_rahul", "idempotency_key": "p51-1"},
                headers={"Authorization": f"Bearer {tok_arun}"},
            )
            assert retry.status_code == 200 and retry.json()["opportunity"]["lead_id"] == assign.json()["opportunity"]["lead_id"]
            detail_after = client.get(f"/api/v1/{CID}/qualifications/{qid}", headers={"Authorization": f"Bearer {tok_arun}"}).json()
            assert detail_after["qualification"]["review_state"] == "forwarded"
            assert detail_after["qualification"]["forwarded_opportunity_count"] == 1

            # Second distinct vehicle on same qualification still assignable (does not hide remaining interests)
            repo.save_yard_car(YardCar(CID, "YD-CRETA-2", "Cochin", "Hyundai", "Creta", 2023, "petrol", 1550000, "bm_cochin", now, status="available"))
            assign2 = client.post(
                f"/api/v1/{CID}/opportunities/assign-hot",
                json={"phone": p1, "source_number_id": NUM_A, "vehicle_id": "YD-CRETA-2", "target_exec_username": "exec_rahul", "idempotency_key": "p51-2"},
                headers={"Authorization": f"Bearer {tok_arun}"},
            )
            assert assign2.status_code == 200
            detail_after2 = client.get(f"/api/v1/{CID}/qualifications/{qid}", headers={"Authorization": f"Bearer {tok_arun}"}).json()
            assert detail_after2["qualification"]["forwarded_opportunity_count"] == 2

            # 5. Notification read endpoint enforces authorization
            rahul_notifs = client.get(f"/api/v1/{CID}/notifications", headers={"Authorization": f"Bearer {tok_exec}"}).json()["notifications"]
            assert len(rahul_notifs) >= 1
            nid = rahul_notifs[0]["notification_id"]
            assert client.post(f"/api/v1/{CID}/notifications/{nid}/read", headers={"Authorization": f"Bearer {tok_maya}"}).status_code == 403
            assert client.post(f"/api/v1/{CID}/notifications/{nid}/read", headers={"Authorization": f"Bearer {tok_exec}"}).status_code == 200
    finally:
        repo.close()
