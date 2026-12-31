"""Live 2026-12-31: "pic send" → "Sending the main photos…", "both" → "coming in a few seconds", "both send wtf" →
the same again, and no photo ever arrived (the dealer's photo server answered 403 AllAccessDisabled).

Fixes: a failed photo gets one honest line with the sales number and the next turn stops promising; customers
never read "main photo"; a reply that quotes a car photo tells the bot which car it is.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.agent import Agent, AgentReply
from app.agent.agent import PHOTOS_DOWN_NOTE, photos_down, without_main_photo_words
from app.conversation.router import MessageRouter
from app.core.client_config import load_client_config
from app.core.clock import FixedClock
from app.core.sales_numbers import DEMO_SALES_NUMBER
from app.inventory import Car, MockInventoryAdapter
from app.providers.llm import MockLLM
from app.storage.models import Message
from app.storage.sqlite_repo import SQLiteRepository
from app.whatsapp.parse import InboundMessage

PHONE = "+919847012345"
NOW = datetime(2026, 12, 31, 2, 0, tzinfo=timezone.utc)
INNOVA = Car(id="TC-21F5AE", make="Toyota", model="Innova Crysta", year=2017, price=1510000, km=61776,
             fuel="diesel", transmission="automatic", location="Calicut showroom", image_url="https://x.test/i.webp")
STOCK = MockInventoryAdapter([INNOVA])


@pytest.fixture
def repo(tmp_path: Path):
    repository = SQLiteRepository(tmp_path / "photo_fail.db")
    yield repository
    repository.close()


class _WhatsApp:
    def __init__(self) -> None:
        self.texts: list[str] = []

    def send_text(self, to: str, text: str) -> str:
        self.texts.append(text)
        return f"wamid.out{len(self.texts)}"

    def mark_read(self, message_id: str, *, typing: bool = False) -> None:
        return None


class _BrokenPhotos:  # the photo server refuses every download
    def send(self, phone: str, car_id: str, *, number_id: str = "") -> bool:
        return False

    def find_car(self, car_id: str) -> Car | None:
        return STOCK.get_car(car_id)

    def send_url(self, *a, **kw) -> bool:
        return False


def test_failed_photos_get_one_honest_line_with_the_sales_number(clients_dir: Path, repo) -> None:
    class _Agent:
        def handle(self, phone: str, text: str, **kw) -> AgentReply:
            return AgentReply("Sending the photo now.", "en", photos=["TC-21F5AE"])

    wa = _WhatsApp()
    router = MessageRouter(load_client_config("truechoice", clients_dir), repo, lambda: _Agent(), wa,
                           FixedClock(NOW), photos=lambda: _BrokenPhotos())
    router.handle(InboundMessage(id="wamid.in1", phone=PHONE, type="text", timestamp=NOW, text="pic send"))
    assert wa.texts[-1].startswith("Sorry, the photos won't send right now") and DEMO_SALES_NUMBER in wa.texts[-1]
    stored = repo.list_messages("truechoice", PHONE)[-1]
    assert stored.meta["photo_failed"] == ["TC-21F5AE"]
    history = repo.list_messages("truechoice", PHONE)
    assert photos_down(history, NOW + timedelta(minutes=5))  # the next turn is told not to promise again
    assert not photos_down(history, NOW + timedelta(hours=2))


def test_the_next_turn_is_told_photos_are_down(clients_dir: Path, repo, clock: FixedClock) -> None:
    repo.add_message(Message("truechoice", PHONE, "out", "Sorry, the photos won't send right now.", clock.now(),
                             source="ai_agent", meta={"photo_failed": ["TC-21F5AE"]}))
    llm = MockLLM([MockLLM.text("Sorry, the photos aren't available right now.")])
    Agent(load_client_config("truechoice", clients_dir), llm, repo, STOCK, clock).handle(PHONE, "both send")
    assert PHOTOS_DOWN_NOTE in llm.calls[0].messages[-1].content


def test_customers_never_read_main_photo() -> None:
    assert without_main_photo_words("Sending the main photos of both Innovas now.") == \
        "Sending the photos of both Innovas now."
    assert without_main_photo_words("Here is the main photo.") == "Here is the photo."
    assert without_main_photo_words("Main pics coming") == "pics coming"


def test_a_reply_to_a_car_photo_names_that_car(clients_dir: Path, repo, clock: FixedClock) -> None:
    repo.add_message(Message("truechoice", PHONE, "out", "[photo] Innova", clock.now(), source="ai_agent",
                             wa_id="wamid.photo1", meta={"photo": "TC-21F5AE"}))
    llm = MockLLM([MockLLM.text("Yes, it is automatic.")])
    agent = Agent(load_client_config("truechoice", clients_dir), llm, repo, STOCK, clock)
    agent.handle(PHONE, "is this automatic?", inbound_meta={"reply_to": "wamid.photo1"})
    note = llm.calls[0].messages[-1].content
    assert "replied to our photo of 2017 Toyota Innova Crysta" in note and "TC-21F5AE" in note
