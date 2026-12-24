"""Strict data rules (user, 2026-12-24): exact figures only, misspelled car names understood, no self-blame."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.agent.agent import without_self_blame
from app.agent.guardrails import check_reply, facts_from
from app.agent.tools import ToolContext, search_cars
from app.core.client_config import load_client_config
from app.inventory import Car, MockInventoryAdapter
from app.inventory.aliases import closest_model
from app.leads.parse import rule_based

STOCK_MODELS = ["Endeavour Trend", "Endeavour Titanium 3.2 4*4", "Fortuner", "Innova Crysta", "Alto 800", "Accord",
                "Superb", "Swift", "Creta", "Seltos"]


@pytest.mark.parametrize("word, model", [("endevour", "Endeavour"), ("endeavor", "Endeavour"),
                                         ("endovour", "Endeavour"), ("fortunar", "Fortuner"),
                                         ("Fortuner", "Fortuner")])
def test_misspelled_models_are_understood(word, model) -> None:
    assert closest_model(word, STOCK_MODELS) == model


@pytest.mark.parametrize("word", ["auto", "alto", "afford", "super", "diesel", "petrol", "budget",
                                  "showroom", "details", "venamenkil", "sweet", "season"])
def test_ordinary_words_never_become_cars(word) -> None:
    assert closest_model(word, STOCK_MODELS) is None


def test_rule_reader_finds_a_misspelled_model() -> None:
    assert rule_based("endevour undo? diesel", {}, STOCK_MODELS).models == ["Endeavour"]
    assert rule_based("auto gear venam", {}, STOCK_MODELS).models == []


def test_the_search_tool_finds_cars_for_a_misspelling(clients_dir) -> None:
    config = load_client_config("truechoice", clients_dir)
    stock = [Car(id="TC-E90C47", make="Ford", model="Endeavour", variant="Trend", year=2017, price=1395000,
                 km=85000, fuel="diesel", transmission="automatic")]
    ctx = ToolContext(config, None, MockInventoryAdapter(stock), "+910000000000", datetime.now(timezone.utc))
    result = search_cars(ctx, {"model": "endevour"}).content
    assert '"count": 1' in result and "is how the customer spelled Endeavour" in result


@pytest.mark.parametrize("reply, ok", [
    ("₹13.85 lakh", False),   # live: invented; the real car is ₹13.95 lakh
    ("₹13.95 lakh", True),
    ("₹13,95,000", True),
    ("₹13,90,000", False),    # written to the rupee, so it must be exact
    ("14 lakh", True),        # rounded to the lakh it shows
    ("13.9 lakh", True),      # rounded to 0.1 lakh
    ("85,000 km", True),
    ("45,600 km", False),
    ("85k km", True),
])
def test_figures_must_be_real_or_plainly_rounded(reply, ok) -> None:
    facts = facts_from(tool_results=['{"cars": ["2017 Ford Endeavour Trend | ₹13,95,000 (₹13.95 lakh) | 85,000 km"]}'])
    assert (not check_reply(reply, facts)) is ok


def test_rounding_5_45_to_5_5_still_passes() -> None:
    assert not check_reply("₹5.5 lakh", facts_from(texts=["₹5.45 lakh"]))


@pytest.mark.parametrize("text, cleaned", [
    ("Sorry, ente bhaagathu oru thettu patti. Endeavour 3 und.", "Endeavour 3 und."),
    ("My mistake! The price is ₹4.95 lakh.", "The price is ₹4.95 lakh."),
    ("ക്ഷമിക്കണം, എനിക്ക് തെറ്റ് പറ്റി. വില ₹4.95 ലക്ഷം.", "വില ₹4.95 ലക്ഷം."),
    ("Sorry for the delay, the team will call you.", "Sorry for the delay, the team will call you."),
    ("Sorry, my mistake.", "Sorry, my mistake."),  # nothing else to send: keep it rather than send nothing
])
def test_self_blame_sentences_are_dropped(text, cleaned) -> None:
    assert without_self_blame(text) == cleaned
