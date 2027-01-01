"""Asked by vehicle number, and the main photo after a car's details (user, 2026-12-30).

"If someone asks by vehicle number, send that specific car." / "After sending the details, send the main photo;
if they want more photos, send the remaining ones."
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
import respx

from app.agent import Agent
from app.agent.tools import ToolContext, get_car_details
from app.core.client_config import load_client_config
from app.core.clock import FixedClock
from app.inventory import CarletInventoryAdapter, CompositeInventoryAdapter, MockInventoryAdapter
from app.inventory.base import Car, plate_in_text
from app.providers.llm import MockLLM
from app.storage.models import Message, YardCar
from app.storage.sqlite_repo import SQLiteRepository

PHONE = "+919847012345"
PHOTO = "https://example.com/ciaz.webp"
NOW = datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)
BASE = "https://stock.test"
PLATES = {"TC-C1A218": "KL10AB1234"}


def ciaz(car_id: str, year: int, price: int, km: int, variant: str) -> Car:
    return Car(id=car_id, make="Maruti Suzuki", model="Ciaz", variant=variant, year=year, price=price, km=km,
               fuel="petrol", transmission="manual", location="Makkaraparamba showroom", image_url=PHOTO)


STOCK = [ciaz("TC-C1A218", 2018, 595000, 38000, "Zeta"), ciaz("TC-C1A219", 2019, 725000, 41000, "Alpha")]
CAR_LIST = ("We have two Ciaz:\n\n*2018 Maruti Suzuki Ciaz Zeta*\nPrice: ₹5.95 lakh\nRun: 38,000 km · 1st owner\n\n"
            "*2019 Maruti Suzuki Ciaz Alpha*\nPrice: ₹7.25 lakh\nRun: 41,000 km · 1st owner\n\nWhich one?")
ZETA = "*2018 Maruti Suzuki Ciaz Zeta*\nPrice: ₹5.95 lakh\nRun: 38,000 km · 1st owner\n\nShall we book a visit?"


class PlateStock(MockInventoryAdapter):
    def find_car_by_plate(self, plate: str) -> Car | None:
        car_id = next((cid for cid, p in PLATES.items() if p == plate), None)
        return self.get_car(car_id) if car_id else None

    def find_cars_by_plate_end(self, digits: str) -> list[Car]:
        return [self.get_car(cid) for cid, p in PLATES.items() if p.endswith(digits)]


@pytest.fixture
def repo(tmp_path: Path):
    repository = SQLiteRepository(tmp_path / "plates.db")
    yield repository
    repository.close()


@pytest.fixture
def make_agent(clients_dir: Path, repo: SQLiteRepository, clock: FixedClock):
    config = load_client_config("truechoice", clients_dir)

    def factory(*script) -> tuple[Agent, MockLLM]:
        llm = MockLLM(list(script))
        return Agent(config, llm, repo, PlateStock(STOCK), clock), llm

    return factory


def test_a_plate_is_found_in_what_the_customer_wrote() -> None:
    assert plate_in_text("KL 10 AB 1234 vandi undo?") == "KL10AB1234"
    assert plate_in_text("details of kl-10-ab-1234 pls") == "KL10AB1234"
    assert plate_in_text("KL 65 1234") == "KL651234" and plate_in_text("22 BH 1234 AA") == "22BH1234AA"
    for not_a_plate in ("5 lakh budget, 2019 model", "KL 2019 model", "is 2 a 1234", "price 595000", "swift vxi"):
        assert plate_in_text(not_a_plate) == "", not_a_plate


@respx.mock
def test_carlet_finds_a_car_by_the_plates_read_in_the_background() -> None:
    row = {"_id": "a1", "showroom": "Pattambi", "brand": "maruti suzuki", "model": "swift vxi", "rate": 525000,
           "makeYear": 2019, "kmsDriven": 45000, "fuel": "Petrol", "transmission": "manual", "owners": "1",
           "status": "showroom", "color": "white", "bodyType": "hatchback"}
    respx.get(f"{BASE}/api/car/list").mock(return_value=httpx.Response(200, json={"success": True, "data": [row]}))
    respx.get(f"{BASE}/api/car/a1/details").mock(
        return_value=httpx.Response(200, json={"data": {"regNumber": "KL 69 D 1011"}}))
    stock = CarletInventoryAdapter(BASE, monotonic=lambda: 0.0, sleep=lambda s: None)
    assert stock.find_car_by_plate("KL69D1011") is None  # not looked up yet: never a download in a reply
    stock.refresh()
    car = stock.find_car_by_plate("kl 69 d 1011")
    assert car is not None and car.source_id == "a1"
    assert stock.find_car_by_plate("KL 01 A 0001") is None and stock.find_car_by_plate("swift") is None


def test_a_yard_car_is_found_by_its_plate(repo: SQLiteRepository) -> None:
    repo.save_yard_car(YardCar("truechoice", "y1", "Pattambi", "Hyundai", "Creta", 2021, "diesel", 1150000, "se1",
                               NOW, km_driven=30000, reg_no="KL 07 BX 1234"))
    stock = CompositeInventoryAdapter(MockInventoryAdapter(STOCK), repo, "truechoice")
    car = stock.find_car_by_plate("KL07BX1234")
    assert car is not None and car.model == "Creta"
    assert stock.find_car_by_plate("KL07BX9999") is None


def test_details_by_plate_through_the_tool(clients_dir: Path, repo: SQLiteRepository) -> None:
    ctx = ToolContext(load_client_config("truechoice", clients_dir), repo, PlateStock(STOCK), PHONE, NOW)
    found = json.loads(get_car_details(ctx, {"car_id": "KL 10 AB 1234"}).content)
    assert found["price"] and ctx.photos == ["TC-C1A218"]
    missing = get_car_details(ctx, {"car_id": "KL 01 A 0001"})
    assert not missing.is_error and "not_in_stock_list" in json.loads(missing.content)


def test_asked_by_vehicle_number_gets_that_car_and_its_photo(make_agent) -> None:
    agent, llm = make_agent(MockLLM.tool("get_car_details", car_id="TC-C1A218"), MockLLM.text(ZETA))
    reply = agent.handle(PHONE, "KL 10 AB 1234 vandi undo?")
    assert "TC-C1A218" in llm.calls[0].messages[-1].content  # the note names the car for the tools
    assert reply.photos == ["TC-C1A218"] and "Ciaz Zeta" in reply.text


def test_an_unknown_vehicle_number_is_said_plainly(make_agent) -> None:
    agent, llm = make_agent(MockLLM.text("That car isn't with us now. Which model are you looking for?"))
    agent.handle(PHONE, "Is KL 01 A 0001 available?")
    assert "isn't one of the cars we have now" in llm.calls[0].messages[-1].content


def test_details_after_a_list_keep_their_text_and_bring_the_main_photo_once(make_agent, repo, clock) -> None:
    agent, _ = make_agent(MockLLM.tool("search_cars", model="ciaz"), MockLLM.text(CAR_LIST),
                          MockLLM.tool("get_car_details", car_id="TC-C1A218"), MockLLM.text(ZETA),
                          MockLLM.tool("get_car_details", call_id="c2", car_id="TC-C1A218"), MockLLM.text(ZETA))
    agent.handle(PHONE, "Do you have a Ciaz?")
    reply = agent.handle(PHONE, "details of the 2018 one")
    assert reply.photos == ["TC-C1A218"] and reply.text.startswith("*2018 Maruti Suzuki Ciaz Zeta*")
    repo.add_message(Message("truechoice", PHONE, "out", "[photo] Ciaz", clock.now(), source="ai_agent",
                             meta={"photo": "TC-C1A218", "photo_url": PHOTO}))  # what PhotoSender stores
    again = agent.handle(PHONE, "2018 one details again")
    assert again.photos == []  # the main photo goes once; more only when they ask


def test_the_car_by_plate_is_looked_up_in_code(make_agent) -> None:
    # Live 2027-01-01: a hedged draft was rewritten (no tools) and the car got lost: "I can't match it".
    agent, llm = make_agent(MockLLM.text("{{car:TC-C1A218}}\nThis is the one. Shall we book a visit?"))
    reply = agent.handle(PHONE, "Kl 10 ab 1234")
    note = llm.calls[0].messages[-1].content
    assert "lookup already done" in note and '"price_text"' in note
    assert "Ciaz Zeta" in reply.text and reply.photos == ["TC-C1A218"]


def test_a_follow_up_reuses_the_plate_just_given(make_agent) -> None:
    agent, llm = make_agent(MockLLM.text("That number isn't with us now. Which model would you like?"),
                            MockLLM.text("{{car:TC-C1A218}}\nHere it is."))
    agent.handle(PHONE, "Is KL 01 A 0001 available?")
    PLATES["TC-C1A218"] = "KL01A0001"  # (same test stock: now that number is ours)
    try:
        agent.handle(PHONE, "Can you tell me with the registration number I asked")
    finally:
        PLATES["TC-C1A218"] = "KL10AB1234"
    assert "lookup already done" in llm.calls[1].messages[-1].content


def test_the_last_four_digits_find_the_car_or_ask_which(make_agent) -> None:
    agent, llm = make_agent(MockLLM.text("{{car:TC-C1A218}}\nThis one?"), MockLLM.text("Which one?"),
                            MockLLM.text("No car with that number now. Which model?"))
    agent.handle(PHONE, "1234 vandi")
    assert "lookup already done" in llm.calls[0].messages[-1].content
    PLATES["TC-C1A219"] = "KL11C1234"
    try:
        agent.handle(PHONE, "1234 number ulla vandi")
    finally:
        PLATES.pop("TC-C1A219")
    assert "we have 2 such cars" in llm.calls[1].messages[-1].content
    agent.handle(PHONE, "0041 enna vandi number ulla vandi")
    assert "none of our cars now has that number" in llm.calls[2].messages[-1].content
