"""Photo promises and car ids (live 2026-12-22: "send both photos" got "The photos are on their way" and no photo)."""

from __future__ import annotations

import pytest

from app.agent.agent import (car_ids_note, cars_in_text, cars_meant, promises_photos, without_car_ids,
                             without_photo_promises)
from app.inventory import Car


def car(car_id: str, model: str, year: int, price: int, color: str = "") -> Car:
    return Car(id=car_id, make="Maruti Suzuki", model=model, year=year, price=price, km=38000, fuel="petrol",
               color=color)


CIAZ_18 = car("TC-C1A218", "Ciaz", 2018, 595000, "White")
CIAZ_19 = car("TC-C1A219", "Ciaz", 2019, 725000, "Grey")
CRETA = car("TC-CE7A20", "Creta", 2020, 1150000)


@pytest.mark.parametrize("text", [
    "The photos are on their way. If you want more pictures or a video, our team can send those. "
    "Which Ciaz are you leaning toward?",  # the live replies, word for word
    "The photos are on their way to you. Take your time choosing, and let me know which one you like.",
    "Sending the photos now.",
    "Sending the photos now, our team can send a video too.",  # "team" after the promise doesn't undo it
    "I'll send you both photos.",
    "Here are the photos of the two Ciaz.",
    "Let me send the pictures.",
    "Photos ippo ayakkam, onnu nokku.",
    "Randu carinteyum photo ayakkunnund.",
    "ഫോട്ടോ ഇപ്പോൾ അയക്കാം.",
])
def test_promises_photos(text: str) -> None:
    assert promises_photos(text)


@pytest.mark.parametrize("text", [
    "Do you want photos of either one?",
    "Shall I send the photos?",
    "Which car would you like a photo of?",
    "If you want more pictures or a video, our team can send those.",
    "If you'd like, I'll send the photos.",  # an offer
    "Our team will send more photos on WhatsApp.",
    "More photos are on their way from our team.",
    "The photo was already sent above.",
    "Photo venel ayakkam.",
    "*2018 Maruti Suzuki Ciaz Zeta*\nPrice: ₹5.95 lakh\nRun: 38,000 km · 1st owner",
])
def test_not_a_photo_promise(text: str) -> None:
    assert not promises_photos(text)


def test_without_photo_promises_keeps_the_rest() -> None:
    assert without_photo_promises("The photos are on their way. If you want more pictures or a video, our team "
                                  "can send those. Which Ciaz are you leaning toward?") == (
        "If you want more pictures or a video, our team can send those. Which Ciaz are you leaning toward?")
    assert without_photo_promises("Sure!\nThe photos are on their way.\n\nAnything else?") == "Sure!\n\nAnything else?"
    assert without_photo_promises("Sending the photos now.") == ""


def test_cars_in_text_by_year_and_model_or_price() -> None:
    cars = [CIAZ_18, CIAZ_19, CRETA]
    assert cars_in_text("*2018 Maruti Suzuki Ciaz*\nPrice: ₹5.95 lakh", cars) == [CIAZ_18]
    assert cars_in_text("The Creta at ₹11.5 lakh is a good pick", cars) == [CRETA]  # by price
    assert cars_in_text("Which Ciaz are you leaning toward?", cars) == []  # no year or price: can't tell which
    go = car("TC-00060", "Go", 2018, 300000)
    assert cars_in_text("2018 is a good year", [go]) == []  # "Go" isn't found inside "good"


def test_cars_meant_by_the_customer() -> None:
    recent = [CIAZ_18, CIAZ_19]
    assert cars_meant(recent, [], "oky sedn both photos") == recent
    assert cars_meant(recent, [], "send the 2019 one's photo") == [CIAZ_19]
    assert cars_meant(recent, [], "the white one") == [CIAZ_18]
    assert cars_meant(recent, [], "the 2021 one") == []  # a year none of them has: ask, don't guess
    assert cars_meant(recent, [CRETA], "Creta undo? photo venam") == [CRETA]  # a car this turn's search found
    assert cars_meant([], [CIAZ_18, CRETA], "send photos") == [CIAZ_18, CRETA]


def test_car_ids_note_and_stripping_them_from_replies() -> None:
    note = car_ids_note({"TC-C1A218": "2018 Maruti Suzuki Ciaz, ₹5.95 lakh"})
    assert note == "[car ids, for your tools only, never write them to the customer: " \
                   "2018 Maruti Suzuki Ciaz, ₹5.95 lakh = TC-C1A218]"
    assert without_car_ids(f"Sure, the 2018 Ciaz (TC-C1A218) is here.\n{note}", ["TC-C1A218"]) == \
        "Sure, the 2018 Ciaz is here."
    assert without_car_ids("Ids: tc-c1a218 and TC-C1A219.", ["TC-C1A218", "TC-C1A219"]) == "Ids: and."
    assert without_car_ids("No ids here.", []) == "No ids here."
