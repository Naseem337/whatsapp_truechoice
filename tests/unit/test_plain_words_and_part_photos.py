"""Live 2027-01-01: "The tool says only the photo of this i20 is available…", "Video call is not something I can
arrange from here", "Our stock list doesn't have km/l figures". The bot is a polite senior sales executive: it never
talks about how it works. "Need engine photo" sends the car's engine room photos from the dealer's app.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.agent.agent import internal_words_problem
from app.agent.tools import ToolContext, send_car_photo
from app.core.client_config import load_client_config
from app.inventory import Car, MockInventoryAdapter
from app.inventory.carlet_adapter import part_urls
from app.storage.sqlite_repo import SQLiteRepository

PHONE = "+919800000606"
NOW = datetime(2027, 1, 1, 6, 0, tzinfo=timezone.utc)
I20 = Car(id="TC-0000I2", make="Hyundai", model="i20", year=2019, price=650000, km=40000, fuel="petrol",
          transmission="manual", location="Pattambi showroom", image_url="https://x.test/main.webp")
ENGINE = ["https://x.test/engine-1.webp", "https://x.test/engine-2.webp"]


@pytest.mark.parametrize("text", [
    "The tool says only the photo of this i20 is available.",
    "Video call is not something I can arrange from here.",
    "Our stock list doesn't have km/l figures, so I can't quote exact mileage.",
    "I can't search cars by registration number from here.",
    "I can't match 0041 to any car in our stock details here.",
])
def test_talk_about_how_the_bot_works_is_sent_back(text: str) -> None:
    assert internal_words_problem(text)


@pytest.mark.parametrize("text", [
    "Our sales team will confirm the mileage: +91 98765 43210.",
    "The engine photos are coming.",
    "Our sales team will send you the video and details: +91 98765 43210.",
])
def test_plain_customer_words_pass(text: str) -> None:
    assert internal_words_problem(text) is None


def test_the_dealer_app_groups_photos_by_part() -> None:
    row = {"image": {"original": "https://x.test/main.webp"},
           "engineImages": [{"original": ENGINE[0]}, {"original": ENGINE[1]}, {"thumbnail": "no original"}],
           "interiorImages": [{"original": "https://x.test/seat.webp"}]}
    assert part_urls(row, "engine") == ENGINE
    assert part_urls(row, "interior") == ["https://x.test/seat.webp"] and part_urls(row, "tyres") == []


@pytest.fixture
def ctx(clients_dir: Path, tmp_path: Path, monkeypatch):
    repo = SQLiteRepository(tmp_path / "parts.db")
    inv = MockInventoryAdapter([I20])
    monkeypatch.setattr(inv, "get_car_photos",
                        lambda car_id, part=None: list(ENGINE) if part == "engine" else [] if part else [I20.image_url])
    yield ToolContext(load_client_config("truechoice", clients_dir), repo, inv, PHONE, NOW)
    repo.close()


def test_engine_photo_sends_the_engine_room_photos(ctx: ToolContext) -> None:
    result = json.loads(send_car_photo(ctx, {"car_ids": [I20.id], "part": "engine"}).content)
    assert result["will_send_photos"] == 2 and ctx.gallery == (I20.id, ENGINE)


def test_no_photos_of_that_part_is_said_plainly(ctx: ToolContext) -> None:
    result = json.loads(send_car_photo(ctx, {"car_ids": [I20.id], "part": "tyres"}).content)
    assert result["will_send_photos"] == 0 and "sales team can send them" in result["reply"]
    assert "tool" not in result["reply"].replace("never mention tools", "")
