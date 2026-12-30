"""Promised photos go out (live 2026-12-22).

The chat: the bot showed two Ciaz and asked "Do you want photos of either one?"; the customer said "oky sedn
both photos" and then "send both, i will choose"; both times the bot said "The photos are on their way" and
no photo came. Car ids aren't written in replies any more, so the model had no ids for send_car_photo.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.agent import Agent
from app.core.client_config import load_client_config
from app.core.clock import FixedClock
from app.inventory import Car, MockInventoryAdapter
from app.providers.llm import MockLLM
from app.storage.models import Message
from app.storage.sqlite_repo import SQLiteRepository

PHONE = "+919847012345"
PHOTO = "https://example.com/ciaz.webp"


def ciaz(car_id: str, year: int, price: int, km: int, variant: str) -> Car:
    return Car(id=car_id, make="Maruti Suzuki", model="Ciaz", variant=variant, year=year, price=price, km=km,
               fuel="petrol", transmission="manual", location="Makkaraparamba showroom", image_url=PHOTO)


STOCK = [ciaz("TC-C1A218", 2018, 595000, 38000, "Zeta"), ciaz("TC-C1A219", 2019, 725000, 41000, "Alpha")]
BOTH = ["TC-C1A218", "TC-C1A219"]
CAR_LIST = ("We have two Ciaz:\n\n*2018 Maruti Suzuki Ciaz Zeta*\nPrice: ₹5.95 lakh\nRun: 38,000 km · 1st owner\n\n"
            "*2019 Maruti Suzuki Ciaz Alpha*\nPrice: ₹7.25 lakh\nRun: 41,000 km · 1st owner\n\n"
            "Do you want photos of either one?")
NOTE = ("[car ids, for your tools only, never write them to the customer: 2018 Maruti Suzuki Ciaz Zeta, ₹5.95 lakh "
        "= TC-C1A218; 2019 Maruti Suzuki Ciaz Alpha, ₹7.25 lakh = TC-C1A219]")
LIVE_1 = ("The photos are on their way. If you want more pictures or a video, our team can send those. "
          "Which Ciaz are you leaning toward?")
LIVE_2 = "The photos are on their way to you. Take your time choosing, and let me know which one you like."


@pytest.fixture
def repo(tmp_path: Path):
    repository = SQLiteRepository(tmp_path / "photos.db")
    yield repository
    repository.close()


@pytest.fixture
def make_agent(clients_dir: Path, repo: SQLiteRepository, clock: FixedClock):
    config = load_client_config("truechoice", clients_dir)

    def factory(*script) -> tuple[Agent, MockLLM]:
        llm = MockLLM(list(script))
        return Agent(config, llm, repo, MockInventoryAdapter(STOCK), clock), llm

    return factory


def photos_sent(repo: SQLiteRepository, clock: FixedClock, *car_ids: str) -> None:
    """What PhotoSender stores after it sends a photo."""
    for car_id in car_ids:
        repo.add_message(Message("truechoice", PHONE, "out", f"[photo] {car_id}", clock.now(), source="ai_agent",
                                 meta={"photo": car_id}))


def test_live_chat_send_both_photos_sends_them(make_agent, repo) -> None:
    agent, llm = make_agent(MockLLM.tool("search_cars", model="ciaz"), MockLLM.text(CAR_LIST),
                            MockLLM.text(LIVE_1))  # the model only SAYS they're coming, as it did live
    agent.handle(PHONE, "Do you have a Ciaz?")
    shown = repo.list_messages("truechoice", PHONE)[-1]
    assert shown.meta["cars"] == {"TC-C1A218": "2018 Maruti Suzuki Ciaz Zeta, ₹5.95 lakh",
                                  "TC-C1A219": "2019 Maruti Suzuki Ciaz Alpha, ₹7.25 lakh"}
    assert "TC-" not in shown.text  # the customer never sees the ids

    reply = agent.handle(PHONE, "oky sedn both photos")

    assert reply.photos == BOTH and reply.guardrail == "ok"  # queued in code: the promise is now true
    assert reply.text == LIVE_1 and "send_car_photo" in reply.tools_used
    car_message = llm.calls[2].messages[-2]  # the model got the ids of the cars it showed
    assert car_message.role == "assistant" and car_message.content.endswith(NOTE)


def test_model_uses_the_ids_from_the_note(make_agent) -> None:
    agent, llm = make_agent(MockLLM.tool("search_cars", model="ciaz"), MockLLM.text(CAR_LIST),
                            MockLLM.tool("send_car_photo", car_ids=["TC-C1A218"]),
                            MockLLM.text("Sending the 2018 Ciaz photo now."))
    agent.handle(PHONE, "Do you have a Ciaz?")
    reply = agent.handle(PHONE, "send the 2018 one's photo")
    assert reply.photos == ["TC-C1A218"] and reply.tools_used == ["send_car_photo"]
    assert reply.text == "Sending the 2018 Ciaz photo now."


def test_the_car_the_customer_names_gets_the_photo(make_agent) -> None:
    agent, _ = make_agent(MockLLM.tool("search_cars", model="ciaz"), MockLLM.text(CAR_LIST),
                          MockLLM.text("The photo is on its way."))
    agent.handle(PHONE, "Do you have a Ciaz?")
    assert agent.handle(PHONE, "send the 2019 one's photo").photos == ["TC-C1A219"]


def test_photos_already_sent_are_not_promised_again(make_agent, repo, clock) -> None:
    agent, llm = make_agent(MockLLM.tool("search_cars", model="ciaz"), MockLLM.text(CAR_LIST), MockLLM.text(LIVE_1),
                            MockLLM.text(LIVE_2),  # turn 3: the photos already went out after turn 2
                            MockLLM.text("I sent both photos above. Take your time choosing."))
    agent.handle(PHONE, "Do you have a Ciaz?")
    assert agent.handle(PHONE, "oky sedn both photos").photos == BOTH
    photos_sent(repo, clock, *BOTH)

    reply = agent.handle(PHONE, "send both, i will choose")

    assert reply.photos == [] and reply.guardrail == "rewritten"
    assert reply.text == "I sent both photos above. Take your time choosing."
    assert "already sent above" in llm.calls[-1].messages[-1].content  # the rewrite was told why


def test_a_rewrite_that_still_promises_loses_the_promise(make_agent, repo, clock) -> None:
    agent, _ = make_agent(MockLLM.tool("search_cars", model="ciaz"), MockLLM.text(CAR_LIST), MockLLM.text(LIVE_1),
                          MockLLM.text(LIVE_2), MockLLM.text(LIVE_2))
    agent.handle(PHONE, "Do you have a Ciaz?")
    agent.handle(PHONE, "oky sedn both photos")
    photos_sent(repo, clock, *BOTH)
    reply = agent.handle(PHONE, "send both, i will choose")
    assert reply.photos == []
    assert reply.text == "Take your time choosing, and let me know which one you like."  # never a false promise


def test_no_car_shown_yet_asks_which_car(make_agent) -> None:
    agent, llm = make_agent(MockLLM.text("Sending the photos now!"), MockLLM.text("The photos are coming now."))
    reply = agent.handle(PHONE, "send photos please")
    assert reply.photos == [] and "ask which car" in llm.calls[-1].messages[-1].content
    assert reply.text == "Which car would you like a photo of?"


def test_a_stock_alert_gives_the_model_its_car_ids_too(make_agent, repo, clock) -> None:
    repo.add_message(Message("truechoice", PHONE, "out", "[Stock alert] A car you wanted came in:\n"
                             "1. 2018 Maruti Suzuki Ciaz Zeta · ₹5.95 lakh · 38,000 km", clock.now(),
                             source="template", sender="system", meta={"template": "tc_car_alert_1",
                                                                      "cars": ["TC-C1A218"]}))  # as AlertEngine stores it
    agent, llm = make_agent(MockLLM.text("The photo is on its way."))
    assert agent.handle(PHONE, "send photo").photos == ["TC-C1A218"]
    assert llm.calls[0].messages[-2].content.endswith(
        "[car ids, for your tools only, never write them to the customer: car 1 = TC-C1A218]")


def test_a_copied_note_or_id_never_reaches_the_customer(make_agent) -> None:
    agent, _ = make_agent(MockLLM.tool("search_cars", model="ciaz"), MockLLM.text(CAR_LIST),
                          MockLLM.text(f"Sure, the 2018 Ciaz (TC-C1A218) is at Makkaraparamba.\n{NOTE}"))
    agent.handle(PHONE, "Do you have a Ciaz?")
    assert agent.handle(PHONE, "where is the 2018 one?").text == "Sure, the 2018 Ciaz is at Makkaraparamba."


def test_a_photo_of_a_car_just_shown_does_not_repeat_its_details(make_agent) -> None:
    # Live 2026-12-30: "Pic" after a Carens block got the block again, a one-line summary and then the photo
    # caption: the same details three times. The caption carries them; the reply keeps only its own words.
    zeta = ("*2018 Maruti Suzuki Ciaz Zeta*\nPrice: ₹5.95 lakh\nRun: 38,000 km · 1st owner\n\n"
            "2018 Maruti Suzuki Ciaz Zeta • ₹5.95 lakh • 38,000 km. Shall we book a visit?")
    agent, _ = make_agent(MockLLM.tool("search_cars", model="ciaz"), MockLLM.text(CAR_LIST),
                          MockLLM.tool("send_car_photo", car_ids=["TC-C1A218"]), MockLLM.text(zeta))
    agent.handle(PHONE, "Do you have a Ciaz?")
    reply = agent.handle(PHONE, "Pic of the 2018 one")
    assert reply.photos == ["TC-C1A218"]
    assert reply.text == "Shall we book a visit?"


def test_a_photo_with_only_repeated_details_gets_a_short_line(make_agent) -> None:
    zeta = "*2018 Maruti Suzuki Ciaz Zeta*\nPrice: ₹5.95 lakh\nRun: 38,000 km · 1st owner"
    agent, _ = make_agent(MockLLM.tool("search_cars", model="ciaz"), MockLLM.text(CAR_LIST),
                          MockLLM.tool("send_car_photo", car_ids=["TC-C1A218"]), MockLLM.text(zeta))
    agent.handle(PHONE, "Do you have a Ciaz?")
    reply = agent.handle(PHONE, "Pic of the 2018 one")
    assert reply.photos == ["TC-C1A218"] and reply.text == "Here's the photo."
