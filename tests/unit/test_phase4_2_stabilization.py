"""Phase 4.2: AI WhatsApp Integration, Conversation Isolation & Security Stabilization tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.alerts.engine import AlertEngine
from app.core.client_config import WhatsAppNumber, load_client_config

CLIENTS_DIR = Path("clients")
from app.core.clock import FixedClock
from app.dashboard.auth import hash_pin
from app.dashboard.authz import AuthPolicy
from app.handoff.handoff import HandoffService
from app.agent.tools import HandoffRequest
from app.main import create_app
from app.providers.llm.mock import MockLLM
from app.runtime import Runtime
from app.settings import SecretResolver, get_settings
from app.storage.migrations_v2 import run_v2_migrations
from app.storage.migrations_v3 import run_v3_migrations
from app.storage.migrations_v4 import run_v4_migrations
from app.storage.migrations_v5 import run_v5_migrations
from app.storage.migrations_v6 import run_v6_migrations
from app.storage.models import Customer, Message, Requirement, StaffUser, YardCar
from app.storage.sqlite_repo import SQLiteRepository
from app.whatsapp.client import MultiWhatsApp
from app.whatsapp.parse import InboundMessage

CID = "truechoice"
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
        self.log.append((self.nid, to, f"text:{text[:40]}"))
        return f"wamid-{self.nid}-{len(self.log)}"

    def send_template(self, to: str, name: str, lang: str, params: list[str], header_image_id: str | None = None) -> str:
        self.log.append((self.nid, to, f"tpl:{name}"))
        return f"wamid-{self.nid}-{len(self.log)}"

    def mark_read(self, msg_id: str, *, typing: bool = False) -> bool:
        return True


def _now() -> datetime:
    return datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc)


def _setup_v6_db(tmp_path: Path) -> tuple[Path, SQLiteRepository]:
    db_path = tmp_path / "p42.sqlite3"
    now = _now()
    repo = SQLiteRepository(db_path, lead_key_secret="p42-secret")
    repo.save_staff(StaffUser(CID, "admin", "Admin", now, role="admin", pin_hash=hash_pin("boss-pass"), showroom="Makkaraparamba"))
    repo.save_staff(StaffUser(CID, "mm_arun", "Arun MM", now, role="marketing_manager", pin_hash=hash_pin("1111"), showroom="Makkaraparamba", phone="+919000000101"))
    repo.save_staff(StaffUser(CID, "mm_maya", "Maya MM", now, role="marketing_manager", pin_hash=hash_pin("1112"), showroom="Makkaraparamba", phone="+919000000102"))
    repo.save_staff(StaffUser(CID, "bm_cochin", "Binu BM", now, role="branch_manager", pin_hash=hash_pin("2221"), showroom="Cochin", phone="+919000000201"))
    repo.save_staff(StaffUser(CID, "bm_calicut", "Kiran BM", now, role="branch_manager", pin_hash=hash_pin("2222"), showroom="Calicut", phone="+919000000202"))
    repo.save_staff(StaffUser(CID, "exec_rahul", "Rahul Exec", now, role="sales_executive", pin_hash=hash_pin("3331"), showroom="Cochin", phone="+919000000301"))
    repo.save_staff(StaffUser(CID, "exec_nikhil", "Nikhil Exec", now, role="sales_executive", pin_hash=hash_pin("3332"), showroom="Cochin", phone="+919000000302"))
    repo.close()

    run_v2_migrations(db_path)
    run_v3_migrations(db_path)
    run_v4_migrations(db_path)
    run_v5_migrations(db_path)
    run_v6_migrations(db_path)
    assert run_v6_migrations(db_path) is False
    repo2 = SQLiteRepository(db_path, lead_key_secret="p42-secret")
    with repo2._lock:
        for nid, label, showroom in (
            (NUM_A, "Number A", "Cochin"),
            (NUM_B, "Number B", "Calicut"),
        ):
            repo2._connection.execute(
                """INSERT OR IGNORE INTO whatsapp_accounts (
                    client_id, number_id, phone_number_id, display_phone, label, branch_id, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, '', 'active', ?, ?)""",
                (CID, nid, nid, nid, label, now.isoformat(), now.isoformat()),
            )
        repo2._connection.commit()
    return db_path, repo2


def test_v6_requires_v5(tmp_path: Path) -> None:
    db = tmp_path / "no_v5.sqlite3"
    SQLiteRepository(db, lead_key_secret="sec").close()
    with pytest.raises(RuntimeError, match="v5"):
        run_v6_migrations(db)


def test_multi_number_conversation_qualification_handoff_alerts_and_reassignment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SESSION_SECRET", "p42-secret")
    get_settings.cache_clear()

    _, repo = _setup_v6_db(tmp_path)
    now = _now()
    try:
        admin_ctx = AuthPolicy.context_from_user(StaffUser(CID, "admin", "Admin", now, role="admin"))
        repo.assign_whatsapp_number_strict(admin_ctx, CID, NUM_A, "mm_arun", at=now)
        repo.assign_whatsapp_number_strict(admin_ctx, CID, NUM_B, "mm_maya", at=now)
        repo.save_yard_car(YardCar(CID, "YD-FORT-1", "Cochin", "Toyota", "Fortuner", 2022, "diesel", 3200000, "bm_cochin", now, status="available"))

        cust_phone = "+919847055555"
        repo.save_customer(Customer(CID, cust_phone, now, name="Sajid", consent=True, last_inbound_at=now))

        cfg = load_client_config(CID, CLIENTS_DIR)
        cfg = cfg.model_copy(update={
            "whatsapp": cfg.whatsapp.model_copy(update={
                "phone_number_id": NUM_A,
                "numbers": [
                    WhatsAppNumber(label="Number A", phone_number_id=NUM_A, showroom="Cochin"),
                    WhatsAppNumber(label="Number B", phone_number_id=NUM_B, showroom="Calicut"),
                ],
            })
        })
        wa_log: list[tuple[str, str, str]] = []
        multi_wa = MultiWhatsApp(NUM_A, {NUM_A: _MockWA(NUM_A, wa_log), NUM_B: _MockWA(NUM_B, wa_log)})
        llm = MockLLM([MockLLM.text("Sure, we have options for you.") for _ in range(5)])
        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(now), llm=llm)
        rt.clients[CID].whatsapp = multi_wa  # type: ignore[misc]

        # 1. Same customer messages Number A (urgent -> hot) and Number B (later -> warm)
        router = rt.clients[CID].router
        with multi_wa.use(NUM_A):
            assert router.handle(InboundMessage("wamid-a1", cust_phone, "text", now, "Need Fortuner today urgent", number_id=NUM_A)) == "replied"
        with multi_wa.use(NUM_B):
            assert router.handle(InboundMessage("wamid-b1", cust_phone, "text", now + timedelta(seconds=5), "Looking for Creta next month", number_id=NUM_B)) == "replied"

        # 2. Both conversations appear independently in their authorized MM inboxes
        with TestClient(create_app(rt)) as client:
            tok_arun = client.post(f"/api/v1/{CID}/auth/login", json={"username": "mm_arun", "pin": "1111"}).json()["token"]
            tok_maya = client.post(f"/api/v1/{CID}/auth/login", json={"username": "mm_maya", "pin": "1112"}).json()["token"]
            tok_bm_cochin = client.post(f"/api/v1/{CID}/auth/login", json={"username": "bm_cochin", "pin": "2221"}).json()["token"]
            tok_bm_calicut = client.post(f"/api/v1/{CID}/auth/login", json={"username": "bm_calicut", "pin": "2222"}).json()["token"]
            tok_rahul = client.post(f"/api/v1/{CID}/auth/login", json={"username": "exec_rahul", "pin": "3331"}).json()["token"]

            inb_a = client.get(f"/api/v1/{CID}/inbox/conversations", headers={"Authorization": f"Bearer {tok_arun}"}).json()["conversations"]
            inb_b = client.get(f"/api/v1/{CID}/inbox/conversations", headers={"Authorization": f"Bearer {tok_maya}"}).json()["conversations"]
            assert len(inb_a) == 1 and inb_a[0]["number_id"] == NUM_A and inb_a[0]["temperature"] == "hot"
            assert len(inb_b) == 1 and inb_b[0]["number_id"] == NUM_B and inb_b[0]["temperature"] == "warm"

            # BM & Sales Exec cannot access private WhatsApp inbox
            assert client.get(f"/api/v1/{CID}/inbox/conversations", headers={"Authorization": f"Bearer {tok_bm_cochin}"}).status_code == 403
            assert client.get(f"/api/v1/{CID}/inbox/conversations", headers={"Authorization": f"Bearer {tok_rahul}"}).status_code == 403

            # Hot qualification did NOT auto-create sales_opportunities
            assert client.get(f"/api/v1/{CID}/opportunities", headers={"Authorization": f"Bearer {tok_arun}"}).json()["opportunities"] == []

            # 3. Pre-assignment handoff notifies ONLY active MM on NUM_A (Arun), not Maya/BMs/Execs
            wa_log.clear()
            handoff = HandoffService(cfg, repo, multi_wa, FixedClock(now))
            cust_obj = repo.get_customer(CID, cust_phone)
            assert cust_obj is not None
            handoff.handle(cust_obj, HandoffRequest("wants callback", "Fortuner urgent"), number_id=NUM_A)
            assert any(to == "+919000000101" for _, to, _ in wa_log)
            assert not any(to == "+919000000102" for _, to, _ in wa_log)
            assert not any(to == "+919000000201" for _, to, _ in wa_log)

            # Pausing Number A does NOT pause Number B
            with multi_wa.use(NUM_A):
                assert router.handle(InboundMessage("wamid-a2", cust_phone, "text", now + timedelta(seconds=10), "hello?", number_id=NUM_A)) == "paused"
            with multi_wa.use(NUM_B):
                assert router.handle(InboundMessage("wamid-b2", cust_phone, "text", now + timedelta(seconds=11), "hello?", number_id=NUM_B)) == "replied"

            # 4. Human reply coordination on Number A does NOT suppress Number B
            router.note_human_outbound(cust_phone, now + timedelta(seconds=15), number_id=NUM_A)
            assert router.coordinator.human_replied_since(repo, CID, cust_phone, now + timedelta(seconds=12), number_id=NUM_A) is True
            assert router.coordinator.human_replied_since(repo, CID, cust_phone, now + timedelta(seconds=12), number_id=NUM_B) is False

            # 5. Arun assigns hot lead -> AI continues on Number A once resumed; post-assignment handoff notifies Exec + BM
            assign_res = client.post(
                f"/api/v1/{CID}/opportunities/assign-hot",
                json={
                    "phone": cust_phone,
                    "source_number_id": NUM_A,
                    "vehicle_id": "YD-FORT-1",
                    "target_exec_username": "exec_rahul",
                    "idempotency_key": "p42-idem-1",
                },
                headers={"Authorization": f"Bearer {tok_arun}"},
            )
            assert assign_res.status_code == 200
            opp = assign_res.json()["opportunity"]

            wa_log.clear()
            handoff.handle(cust_obj, HandoffRequest("discount", "Needs best price"), number_id=NUM_A)
            notified_phones = {to for _, to, _ in wa_log}
            assert "+919000000301" in notified_phones  # Rahul (assigned exec)
            assert "+919000000201" in notified_phones  # Binu (Cochin BM)
            assert "+919000000202" not in notified_phones  # Calicut BM excluded

            # 6. Duplicate cross-number assignment for same customer + vehicle is blocked (409) without leaking conversation
            dup_cross = client.post(
                f"/api/v1/{CID}/opportunities/assign-hot",
                json={
                    "phone": cust_phone,
                    "source_number_id": NUM_B,
                    "vehicle_id": "YD-FORT-1",
                    "target_exec_username": "exec_nikhil",
                    "idempotency_key": "p42-idem-2",
                },
                headers={"Authorization": f"Bearer {tok_maya}"},
            )
            assert dup_cross.status_code == 409

            # 7. Approved reassignment: original MM (Arun) and responsible BM (Cochin) allowed; Maya, Calicut BM, Rahul denied
            assert client.post(
                f"/api/v1/{CID}/opportunities/{opp['lead_id']}/reassign",
                json={"target_exec_username": "exec_nikhil", "reason": "Maya shouldn't"},
                headers={"Authorization": f"Bearer {tok_maya}"},
            ).status_code == 403
            assert client.post(
                f"/api/v1/{CID}/opportunities/{opp['lead_id']}/reassign",
                json={"target_exec_username": "exec_nikhil", "reason": "Wrong branch BM"},
                headers={"Authorization": f"Bearer {tok_bm_calicut}"},
            ).status_code == 403
            assert client.post(
                f"/api/v1/{CID}/opportunities/{opp['lead_id']}/reassign",
                json={"target_exec_username": "exec_nikhil", "reason": "Exec shouldn't"},
                headers={"Authorization": f"Bearer {tok_rahul}"},
            ).status_code == 403
            assert client.post(
                f"/api/v1/{CID}/opportunities/{opp['lead_id']}/reassign",
                json={"target_exec_username": "exec_nikhil", "reason": "MM reassigns to Nikhil"},
                headers={"Authorization": f"Bearer {tok_arun}"},
            ).status_code == 200

            # 8. AlertEngine uses originating number_id and ignores unresolved origins
            repo.set_conversation_paused_v2(CID, NUM_A, cust_phone, False, at=now)
            repo.create_requirement(Requirement(CID, cust_phone, now - timedelta(hours=1), now + timedelta(days=30), make="Hyundai", model="Creta", number_id=NUM_B))
            repo.create_requirement(Requirement(CID, cust_phone, now - timedelta(hours=1), now + timedelta(days=30), make="Maruti", model="Swift", number_id=""))
            wa_log.clear()
            from app.inventory.base import Car
            from app.inventory.mock_adapter import MockInventoryAdapter
            creta = Car(id="CR-1", make="Hyundai", model="Creta", year=2023, price=1500000, km=10000, fuel="petrol", location="Calicut", status="available")
            swift = Car(id="SW-1", make="Maruti", model="Swift", year=2022, price=600000, km=15000, fuel="petrol", location="Cochin", status="available")
            class _FakePhotos:
                def media_id(self, car) -> str:
                    return f"media-{car.id}"

            eng = AlertEngine(cfg, repo, lambda: MockInventoryAdapter([creta, swift]), multi_wa, FixedClock(now), photos=lambda: _FakePhotos())
            rep = eng.run_for_car(creta)
            assert rep.sent == 1
            assert any(nid == NUM_B and to == cust_phone for nid, to, _ in wa_log)
            # Empty/unknown origin in multi-number v6 does NOT fall back to NUM_A
            wa_log.clear()
            rep2 = eng.run_for_car(swift)
            assert rep2.sent == 0
            assert rep2.skipped.get("unresolved whatsapp account", 0) >= 1

        # 9. client.yaml has no sales_manager role
        assert cfg.organization.role_config("sales_manager") is None
    finally:
        repo.close()
