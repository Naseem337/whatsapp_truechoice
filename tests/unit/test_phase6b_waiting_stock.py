from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from app.alerts.engine import AlertEngine
from app.conversation.router import MessageRouter
from app.core.client_config import load_client_config
from app.core.clock import FixedClock
from app.dashboard.auth import Sessions
from app.dashboard.service import DashboardService
from app.inventory import Car
from app.main import create_app
from app.runtime import Runtime
from app.settings import SecretNotFound, get_settings
from app.storage.models import Customer, Message, Rating, Requirement, StaffUser
from app.storage.sqlite_repo import SQLiteRepository
from app.whatsapp.parse import InboundMessage

NOW = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)  # 15:30 IST (inside send window)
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
        wamid = f"wamid.tpl.{self._seq}"
        self.sent_templates.append((to, template_name, language, list(params)))
        return wamid

    def send_text(self, to: str, text: str) -> str:
        self._seq += 1
        self.sent_texts.append((to, text))
        return f"wamid.txt.{self._seq}"


class _FakeInventory:
    def __init__(self, cars: list[Car]) -> None:
        self._cars = cars

    def list_all_cars(self) -> list[Car]:
        return list(self._cars)

    def get_car(self, car_id: str) -> Car | None:
        return next((c for c in self._cars if c.id == car_id), None)


class _FakePhotos:
    def media_id(self, car: Car) -> str:
        return f"media-{car.id}"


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


def _sample_car(car_id: str = "TC-1001", model: str = "Creta", year: int = 2022, price: int = 850000) -> Car:
    return Car(
        id=car_id,
        make="Hyundai",
        model=model,
        variant="SX",
        year=year,
        price=price,
        fuel="petrol",
        transmission="automatic",
        km=25000,
        color="White",
        owners=1,
        location="Cochin",
        status="available",
        listed_on=NOW.date(),
    )


def test_waiting_stock_and_auto_match_role_access_403_for_executive(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "p6b-secret")
    get_settings.cache_clear()

    repo = SQLiteRepository(tmp_path / "p6b_roles.sqlite3", lead_key_secret="p6b-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "p6b-secret")
        boss = StaffUser(CID, "admin", "Boss", NOW, role="admin")
        svc.add_salesman(boss, "mm1", "Maya", "1111", "Cochin", role="marketing_manager")
        svc.add_salesman(boss, "sm1", "Fariz", "2222", "Cochin", role="sales_manager")
        svc.add_salesman(boss, "se1", "Anil", "3333", "Cochin", role="sales_executive")

        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))
        with TestClient(create_app(rt), follow_redirects=False) as raw_client:
            client = _csrf_client(raw_client, "p6b-secret")

            # Sales executive gets 403 on GET & POST, and no sidebar links
            assert client.post(f"/d/{CID}/login", data={"username": "se1", "pin": "3333"}).status_code == 303
            home_se = client.get(f"/d/{CID}/").text
            assert "/waiting-stock" not in home_se
            assert "/auto-match-log" not in home_se
            assert client.get(f"/d/{CID}/waiting-stock").status_code == 403
            assert client.get(f"/d/{CID}/auto-match-log").status_code == 403
            assert client.post(f"/d/{CID}/waiting-stock/req1/check").status_code == 403

            # Sales manager also gets 403
            assert client.post(f"/d/{CID}/login", data={"username": "sm1", "pin": "2222"}).status_code == 303
            assert client.get(f"/d/{CID}/waiting-stock").status_code == 403
            assert client.get(f"/d/{CID}/auto-match-log").status_code == 403

            # Marketing manager gets 200 and sees sidebar links
            assert client.post(f"/d/{CID}/login", data={"username": "mm1", "pin": "1111"}).status_code == 303
            ws_resp = client.get(f"/d/{CID}/waiting-stock")
            assert ws_resp.status_code == 200
            assert "/waiting-stock" in ws_resp.text
            assert "/auto-match-log" in ws_resp.text
            assert client.get(f"/d/{CID}/auto-match-log").status_code == 200

            # Missing CSRF on POST returns 403
            assert raw_client.post(f"/d/{CID}/waiting-stock/req1/close").status_code == 403

            # Boss gets 200
            assert client.post(f"/d/{CID}/login", data={"username": "admin", "pin": "boss-pass"}).status_code == 303
            assert client.get(f"/d/{CID}/waiting-stock").status_code == 200
            assert client.get(f"/d/{CID}/auto-match-log").status_code == 200
    finally:
        repo.close()


def test_waiting_stock_check_matches_now_trigger(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "p6b-secret")
    get_settings.cache_clear()

    repo = SQLiteRepository(tmp_path / "p6b_check.sqlite3", lead_key_secret="p6b-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "p6b-secret")
        boss = StaffUser(CID, "admin", "Boss", NOW, role="admin")
        svc.add_salesman(boss, "mm1", "Maya", "1111", "Cochin", role="marketing_manager")

        phone = "+919877710001"
        repo.save_customer(Customer(CID, phone, NOW, name="Ramesh", consent=True, consent_source="chat", consent_at=NOW))
        repo.save_rating(Rating(CID, phone, NOW, temp="warm", reason="Creta", showroom="Cochin", stage="waiting_for_stock"))
        req = Requirement(
            client_id=CID, phone=phone, created_at=NOW - timedelta(days=5),
            expires_at=NOW + timedelta(days=85), make="Hyundai", model="Creta",
            min_year=2021, budget_max=1000000, fuel="petrol", status="active",
        )
        repo.create_requirement(req)

        fake_wa = _FakeWhatsApp()
        fake_inv = _FakeInventory([_sample_car("TC-1001", "Creta", 2022, 850000)])
        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))
        client_rt = rt.clients[CID]
        client_rt.alerts = AlertEngine(cfg, repo, lambda: fake_inv, fake_wa, FixedClock(NOW), photos=lambda: _FakePhotos())

        with TestClient(create_app(rt), follow_redirects=False) as raw_client:
            client = _csrf_client(raw_client, "p6b-secret")
            assert client.post(f"/d/{CID}/login", data={"username": "mm1", "pin": "1111"}).status_code == 303

            # Trigger "Check matches now"
            resp = client.post(f"/d/{CID}/waiting-stock/{req.id}/check")
            assert resp.status_code == 303
            assert len(fake_wa.sent_templates) == 1
            assert fake_wa.sent_templates[0][1] == "tc_car_alert_1"

            alerts = repo.list_alerts(CID, phone=phone)
            assert len(alerts) == 1 and alerts[0].car_id == "TC-1001" and alerts[0].status == "sent"

            # Simulate WhatsApp status webhook updating message delivery/read
            repo.update_message_delivery(CID, alerts[0].wa_message_id, status="read")
            log_html = client.get(f"/d/{CID}/auto-match-log").text
            assert "Ramesh" in log_html
            assert "TC-1001" in log_html
            assert f"/d/{CID}/stock?q=TC-1001" in log_html

            # Edit and Close also work on /waiting-stock
            edit_resp = client.post(
                f"/d/{CID}/waiting-stock/{req.id}/edit",
                data={"model": "Seltos", "min_year": "2022", "budget_max": "1200000", "fuel": "diesel", "notes": "White"},
            )
            assert edit_resp.status_code == 303
            assert repo.get_requirement(CID, req.id).model == "Seltos"

            close_resp = client.post(f"/d/{CID}/waiting-stock/{req.id}/close")
            assert close_resp.status_code == 303
            assert repo.get_requirement(CID, req.id).status == "fulfilled"
    finally:
        repo.close()


def test_expiry_reminder_sent_once(tmp_path: Path):
    repo = SQLiteRepository(tmp_path / "p6b_remind.sqlite3", lead_key_secret="p6b-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        phone = "+919877710002"
        repo.save_customer(Customer(CID, phone, NOW, name="Suresh", consent=True, consent_source="chat", consent_at=NOW))
        req = Requirement(
            client_id=CID, phone=phone, created_at=NOW - timedelta(days=85),
            expires_at=NOW + timedelta(days=5), model="Baleno", status="active",
        )
        repo.create_requirement(req)

        fake_wa = _FakeWhatsApp()
        fake_inv = _FakeInventory([_sample_car("TC-9999", "Fortuner", 2022, 3500000)])
        engine = AlertEngine(cfg, repo, lambda: fake_inv, fake_wa, FixedClock(NOW))

        # First run seeds stock, second run sends the expiry reminder once
        engine.run()
        r1 = engine.run()
        assert len(fake_wa.sent_templates) == 1
        assert fake_wa.sent_templates[0][1] == "tc_still_looking"
        assert fake_wa.sent_templates[0][3] == ["Baleno"]
        assert r1.sent == 1
        assert repo.get_requirement(CID, req.id).still_looking_sent_at == NOW

        # Subsequent run must NOT send a duplicate reminder
        r2 = engine.run()
        assert len(fake_wa.sent_templates) == 1
        assert r2.sent == 0
    finally:
        repo.close()


def test_yes_reply_extends_profile_and_marks_hot(tmp_path: Path):
    repo = SQLiteRepository(tmp_path / "p6b_yes.sqlite3", lead_key_secret="p6b-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        phone = "+919877710003"
        repo.save_customer(Customer(CID, phone, NOW, name="Deepak", consent=True, consent_source="chat", consent_at=NOW))
        repo.save_rating(Rating(CID, phone, NOW - timedelta(days=85), temp="cold", reason="Swift", stage="waiting_for_stock"))
        req = Requirement(
            client_id=CID, phone=phone, created_at=NOW - timedelta(days=85),
            expires_at=NOW + timedelta(days=5), model="Swift", status="active",
            still_looking_sent_at=NOW - timedelta(hours=2),
        )
        repo.create_requirement(req)

        fake_wa = _FakeWhatsApp()
        router = MessageRouter(cfg, repo, lambda: None, fake_wa, FixedClock(NOW))
        outcome = router.handle(InboundMessage(
            id="wamid.in.yes1",
            phone=phone,
            type="text",
            timestamp=NOW,
            text="YES",
            profile_name="Deepak",
        ))
        assert outcome == "still_looking_extended"
        updated_req = repo.get_requirement(CID, req.id)
        assert updated_req.expires_at == NOW + timedelta(days=90)
        assert updated_req.still_looking_sent_at is None
        updated_rating = repo.get_rating(CID, phone)
        assert updated_rating.temp == "hot"
        assert len(fake_wa.sent_texts) == 1
        assert "90 days" in fake_wa.sent_texts[0][1]
    finally:
        repo.close()


def test_expiry_closes_profile_when_no_reply(tmp_path: Path):
    repo = SQLiteRepository(tmp_path / "p6b_expire.sqlite3", lead_key_secret="p6b-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        phone = "+919877710004"
        repo.save_customer(Customer(CID, phone, NOW, name="Nikhil", consent=True, consent_source="chat", consent_at=NOW))
        req = Requirement(
            client_id=CID, phone=phone, created_at=NOW - timedelta(days=91),
            expires_at=NOW - timedelta(hours=1), model="Innova", status="active",
            still_looking_sent_at=NOW - timedelta(days=7),
        )
        repo.create_requirement(req)

        fake_wa = _FakeWhatsApp()
        fake_inv = _FakeInventory([_sample_car("TC-9999", "Fortuner", 2022, 3500000)])
        engine = AlertEngine(cfg, repo, lambda: fake_inv, fake_wa, FixedClock(NOW))
        report = engine.run()

        assert report.expired >= 1
        assert repo.get_requirement(CID, req.id).status == "expired"
        assert repo.list_requirements(CID, status="active", phone=phone) == []
    finally:
        repo.close()
