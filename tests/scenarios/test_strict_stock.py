"""Only real stock data, never a guess (user, 2026-12-24: "no prediction, only valid data, strict rule").

Live 2026-12-24 (Gemini timed out, the backup model answered): the bot invented a "2019 Endeavour, ₹13.85 lakh,
45,600 km" without searching, then wrote "Sorry, ente bhaagathu oru thettu patti. Endeavour varumbo WhatsApp-il
ariyikkaam" while 3 Endeavours were in stock. Earlier (2026-12-24 01:05) a Ciaz shown at ₹4.95 lakh was quoted
as ₹5.45 lakh, the rewrite had no data, and the customer got "Let me check that with the team".
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.agent import Agent
from app.core.client_config import load_client_config
from app.core.clock import FixedClock
from app.inventory import Car, MockInventoryAdapter
from app.providers.llm import MockLLM
from app.storage.sqlite_repo import SQLiteRepository

PHONE = "+919847012399"


def car(car_id: str, make: str, model: str, variant: str, year: int, price: int, km: int, fuel: str) -> Car:
    return Car(id=car_id, make=make, model=model, variant=variant, year=year, price=price, km=km, fuel=fuel,
               transmission="automatic", location="Makkaraparamba showroom")


STOCK = [
    car("TC-F13035", "Ford", "Endeavour", "Titanium 3.2 4*4", 2018, 2290000, 76000, "diesel"),
    car("TC-EFE8E3", "Ford", "Endeavour", "Trend 2.2 4*2", 2017, 1475000, 100000, "diesel"),
    car("TC-E90C47", "Ford", "Endeavour", "Trend", 2017, 1395000, 85000, "diesel"),
    car("TC-9110A7", "Maruti Suzuki", "Ciaz", "VDI", 2016, 495000, 158000, "diesel"),
]


@pytest.fixture
def repo(tmp_path: Path):
    repository = SQLiteRepository(tmp_path / "strict.db")
    yield repository
    repository.close()


@pytest.fixture
def make_agent(clients_dir: Path, repo: SQLiteRepository, clock: FixedClock):
    config = load_client_config("truechoice", clients_dir)

    def factory(*script) -> tuple[Agent, MockLLM]:
        llm = MockLLM(list(script))
        return Agent(config, llm, repo, MockInventoryAdapter(STOCK), clock), llm

    return factory


def test_an_invented_car_is_replaced_by_the_real_stock(make_agent) -> None:
    real = "Endeavour 3 ennam und: 2017 Trend ₹13.95 lakh, 85,000 km; 2017 Trend 2.2 ₹14.75 lakh; 2018 Titanium ₹22.9 lakh."
    agent, llm = make_agent(MockLLM.text("Undu! 2019 Ford Endeavour, ₹13.85 lakh, 45,600 km odiyathu."),
                            MockLLM.text(real))
    reply = agent.handle(PHONE, "oru valiya family vandi undo?")  # names no car: nothing was searched first

    assert reply.guardrail == "rewritten" and reply.text == real
    instruction = llm.calls[1].messages[-1].content
    assert "the customer never saw it" in instruction
    assert "₹13,95,000 (₹13.95 lakh) | 85,000 km" in instruction  # the real cars, searched in code
    assert "2018 Ford Endeavour Titanium 3.2 4*4" in instruction
    assert "unsourced_amount: 13.85 lakh" in instruction  # 13.85 is not "about 13.95": the rule is strict
    assert "team will confirm" not in instruction  # it has the data, so no "I'll check with the team"


def test_not_in_stock_is_never_said_of_a_car_we_have(make_agent) -> None:
    live = ("Sorry, ente bhaagathu oru thettu patti. Endeavour varumbo WhatsApp-il ariyikkaam, athu save cheyyam. "
            "Ningalude budget-um fuel-um onnu parayaamo?")
    agent, llm = make_agent(MockLLM.text(live),
                            MockLLM.text("Sorry, ente thettu patti. Endeavour 3 und: 2017 Trend ₹13.95 lakh muthal. "
                                         "Ethu venam?"))
    reply = agent.handle(PHONE, "athu ippo undo?")

    instruction = llm.calls[1].messages[-1].content
    assert "STOCK:" in instruction and "never say a model listed here is not in stock" in instruction
    assert "real Endeavour cars in stock now" in instruction
    assert reply.text == "Endeavour 3 und: 2017 Trend ₹13.95 lakh muthal. Ethu venam?"  # no self-blame
    assert "thettu" not in reply.text.lower()


def test_a_wrong_price_of_a_shown_car_is_corrected_not_handed_off(make_agent) -> None:
    agent, llm = make_agent(MockLLM.tool("search_cars", model="ciaz"),
                            MockLLM.text("Ciaz und: 2016 Maruti Suzuki Ciaz VDI, ₹4.95 lakh, 1,58,000 km."),
                            MockLLM.text("Aa Ciaz-inte vila ₹5.45 lakh aanu."),
                            MockLLM.text("Aa Ciaz-inte vila ₹4.95 lakh aanu."))
    agent.handle(PHONE, "Ciaz undo?")
    reply = agent.handle(PHONE, "vila ethra?")

    assert reply.guardrail == "rewritten" and reply.handoff is None
    assert reply.text == "Aa Ciaz-inte vila ₹4.95 lakh aanu."
    assert "2016 Maruti Suzuki Ciaz VDI | ₹4,95,000" in llm.calls[3].messages[-1].content


def test_a_misspelled_model_is_searched_before_the_ai_answers(make_agent) -> None:
    agent, llm = make_agent(MockLLM.text("Endeavour 3 und: 2017 Trend ₹13.95 lakh muthal."))
    reply = agent.handle(PHONE, "endevour undo?")

    assert reply.guardrail == "ok"
    turn = llm.calls[0].messages[-1].content
    assert "Stock search ALREADY DONE" in turn and "₹13,95,000" in turn and "'count': 0" not in turn
