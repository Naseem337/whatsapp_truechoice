"""'Need a car' with no name → ask budget, fuel etc. (user, 2026-12-31)."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.agent import Agent
from app.agent.prefetch import VAGUE_CAR_NOTE, vague_car_request
from app.core.client_config import load_client_config
from app.core.clock import FixedClock
from app.inventory import MockInventoryAdapter
from app.providers.llm import MockLLM
from app.storage.sqlite_repo import SQLiteRepository

PHONE = "+919847012345"


@pytest.mark.parametrize("text", ["I need a car", "oru vandi venam", "എനിക്ക് ഒരു കാർ വേണം",
                                  "Looking for a used car", "Hi, I want to buy a car"])
def test_a_car_wanted_with_nothing_else_is_vague(text: str) -> None:
    assert vague_car_request(text)


@pytest.mark.parametrize("text", ["I need a Swift", "need a car under 5 lakh", "need a diesel car",
                                  "need a Tesla car", "is this car available", "hi", "send car photo"])
def test_any_detail_or_other_question_is_not_vague(text: str) -> None:
    assert not vague_car_request(text)


@pytest.fixture
def repo(tmp_path: Path):
    repository = SQLiteRepository(tmp_path / "vague.db")
    yield repository
    repository.close()


def test_the_bot_is_told_to_ask_budget_and_fuel(clients_dir: Path, repo, clock: FixedClock) -> None:
    llm = MockLLM([MockLLM.text("Sure! What's your budget, and do you prefer petrol or diesel, manual or automatic?")])
    agent = Agent(load_client_config("truechoice", clients_dir), llm, repo, MockInventoryAdapter([]), clock)
    reply = agent.handle(PHONE, "I need a car")
    assert VAGUE_CAR_NOTE in llm.calls[0].messages[-1].content
    assert "budget" in reply.text.lower()
