from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from app.alerts.engine import AlertEngine
from app.core.client_config import load_client_config
from app.core.clock import FixedClock
from app.dashboard.auth import Sessions
from app.dashboard.service import DashboardService
from app.inventory import Car
from app.main import create_app
from app.runtime import Runtime
from app.scheduler import run_jobs_once
from app.settings import SecretNotFound, get_settings
from app.storage.models import Customer, Rating, StaffUser
from app.storage.sqlite_repo import SQLiteRepository

NOW = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)
CID = "truechoice"
CLIENTS_DIR = Path(__file__).resolve().parents[2] / "clients"


class _Secrets:
    def get(self, name: str) -> str:
        if name == "truechoice/dashboard_password":
            return "boss-pass"
        raise SecretNotFound(name)


class _FakeWhatsApp:
    def __init__(self) -> None:
        self.sent_templates: list[tuple[str, str, str, list[str]]] = []
        self.sent_texts: list[tuple[str, str]] = []
        self._seq = 0

    def send_template(self, to: str, template_name: str, language: str, params: list[str], *, header_image_id=None) -> str:
        self._seq += 1
        self.sent_templates.append((to, template_name, language, list(params)))
        return f"wamid.tpl.{self._seq}"

    def send_text(self, to: str, text: str) -> str:
        self._seq += 1
        self.sent_texts.append((to, text))
        return f"wamid.txt.{self._seq}"


class _EmptyInventory:
    def list_all_cars(self) -> list[Car]:
        return []


def _csrf_client(raw_client: TestClient, secret: str):
    sessions = Sessions(secret)

    class _Wrapped:
        def post(self, url: str, *, data=None, **kw):
            if "/login" not in url and "/api/" not in url and "json" not in kw:
                ck = raw_client.cookies.get("tc_session")
                u = sessions.read(ck, CID) if ck else None
                if u:
                    data = {**(data or {}), "csrf_token": sessions.csrf_token(ck, CID, u)}
            return raw_client.post(url, data=data, **kw)

        def __getattr__(self, name: str):
            return getattr(raw_client, name)

    return _Wrapped()


def test_retry_scheduled_at_plus_2h(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "p6c-secret")
    get_settings.cache_clear()

    repo = SQLiteRepository(tmp_path / "p6c_2h.sqlite3", lead_key_secret="p6c-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "p6c-secret")
        boss = StaffUser(CID, "admin", "Boss", NOW, role="admin")
        svc.add_salesman(boss, "mm1", "Maya", "1111", "Cochin", role="marketing_manager")

        phone_retry = "+919877720001"
        phone_warm = "+919877720002"
        repo.save_customer(Customer(CID, phone_retry, NOW, name="RetryLead"))
        repo.save_customer(Customer(CID, phone_warm, NOW, name="PlainWarm"))
        repo.save_rating(Rating(CID, phone_retry, NOW - timedelta(hours=4), temp="warm", reason="Creta", showroom="Cochin"))
        repo.save_rating(Rating(CID, phone_warm, NOW, temp="warm", reason="Swift", showroom="Cochin"))
        key_retry = svc.key(phone_retry)

        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))
        with TestClient(create_app(rt), follow_redirects=False) as raw_client:
            client = _csrf_client(raw_client, "p6c-secret")
            assert client.post(f"/d/{CID}/login", data={"username": "mm1", "pin": "1111"}).status_code == 303

            resp = client.post(f"/d/{CID}/lead/{key_retry}/update", data={"call_outcome": "no_answer"})
            assert resp.status_code == 303

            r = repo.get_rating(CID, phone_retry)
            assert r.call_attempts == 1
            assert r.next_retry_at == NOW + timedelta(hours=2)
            assert r.follow_up_at == NOW + timedelta(hours=2)

            lead_html = client.get(f"/d/{CID}/lead/{key_retry}").text
            assert "Attempt 1 of 3" in lead_html

            # Log 2nd failure (busy) and simulate time past next_retry_at -> due retry appears before plain warm
            resp2 = client.post(f"/d/{CID}/lead/{key_retry}/update", data={"call_outcome": "busy"})
            assert resp2.status_code == 303
            r2 = repo.get_rating(CID, phone_retry)
            assert r2.call_attempts == 2
            # Move next_retry_at into the past so it is due/overdue now
            r2.next_retry_at = NOW - timedelta(minutes=10)
            repo.save_rating(r2)

            queue_html = client.get(f"/d/{CID}/leads?tab=warm").text
            assert "Attempt 2 of 3" in queue_html
            assert "Overdue" in queue_html
            assert queue_html.index("RetryLead") < queue_html.index("PlainWarm")
    finally:
        repo.close()


def test_template_sent_only_on_first_no_answer(tmp_path: Path):
    repo = SQLiteRepository(tmp_path / "p6c_tpl.sqlite3", lead_key_secret="p6c-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "p6c-secret")
        mm = StaffUser(CID, "mm1", "Maya", NOW, role="marketing_manager",
                       allowed_sections=list(cfg.organization.roles[1].sections),
                       capabilities=list(cfg.organization.roles[1].capabilities))

        # Customer outside 24h window -> receives tc_tried_calling template on 1st no-answer
        phone1 = "+919877720011"
        repo.save_customer(Customer(
            CID, phone1, NOW - timedelta(days=5), name="Rohan",
            consent=True, consent_source="chat", consent_at=NOW - timedelta(days=5),
            last_inbound_at=NOW - timedelta(hours=30),
        ))
        repo.save_rating(Rating(CID, phone1, NOW, temp="warm", reason="Creta", showroom="Cochin"))
        svc.update(mm, svc.key(phone1), temp=None, stage=None, comment="", follow_up=None, call_outcome="no_answer")

        # Customer inside 24h window -> receives normal session text instead of template
        phone2 = "+919877720012"
        repo.save_customer(Customer(
            CID, phone2, NOW - timedelta(days=1), name="Meera",
            consent=True, consent_source="chat", consent_at=NOW - timedelta(days=1),
            last_inbound_at=NOW - timedelta(hours=2),
        ))
        repo.save_rating(Rating(CID, phone2, NOW, temp="warm", reason="Baleno", showroom="Cochin"))
        svc.update(mm, svc.key(phone2), temp=None, stage=None, comment="", follow_up=None, call_outcome="busy")

        fake_wa = _FakeWhatsApp()
        engine = AlertEngine(cfg, repo, lambda: _EmptyInventory(), fake_wa, FixedClock(NOW))
        sent = engine.process_call_retries()
        assert sent == 2
        assert len(fake_wa.sent_templates) == 1
        assert fake_wa.sent_templates[0][0] == phone1
        assert fake_wa.sent_templates[0][1] == "tc_tried_calling"
        assert fake_wa.sent_templates[0][3] == ["Rohan", "Creta"]

        assert len(fake_wa.sent_texts) == 1
        assert fake_wa.sent_texts[0][0] == phone2
        assert "tried calling you about the Baleno" in fake_wa.sent_texts[0][1]

        # 2nd no-answer must NOT send another template or message
        svc.update(mm, svc.key(phone1), temp=None, stage=None, comment="", follow_up=None, call_outcome="no_answer")
        assert engine.process_call_retries() == 0
        assert len(fake_wa.sent_templates) == 1
    finally:
        repo.close()


def test_three_failures_go_to_nurture_and_removed_from_queue(tmp_path: Path):
    repo = SQLiteRepository(tmp_path / "p6c_nurture.sqlite3", lead_key_secret="p6c-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "p6c-secret")
        mm = StaffUser(CID, "mm1", "Maya", NOW, role="marketing_manager",
                       allowed_sections=list(cfg.organization.roles[1].sections),
                       capabilities=list(cfg.organization.roles[1].capabilities))

        phone = "+919877720021"
        repo.save_customer(Customer(CID, phone, NOW, name="ThreeStrikes"))
        repo.save_rating(Rating(CID, phone, NOW, temp="warm", reason="Swift", showroom="Cochin"))
        key = svc.key(phone)

        for outcome in ("no_answer", "busy", "switched_off"):
            svc.update(mm, key, temp=None, stage=None, comment="", follow_up=None, call_outcome=outcome)

        r = repo.get_rating(CID, phone)
        assert r.call_attempts == 3
        assert r.stage == "nurture"
        assert r.next_retry_at is None
        assert r.follow_up_at is None

        cards, counts = svc.board(mm, "warm")
        assert counts["warm"] == 0 and cards == []

        acts = repo.list_activity(CID, phone, limit=10)
        assert any("moved to Nurture" in a.text for a in acts)
    finally:
        repo.close()


def test_connected_resets_attempt_counter(tmp_path: Path):
    repo = SQLiteRepository(tmp_path / "p6c_reset.sqlite3", lead_key_secret="p6c-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "p6c-secret")
        mm = StaffUser(CID, "mm1", "Maya", NOW, role="marketing_manager",
                       allowed_sections=list(cfg.organization.roles[1].sections),
                       capabilities=list(cfg.organization.roles[1].capabilities))

        phone = "+919877720031"
        repo.save_customer(Customer(CID, phone, NOW, name="ConnectedLead"))
        repo.save_rating(Rating(CID, phone, NOW, temp="warm", reason="Nexon", showroom="Cochin"))
        key = svc.key(phone)

        svc.update(mm, key, temp=None, stage=None, comment="", follow_up=None, call_outcome="no_answer")
        svc.update(mm, key, temp=None, stage=None, comment="", follow_up=None, call_outcome="busy")
        assert repo.get_rating(CID, phone).call_attempts == 2

        svc.update(mm, key, temp=None, stage=None, comment="", follow_up=None, call_outcome="connected")
        r = repo.get_rating(CID, phone)
        assert r.call_attempts == 0
        assert r.next_retry_at is None
    finally:
        repo.close()


def test_no_double_send_with_two_scheduler_runs(tmp_path: Path):
    repo = SQLiteRepository(tmp_path / "p6c_sched.sqlite3", lead_key_secret="p6c-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "p6c-secret")
        mm = StaffUser(CID, "mm1", "Maya", NOW, role="marketing_manager",
                       allowed_sections=list(cfg.organization.roles[1].sections),
                       capabilities=list(cfg.organization.roles[1].capabilities))

        phone = "+919877720041"
        repo.save_customer(Customer(CID, phone, NOW - timedelta(days=3), name="SchedUser", consent=True, consent_source="chat", consent_at=NOW - timedelta(days=3)))
        repo.save_rating(Rating(CID, phone, NOW, temp="warm", reason="Seltos", showroom="Cochin"))
        svc.update(mm, svc.key(phone), temp=None, stage=None, comment="", follow_up=None, call_outcome="no_answer")

        fake_wa = _FakeWhatsApp()
        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))
        rt.clients[CID].alerts = AlertEngine(cfg, repo, lambda: _EmptyInventory(), fake_wa, FixedClock(NOW))

        run_jobs_once(rt)
        run_jobs_once(rt)
        assert len(fake_wa.sent_templates) == 1
    finally:
        repo.close()


def test_opted_out_customer_gets_no_template(tmp_path: Path):
    repo = SQLiteRepository(tmp_path / "p6c_optout.sqlite3", lead_key_secret="p6c-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "p6c-secret")
        mm = StaffUser(CID, "mm1", "Maya", NOW, role="marketing_manager",
                       allowed_sections=list(cfg.organization.roles[1].sections),
                       capabilities=list(cfg.organization.roles[1].capabilities))

        phone = "+919877720051"
        repo.save_customer(Customer(CID, phone, NOW - timedelta(days=3), name="OptOutUser", consent=True, opted_out_at=NOW - timedelta(days=1)))
        repo.save_rating(Rating(CID, phone, NOW, temp="warm", reason="Creta", showroom="Cochin"))
        svc.update(mm, svc.key(phone), temp=None, stage=None, comment="", follow_up=None, call_outcome="no_answer")

        fake_wa = _FakeWhatsApp()
        engine = AlertEngine(cfg, repo, lambda: _EmptyInventory(), fake_wa, FixedClock(NOW))
        assert engine.process_call_retries() == 0
        assert fake_wa.sent_templates == []
        assert fake_wa.sent_texts == []
    finally:
        repo.close()


def test_call_hours_moves_retry_and_queues_template_until_opening(tmp_path: Path):
    # Saturday 2026-12-05 18:00 IST = 12:30 UTC
    sat_18_ist = datetime(2026, 12, 5, 12, 30, tzinfo=timezone.utc)
    # Monday 2026-12-07 09:30 IST = 04:00 UTC
    mon_0930_ist = datetime(2026, 12, 7, 4, 0, tzinfo=timezone.utc)

    repo = SQLiteRepository(tmp_path / "p6c_hours.sqlite3", lead_key_secret="p6c-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        clock = FixedClock(sat_18_ist)
        svc = DashboardService(cfg, repo, clock, "p6c-secret")
        mm = StaffUser(CID, "mm1", "Maya", sat_18_ist, role="marketing_manager",
                       allowed_sections=list(cfg.organization.roles[1].sections),
                       capabilities=list(cfg.organization.roles[1].capabilities))

        phone = "+919877720061"
        repo.save_customer(Customer(CID, phone, sat_18_ist - timedelta(days=3), name="SatUser", consent=True, consent_source="chat", consent_at=sat_18_ist - timedelta(days=3)))
        repo.save_rating(Rating(CID, phone, sat_18_ist, temp="warm", reason="Creta", showroom="Cochin"))
        svc.update(mm, svc.key(phone), temp=None, stage=None, comment="", follow_up=None, call_outcome="no_answer")

        # +2h would be Saturday 20:00 IST (outside 09:30-19:00) and Sunday is closed -> Monday 09:30 IST
        r = repo.get_rating(CID, phone)
        assert r.next_retry_at == mon_0930_ist

        # Outside call_hours (Saturday 20:00 IST), template is queued, not sent
        clock.set(sat_18_ist + timedelta(hours=2))
        fake_wa = _FakeWhatsApp()
        engine = AlertEngine(cfg, repo, lambda: _EmptyInventory(), fake_wa, clock)
        assert engine.process_call_retries() == 0
        assert fake_wa.sent_templates == []

        # At Monday 09:30 IST opening, queued template sends
        clock.set(mon_0930_ist)
        assert engine.process_call_retries() == 1
        assert len(fake_wa.sent_templates) == 1
        assert fake_wa.sent_templates[0][1] == "tc_tried_calling"
    finally:
        repo.close()


def test_first_no_answer_sends_immediately_via_background_task_and_no_double_send(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "p6c-secret")
    get_settings.cache_clear()

    repo = SQLiteRepository(tmp_path / "p6c_bg.sqlite3", lead_key_secret="p6c-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "p6c-secret")
        boss = StaffUser(CID, "admin", "Boss", NOW, role="admin")
        svc.add_salesman(boss, "mm1", "Maya", "1111", "Cochin", role="marketing_manager")

        phone = "+919877720071"
        repo.save_customer(Customer(CID, phone, NOW - timedelta(days=3), name="BgUser", consent=True, consent_source="chat", consent_at=NOW - timedelta(days=3)))
        repo.save_rating(Rating(CID, phone, NOW, temp="warm", reason="Creta", showroom="Cochin"))
        key = svc.key(phone)

        fake_wa = _FakeWhatsApp()
        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))
        rt.clients[CID].alerts = AlertEngine(cfg, repo, lambda: _EmptyInventory(), fake_wa, FixedClock(NOW))

        with TestClient(create_app(rt), follow_redirects=False) as raw_client:
            client = _csrf_client(raw_client, "p6c-secret")
            assert client.post(f"/d/{CID}/login", data={"username": "mm1", "pin": "1111"}).status_code == 303

            resp = client.post(f"/d/{CID}/lead/{key}/update", data={"call_outcome": "no_answer"})
            assert resp.status_code == 303
            # BackgroundTasks ran during request lifecycle and sent immediately
            assert len(fake_wa.sent_templates) == 1
            assert fake_wa.sent_templates[0][1] == "tc_tried_calling"

            # Scheduler fallback afterward must NOT double-send
            run_jobs_once(rt)
            assert len(fake_wa.sent_templates) == 1
    finally:
        repo.close()


def test_tried_calling_is_service_message_ignores_and_excludes_marketing_cooldown(tmp_path: Path):
    from app.storage.models import AlertLog, Requirement

    class _MatchInv:
        def __init__(self, car: Car) -> None:
            self._car = car

        def list_all_cars(self) -> list[Car]:
            return [self._car]

        def get_car(self, car_id: str) -> Car | None:
            return self._car if car_id == self._car.id else None

    class _Photos:
        def media_id(self, car: Car) -> str:
            return f"media-{car.id}"

    repo = SQLiteRepository(tmp_path / "p6c_srv.sqlite3", lead_key_secret="p6c-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "p6c-secret")
        mm = StaffUser(CID, "mm1", "Maya", NOW, role="marketing_manager",
                       allowed_sections=list(cfg.organization.roles[1].sections),
                       capabilities=list(cfg.organization.roles[1].capabilities))

        phone = "+919877720081"
        repo.save_customer(Customer(CID, phone, NOW - timedelta(days=5), name="SvcUser", consent=True, consent_source="chat", consent_at=NOW - timedelta(days=5)))
        repo.save_rating(Rating(CID, phone, NOW, temp="warm", reason="Creta", showroom="Cochin"))
        # Prior marketing alert 1 day ago (within 3-day marketing cooldown)
        repo.claim_alert(AlertLog(CID, phone, "TC-OLD", "req:old", "match", NOW - timedelta(days=1), batch_id="b-old"))
        repo.mark_alert(CID, phone, "TC-OLD", "sent", at=NOW - timedelta(days=1), wa_message_id="wamid.old")

        svc.update(mm, svc.key(phone), temp=None, stage=None, comment="", follow_up=None, call_outcome="no_answer")
        car = Car(id="TC-NEW", make="Hyundai", model="Creta", variant="SX", year=2022, price=850000,
                  fuel="petrol", transmission="automatic", km=20000, color="White", owners=1,
                  location="Cochin", status="available", listed_on=NOW.date())
        fake_wa = _FakeWhatsApp()
        engine = AlertEngine(cfg, repo, lambda: _MatchInv(car), fake_wa, FixedClock(NOW), photos=lambda: _Photos())

        # Service message is NOT blocked by 3-day marketing cooldown
        assert engine.process_call_retries() == 1
        assert len(fake_wa.sent_templates) == 1
        assert fake_wa.sent_templates[0][1] == "tc_tried_calling"

        # Conversely, a fresh marketing alert (without prior marketing alert) is NOT blocked by tried_calling
        phone2 = "+919877720082"
        repo.save_customer(Customer(CID, phone2, NOW - timedelta(days=5), name="SvcUser2", consent=True, consent_source="chat", consent_at=NOW - timedelta(days=5)))
        repo.save_rating(Rating(CID, phone2, NOW, temp="warm", reason="Creta", showroom="Cochin"))
        repo.create_requirement(Requirement(
            client_id=CID, phone=phone2, created_at=NOW - timedelta(days=5),
            expires_at=NOW + timedelta(days=85), make="Hyundai", model="Creta", status="active",
        ))
        svc.update(mm, svc.key(phone2), temp=None, stage=None, comment="", follow_up=None, call_outcome="no_answer")
        assert engine.process_call_retries() == 1
        r_car = engine.run_for_car(car)
        assert r_car.sent == 1
    finally:
        repo.close()


def test_inbound_message_from_nurture_reopens_to_follow_up_and_resets_attempts(tmp_path: Path):
    from app.agent import AgentReply
    from app.conversation.router import MessageRouter
    from app.whatsapp.parse import InboundMessage

    class _FakeAgent:
        def handle(self, phone: str, text: str, **kw):
            return AgentReply(text="Welcome back!", language="en")

    class _WaWithRead(_FakeWhatsApp):
        def mark_read(self, message_id: str, *, typing: bool = False) -> None:
            return None

    repo = SQLiteRepository(tmp_path / "p6c_reopen.sqlite3", lead_key_secret="p6c-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        phone = "+919877720091"
        repo.save_customer(Customer(CID, phone, NOW - timedelta(days=5), name="NurtureLead"))
        repo.save_rating(Rating(
            CID, phone, NOW - timedelta(days=2), temp="warm", reason="Creta",
            showroom="Cochin", stage="nurture", call_attempts=3,
        ))
        router = MessageRouter(cfg, repo, lambda: _FakeAgent(), _WaWithRead(), FixedClock(NOW))
        outcome = router.handle(InboundMessage(
            id="wamid.in.nurture1", phone=phone, type="text", timestamp=NOW,
            text="Hi, is Creta still available?", profile_name="NurtureLead",
        ))
        assert outcome == "replied"
        r = repo.get_rating(CID, phone)
        assert r.stage == "follow_up"
        assert r.call_attempts == 0
        assert r.next_retry_at is None
        acts = repo.list_activity(CID, phone, limit=5)
        assert any("reopened from Nurture to Follow-up" in a.text for a in acts)
    finally:
        repo.close()


def test_earlier_manual_follow_up_not_overwritten_by_later_auto_retry(tmp_path: Path):
    repo = SQLiteRepository(tmp_path / "p6c_fu.sqlite3", lead_key_secret="p6c-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "p6c-secret")
        mm = StaffUser(CID, "mm1", "Maya", NOW, role="marketing_manager",
                       allowed_sections=list(cfg.organization.roles[1].sections),
                       capabilities=list(cfg.organization.roles[1].capabilities))

        phone = "+919877720101"
        manual_fu = NOW + timedelta(minutes=30)
        repo.save_customer(Customer(CID, phone, NOW, name="ManualFuLead"))
        repo.save_rating(Rating(
            CID, phone, NOW, temp="warm", reason="Creta", showroom="Cochin", follow_up_at=manual_fu,
        ))

        svc.update(mm, svc.key(phone), temp=None, stage=None, comment="", follow_up=None, call_outcome="no_answer")
        r = repo.get_rating(CID, phone)
        assert r.next_retry_at == NOW + timedelta(hours=2)
        assert r.follow_up_at == manual_fu
    finally:
        repo.close()
