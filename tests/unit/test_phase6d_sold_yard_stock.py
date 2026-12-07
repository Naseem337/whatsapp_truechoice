from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.client_config import load_client_config
from app.core.clock import FixedClock
from app.dashboard.auth import Sessions
from app.dashboard.service import DashboardService
from app.inventory import Car, CarQuery, CompositeInventoryAdapter
from app.main import create_app
from app.runtime import Runtime
from app.scheduler import run_jobs_once
from app.settings import SecretNotFound, get_settings
from app.storage.models import AlertLog, Customer, Rating, Requirement, StaffUser, YardCar
from app.storage.sqlite_repo import SQLiteRepository

NOW = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)
CID = "truechoice"
CLIENTS_DIR = Path(__file__).resolve().parents[2] / "clients"


class _Secrets:
    def get(self, name: str) -> str:
        if name == "truechoice/dashboard_password":
            return "boss-pass"
        raise SecretNotFound(name)


class _EmptyBaseInventory:
    def list_all_cars(self) -> list[Car]:
        return []

    def search_cars(self, query: CarQuery) -> list[Car]:
        return []

    def get_car(self, car_id: str) -> Car | None:
        return None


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


def _yard_car(car_id: str = "YC-1001", branch: str = "Cochin", model: str = "Creta") -> YardCar:
    return YardCar(
        client_id=CID, car_id=car_id, branch=branch, make="Hyundai", model=model,
        variant="SX", year=2022, fuel="petrol", transmission="automatic",
        km_driven=20000, color="White", owners=1, price=850000, body_type="suv",
        status="available", added_by="bm_c", added_at=NOW - timedelta(days=2),
    )


def test_sold_updates_both_records_atomically_and_closes_requirement(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "p6d-secret")
    get_settings.cache_clear()

    repo = SQLiteRepository(tmp_path / "p6d_sold.sqlite3", lead_key_secret="p6d-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "p6d-secret")
        boss = StaffUser(CID, "admin", "Boss", NOW, role="admin")
        svc.add_salesman(boss, "mm1", "Maya", "1111", "Cochin", role="marketing_manager")
        svc.add_salesman(boss, "se_c", "Anil", "2222", "Cochin", role="sales_executive")

        phone = "+919877730001"
        other_phone = "+919877730002"
        repo.save_customer(Customer(CID, phone, NOW, name="BuyerOne"))
        repo.save_customer(Customer(CID, other_phone, NOW, name="WatcherTwo"))
        repo.save_rating(Rating(
            CID, phone, NOW, temp="hot", reason="Creta", showroom="Cochin",
            stage="negotiation", assigned_to="se_c", accepted_by="se_c", accepted_at=NOW,
        ))
        repo.create_requirement(Requirement(
            client_id=CID, phone=phone, created_at=NOW - timedelta(days=5),
            expires_at=NOW + timedelta(days=85), make="Hyundai", model="Creta", status="active",
        ))
        repo.save_yard_car(_yard_car("YC-1001", "Cochin", "Creta"))
        repo.claim_alert(AlertLog(CID, other_phone, "yard:YC-1001", "req:other", "match", NOW - timedelta(hours=5), batch_id="b1"))
        repo.mark_alert(CID, other_phone, "yard:YC-1001", "sent", at=NOW - timedelta(hours=5), wa_message_id="w1")
        key = svc.key(phone)

        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))
        with TestClient(create_app(rt), follow_redirects=False) as raw_client:
            client = _csrf_client(raw_client, "p6d-secret")
            assert client.post(f"/d/{CID}/login", data={"username": "se_c", "pin": "2222"}).status_code == 303

            resp = client.post(
                f"/d/{CID}/lead/{key}/sell",
                data={"car_id": "YC-1001", "sold_price": "840000", "sale_date": "2026-12-07"},
            )
            assert resp.status_code == 303

            r = repo.get_rating(CID, phone)
            yc = repo.get_yard_car(CID, "YC-1001")
            assert r.stage == "sold"
            assert r.sold_car_id == "YC-1001"
            assert yc.status == "sold"
            assert yc.sold_to_lead_key == key
            assert yc.sold_price == 840000
            assert yc.sold_by == "se_c"
            assert yc.sold_at is not None
            assert repo.list_requirements(CID, status="active", phone=phone) == []

            # Auto-match log shows Sold badge for WatcherTwo without messaging them
            assert client.post(f"/d/{CID}/login", data={"username": "mm1", "pin": "1111"}).status_code == 303
            am_html = client.get(f"/d/{CID}/auto-match-log").text
            assert "WatcherTwo" in am_html
            assert "Sold" in am_html

            # Other car (not in yard) also works
            phone_other = "+919877730003"
            repo.save_customer(Customer(CID, phone_other, NOW, name="OtherBuyer"))
            repo.save_rating(Rating(
                CID, phone_other, NOW, temp="hot", reason="City", showroom="Cochin",
                stage="negotiation", assigned_to="se_c",
            ))
            assert client.post(f"/d/{CID}/login", data={"username": "se_c", "pin": "2222"}).status_code == 303
            resp_other = client.post(
                f"/d/{CID}/lead/{svc.key(phone_other)}/sell",
                data={"car_id": "__other__", "other_make": "Honda", "other_model": "City", "other_year": "2021", "other_reg": "KL07AB1234", "sold_price": "750000"},
            )
            assert resp_other.status_code == 303
            assert repo.get_rating(CID, phone_other).stage == "sold"
    finally:
        repo.close()


def test_double_sale_race_is_rejected(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "p6d-secret")
    get_settings.cache_clear()

    repo = SQLiteRepository(tmp_path / "p6d_race.sqlite3", lead_key_secret="p6d-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "p6d-secret")
        boss = StaffUser(CID, "admin", "Boss", NOW, role="admin")
        svc.add_salesman(boss, "se1", "Exec1", "1111", "Cochin", role="sales_executive")
        svc.add_salesman(boss, "se2", "Exec2", "2222", "Cochin", role="sales_executive")

        p1, p2 = "+919877730011", "+919877730012"
        repo.save_rating(Rating(CID, p1, NOW, temp="hot", reason="Creta", showroom="Cochin", stage="negotiation", assigned_to="se1"))
        repo.save_rating(Rating(CID, p2, NOW, temp="hot", reason="Creta", showroom="Cochin", stage="negotiation", assigned_to="se2"))
        repo.save_yard_car(_yard_car("YC-RACE", "Cochin", "Creta"))

        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))
        with TestClient(create_app(rt), follow_redirects=False) as raw_client:
            client = _csrf_client(raw_client, "p6d-secret")
            assert client.post(f"/d/{CID}/login", data={"username": "se1", "pin": "1111"}).status_code == 303
            assert client.post(f"/d/{CID}/lead/{svc.key(p1)}/sell", data={"car_id": "YC-RACE", "sold_price": "850000"}).status_code == 303

            assert client.post(f"/d/{CID}/login", data={"username": "se2", "pin": "2222"}).status_code == 303
            r2 = client.post(
                f"/d/{CID}/lead/{svc.key(p2)}/sell",
                data={"car_id": "YC-RACE", "sold_price": "860000"},
                headers={"Accept": "application/json"},
            )
            assert r2.status_code == 400
            assert "already sold" in r2.json()["error"].lower()
            assert repo.get_rating(CID, p2).stage == "negotiation"
            assert repo.get_yard_car(CID, "YC-RACE").sold_to_lead_key == svc.key(p1)
    finally:
        repo.close()


def test_sold_car_dropped_from_bot_search_and_auto_match(tmp_path: Path):
    repo = SQLiteRepository(tmp_path / "p6d_search.sqlite3", lead_key_secret="p6d-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "p6d-secret")
        boss = StaffUser(CID, "admin", "Boss", NOW, role="admin")
        svc.add_salesman(boss, "se1", "Exec1", "1111", "Cochin", role="sales_executive")

        phone = "+919877730021"
        repo.save_rating(Rating(CID, phone, NOW, temp="hot", reason="Creta", showroom="Cochin", stage="negotiation", assigned_to="se1"))
        repo.save_yard_car(_yard_car("YC-SRCH", "Cochin", "Creta"))

        adapter = CompositeInventoryAdapter(_EmptyBaseInventory(), repo, CID)
        assert len(adapter.search_cars(CarQuery(model="Creta"))) == 1

        se1 = repo.get_staff(CID, "se1")
        svc.sell_lead(se1, svc.key(phone), car_id="YC-SRCH", sold_price=850000)

        assert adapter.search_cars(CarQuery(model="Creta")) == []
        assert adapter.list_all_cars() == []
    finally:
        repo.close()


def test_undo_restores_car_and_lead(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "p6d-secret")
    get_settings.cache_clear()

    repo = SQLiteRepository(tmp_path / "p6d_undo.sqlite3", lead_key_secret="p6d-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "p6d-secret")
        boss = StaffUser(CID, "admin", "Boss", NOW, role="admin")
        svc.add_salesman(boss, "sm1", "Fariz", "1111", "Cochin", role="sales_manager")
        svc.add_salesman(boss, "se1", "Exec1", "2222", "Cochin", role="sales_executive")

        phone = "+919877730031"
        repo.save_rating(Rating(CID, phone, NOW, temp="hot", reason="Creta", showroom="Cochin", stage="negotiation", assigned_to="se1"))
        repo.save_yard_car(_yard_car("YC-UNDO", "Cochin", "Creta"))
        key = svc.key(phone)
        svc.sell_lead(repo.get_staff(CID, "se1"), key, car_id="YC-UNDO", sold_price=850000)

        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))
        with TestClient(create_app(rt), follow_redirects=False) as raw_client:
            client = _csrf_client(raw_client, "p6d-secret")
            assert client.post(f"/d/{CID}/login", data={"username": "sm1", "pin": "1111"}).status_code == 303
            resp = client.post(f"/d/{CID}/lead/{key}/undo-sale", data={"reason": "Loan cancelled"})
            assert resp.status_code == 303

            yc = repo.get_yard_car(CID, "YC-UNDO")
            r = repo.get_rating(CID, phone)
            assert yc.status == "available"
            assert yc.sold_to_lead_key == ""
            assert yc.sold_price is None
            assert r.stage == "negotiation"
            acts = repo.list_activity(CID, phone, limit=5)
            assert any("Loan cancelled" in a.text for a in acts)
    finally:
        repo.close()


def test_executive_cannot_undo_sale(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "p6d-secret")
    get_settings.cache_clear()

    repo = SQLiteRepository(tmp_path / "p6d_noundo.sqlite3", lead_key_secret="p6d-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "p6d-secret")
        boss = StaffUser(CID, "admin", "Boss", NOW, role="admin")
        svc.add_salesman(boss, "se1", "Exec1", "2222", "Cochin", role="sales_executive")

        phone = "+919877730041"
        repo.save_rating(Rating(CID, phone, NOW, temp="hot", reason="Creta", showroom="Cochin", stage="negotiation", assigned_to="se1"))
        repo.save_yard_car(_yard_car("YC-LOCK", "Cochin", "Creta"))
        key = svc.key(phone)
        svc.sell_lead(repo.get_staff(CID, "se1"), key, car_id="YC-LOCK", sold_price=850000)

        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))
        with TestClient(create_app(rt), follow_redirects=False) as raw_client:
            client = _csrf_client(raw_client, "p6d-secret")
            assert client.post(f"/d/{CID}/login", data={"username": "se1", "pin": "2222"}).status_code == 303
            resp = client.post(f"/d/{CID}/lead/{key}/undo-sale", data={"reason": "Mistake"})
            assert resp.status_code == 403
            assert repo.get_yard_car(CID, "YC-LOCK").status == "sold"
            assert repo.get_rating(CID, phone).stage == "sold"
    finally:
        repo.close()


def test_reservation_hides_from_auto_match_and_expires_after_3_days(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "p6d-secret")
    get_settings.cache_clear()

    clock = FixedClock(NOW)
    repo = SQLiteRepository(tmp_path / "p6d_res.sqlite3", lead_key_secret="p6d-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, clock, "p6d-secret")
        boss = StaffUser(CID, "admin", "Boss", NOW, role="admin")
        svc.add_salesman(boss, "se1", "Exec1", "2222", "Cochin", role="sales_executive")

        phone = "+919877730051"
        repo.save_rating(Rating(CID, phone, NOW, temp="hot", reason="Creta", showroom="Cochin", stage="negotiation", assigned_to="se1"))
        repo.save_yard_car(_yard_car("YC-RES", "Cochin", "Creta"))
        key = svc.key(phone)

        rt = Runtime({CID: cfg}, repo, _Secrets(), clock)
        with TestClient(create_app(rt), follow_redirects=False) as raw_client:
            client = _csrf_client(raw_client, "p6d-secret")
            assert client.post(f"/d/{CID}/login", data={"username": "se1", "pin": "2222"}).status_code == 303
            resp = client.post(f"/d/{CID}/lead/{key}/reserve", data={"car_id": "YC-RES"})
            assert resp.status_code == 303

            yc = repo.get_yard_car(CID, "YC-RES")
            assert yc.status == "reserved"
            assert yc.reserved_for_lead_key == key
            assert yc.reserved_until == NOW + timedelta(days=3)

            # Hidden from auto-match / bot search while reserved, visible to staff in /stock
            adapter = CompositeInventoryAdapter(_EmptyBaseInventory(), repo, CID)
            assert adapter.list_all_cars() == []
            assert "YC-RES" in client.get(f"/d/{CID}/stock").text or "Creta" in client.get(f"/d/{CID}/stock").text

            # After 3 days, scheduler expires reservation back to available
            clock.advance(days=3, minutes=1)
            run_jobs_once(rt)
            yc_after = repo.get_yard_car(CID, "YC-RES")
            assert yc_after.status == "available"
            assert yc_after.reserved_for_lead_key == ""
            assert len(adapter.list_all_cars()) == 1
    finally:
        repo.close()
