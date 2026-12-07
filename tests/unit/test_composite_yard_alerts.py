from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.client_config import load_client_config
from app.core.clock import FixedClock
from app.dashboard.auth import Sessions
from app.inventory import CarQuery, build_inventory_adapter, yard_car_to_car
from app.main import create_app
from app.runtime import Runtime
from app.settings import SecretNotFound, get_settings
from app.storage.models import Customer, Requirement, StaffUser, YardCar
from app.storage.sqlite_repo import SQLiteRepository

NOW = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)  # 15:30 IST (inside 09:00-20:00 IST send window)
CID = "truechoice"
CLIENTS_DIR = Path(__file__).resolve().parents[2] / "clients"
PHONE_ID = "1414805245056988"


class _Secrets:
    def get(self, name: str) -> str:
        if name == "truechoice/dashboard_password":
            return "boss-pass"
        if "whatsapp" in name:
            return "wa-token"
        raise SecretNotFound(name)


def _seed_customer_with_req(
    repo: SQLiteRepository,
    phone: str,
    *,
    make: str = "Hyundai",
    model: str = "Creta",
    budget_max: int = 1200000,
    min_year: int = 2020,
    fuel: str = "diesel",
    opted_out: bool = False,
) -> None:
    repo.save_customer(
        Customer(
            CID,
            phone,
            NOW - timedelta(days=5),
            consent=True,
            opted_out_at=NOW - timedelta(days=1) if opted_out else None,
        )
    )
    repo.create_requirement(
        Requirement(
            CID,
            phone,
            NOW - timedelta(days=2),
            NOW + timedelta(days=88),
            budget_max=budget_max,
            min_year=min_year,
            make=make,
            model=model,
            fuel=fuel,
        )
    )


def test_composite_inventory_search_dedup_and_status_exclusion(tmp_path: Path):
    cfg = load_client_config(CID, CLIENTS_DIR)
    repo = SQLiteRepository(tmp_path / "comp.sqlite3")
    try:
        adapter = build_inventory_adapter(cfg, repo)
        base_cars = adapter.list_all_cars()
        assert base_cars

        # Available yard car appears in search_inventory with yard: prefix
        repo.save_yard_car(
            YardCar(
                CID, "YC1", "Cochin", "Volkswagen", "Taigun", 2023, "petrol",
                1450000, "se1", NOW, variant="GT", transmission="automatic",
                km_driven=12000, status="available",
            )
        )
        # Reserved & sold yard cars are excluded
        repo.save_yard_car(
            YardCar(CID, "YC2", "Cochin", "Volkswagen", "Virtus", 2023, "petrol", 1300000, "se1", NOW, status="reserved")
        )
        repo.save_yard_car(
            YardCar(CID, "YC3", "Cochin", "Volkswagen", "Polo", 2021, "petrol", 800000, "se1", NOW, status="sold")
        )
        # Duplicate of an existing base car (same make, model, year, km, price) is de-duplicated
        first_base = base_cars[0]
        repo.save_yard_car(
            YardCar(
                CID, "YCDUP", first_base.location or "Makkaraparamba",
                first_base.make, first_base.model, first_base.year, first_base.fuel,
                first_base.price, "se1", NOW, km_driven=first_base.km, status="available",
            )
        )

        found = adapter.search_cars(CarQuery(make="Volkswagen"))
        assert [c.id for c in found] == ["yard:YC1"]
        all_ids = [c.id for c in adapter.list_all_cars()]
        assert "yard:YCDUP" not in all_ids
        assert "yard:YC2" not in all_ids
        assert "yard:YC3" not in all_ids
    finally:
        repo.close()


def test_yard_car_triggers_alerts_respects_antispam_and_price_drop(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("TRUECHOICE_WHATSAPP_PHONE_NUMBER_ID", PHONE_ID)
    monkeypatch.setenv("SESSION_SECRET", "yard-alert-secret")
    get_settings.cache_clear()

    repo = SQLiteRepository(tmp_path / "alerts.sqlite3")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        p_match = "+919811100001"
        p_optout = "+919811100002"
        p_budget = "+919811100003"
        _seed_customer_with_req(repo, p_match, budget_max=1200000)
        _seed_customer_with_req(repo, p_optout, budget_max=1200000, opted_out=True)
        _seed_customer_with_req(repo, p_budget, budget_max=950000)  # too expensive at 11.5L, matches at 10.2L (near <=10.45L)

        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))
        called_cars: list[str] = []
        orig_run_for_car = rt.clients[CID].alerts.run_for_car

        def spy_run_for_car(car, **kwargs):
            called_cars.append(f"{car.id}:{car.price}")
            return orig_run_for_car(car, **kwargs)

        monkeypatch.setattr(rt.clients[CID].alerts, "run_for_car", spy_run_for_car)

        with TestClient(create_app(rt), follow_redirects=False) as raw_client:
            sessions = Sessions("yard-alert-secret")
            class _C:
                def post(self, url, *, data=None, **kw):
                    if "/login" not in url and "/api/" not in url and "json" not in kw:
                        ck = raw_client.cookies.get("tc_session")
                        u = sessions.read(ck, CID) if ck else None
                        if u:
                            data = {**(data or {}), "csrf_token": sessions.csrf_token(ck, CID, u)}
                    return raw_client.post(url, data=data, **kw)
                def __getattr__(self, n): return getattr(raw_client, n)
            client = _C()
            assert client.post(f"/d/{CID}/login", data={"username": "admin", "pin": "boss-pass"}).status_code == 303
            res = client.post(
                f"/d/{CID}/stock/add",
                data={
                    "branch": "Cochin", "make": "Hyundai", "model": "Creta", "variant": "SX",
                    "year": 2021, "fuel": "diesel", "transmission": "manual", "price": 1150000,
                },
            )
            assert res.status_code == 303
            assert "1+waiting+customer+will+be+notified" in res.headers["location"] or "1%20waiting%20customer%20will%20be%20notified" in res.headers["location"]

            cars = repo.list_yard_cars(CID)
            assert len(cars) == 1
            car_id = cars[0].car_id
            assert f"yard:{car_id}:1150000" in called_cars

            # One notification queued for p_match, none for opted-out p_optout or over-budget p_budget
            alerts_match = repo.list_alerts(CID, phone=p_match)
            assert len(alerts_match) == 1
            assert alerts_match[0].car_id == f"yard:{car_id}"
            assert repo.list_alerts(CID, phone=p_optout) == []
            assert repo.list_alerts(CID, phone=p_budget) == []

            # Re-running for the same car produces no duplicate notification
            orig_run_for_car(yard_car_to_car(cars[0]))
            assert len(repo.list_alerts(CID, phone=p_match)) == 1

            # Price increase -> does NOT trigger AlertEngine
            before_calls = len(called_cars)
            up = client.post(f"/d/{CID}/stock/{car_id}/update", data={"price": 1200000, "status": "available"})
            assert up.status_code == 303
            assert len(called_cars) == before_calls

            # Price drop into p_budget's budget -> triggers AlertEngine, queues 1 for p_budget, no duplicate for p_match
            down = client.post(f"/d/{CID}/stock/{car_id}/update", data={"price": 1020000, "status": "available"})
            assert down.status_code == 303
            assert len(called_cars) == before_calls + 1
            assert len(repo.list_alerts(CID, phone=p_budget)) == 1
            assert len(repo.list_alerts(CID, phone=p_match)) == 1
            assert repo.list_alerts(CID, phone=p_optout) == []
    finally:
        repo.close()
