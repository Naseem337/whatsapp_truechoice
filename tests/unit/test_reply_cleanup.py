"""Reply clean-up rules from the user (2026-10-21): never the customer's name; 24/7, no unasked timings."""

from __future__ import annotations

from datetime import datetime

import pytest

from app.agent import prompts
from app.agent.agent import plain_dashes, without_names
from app.core.client_config import load_client_config
from app.core.clock import IST


@pytest.mark.parametrize("reply, expected", [
    ("Hi Danish, Swift undu. Kaananam?", "Hi, Swift undu. Kaananam?"),
    ("Hello danish sir, Creta undu", "Hello sir, Creta undu"),
    ("Danish, ithu nokku: Swift ₹5 lakh", "ithu nokku: Swift ₹5 lakh"),
    ("Thanks, Danish Ali!", "Thanks!"),
    ("Swift VXi 2019 undu sir", "Swift VXi 2019 undu sir"),
])
def test_customer_name_is_removed_from_address_positions(reply, expected) -> None:
    assert without_names(reply, ["Danish Ali", None]) == expected


def test_a_profile_name_that_is_a_car_word_does_not_damage_the_reply() -> None:
    assert without_names("Swift undu, Swift VXi 2019", ["Swift"]) == "Swift undu, Swift VXi 2019"
    assert without_names("Hi, Swift undu", [None, ""]) == "Hi, Swift undu"


def test_odd_hyphens_in_car_ids_become_plain() -> None:
    assert plain_dashes("TC‑2253AD · ₹5–6 lakh") == "TC-2253AD · ₹5–6 lakh"


def test_turn_context_says_24x7_and_hours_only_when_asked(clients_dir) -> None:
    config = load_client_config("truechoice", clients_dir)
    night = datetime(2026, 10, 16, 23, 0, tzinfo=IST)
    text = prompts.turn_context(config, language="en", now=night, customer_name=None, source="text",
                                profile_name="Danish")
    assert "You answer 24/7" in text and "ONLY if the customer asks about timings" in text
    # The profile name is never used to guess sir or madam (user, 2026-12), and never written.
    assert "do not use it to guess sir or madam" in text and "NEVER write their name" in text


@pytest.mark.parametrize("reply, hedged", [
    ("Yeah, I guess it's a new car", True),
    ("Probably a 2019 model", True),
    ("ഒരുപക്ഷേ പുതിയതാകാം", True),
    ("It's a 2019 Swift, ₹5.5 lakh (TC-1E6434), pre-owned", False),
    ("Our salesman will contact you to confirm", False),
])
def test_guessing_words_trigger_a_rewrite(reply, hedged) -> None:
    from app.agent.agent import hedge_problem
    assert bool(hedge_problem(reply)) == hedged


def test_prompt_forbids_guessing_and_says_every_car_is_pre_owned(clients_dir) -> None:
    config = load_client_config("truechoice", clients_dir)
    system = prompts.build_system_prompt(config)
    assert "NEVER GUESS" in system and "PRE-OWNED" in system and "salesman will contact" in system


@pytest.mark.parametrize("reply, expected", [
    ("Undu sir, 5 lakh il automatic und.", "Undu, 5 lakh il automatic und."),
    ("സാർ, വില കാര്യം team ആണ്.", "വില കാര്യം team ആണ്."),
    ("Hello madam!", "Hello!"),
    ("Desire undu", "Desire undu"),
])
def test_titles_are_removed_when_nothing_tells_the_gender(reply, expected) -> None:
    from app.agent.agent import without_titles
    assert without_titles(reply) == expected


# --------------------------------------------------------------------------- car details layout (user, 2026-12-22)

SARVAM_LIVE = (  # exactly as Sarvam sent it on 2026-12-22: no bold titles, no blank lines
    "Undu sir, 10 lakh-il 3 Creta options und.\n"
    "2018 Hyundai Creta E+\nPrice: ₹8.25 lakh\nRun: 94,500 km · 1st owner\nDiesel · Manual · Fiery red\n"
    "Showroom: Pattambi\nInsurance till Jun 2027\n"
    "2017 Hyundai Creta E\nPrice: ₹7.6 lakh\nRun: 111,000 km · 1st owner\nDiesel · Manual · White\n"
    "Showroom: Makkaraparamba\nInsurance till Jan 2027\n"
    "2016 Hyundai Creta SX+ Automatic\nPrice: ₹7.15 lakh\nRun: 110,291 km · 2nd owner\n"
    "Petrol · Automatic · Phantom black\nShowroom: Makkaraparamba\nInsurance till Apr 2026\n"
    "Ethaanu nokkunne?"
)
SARVAM_TIDY = (
    "Undu sir, 10 lakh-il 3 Creta options und.\n\n"
    "*2018 Hyundai Creta E+*\nPrice: ₹8.25 lakh\nRun: 94,500 km · 1st owner\nDiesel · Manual · Fiery red\n"
    "Showroom: Pattambi\nInsurance till Jun 2027\n\n"
    "*2017 Hyundai Creta E*\nPrice: ₹7.6 lakh\nRun: 111,000 km · 1st owner\nDiesel · Manual · White\n"
    "Showroom: Makkaraparamba\nInsurance till Jan 2027\n\n"
    "*2016 Hyundai Creta SX+ Automatic*\nPrice: ₹7.15 lakh\nRun: 110,291 km · 2nd owner\n"
    "Petrol · Automatic · Phantom black\nShowroom: Makkaraparamba\nInsurance till Apr 2026\n\n"
    "Ethaanu nokkunne?"
)


def test_car_blocks_get_bold_titles_and_blank_lines() -> None:
    from app.agent.agent import tidy_car_blocks
    assert tidy_car_blocks(SARVAM_LIVE) == SARVAM_TIDY


def test_a_tidy_reply_stays_as_it_is() -> None:
    from app.agent.agent import tidy_car_blocks
    assert tidy_car_blocks(SARVAM_TIDY) == SARVAM_TIDY
    assert tidy_car_blocks(tidy_car_blocks(SARVAM_LIVE)) == SARVAM_TIDY


def test_malayalam_labels_get_the_same_layout() -> None:
    from app.agent.agent import tidy_car_blocks
    reply = ("ഉണ്ട്, 2 Creta ഉണ്ട്.\n2018 Hyundai Creta E+\nവില: ₹8.25 lakh\nഓടിയത്: 94,500 km · 1st owner\n"
             "ഡീസൽ · മാനുവൽ · ചുവപ്പ്\nഷോറൂം: Pattambi\n2017 Hyundai Creta E\nവില: ₹7.6 lakh\n"
             "ഷോറൂം: Makkaraparamba\nഏതാണ് നോക്കുന്നത്?")
    assert tidy_car_blocks(reply) == (
        "ഉണ്ട്, 2 Creta ഉണ്ട്.\n\n*2018 Hyundai Creta E+*\nവില: ₹8.25 lakh\nഓടിയത്: 94,500 km · 1st owner\n"
        "ഡീസൽ · മാനുവൽ · ചുവപ്പ്\nഷോറൂം: Pattambi\n\n*2017 Hyundai Creta E*\nവില: ₹7.6 lakh\n"
        "ഷോറൂം: Makkaraparamba\n\nഏതാണ് നോക്കുന്നത്?")


def test_bullets_and_double_bold_are_cleaned_and_numbers_kept() -> None:
    from app.agent.agent import tidy_car_blocks
    reply = ("Ithaa 2 options:\n**1. 2019 Hyundai i20 Asta**\n- Price: **₹6.5 lakh**\n- Run: 42,000 km · 1st owner\n"
             "**2. 2020 Maruti Suzuki Swift VXi**\n• Price: ₹5.9 lakh\n• Showroom: Cochin\nEthaanu ishtam?")
    assert tidy_car_blocks(reply) == (
        "Ithaa 2 options:\n\n*1. 2019 Hyundai i20 Asta*\nPrice: *₹6.5 lakh*\nRun: 42,000 km · 1st owner\n\n"
        "*2. 2020 Maruti Suzuki Swift VXi*\nPrice: ₹5.9 lakh\nShowroom: Cochin\n\nEthaanu ishtam?")


@pytest.mark.parametrize("reply", [
    "2019 model aanu nallath.",                                     # a sentence that starts with a year
    "2019 model aanu nallath\nVila ₹9.45 lakh aanu.",               # ...even with a price under it
    "Hi,  ethu car aanu nokkunne?\n\n\nBudget parayamo?",           # no cars: not even the spacing changes
    "2018 Hyundai Creta E+\nShowroom: Pattambi\nVisit cheyyumo?",  # no price line: not a car block
    "Swift und: *2021 Maruti Suzuki Swift ZXi AMT* – ₹6,95,000 (₹6.95 lakh), 28,500 km",  # one-line car
])
def test_text_without_a_car_block_is_unchanged(reply) -> None:
    from app.agent.agent import tidy_car_blocks
    assert tidy_car_blocks(reply) == reply


def test_tool_messages_become_plain_text_when_a_call_has_no_tools() -> None:
    """Sarvam rejects tool messages without tools; the guardrail rewrite sends none (live 2026-10-25)."""
    from app.providers.llm import ChatMessage, ToolCall
    from app.providers.llm.openai_compatible import _to_wire

    call = ToolCall("c1", "search_cars", {"model": "swift"}, None, None)
    messages = [ChatMessage.user("Swift undo?"), ChatMessage("assistant", "", tool_calls=[call]),
                ChatMessage.tool_result("c1", '{"cars": []}'), ChatMessage("assistant", "Illa."),
                ChatMessage.user("rewrite")]
    plain = _to_wire("system", messages, keep_tools=False)
    assert [m["role"] for m in plain] == ["system", "user", "user", "assistant", "user"]
    assert all("tool_calls" not in m and m["role"] != "tool" for m in plain)
    assert "stock tool result" in plain[2]["content"] and '"cars"' in plain[2]["content"]
    assert [m["role"] for m in _to_wire("system", messages)] == ["system", "user", "assistant", "tool", "assistant", "user"]


# The question after a car list goes out as its own WhatsApp message (user, 2026-12-30).
def test_split_after_cars_puts_the_question_in_its_own_message():
    from app.agent.agent import split_after_cars
    text = ("Ithaa options:\n\n*2021 Tata Nexon XM*\nPrice: ₹5.98 lakh\nRun: 56,000 km · 1st owner\n\n"
            "*2019 Maruti Swift VXI*\nPrice: ₹4.75 lakh\n\n"
            "Ithil etha vandi aanu nokkunnath? Budget parayaamo?")
    cars, question = split_after_cars(text)
    assert cars.startswith("Ithaa options:") and cars.endswith("Price: ₹4.75 lakh")
    assert question == "Ithil etha vandi aanu nokkunnath? Budget parayaamo?"


def test_split_after_cars_leaves_other_replies_whole():
    from app.agent.agent import split_after_cars
    assert split_after_cars("Budget ethra aanu?") == ("Budget ethra aanu?", "")
    only_cars = "*2021 Tata Nexon XM*\nPrice: ₹5.98 lakh"
    assert split_after_cars(only_cars) == (only_cars, "")
