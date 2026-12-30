from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.client_config import load_client_config
from app.core.clock import FixedClock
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


def _yard_car(car_id: str = "YC-1001", branch: str = "Cochin", model: str = "Creta") -> YardCar:
    return YardCar(
        client_id=CID, car_id=car_id, branch=branch, make="Hyundai", model=model,
        variant="SX", year=2022, fuel="petrol", transmission="automatic",
        km_driven=20000, color="White", owners=1, price=850000, body_type="suv",
        status="available", added_by="bm_c", added_at=NOW - timedelta(days=2),
    )


def test_sold_updates_both_records_atomically_and_closes_requirement(tmp_path: Path, monkeypatch, api_login):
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
        with TestClient(create_app(rt), follow_redirects=False) as client:
            api_login(client, CID, "se_c", "2222")

            resp = client.post(
                f"/api/v1/{CID}/lead/{key}/sell",
                json={"car_id": "YC-1001", "sold_price": "840000", "sale_date": "2026-12-07"},
            )
            assert resp.status_code == 200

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
            api_login(client, CID, "mm1", "1111")
            am_rows = client.get(f"/api/v1/{CID}/auto-match-log").json()["rows"]
            watcher = next(r for r in am_rows if r["customer_name"] == "WatcherTwo")
            assert watcher["car_sold"] is True

            # Other car (not in yard) also works
            phone_other = "+919877730003"
            repo.save_customer(Customer(CID, phone_other, NOW, name="OtherBuyer"))
            repo.save_rating(Rating(
                CID, phone_other, NOW, temp="hot", reason="City", showroom="Cochin",
                stage="negotiation", assigned_to="se_c",
            ))
            api_login(client, CID, "se_c", "2222")
            resp_other = client.post(
                f"/api/v1/{CID}/lead/{svc.key(phone_other)}/sell",
                json={"car_id": "__other__", "other_make": "Honda", "other_model": "City", "other_year": "2021", "other_reg": "KL07AB1234", "sold_price": "750000"},
            )
            assert resp_other.status_code == 200
            assert repo.get_rating(CID, phone_other).stage == "sold"
    finally:
        repo.close()


def test_double_sale_race_is_rejected(tmp_path: Path, monkeypatch, api_login):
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
        with TestClient(create_app(rt), follow_redirects=False) as client:
            api_login(client, CID, "se1", "1111")
            assert client.post(f"/api/v1/{CID}/lead/{svc.key(p1)}/sell", json={"car_id": "YC-RACE", "sold_price": "850000"}).status_code == 200

            api_login(client, CID, "se2", "2222")
            r2 = client.post(
                f"/api/v1/{CID}/lead/{svc.key(p2)}/sell",
                json={"car_id": "YC-RACE", "sold_price": "860000"},
            )
            assert r2.status_code == 400
            assert "already sold" in r2.json()["detail"].lower()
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


def test_undo_restores_car_and_lead(tmp_path: Path, monkeypatch, api_login):
    monkeypatch.setenv("SESSION_SECRET", "p6d-secret")
    get_settings.cache_clear()

    repo = SQLiteRepository(tmp_path / "p6d_undo.sqlite3", lead_key_secret="p6d-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "p6d-secret")
        boss = StaffUser(CID, "admin", "Boss", NOW, role="admin")
        svc.add_salesman(boss, "sm1", "Fariz", "1111", "Cochin", role="branch_manager")
        svc.add_salesman(boss, "se1", "Exec1", "2222", "Cochin", role="sales_executive")

        phone = "+919877730031"
        repo.save_rating(Rating(CID, phone, NOW, temp="hot", reason="Creta", showroom="Cochin", stage="negotiation", assigned_to="se1"))
        repo.save_yard_car(_yard_car("YC-UNDO", "Cochin", "Creta"))
        key = svc.key(phone)
        svc.sell_lead(repo.get_staff(CID, "se1"), key, car_id="YC-UNDO", sold_price=850000)

        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))
        with TestClient(create_app(rt), follow_redirects=False) as client:
            api_login(client, CID, "sm1", "1111")
            resp = client.post(f"/api/v1/{CID}/lead/{key}/undo-sale", json={"reason": "Loan cancelled"})
            assert resp.status_code == 200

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


def test_executive_cannot_undo_sale(tmp_path: Path, monkeypatch, api_login):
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
        with TestClient(create_app(rt), follow_redirects=False) as client:
            api_login(client, CID, "se1", "2222")
            resp = client.post(f"/api/v1/{CID}/lead/{key}/undo-sale", json={"reason": "Mistake"})
            assert resp.status_code == 403
            assert repo.get_yard_car(CID, "YC-LOCK").status == "sold"
            assert repo.get_rating(CID, phone).stage == "sold"
    finally:
        repo.close()


def test_reservation_hides_from_auto_match_and_expires_after_3_days(tmp_path: Path, monkeypatch, api_login):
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
        with TestClient(create_app(rt), follow_redirects=False) as client:
            api_login(client, CID, "se1", "2222")
            resp = client.post(f"/api/v1/{CID}/lead/{key}/reserve", json={"car_id": "YC-RES"})
            assert resp.status_code == 200

            yc = repo.get_yard_car(CID, "YC-RES")
            assert yc.status == "reserved"
            assert yc.reserved_for_lead_key == key
            assert yc.reserved_until == NOW + timedelta(days=3)

            # Hidden from auto-match / bot search while reserved, visible to staff in /stock
            adapter = CompositeInventoryAdapter(_EmptyBaseInventory(), repo, CID)
            assert adapter.list_all_cars() == []
            assert "YC-RES" in client.get(f"/api/v1/{CID}/stock").text or "Creta" in client.get(f"/api/v1/{CID}/stock").text

            # After 3 days, scheduler expires reservation back to available
            clock.advance(days=3, minutes=1)
            run_jobs_once(rt)
            yc_after = repo.get_yard_car(CID, "YC-RES")
            assert yc_after.status == "available"
            assert yc_after.reserved_for_lead_key == ""
            assert len(adapter.list_all_cars()) == 1
    finally:
        repo.close()


def test_reserved_car_sale_and_reserve_override_rules_and_single_extension(tmp_path: Path, monkeypatch, api_login):
    monkeypatch.setenv("SESSION_SECRET", "p6d-secret")
    get_settings.cache_clear()

    repo = SQLiteRepository(tmp_path / "p6d_ovr.sqlite3", lead_key_secret="p6d-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "p6d-secret")
        boss = StaffUser(CID, "admin", "Boss", NOW, role="admin")
        svc.add_salesman(boss, "sm1", "Fariz", "1111", "Cochin", role="branch_manager")
        svc.add_salesman(boss, "se1", "Exec1", "2222", "Cochin", role="sales_executive")
        svc.add_salesman(boss, "se2", "Exec2", "3333", "Cochin", role="sales_executive")

        p1, p2 = "+919877730061", "+919877730062"
        repo.save_rating(Rating(CID, p1, NOW, temp="hot", reason="Creta", showroom="Cochin", stage="negotiation", assigned_to="se1"))
        repo.save_rating(Rating(CID, p2, NOW, temp="hot", reason="Creta", showroom="Cochin", stage="negotiation", assigned_to="se2"))
        repo.save_yard_car(_yard_car("YC-OVR", "Cochin", "Creta"))
        k1, k2 = svc.key(p1), svc.key(p2)

        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))
        with TestClient(create_app(rt), follow_redirects=False) as client:
            api_login(client, CID, "se1", "2222")

            # se1 reserves YC-OVR for p1 (3 days)
            assert client.post(f"/api/v1/{CID}/lead/{k1}/reserve", json={"car_id": "YC-OVR"}).status_code == 200
            yc1 = repo.get_yard_car(CID, "YC-OVR")
            assert yc1.reserved_until == NOW + timedelta(days=3)

            # se1 extends once (max 6 days total)
            assert client.post(f"/api/v1/{CID}/lead/{k1}/reserve", json={"car_id": "YC-OVR"}).status_code == 200
            yc2 = repo.get_yard_car(CID, "YC-OVR")
            assert yc2.reservation_extensions == 1
            assert yc2.reserved_until == NOW + timedelta(days=6)

            # 2nd extension is rejected
            ext2 = client.post(f"/api/v1/{CID}/lead/{k1}/reserve", json={"car_id": "YC-OVR"})
            assert ext2.status_code == 400 and "extended once" in ext2.json()["detail"]

            # se2 cannot sell or reserve a car reserved for another lead
            api_login(client, CID, "se2", "3333")
            r_sell = client.post(
                f"/api/v1/{CID}/lead/{k2}/sell",
                json={"car_id": "YC-OVR", "sold_price": "850000"},
            )
            assert r_sell.status_code == 400
            assert "reserved for another lead" in r_sell.json()["detail"].lower()

            r_res = client.post(f"/api/v1/{CID}/lead/{k2}/reserve", json={"car_id": "YC-OVR"})
            assert r_res.status_code == 400 and "reserved for another lead" in r_res.json()["detail"].lower()

            # sales_manager overrides reservation and sells to p2 -> p1 gets activity notification
            api_login(client, CID, "sm1", "1111")
            r_sm = client.post(f"/api/v1/{CID}/lead/{k2}/sell", json={"car_id": "YC-OVR", "sold_price": "860000"})
            assert r_sm.status_code == 200
            assert repo.get_yard_car(CID, "YC-OVR").status == "sold"
            acts_p1 = repo.list_activity(CID, p1, limit=5)
            assert any("Reservation override" in a.text for a in acts_p1)
    finally:
        repo.close()


def test_other_car_requires_registration_suppresses_sheet_and_undo_restores(tmp_path: Path, monkeypatch, api_login):
    monkeypatch.setenv("SESSION_SECRET", "p6d-secret")
    get_settings.cache_clear()

    class _SheetBaseInventory:
        def __init__(self, car: Car) -> None:
            self._car = car

        def list_all_cars(self) -> list[Car]:
            return [self._car]

        def search_cars(self, query: CarQuery) -> list[Car]:
            return [self._car]

        def get_car(self, car_id: str) -> Car | None:
            return self._car if car_id == self._car.id else None

    sheet_car = Car(
        id="TC-SHEET1", make="Honda", model="City", variant="VX", year=2021, price=780000,
        km=30000, fuel="petrol", transmission="manual", owners=1, color="Silver",
        location="Cochin", status="available", registration="KL07AB1234", listed_on=NOW.date(),
    )

    repo = SQLiteRepository(tmp_path / "p6d_sheet.sqlite3", lead_key_secret="p6d-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "p6d-secret")
        boss = StaffUser(CID, "admin", "Boss", NOW, role="admin")
        svc.add_salesman(boss, "sm1", "Fariz", "1111", "Cochin", role="branch_manager")
        svc.add_salesman(boss, "se1", "Exec1", "2222", "Cochin", role="sales_executive")

        phone = "+919877730071"
        repo.save_rating(Rating(CID, phone, NOW, temp="hot", reason="City", showroom="Cochin", stage="negotiation", assigned_to="se1"))
        req = Requirement(
            client_id=CID, phone=phone, created_at=NOW - timedelta(days=2),
            expires_at=NOW + timedelta(days=88), make="Honda", model="City", status="active",
        )
        repo.create_requirement(req)
        key = svc.key(phone)

        adapter = CompositeInventoryAdapter(_SheetBaseInventory(sheet_car), repo, CID)
        assert len(adapter.list_all_cars()) == 1

        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))
        with TestClient(create_app(rt), follow_redirects=False) as client:
            api_login(client, CID, "se1", "2222")

            # Missing registration for __other__ is rejected
            bad = client.post(
                f"/api/v1/{CID}/lead/{key}/sell",
                json={"car_id": "__other__", "other_make": "Honda", "other_model": "City", "sold_price": "760000"},
            )
            assert bad.status_code == 400

            # With registration -> succeeds, flashes sheet reminder, suppresses KL07AB1234
            ok = client.post(
                f"/api/v1/{CID}/lead/{key}/sell",
                json={"car_id": "__other__", "other_make": "Honda", "other_model": "City", "other_year": "2021", "other_reg": "KL 07 AB 1234", "sold_price": "760000"},
            )
            assert ok.status_code == 200
            assert "Remember to remove" in ok.json()["message"]
            assert "KL07AB1234" in repo.list_sold_registrations(CID)
            assert adapter.list_all_cars() == []
            assert adapter.get_car("TC-SHEET1") is None
            assert repo.get_requirement(CID, req.id).status == "fulfilled"

            # Undo sale reopens the closed requirement and unsuppresses KL07AB1234
            api_login(client, CID, "sm1", "1111")
            assert client.post(f"/api/v1/{CID}/lead/{key}/undo-sale", json={"reason": "Customer cancelled"}).status_code == 200
            assert repo.get_requirement(CID, req.id).status == "active"
            assert "KL07AB1234" not in repo.list_sold_registrations(CID)
            assert len(adapter.list_all_cars()) == 1
    finally:
        repo.close()
