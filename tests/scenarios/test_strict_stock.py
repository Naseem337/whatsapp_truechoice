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


NEXONS = [car("TC-714AFB", "Tata", "Nexon", "XM", 2021, 598000, 56000, "petrol"),
          car("TC-EF99BD", "Tata", "Nexon", "XM", 2019, 435000, 90000, "petrol")]
LIVE_NEXON = ("പെട്രോൾ വണ്ടികൾക്ക് മൈലേജ് കൂടുതലായിരിക്കും. ഞങ്ങളുടെ stock-ൽ ഏറ്റവും നല്ല മൈലേജ് ഉള്ളത് 2020 Nexon XM "
              "petrol manual ആണ്, 5.95 lakh രൂപ. 1st owner, 62,000 km മാത്രം ഓടിയത്. പിന്നെ 2019 Nexon XM petrol "
              "manual 4.35 lakh-നും ഉണ്ട്, 90,000 km ഓടിയത്. ഇതിൽ ഏതാണ് നോക്കുന്നത്?")


@pytest.fixture
def nexon_agent(clients_dir: Path, repo: SQLiteRepository, clock: FixedClock):
    config = load_client_config("truechoice", clients_dir)

    def factory(*script) -> tuple[Agent, MockLLM]:
        llm = MockLLM(list(script))
        return Agent(config, llm, repo, MockInventoryAdapter([*NEXONS, *STOCK]), clock), llm

    return factory


def test_the_code_writes_the_car_details(make_agent) -> None:
    agent, _ = make_agent(MockLLM.tool("search_cars", model="ciaz"),
                          MockLLM.text("Ciaz und:\n{car:TC-9110A7}\nIthu nokkunno?"))
    reply = agent.handle(PHONE, "Ciaz undo?")
    assert reply.guardrail == "ok"
    assert reply.text == ("Ciaz und:\n\n*2016 Maruti Suzuki Ciaz VDI*\nPrice: ₹4.95 lakh\nRun: 158,000 km · 1st owner\n"
                          "Diesel · Automatic\nShowroom: Makkaraparamba\n\nIthu nokkunno?")


def test_live_mixed_up_nexon_is_never_sent(nexon_agent) -> None:
    # Live 12:17: year, price, km and showroom of different Nexons in one car; "best mileage" with no km/l data.
    agent, llm = nexon_agent(MockLLM.tool("search_cars", model="nexon"), MockLLM.text(LIVE_NEXON),
                             MockLLM.text(LIVE_NEXON))  # the rewrite makes the same mistake again
    reply = agent.handle(PHONE, "എനിക്കിതിൽ ഏറ്റവും നല്ല മൈലേജ് ഉള്ള വണ്ടിയാ ഉദ്ദേശിക്കുന്നത്, ഏതാ ഉള്ളത്?")

    problems = " ".join(reply.problems)
    assert "CAR FACTS" in problems or "unsourced_amount" in problems
    assert reply.guardrail == "data_only" and reply.handoff is None  # the real cars, not "ask the team"
    assert "*2021 Tata Nexon XM*\nPrice: ₹5.98 lakh\nRun: 56,000 km" in reply.text
    assert "5.95" not in reply.text and "62,000" not in reply.text
    assert reply.text.endswith("ഇതിൽ ഏതാണ് നോക്കുന്നത്?")


def test_best_mileage_claims_get_a_rewrite_general_facts_are_fine(nexon_agent) -> None:
    agent, llm = nexon_agent(MockLLM.tool("search_cars", model="nexon"),
                             MockLLM.text("Nexon-inu ettavum nalla mileage und, 18 kmpl."),
                             MockLLM.text("Diesel-nu aanu sadharana mileage kooduthal. Ee Nexon petrol aanu:\n"
                                          "{car:TC-714AFB}"))
    reply = agent.handle(PHONE, "nalla mileage ulla Nexon undo?")
    assert "MILEAGE" in llm.calls[2].messages[-1].content
    assert reply.guardrail == "rewritten" and "*2021 Tata Nexon XM*" in reply.text


def test_a_misspelled_model_is_searched_before_the_ai_answers(make_agent) -> None:
    agent, llm = make_agent(MockLLM.text("Endeavour 3 und: 2017 Trend ₹13.95 lakh muthal."))
    reply = agent.handle(PHONE, "endevour undo?")

    assert reply.guardrail == "ok"
    turn = llm.calls[0].messages[-1].content
    assert "Stock search ALREADY DONE" in turn and "₹13,95,000" in turn and "'count': 0" not in turn
