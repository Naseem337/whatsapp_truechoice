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
