"""More photos of one car (user, 2026-12-30): the first time one main photo; asked for more, every photo of it."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
import respx

import app.conversation.photos as photos_module
from app.agent import Agent, AgentReply
from app.agent.tools import MAX_GALLERY_PHOTOS, ToolContext, run_tool, send_car_photo
from app.conversation.photos import PhotoSender, caption
from app.conversation.router import MessageRouter
from app.core.client_config import load_client_config
from app.core.clock import FixedClock
from app.inventory import Car, MockInventoryAdapter
from app.providers.llm import MockLLM, ToolCall
from app.storage.models import Message
from app.storage.sqlite_repo import SQLiteRepository
from app.whatsapp.client import WhatsAppClient
from app.whatsapp.parse import InboundMessage

PHONE = "+919847012345"
MAIN = "https://photos.test/cars/ciaz-1.webp"
URLS = [MAIN, "https://photos.test/cars/ciaz-2.webp", "https://photos.test/cars/ciaz-3.webp"]
NOW = datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)


def car(car_id: str, status: str = "available") -> Car:
    return Car(id=car_id, make="Maruti Suzuki", model="Ciaz Zeta", year=2018, price=595000, km=38000,
               fuel="petrol", transmission="automatic", location="Makkaraparamba showroom", image_url=MAIN,
               status=status)


def stock(monkeypatch, photos: list[str] | None = None) -> tuple[MockInventoryAdapter, list[str]]:
    """Mock stock whose get_car_photos returns `photos` and counts its calls (each is a network request live)."""
    inv = MockInventoryAdapter([car("TC-C1A218"), car("TC-000002"), car("TC-SOLD01", status="sold")])
    calls: list[str] = []

    def get_car_photos(car_id: str) -> list[str]:
        calls.append(car_id)
        return list(URLS if photos is None else photos)

    monkeypatch.setattr(inv, "get_car_photos", get_car_photos)
    return inv, calls


@pytest.fixture
def repo(tmp_path: Path):
    repository = SQLiteRepository(tmp_path / "more_photos.db")
    yield repository
    repository.close()


def ctx(clients_dir: Path, repo: SQLiteRepository, inv: MockInventoryAdapter) -> ToolContext:
    return ToolContext(load_client_config("truechoice", clients_dir), repo, inv, PHONE, NOW)


def sent(repo: SQLiteRepository, **meta) -> None:
    repo.add_message(Message("truechoice", PHONE, "out", "[photo] earlier", NOW, source="ai_agent", meta=meta))


def test_all_photos_queues_every_photo_once(clients_dir, repo, monkeypatch) -> None:
    inv, calls = stock(monkeypatch)
    c = ctx(clients_dir, repo, inv)
    result = json.loads(send_car_photo(c, {"car_ids": ["tc-c1a218"], "all_photos": True}).content)
    assert c.gallery == ("TC-C1A218", URLS) and c.photos == []
    assert result["will_send_photos"] == 3
    send_car_photo(c, {"car_ids": ["TC-C1A218"], "all_photos": True})  # asked twice in one turn
    assert calls == ["TC-C1A218"]  # one request to the stock site, not two
    send_car_photo(c, {"car_ids": ["TC-C1A218"]})  # its main photo is already in the gallery
    assert c.photos == []


def test_first_photo_request_does_not_fetch_the_gallery(clients_dir, repo, monkeypatch) -> None:
    inv, calls = stock(monkeypatch)
    c = ctx(clients_dir, repo, inv)
    send_car_photo(c, {"car_ids": ["TC-C1A218"]})
    assert c.photos == ["TC-C1A218"] and c.gallery is None and calls == []


def test_all_photos_skips_photos_already_sent(clients_dir, repo, monkeypatch) -> None:
    inv, _ = stock(monkeypatch)
    sent(repo, photo="TC-C1A218", photo_url=MAIN)  # the main photo, as PhotoSender.send stores it
    sent(repo, photo_url=URLS[1], car_id="TC-C1A218")
    c = ctx(clients_dir, repo, inv)
    result = json.loads(send_car_photo(c, {"car_ids": ["TC-C1A218"], "all_photos": True}).content)
    assert c.gallery == ("TC-C1A218", [URLS[2]]) and result["will_send_photos"] == 1


def test_all_photos_needs_exactly_one_car(clients_dir, repo, monkeypatch) -> None:
    inv, calls = stock(monkeypatch)
    c = ctx(clients_dir, repo, inv)
    result = run_tool(c, ToolCall("1", "send_car_photo", {"car_ids": ["TC-C1A218", "TC-000002"],
                                                          "all_photos": True}))
    assert result.is_error and "exactly one car" in json.loads(result.content)["error"]
    assert c.gallery is None and calls == []


def test_all_photos_of_an_unavailable_car(clients_dir, repo, monkeypatch) -> None:
    inv, calls = stock(monkeypatch)
    c = ctx(clients_dir, repo, inv)
    result = json.loads(send_car_photo(c, {"car_ids": ["TC-SOLD01"], "all_photos": True}).content)
    assert result["not_available_now"] == ["TC-SOLD01"] and c.gallery is None and calls == []


def test_nothing_left_to_send_says_so(clients_dir, repo, monkeypatch) -> None:
    inv, _ = stock(monkeypatch)
    for url in URLS:
        sent(repo, photo_url=url, car_id="TC-C1A218")
    c = ctx(clients_dir, repo, inv)
    result = json.loads(send_car_photo(c, {"car_ids": ["TC-C1A218"], "all_photos": True}).content)
    assert result["will_send_photos"] == 0 and "already sent" in result["reply"] and "sales team" in result["reply"]
    assert c.gallery is None

    inv, _ = stock(monkeypatch, photos=[MAIN])  # the dealer has only the main photo, and it was sent
    c = ctx(clients_dir, repo, inv)
    result = json.loads(send_car_photo(c, {"car_ids": ["TC-C1A218"], "all_photos": True}).content)
    assert "the only photo of this car" in result["reply"]


def test_gallery_is_capped(clients_dir, repo, monkeypatch) -> None:
    inv, _ = stock(monkeypatch, photos=[f"https://photos.test/{i}.webp" for i in range(50)])
    c = ctx(clients_dir, repo, inv)
    send_car_photo(c, {"car_ids": ["TC-C1A218"], "all_photos": True})
    assert c.gallery and len(c.gallery[1]) == MAX_GALLERY_PHOTOS


def test_agent_reply_carries_the_gallery_without_a_duplicate_main_photo(clients_dir, repo, monkeypatch) -> None:
    inv, _ = stock(monkeypatch)
    llm = MockLLM([MockLLM.tool("send_car_photo", car_ids=["TC-C1A218"], all_photos=True),
                   MockLLM.text("Sending all the photos now.")])
    agent = Agent(load_client_config("truechoice", clients_dir), llm, repo, inv, FixedClock(NOW))
    reply = agent.handle(PHONE, "send more photos of the ciaz")
    assert reply.gallery == ("TC-C1A218", URLS)
    assert reply.photos == []  # the promise is kept by the gallery: no extra main photo queued in code
    assert reply.text == "Sending all the photos now."


class _Photos:
    """Records what the router asks PhotoSender to send, into the same log as the texts."""

    def __init__(self, log: list, inv: MockInventoryAdapter) -> None:
        self.log, self.inv = log, inv
        self.numbers: list[str] = []  # the WhatsApp number each photo was tagged with

    def send(self, phone: str, car_id: str, *, number_id: str = "") -> bool:
        self.log.append(("photo", car_id))
        self.numbers.append(number_id)
        return True

    def find_car(self, car_id: str) -> Car | None:
        return self.inv.get_car(car_id)

    def send_url(self, phone: str, car: Car, url: str, caption_text: str | None, *, number_id: str = "") -> bool:
        self.log.append(("url", url, caption_text))
        self.numbers.append(number_id)
        return url != URLS[1]  # one photo fails: the rest still go


class _WhatsApp:
    def __init__(self, log: list) -> None:
        self.log = log

    def send_text(self, to: str, text: str) -> str:
        self.log.append(("text", text))
        return f"wamid.{len(self.log)}"

    def mark_read(self, message_id: str, *, typing: bool = False) -> None:
        return None


def test_router_sends_gallery_after_main_photos_before_the_question(clients_dir, repo, monkeypatch) -> None:
    inv, _ = stock(monkeypatch)
    text = ("Here it is:\n\n*2018 Maruti Suzuki Ciaz Zeta*\nPrice: ₹5.95 lakh\n\n"
            "Shall I book a test drive?")

    class _Agent:
        def handle(self, phone: str, text_in: str, **kw) -> AgentReply:
            return AgentReply(text, "en", tools_used=["search_cars"], photos=["TC-000002"],
                              gallery=("TC-C1A218", list(URLS)))

    log: list = []
    router = MessageRouter(load_client_config("truechoice", clients_dir), repo, lambda: _Agent(), _WhatsApp(log),
                           FixedClock(NOW), photos=lambda: _Photos(log, inv))
    assert router.handle(InboundMessage(id="wamid.in1", phone=PHONE, type="text", timestamp=NOW,
                                        text="more photos of the ciaz please")) == "replied"
    first = caption(inv.get_car("TC-C1A218"))
    assert log == [("text", text.removesuffix("\n\nShall I book a test drive?")),
                   ("photo", "TC-000002"),
                   ("url", URLS[0], first), ("url", URLS[1], None), ("url", URLS[2], None),
                   ("text", "Shall I book a test drive?")]


@respx.mock
def test_send_url_caches_media_per_url_and_records_it(clients_dir, repo, monkeypatch, clock) -> None:
    monkeypatch.setattr(photos_module, "to_jpeg", lambda data, ffmpeg: b"\xff\xd8\xff" + data)
    downloads = [respx.get(url).mock(return_value=httpx.Response(200, content=b"RIFFwebp")) for url in URLS[:2]]
    upload = respx.post("https://graph.facebook.com/v25.0/123/media").mock(
        side_effect=[httpx.Response(200, json={"id": "img-1"}), httpx.Response(200, json={"id": "img-2"})])
    send = respx.post("https://graph.facebook.com/v25.0/123/messages").mock(
        return_value=httpx.Response(200, json={"messages": [{"id": "wamid.p"}]}))
    inv = MockInventoryAdapter([car("TC-C1A218")])
    sender = PhotoSender(load_client_config("truechoice", clients_dir), lambda: inv, WhatsAppClient("123", "t"),
                         repo, clock, "ffmpeg")
    ciaz = inv.get_car("TC-C1A218")
    assert sender.send_url(PHONE, ciaz, URLS[0], caption(ciaz))
    assert sender.send_url(PHONE, ciaz, URLS[1], None)
    assert sender.send(PHONE, "TC-C1A218")  # the main photo = URLS[0]: its cached media id is reused
    assert [d.call_count for d in downloads] == [1, 1] and upload.call_count == 2
    bodies = [json.loads(c.request.content)["image"] for c in send.calls]
    assert bodies[0] == {"id": "img-1", "caption": caption(ciaz)} and bodies[1] == {"id": "img-2"}
    metas = [m.meta for m in repo.list_messages("truechoice", PHONE)]
    assert metas == [{"photo_url": URLS[0], "car_id": "TC-C1A218"},
                     {"photo_url": URLS[1], "car_id": "TC-C1A218", "extra_photo": True},
                     {"photo": "TC-C1A218", "photo_url": URLS[0]}]


# Live chat 2026-12-30: "send photo" again got "the photo was already sent", then the sales number.
def test_asking_again_for_a_car_already_pictured_sends_all_its_photos(clients_dir, repo, monkeypatch) -> None:
    inv, calls = stock(monkeypatch)
    sent(repo, photo="TC-C1A218", photo_url=MAIN)  # its main photo went out earlier in this chat
    c = ctx(clients_dir, repo, inv)
    result = json.loads(send_car_photo(c, {"car_ids": ["TC-C1A218"]}).content)  # no all_photos: the AI forgot it
    assert calls == ["TC-C1A218"]
    assert c.gallery == ("TC-C1A218", URLS[1:])  # the photos they haven't got yet, not "already sent"
    assert result["will_send_photos"] == 2 and "photo_already_sent_above" not in result


def test_first_ask_for_a_car_still_sends_only_its_main_photo(clients_dir, repo, monkeypatch) -> None:
    inv, calls = stock(monkeypatch)
    c = ctx(clients_dir, repo, inv)
    send_car_photo(c, {"car_ids": ["TC-C1A218"]})
    assert c.photos == ["TC-C1A218"] and c.gallery is None and calls == []  # no stock request for a first photo


def test_the_ai_is_told_photos_come_before_the_sales_number(clients_dir) -> None:
    from app.agent import prompts
    system = prompts.build_system_prompt(load_client_config("truechoice", clients_dir))
    assert "never instead of photos" in system


# Live chat 2026-12-30: "scratches undo" got "Sales team number venamo?" instead of the number.
def test_unknown_car_details_get_the_sales_number_at_once(clients_dir, repo) -> None:
    from app.agent import prompts
    from app.core import sales_numbers
    system = prompts.build_system_prompt(load_client_config("truechoice", clients_dir))
    assert "scratches" in system and "don't ask whether they want it" in system
    assert "A photo of a part → send_car_photo" in system
    assert "asks a car detail we don't have (then give it at once" in sales_numbers.prompt_note(repo, "truechoice")


# Bug 2026-12-30: photos were saved without the customer's WhatsApp number, so a marketing manager's
# dashboard (which shows only the numbers they handle) left them out of the chat.
def test_photos_are_tagged_with_the_number_the_customer_wrote_to(clients_dir, repo, monkeypatch) -> None:
    inv, _ = stock(monkeypatch)

    class _Agent:
        def handle(self, phone: str, text_in: str, **kw) -> AgentReply:
            return AgentReply("Here you go.", "en", photos=["TC-000002"], gallery=("TC-C1A218", list(URLS)))

    log: list = []
    photos = _Photos(log, inv)
    router = MessageRouter(load_client_config("truechoice", clients_dir), repo, lambda: _Agent(), _WhatsApp(log),
                           FixedClock(NOW), photos=lambda: photos)
    router.handle(InboundMessage(id="wamid.in2", phone=PHONE, type="text", timestamp=NOW, text="photos",
                                 number_id="NUM-2"))
    assert photos.numbers and set(photos.numbers) == {"NUM-2"}


def test_photo_sender_saves_the_number_on_the_message(clients_dir, repo, clock, monkeypatch) -> None:
    inv = MockInventoryAdapter([car("TC-C1A218")])
    sender = PhotoSender(load_client_config("truechoice", clients_dir), lambda: inv, WhatsAppClient("123", "t"),
                         repo, clock, "ffmpeg")
    monkeypatch.setattr(sender, "url_media_id", lambda url: "img-1")
    monkeypatch.setattr(sender.whatsapp, "send_image", lambda phone, media_id, cap: "wamid.p1")
    assert sender.send(PHONE, "TC-C1A218", number_id="NUM-2")
    saved = repo.list_messages("truechoice", PHONE)[-1]
    assert saved.meta["number_id"] == "NUM-2" and saved.number_id in ("", "NUM-2")  # column only on the v2 schema
