"""Yard cars with number plates (user, 2026-12-25): staff add a yard car with its plate; when a car with the same
plate is in the dealer's app, our yard entry is removed (never the app's); the plate never reaches customers."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from app.core.client_config import load_client_config
from app.core.clock import FixedClock
from app.dashboard.service import DashboardError, DashboardService
from app.inventory import CarletInventoryAdapter, CompositeInventoryAdapter, yard_car_to_car
from app.inventory.base import clean_plate, format_plate, is_plate
from app.main import create_app
from app.runtime import Runtime
from app.settings import SecretNotFound, get_settings
from app.storage.models import StaffUser, YardCar
from app.storage.sqlite_repo import SQLiteRepository

NOW = datetime(2026, 12, 25, 6, 0, tzinfo=timezone.utc)
CID = "truechoice"
CLIENTS_DIR = Path(__file__).resolve().parents[2] / "clients"
BASE = "https://stock.test"  # the real address lives only in Railway variables


def _row(_id: str, **kw) -> dict:
    return {"_id": _id, "showroom": "Pattambi", "brand": "maruti suzuki", "model": "swift vxi", "rate": 525000,
            "makeYear": 2019, "kmsDriven": 45000, "fuel": "Petrol", "transmission": "manual", "owners": "1",
            "status": "showroom", "color": "white", "bodyType": "hatchback", **kw}


def _yard(car_id: str, plate: str, status: str = "available", km: int = 0) -> YardCar:
    return YardCar(CID, car_id, "Pattambi", "Hyundai", "Creta", 2021, "diesel", 1150000, "se1", NOW,
                   km_driven=km or 30000 + int(car_id[-1]) * 1000, status=status, reg_no=plate)


@pytest.fixture
def repo(tmp_path: Path):
    r = SQLiteRepository(tmp_path / "yard.sqlite3")
    yield r
    r.close()


def test_plates_are_stored_the_app_way_and_compared_without_spaces() -> None:
    assert format_plate("kl14a3211") == "KL 14 A 3211"  # the dealer app writes "KL 69 D 1011", "KL 05 AW 2937"
    assert format_plate("KL5AW2937") == "KL 05 AW 2937" and format_plate("22bh1234aa") == "22 BH 1234 AA"
    assert clean_plate("kl 14 a-3211") == clean_plate("KL 14 A 3211") == "KL14A3211"
    assert clean_plate("KL 5 AW 2937") == clean_plate("KL 05 AW 2937")  # a missing leading zero still matches
    assert is_plate("KL14A3211") and is_plate("KL 07 BX 1234") and is_plate("22BH1234AA")
    assert not is_plate("") and not is_plate("SWIFT") and not is_plate("123456")
    assert format_plate("SWIFT") == "" and clean_plate("SWIFT") == ""


@respx.mock
def test_carlet_plates_are_read_once_in_the_background() -> None:
    respx.get(f"{BASE}/api/car/list").mock(return_value=httpx.Response(
        200, json={"success": True, "data": [_row("a1"), _row("b2"), _row("c3")]}))
    a1 = respx.get(f"{BASE}/api/car/a1/details").mock(
        return_value=httpx.Response(200, json={"data": {"regNumber": "KL 69 D 1011"}}))
    respx.get(f"{BASE}/api/car/b2/details").mock(return_value=httpx.Response(404))
    respx.get(f"{BASE}/api/car/c3/details").mock(return_value=httpx.Response(200, json={"data": {"regNumber": ""}}))
    stock = CarletInventoryAdapter(BASE, monotonic=lambda: 0.0, sleep=lambda s: None)

    stock.list_all_cars()  # a customer's search: no plate lookups here
    assert a1.call_count == 0 and stock.listed_plates() == set()

    stock.refresh()  # the background job
    assert stock.listed_plates() == {"KL69D1011"}
    stock.refresh()
    assert a1.call_count == 1  # never looked up twice
    # The plate is not on any Car the AI or customers see.
    assert all("KL69D1011" not in c.to_line() and "1011" not in str(c.to_summary()) for c in stock.list_all_cars())


@respx.mock
def test_busy_server_stops_plate_lookups_until_the_next_refresh() -> None:
    respx.get(f"{BASE}/api/car/list").mock(return_value=httpx.Response(
        200, json={"success": True, "data": [_row("a1"), _row("b2")]}))
    details = respx.get(url__regex=rf"{BASE}/api/car/\w+/details").mock(return_value=httpx.Response(429))
    stock = CarletInventoryAdapter(BASE, monotonic=lambda: 0.0, sleep=lambda s: None)
    stock.refresh()
    assert details.call_count == 1 and stock.listed_plates() == set()


class _Base:
    """Stands in for the dealer's app: no cars of its own, just the plates it lists."""

    def __init__(self, plates: set[str]) -> None:
        self.plates = plates

    def refresh(self) -> None:
        pass

    def list_all_cars(self):
        return []

    def get_car(self, car_id):
        return None

    def search_cars(self, query):
        return []

    def listed_plates(self) -> set[str]:
        return set(self.plates)


def test_yard_car_is_removed_when_the_same_plate_is_in_the_app(repo: SQLiteRepository) -> None:
    repo.save_yard_car(_yard("YD-1", "KL 14 A 3211"))  # stored the app way
    repo.save_yard_car(_yard("YD-2", "KL 10 AB 1234"))
    repo.save_yard_car(_yard("YD-3", "KL 53 P 6002", status="reserved"))
    base = _Base(set())
    stock = CompositeInventoryAdapter(base, repo, CID)
    assert {c.id for c in stock.list_all_cars()} == {"yard:YD-1", "yard:YD-2"}

    base.plates = {"KL14A3211", "KL53P6002"}  # staff added these two cars in the app
    assert {c.id for c in stock.list_all_cars()} == {"yard:YD-2"}  # hidden at once: never shown twice
    stock.refresh()
    left = {yc.car_id for yc in repo.list_yard_cars(CID)}
    assert left == {"YD-2", "YD-3"}  # YD-1 deleted from OUR list; a reserved car keeps its lead history


def test_the_plate_never_reaches_the_bot(repo: SQLiteRepository) -> None:
    car = yard_car_to_car(_yard("YD-1", "KL14A3211"))
    seen = f"{car.model_dump()} {car.to_line()} {car.to_summary()}"
    assert "KL14A3211" not in seen and "3211" not in seen


def _service(repo: SQLiteRepository) -> DashboardService:
    return DashboardService(load_client_config(CID, CLIENTS_DIR), repo, FixedClock(NOW), "test-secret")


def _add(service: DashboardService, user: StaffUser, plate: str, listed: set[str] | None = None, **kw):
    return service.add_yard_car(user, branch=kw.pop("branch", "Pattambi"), make="Hyundai", model="Creta", year=2021,
                                fuel="diesel", price=1150000, km_driven=30000, reg_no=plate,
                                listed_plates=listed, **kw)


def test_staff_add_a_yard_car_with_its_plate(repo: SQLiteRepository) -> None:
    service = _service(repo)
    admin = StaffUser(CID, "admin", "", "Admin", role="admin")
    car, _ = _add(service, admin, "kl 14 a 3211")
    assert car.reg_no == "KL 14 A 3211" and repo.get_yard_car(CID, car.car_id).reg_no == "KL 14 A 3211"

    with pytest.raises(DashboardError, match="number plate"):
        _add(service, admin, "")
    with pytest.raises(DashboardError, match="already in the yard"):
        _add(service, admin, "KL-14-A-3211")
    with pytest.raises(DashboardError, match="already in the app"):
        _add(service, admin, "KL 69 D 1011", listed={"KL69D1011"})


def test_branch_staff_add_to_their_own_showroom_and_marketing_cannot_add(repo: SQLiteRepository) -> None:
    service = _service(repo)
    exec_ = StaffUser(CID, "anu", "", "Anu", role="sales_executive", showroom="Cochin")
    car, _ = _add(service, exec_, "KL07BX1234", branch="Pattambi")
    assert car.branch == "Cochin"
    marketing = StaffUser(CID, "mm", "", "MM", role="marketing_manager")
    with pytest.raises(DashboardError, match="permission"):
        _add(service, marketing, "KL07BX9999")


def test_remove_deletes_only_our_entry_and_keeps_sold_cars(repo: SQLiteRepository) -> None:
    service = _service(repo)
    admin = StaffUser(CID, "admin", "", "Admin", role="admin")
    repo.save_yard_car(_yard("YD-1", "KL14A3211"))
    repo.save_yard_car(_yard("YD-9", "KL14A9999", status="sold"))
    service.delete_yard_car(admin, "YD-1")
    assert repo.get_yard_car(CID, "YD-1") is None
    with pytest.raises(DashboardError, match="sold"):
        service.delete_yard_car(admin, "YD-9")


class _Secrets:
    def get(self, name: str) -> str:
        if name == "truechoice/dashboard_password":
            return "boss-pass"
        if "whatsapp" in name:
            return "wa-token"
        raise SecretNotFound(name)


def test_staff_api_adds_lists_and_removes_a_yard_car_by_plate(repo: SQLiteRepository, monkeypatch) -> None:
    monkeypatch.setenv("SESSION_SECRET", "yard-page-secret")
    get_settings.cache_clear()
    rt = Runtime({CID: load_client_config(CID, CLIENTS_DIR)}, repo, _Secrets(), FixedClock(NOW))
    with TestClient(create_app(rt), follow_redirects=False) as client:
        login = client.post(f"/api/v1/{CID}/auth/login", json={"username": "admin", "pin": "boss-pass"})
        h = {"Authorization": f"Bearer {login.json()['token']}"}
        base = f"/api/v1/{CID}"
        res = client.post(f"{base}/stock/add", headers=h, json={
            "reg_no": "KL 10 B 7788", "branch": "Pattambi", "make": "Hyundai", "model": "Creta", "year": 2021,
            "fuel": "diesel", "transmission": "manual", "price": 1150000, "km_driven": 30000, "owners": 1})
        assert res.status_code == 200, res.text
        assert [yc.reg_no for yc in repo.list_yard_cars(CID)] == ["KL 10 B 7788"]
        rows = client.get(f"{base}/stock", headers=h).json()["yard_rows"]
        assert [r["car"]["reg_no"] for r in rows] == ["KL 10 B 7788"]  # staff see the plate
        missing = client.post(f"{base}/stock/add", headers=h, json={
            "branch": "Pattambi", "make": "Hyundai", "model": "Creta", "year": 2021, "price": 1150000})
        assert missing.status_code == 400  # the plate is required
        dup = client.post(f"{base}/stock/add", headers=h, json={
            "reg_no": "kl-10-b-7788", "branch": "Pattambi", "make": "Hyundai", "model": "Creta", "year": 2021,
            "fuel": "diesel", "price": 1150000, "km_driven": 30000})
        assert dup.status_code == 400 and len(repo.list_yard_cars(CID)) == 1  # same plate, other spelling
        car_id = repo.list_yard_cars(CID)[0].car_id
        gone = client.post(f"{base}/stock/{car_id}/delete", headers=h)
        assert gone.status_code == 200 and repo.list_yard_cars(CID) == []
        # Error messages end up in browser consoles and logs: never the plate.
        for r in (missing, dup, gone):
            assert "7788" not in r.text, r.text


def test_stock_page_shows_the_car_number_of_app_cars(repo: SQLiteRepository, monkeypatch) -> None:
    # "Display the car number also in the dashboard stock" (user, 2026-12-31): staff screens only.
    import app.api.v1 as v1

    monkeypatch.setenv("SESSION_SECRET", "yard-page-secret")
    get_settings.cache_clear()
    rt = Runtime({CID: load_client_config(CID, CLIENTS_DIR)}, repo, _Secrets(), FixedClock(NOW))
    with TestClient(create_app(rt), follow_redirects=False) as client:
        login = client.post(f"/api/v1/{CID}/auth/login", json={"username": "admin", "pin": "boss-pass"})
        h = {"Authorization": f"Bearer {login.json()['token']}"}
        base = f"/api/v1/{CID}"
        first = client.get(f"{base}/stock", headers=h).json()["cars"][0]
        monkeypatch.setattr(v1, "_app_plates", lambda rt_: {first["id"]: "KL10AB1234"})
        cars = client.get(f"{base}/stock", headers=h).json()["cars"]
        assert next(c for c in cars if c["id"] == first["id"])["reg_no"] == "KL 10 AB 1234"
        found = client.get(f"{base}/stock", headers=h, params={"q": "kl 10 ab"}).json()["cars"]
        assert [c["id"] for c in found] == [first["id"]]  # staff can search by the number too
