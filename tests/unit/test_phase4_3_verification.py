"""Phase 4.3: Final Security, AI Integration & Existing CRM Verification Gate."""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.agent.tools import HandoffRequest
from app.alerts.engine import AlertEngine
from app.core.client_config import WhatsAppNumber, load_client_config
from app.core.clock import FixedClock
from app.dashboard.auth import hash_pin
from app.dashboard.authz import UNRESOLVED_NUMBER_ID, AuthPolicy
from app.dashboard.events import EventBus
from app.handoff.handoff import HandoffService
from app.inventory.base import Car
from app.inventory.mock_adapter import MockInventoryAdapter
from app.main import create_app
from app.providers.llm.mock import MockLLM
from app.runtime import Runtime
from app.settings import SecretResolver, get_settings
from app.storage.migrations_v2 import backup_and_verify, run_v2_migrations
from app.storage.migrations_v3 import run_v3_migrations
from app.storage.migrations_v4 import run_v4_migrations
from app.storage.migrations_v5 import run_v5_migrations
from app.storage.migrations_v6 import run_v6_migrations
from app.storage.models import Customer, Message, Rating, Requirement, StaffUser, YardCar
from app.storage.sqlite_repo import SQLiteRepository
from app.whatsapp.client import MultiWhatsApp
from app.whatsapp.parse import InboundMessage

CID = "truechoice"
CLIENTS_DIR = Path("clients")
NUM_A = "111111111111111"
NUM_B = "222222222222222"
NUM_RETIRED = "999999999999999"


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


def _setup_v6(tmp_path: Path, *, seed_accounts: bool = True) -> tuple[Path, SQLiteRepository]:
    db_path = tmp_path / "p43.sqlite3"
    now = _now()
    repo = SQLiteRepository(db_path, lead_key_secret="p43-secret")
    repo.save_staff(StaffUser(CID, "admin", "Admin", now, role="admin", pin_hash=hash_pin("boss-pass"), showroom="Makkaraparamba"))
    repo.save_staff(StaffUser(CID, "mm_arun", "Arun MM", now, role="marketing_manager", pin_hash=hash_pin("1111"), showroom="Makkaraparamba", phone="+919000000101"))
    repo.save_staff(StaffUser(CID, "mm_maya", "Maya MM", now, role="marketing_manager", pin_hash=hash_pin("1112"), showroom="Makkaraparamba", phone="+919000000102"))
    repo.save_staff(StaffUser(CID, "mm_charlie", "Charlie MM", now, role="marketing_manager", pin_hash=hash_pin("1113"), showroom="Makkaraparamba", phone="+919000000103"))
    repo.save_staff(StaffUser(CID, "bm_cochin", "Binu BM", now, role="branch_manager", pin_hash=hash_pin("2221"), showroom="Cochin", phone="+919000000201"))
    repo.save_staff(StaffUser(CID, "bm_calicut", "Kiran BM", now, role="branch_manager", pin_hash=hash_pin("2222"), showroom="Calicut", phone="+919000000202"))
    repo.save_staff(StaffUser(CID, "exec_rahul", "Rahul Exec", now, role="sales_executive", pin_hash=hash_pin("3331"), showroom="Cochin", phone="+919000000301"))
    repo.save_staff(StaffUser(CID, "exec_nikhil", "Nikhil Exec", now, role="sales_executive", pin_hash=hash_pin("3332"), showroom="Cochin", phone="+919000000302"))
    repo.save_staff(StaffUser(CID, "exec_inactive", "Inactive Exec", now, role="sales_executive", pin_hash=hash_pin("3339"), showroom="Cochin", active=False, phone="+919000000309"))
    repo.close()

    run_v2_migrations(db_path)
    run_v3_migrations(db_path)
    run_v4_migrations(db_path)
    run_v5_migrations(db_path)
    run_v6_migrations(db_path)
    repo2 = SQLiteRepository(db_path, lead_key_secret="p43-secret")
    if seed_accounts:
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


def test_qualification_uniqueness_manual_override_api_security_and_ai_continuation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SESSION_SECRET", "p43-secret")
    get_settings.cache_clear()

    db_path, repo = _setup_v6(tmp_path)
    now = _now()
    try:
        admin_ctx = AuthPolicy.context_from_user(StaffUser(CID, "admin", "Admin", now, role="admin"))
        repo.assign_whatsapp_number_strict(admin_ctx, CID, NUM_A, "mm_arun", at=now)
        # NUM_B intentionally left unassigned initially to test unassigned qualification uniqueness
        repo.save_yard_car(YardCar(CID, "YD-FORT-1", "Cochin", "Toyota", "Fortuner", 2022, "diesel", 3200000, "bm_cochin", now, status="available"))
        repo.save_yard_car(YardCar(CID, "YD-RES-2", "Cochin", "Maruti", "Swift", 2022, "petrol", 650000, "bm_cochin", now, status="reserved"))

        cust_phone = "+919847066666"
        repo.save_customer(Customer(CID, cust_phone, now, name="Niyas", consent=True, last_inbound_at=now))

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
        llm = MockLLM([
            MockLLM.tool("search_cars", make="Toyota", model="Fortuner"),
            MockLLM.text("We have a 2022 Toyota Fortuner at Cochin."),
            MockLLM.text("Yes, automatic transmission is available."),
            MockLLM.text("It comes with full service history."),
            MockLLM.text("You can visit anytime today."),
            MockLLM.text("Happy to help after resume!"),
            MockLLM.text("Unassigned account reply."),
            MockLLM.text("Repeated unassigned reply."),
        ])
        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(now), llm=llm)
        rt.clients[CID].whatsapp = multi_wa  # type: ignore[misc]
        router = rt.clients[CID].router

        # 1. Repeated turns on unassigned NUM_B -> 1 qualification row, no fabricated MM attribution
        with multi_wa.use(NUM_B):
            assert router.handle(InboundMessage("m-b1", cust_phone, "text", now, "Looking for Swift", number_id=NUM_B)) == "replied"
            assert router.handle(InboundMessage("m-b2", cust_phone, "text", now + timedelta(seconds=1), "Tell me more", number_id=NUM_B)) == "replied"
        with repo._lock:
            b_quals = repo._connection.execute(
                "SELECT * FROM conversation_qualifications WHERE client_id=? AND number_id=? AND phone=?",
                (CID, NUM_B, cust_phone),
            ).fetchall()
        assert len(b_quals) == 1
        assert b_quals[0]["assignment_id"] == "" and b_quals[0]["responsible_mm_employee_id"] == ""

        # 2. AI recommends Fortuner on NUM_A (cold/warm) -> NOT treated as confirmed vehicle_id, no opportunity auto-created
        with multi_wa.use(NUM_A):
            assert router.handle(InboundMessage("m-a1", cust_phone, "text", now + timedelta(seconds=2), "Fortuner details?", number_id=NUM_A)) == "replied"
        with repo._lock:
            a_qual = repo._connection.execute(
                "SELECT * FROM conversation_qualifications WHERE client_id=? AND number_id=? AND phone=?",
                (CID, NUM_A, cust_phone),
            ).fetchone()
        assert a_qual is not None
        assert a_qual["interested_vehicle_id"] == ""
        assert "YD-FORT-1" in json.loads(a_qual["recommended_vehicle_ids"])

        with TestClient(create_app(rt)) as client:
            tok_arun = client.post(f"/api/v1/{CID}/auth/login", json={"username": "mm_arun", "pin": "1111"}).json()["token"]
            tok_maya = client.post(f"/api/v1/{CID}/auth/login", json={"username": "mm_maya", "pin": "1112"}).json()["token"]
            tok_bm = client.post(f"/api/v1/{CID}/auth/login", json={"username": "bm_cochin", "pin": "2221"}).json()["token"]
            tok_rahul = client.post(f"/api/v1/{CID}/auth/login", json={"username": "exec_rahul", "pin": "3331"}).json()["token"]
            tok_admin = client.post(f"/api/v1/{CID}/auth/login", json={"username": "admin", "pin": "boss-pass"}).json()["token"]

            # Qualification API security checks
            assert client.get(f"/api/v1/{CID}/qualifications", headers={"Authorization": f"Bearer {tok_bm}"}).status_code == 403
            assert client.get(f"/api/v1/{CID}/qualifications", headers={"Authorization": f"Bearer {tok_rahul}"}).status_code == 403
            assert client.get(f"/api/v1/{CID}/qualifications?number_id={NUM_B}", headers={"Authorization": f"Bearer {tok_arun}"}).status_code == 403
            assert client.post(
                f"/api/v1/{CID}/qualifications/override",
                json={"number_id": NUM_A, "phone": cust_phone, "temperature": "invalid"},
                headers={"Authorization": f"Bearer {tok_arun}"},
            ).status_code == 400
            assert client.post(
                f"/api/v1/{CID}/qualifications/override",
                json={"number_id": NUM_A, "phone": cust_phone, "temperature": "hot", "reason": "Maya blocked"},
                headers={"Authorization": f"Bearer {tok_maya}"},
            ).status_code == 403

            # Manual override by Arun -> audited, and subsequent AI turn does NOT overwrite manual override
            ov = client.post(
                f"/api/v1/{CID}/qualifications/override",
                json={"number_id": NUM_A, "phone": cust_phone, "temperature": "hot", "reason": "Confirmed buyer"},
                headers={"Authorization": f"Bearer {tok_arun}"},
            )
            assert ov.status_code == 200 and ov.json()["qualification"]["source"] == "manual"

            # Reserved car excluded from eligible inventory & rejected on assign-hot
            elig = client.get(f"/api/v1/{CID}/inventory/eligible", headers={"Authorization": f"Bearer {tok_arun}"}).json()["vehicles"]
            assert not any(v["vehicle_id"] == "YD-RES-2" for v in elig)
            assert client.post(
                f"/api/v1/{CID}/opportunities/assign-hot",
                json={"phone": cust_phone, "source_number_id": NUM_A, "vehicle_id": "YD-RES-2", "target_exec_username": "exec_rahul"},
                headers={"Authorization": f"Bearer {tok_arun}"},
            ).status_code == 400

            # Arun assigns Fortuner -> creates opportunity, vehicle remains available (not auto-reserved)
            res = client.post(
                f"/api/v1/{CID}/opportunities/assign-hot",
                json={"phone": cust_phone, "source_number_id": NUM_A, "vehicle_id": "YD-FORT-1", "target_exec_username": "exec_rahul", "idempotency_key": "p43-1"},
                headers={"Authorization": f"Bearer {tok_arun}"},
            )
            assert res.status_code == 200
            opp = res.json()["opportunity"]
            assert repo.get_yard_car(CID, "YD-FORT-1").status == "available"  # type: ignore[union-attr]

            # 3. AI continues after assignment & after reassignment (using NUM_A)
            wa_log.clear()
            with multi_wa.use(NUM_A):
                assert router.handle(InboundMessage("m-a2", cust_phone, "text", now + timedelta(seconds=10), "Is it automatic?", number_id=NUM_A)) == "replied"
            assert any(nid == NUM_A and to == cust_phone for nid, to, _ in wa_log)

            assert client.post(
                f"/api/v1/{CID}/opportunities/{opp['lead_id']}/reassign",
                json={"target_exec_username": "exec_nikhil", "reason": "Reassign check"},
                headers={"Authorization": f"Bearer {tok_bm}"},
            ).status_code == 200
            with multi_wa.use(NUM_A):
                assert router.handle(InboundMessage("m-a3", cust_phone, "text", now + timedelta(seconds=15), "Service history?", number_id=NUM_A)) == "replied"

            # Manual override still preserved after auto turns
            arun_quals = client.get(f"/api/v1/{CID}/qualifications", headers={"Authorization": f"Bearer {tok_arun}"}).json()["qualifications"]
            assert len(arun_quals) == 1 and arun_quals[0]["source"] == "manual" and arun_quals[0]["temperature"] == "hot"

            # 4. Authorized human takeover via inbox reply pauses NUM_A only; resume-ai resumes NUM_A
            key = client.get(f"/api/v1/{CID}/inbox/conversations", headers={"Authorization": f"Bearer {tok_arun}"}).json()["conversations"][0]["key"]
            assert client.post(
                f"/api/v1/{CID}/inbox/{key}/reply",
                json={"text": "Arun taking over"},
                headers={"Authorization": f"Bearer {tok_arun}"},
            ).status_code == 200
            with multi_wa.use(NUM_A):
                assert router.handle(InboundMessage("m-a4", cust_phone, "text", now + timedelta(seconds=20), "Hello?", number_id=NUM_A)) == "paused"

            # Resume via conversation pause toggle -> AI resumes
            repo.set_conversation_paused_v2(CID, NUM_A, cust_phone, False, at=now + timedelta(seconds=25), reason="manual_resume")
            with multi_wa.use(NUM_A):
                assert router.handle(InboundMessage("m-a5", cust_phone, "text", now + timedelta(seconds=30), "Still open?", number_id=NUM_A)) == "replied"

            # Stale session after reassignment rejected (401)
            repo.assign_whatsapp_number_strict(admin_ctx, CID, NUM_A, "mm_charlie", at=now + timedelta(minutes=5))
            assert client.get(f"/api/v1/{CID}/qualifications", headers={"Authorization": f"Bearer {tok_arun}"}).status_code == 401
            # Admin can still view all qualifications and backup verifies
            assert len(client.get(f"/api/v1/{CID}/qualifications", headers={"Authorization": f"Bearer {tok_admin}"}).json()["qualifications"]) == 2
            b_rep = backup_and_verify(db_path, tmp_path / "backups")
            assert b_rep["integrity"] == "ok"
    finally:
        repo.close()


def test_active_sse_stream_terminates_immediately_on_mid_stream_revocation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercises an actual live async SSE stream (_guarded_stream) and revokes access mid-stream."""
    monkeypatch.setenv("SESSION_SECRET", "p43-sse-sec")
    get_settings.cache_clear()

    _, repo = _setup_v6(tmp_path)
    t0 = _now()
    t1 = t0 + timedelta(minutes=10)
    try:
        admin_ctx = AuthPolicy.context_from_user(StaffUser(CID, "admin", "Admin", t0, role="admin"))
        repo.assign_whatsapp_number_strict(admin_ctx, CID, NUM_A, "mm_arun", at=t0)
        repo.save_customer(Customer(CID, "+919847011111", t0, name="SseCust", number_id=NUM_A))
        cfg = load_client_config(CID, CLIENTS_DIR)
        bus = EventBus()
        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(t0), events=bus)
        app = create_app(rt)

        # Log in as mm_arun through the staff API to get a token, as website B does
        from app.api.staff import inbox_events
        with TestClient(app, follow_redirects=False) as client:
            login = client.post(f"/api/v1/{CID}/auth/login", json={"username": "mm_arun", "pin": "1111"})
            assert login.status_code == 200
            token = login.json()["token"]

        # Simulate active SSE subscriber via the real inbox_events route handler
        from starlette.requests import Request

        scope = {
            "type": "http",
            "method": "GET",
            "path": f"/api/v1/{CID}/inbox/events",
            "headers": [(b"authorization", f"Bearer {token}".encode())],
            "query_string": b"last_event_id=0",
            "app": app,
        }
        async def _receive():
            await asyncio.sleep(30)
            return {"type": "http.disconnect"}

        req = Request(scope, receive=_receive)

        async def _exercise_stream() -> list[str]:
            # 1. Open active stream first (subscribes to EventBus), then publish authorized event on NUM_A
            resp = await inbox_events(req, CID, last_event_id=None, once=0)
            agen = resp.body_iterator
            collected: list[str] = []
            init_chunk = await asyncio.wait_for(agen.__anext__(), timeout=2.0)
            collected.append(init_chunk if isinstance(init_chunk, str) else init_chunk.decode())

            bus.publish(CID, "message.created", {"phone": "+919847011111", "number_id": NUM_A, "text": "Allowed"})
            for _ in range(5):
                chunk = await asyncio.wait_for(agen.__anext__(), timeout=2.0)
                txt = chunk if isinstance(chunk, str) else chunk.decode()
                collected.append(txt)
                if "Allowed" in txt:
                    break

            # 2. Mid-stream revocation: reassign NUM_A from mm_arun -> mm_maya (bumps auth_version & changes assignment)
            repo.assign_whatsapp_number_strict(admin_ctx, CID, NUM_A, "mm_maya", at=t1)

            # 3. Publish another event on NUM_A; active stream MUST terminate without yielding it
            bus.publish(CID, "message.created", {"phone": "+919847011111", "number_id": NUM_A, "text": "Leaked"})
            try:
                nxt = await asyncio.wait_for(agen.__anext__(), timeout=2.0)
                collected.append(nxt if isinstance(nxt, str) else nxt.decode())
            except StopAsyncIteration:
                pass
            return collected

        chunks = asyncio.run(_exercise_stream())
        assert any("Allowed" in c for c in chunks)
        assert not any("Leaked" in c for c in chunks)
    finally:
        repo.close()


def test_concurrent_duplicate_opportunity_assignment_is_safe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SESSION_SECRET", "p43-conc")
    get_settings.cache_clear()

    _, repo = _setup_v6(tmp_path)
    now = _now()
    try:
        admin_ctx = AuthPolicy.context_from_user(StaffUser(CID, "admin", "Admin", now, role="admin"))
        repo.assign_whatsapp_number_strict(admin_ctx, CID, NUM_A, "mm_arun", at=now)
        repo.assign_whatsapp_number_strict(admin_ctx, CID, NUM_B, "mm_maya", at=now)
        repo.save_yard_car(YardCar(CID, "YD-FORT-1", "Cochin", "Toyota", "Fortuner", 2022, "diesel", 3200000, "bm_cochin", now, status="available"))

        cust_phone = "+919847077777"
        repo.save_customer(Customer(CID, cust_phone, now, name="ConcurrentCust", last_inbound_at=now))
        repo.get_or_create_conversation(CID, NUM_A, cust_phone, now)
        repo.get_or_create_conversation(CID, NUM_B, cust_phone, now)

        ctx_arun = AuthPolicy.context_from_user(
            repo.get_staff(CID, "mm_arun"), assigned_number_ids=[NUM_A]
        )
        ctx_maya = AuthPolicy.context_from_user(
            repo.get_staff(CID, "mm_maya"), assigned_number_ids=[NUM_B]
        )

        def _try_assign(ctx, nid: str, idem: str) -> str:
            try:
                opp = repo.assign_hot_lead_from_conversation(
                    ctx,
                    client_id=CID,
                    phone=cust_phone,
                    source_number_id=nid,
                    vehicle_id="YD-FORT-1",
                    vehicle_title="2022 Toyota Fortuner",
                    vehicle_price=3200000,
                    vehicle_branch_name="Cochin",
                    vehicle_status="available",
                    target_exec_username="exec_rahul",
                    idempotency_key=idem,
                    now=now,
                )
                return f"ok:{opp['lead_id']}"
            except Exception as exc:
                return f"err:{type(exc).__name__}"

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_try_assign, ctx_arun, NUM_A, "conc-1")
            f2 = pool.submit(_try_assign, ctx_maya, NUM_B, "conc-2")
            results = sorted([f1.result(), f2.result()])

        assert sum(1 for r in results if r.startswith("ok:")) == 1
        assert sum(1 for r in results if r.startswith("err:")) == 1
    finally:
        repo.close()


def test_legacy_sales_exec_cannot_bypass_canonical_sale_on_v2_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SESSION_SECRET", "p43-legacy")
    get_settings.cache_clear()

    _, repo = _setup_v6(tmp_path)
    now = _now()
    try:
        cust_phone = "+919847088888"
        repo.save_rating(Rating(CID, cust_phone, now, temp="hot", reason="Fortuner", showroom="Cochin", assigned_to="exec_rahul"))
        repo.save_yard_car(YardCar(CID, "YD-FORT-1", "Cochin", "Toyota", "Fortuner", 2022, "diesel", 3200000, "bm_cochin", now, status="available"))

        from app.dashboard.service import DashboardError, DashboardService

        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(now), "p43-secret")
        for uname in ("exec_rahul", "mm_arun", "bm_cochin"):
            staff = repo.get_staff(CID, uname)
            assert staff is not None
            with pytest.raises(DashboardError, match="canonical conversions"):
                svc.sell_lead(staff, svc.key(cust_phone), car_id="YD-FORT-1", sold_price=3150000)
        assert repo.get_yard_car(CID, "YD-FORT-1").status == "available"  # type: ignore[union-attr]
    finally:
        repo.close()
