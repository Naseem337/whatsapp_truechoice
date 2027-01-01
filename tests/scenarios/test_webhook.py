"""Meta → webhook → router → agent → WhatsApp send, with a scripted LLM and a mocked Graph API."""

from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from app.core.client_config import load_client_config
from app.core.clock import FixedClock
from app.main import create_app
from app.providers.llm import MockLLM
from app.providers.stt import MockSTT, STTError, Transcript
from app.providers.tts import MockTTS
import app.conversation.voice_out as voice_out_module
from app.runtime import Runtime
from app.settings import SecretNotFound
from app.storage.sqlite_repo import SQLiteRepository
from app.whatsapp.client import WhatsAppClient, WhatsAppError
from app.whatsapp.parse import parse_webhook, verify_signature

PHONE_ID = "123456789"
GRAPH = f"https://graph.facebook.com/v25.0/{PHONE_ID}/messages"
SECRET = "app-secret"
CUSTOMER = "+919847012345"
SECRETS = {"truechoice/whatsapp_token": "wa-token", "truechoice/whatsapp_app_secret": SECRET,
           "truechoice/whatsapp_verify_token": "verify-me"}


class DictSecrets:
    def get(self, name: str) -> str:
        if name not in SECRETS:
            raise SecretNotFound(name)
        return SECRETS[name]


def payload(*messages: dict, phone_id: str = PHONE_ID, statuses: list | None = None) -> dict:
    value = {"messaging_product": "whatsapp", "metadata": {"phone_number_id": phone_id},
             "contacts": [{"wa_id": "919847012345", "profile": {"name": "Arun"}}],
             "messages": list(messages)}
    if statuses:
        value = {"metadata": {"phone_number_id": phone_id}, "statuses": statuses}
    return {"object": "whatsapp_business_account",
            "entry": [{"id": "waba", "changes": [{"field": "messages", "value": value}]}]}


def text_msg(body: str, msg_id: str = "wamid.1") -> dict:
    return {"from": "919847012345", "id": msg_id, "timestamp": "1792219612", "type": "text", "text": {"body": body}}


def signed(body: bytes) -> dict[str, str]:
    digest = hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    return {"X-Hub-Signature-256": f"sha256={digest}", "Content-Type": "application/json"}


MEDIA_URL = "https://lookaside.fbsbx.com/whatsapp_business/attachments/?mid=media-1"
VOICE_BYTES = b"OggS-not-really-audio"


@pytest.fixture
def stt() -> MockSTT:
    return MockSTT()


def make_env(monkeypatch, clients_dir: Path, tmp_path: Path, clock: FixedClock, stt, tts=None):
    monkeypatch.setenv("TRUECHOICE_WHATSAPP_PHONE_NUMBER_ID", PHONE_ID)
    monkeypatch.setenv("TRUECHOICE_STAFF_NUMBERS", "")
    config = load_client_config("truechoice", clients_dir)
    repo = SQLiteRepository(tmp_path / "webhook.db")
    llm = MockLLM()
    runtime = Runtime({"truechoice": config}, repo, DictSecrets(), clock, llm=llm, stt=stt, tts=tts,
                      ffmpeg="ffmpeg" if tts else None)
    monkeypatch.setattr(voice_out_module, "wav_to_ogg_opus", lambda wav, ffmpeg: b"OggS" + wav)
    with respx.mock(assert_all_called=False) as graph:
        sent = graph.post(GRAPH).mock(return_value=httpx.Response(200, json={"messages": [{"id": "wamid.out"}]}))
        graph.get("https://graph.facebook.com/v25.0/media-1").mock(return_value=httpx.Response(200, json={
            "url": MEDIA_URL, "mime_type": "audio/ogg; codecs=opus", "file_size": len(VOICE_BYTES), "id": "media-1"}))
        graph.get(MEDIA_URL).mock(return_value=httpx.Response(200, content=VOICE_BYTES))
        graph.post(f"https://graph.facebook.com/v25.0/{PHONE_ID}/media").mock(
            return_value=httpx.Response(200, json={"id": "uploaded-voice"}))
        yield TestClient(create_app(runtime)), llm, repo, sent
    repo.close()


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, clients_dir: Path, tmp_path: Path, clock: FixedClock, stt: MockSTT):
    yield from make_env(monkeypatch, clients_dir, tmp_path, clock, stt)


@pytest.fixture
def env_with_voice(monkeypatch: pytest.MonkeyPatch, clients_dir: Path, tmp_path: Path, clock: FixedClock,
                   stt: MockSTT):
    tts = MockTTS()
    monkeypatch.setenv("VOICE_POLICY", "mirror")  # voice replies are off on the live bot (2026-12-25); tested on
    for item in make_env(monkeypatch, clients_dir, tmp_path, clock, stt, tts):
        yield (*item, tts)


@pytest.fixture
def env_without_stt(monkeypatch: pytest.MonkeyPatch, clients_dir: Path, tmp_path: Path, clock: FixedClock):
    yield from make_env(monkeypatch, clients_dir, tmp_path, clock, None)  # no Sarvam key in DictSecrets


def post(client: TestClient, data: dict):
    body = json.dumps(data).encode()
    return client.post("/webhook/truechoice", content=body, headers=signed(body))


def sent_bodies(route) -> list[dict]:
    return [json.loads(call.request.content) for call in route.calls]


def test_verification_handshake(env) -> None:
    client, *_ = env
    ok = client.get("/webhook/truechoice", params={"hub.mode": "subscribe", "hub.verify_token": "verify-me",
                                                   "hub.challenge": "1158201444"})
    assert ok.status_code == 200 and ok.text == "1158201444"
    bad = client.get("/webhook/truechoice", params={"hub.mode": "subscribe", "hub.verify_token": "nope",
                                                    "hub.challenge": "x"})
    assert bad.status_code == 403
    assert client.get("/webhook/someone-else").status_code == 404


def test_text_message_gets_agent_reply(env) -> None:
    client, llm, repo, sent = env
    llm.script.append(MockLLM.text("Hello! Which car are you looking for?"))
    response = post(client, payload(text_msg("Which cars do you have?")))
    assert response.status_code == 200 and response.json() == {"received": 1}

    read_receipt, reply = sent_bodies(sent)
    assert read_receipt == {"messaging_product": "whatsapp", "status": "read", "message_id": "wamid.1",
                            "typing_indicator": {"type": "text"}}
    assert reply["to"] == "919847012345" and reply["text"]["body"] == "Hello! Which car are you looking for?"
    assert sent.calls[1].request.headers["Authorization"] == "Bearer wa-token"
    stored = repo.list_messages("truechoice", CUSTOMER)
    assert [(m.direction, m.id if m.direction == "in" else None) for m in stored] == [("in", "wamid.1"), ("out", None)]


def test_bad_signature_is_rejected(env) -> None:
    client, llm, _, sent = env
    body = json.dumps(payload(text_msg("Hi"))).encode()
    assert client.post("/webhook/truechoice", content=body,
                       headers={"X-Hub-Signature-256": "sha256=deadbeef"}).status_code == 403
    assert client.post("/webhook/truechoice", content=body).status_code == 403
    assert llm.calls == [] and sent.calls.call_count == 0


def test_duplicate_delivery_is_answered_once(env) -> None:
    client, llm, _, sent = env
    llm.script.append(MockLLM.text("Hello!"))
    post(client, payload(text_msg("Which cars do you have?")))
    post(client, payload(text_msg("Which cars do you have?")))
    assert len(llm.calls) == 1 and sent.calls.call_count == 2  # one read receipt + one reply


def test_statuses_and_other_numbers_are_ignored(env) -> None:
    client, llm, _, sent = env
    assert post(client, payload(statuses=[{"id": "wamid.out", "status": "delivered"}])).json() == {"received": 0}
    assert post(client, payload(text_msg("Hi"), phone_id="999")).json() == {"received": 0}
    assert llm.calls == [] and sent.calls.call_count == 0


def test_paused_chat_is_stored_but_not_answered(env, clock) -> None:
    client, llm, repo, sent = env
    repo.set_bot_paused("truechoice", CUSTOMER, True, at=clock.now(), reason="handoff")
    post(client, payload(text_msg("Hello, are you there?")))
    assert llm.calls == [] and sent.calls.call_count == 0
    assert repo.list_messages("truechoice", CUSTOMER)[0].text == "Hello, are you there?"


VOICE = {"from": "919847012345", "id": "wamid.v", "timestamp": "1792219612", "type": "audio",
         "audio": {"id": "media-1", "mime_type": "audio/ogg; codecs=opus", "voice": True}}


def test_voice_note_is_transcribed_and_answered(env, stt) -> None:
    client, llm, repo, sent = env
    stt.script.append(Transcript("എനിക്ക് പത്ത് ലക്ഷത്തിന് താഴെ ഒരു എസ്‌യുവി വേണം", "ml-IN", 1.0))
    llm.script.append(MockLLM.text("ഉണ്ട്! ഏത് ഇന്ധനം വേണം?"))
    post(client, payload(VOICE))

    assert stt.calls == [(VOICE_BYTES, "audio/ogg; codecs=opus")]
    prompt = llm.calls[0].messages[-1].content
    assert "Message type: voice" in prompt and "transcribed from a voice note" in prompt
    assert prompt.endswith("എനിക്ക് പത്ത് ലക്ഷത്തിന് താഴെ ഒരു എസ്‌യുവി വേണം")
    assert "Reply language: Malayalam" in prompt
    read_receipt, reply = sent_bodies(sent)
    assert read_receipt["status"] == "read" and reply["text"]["body"] == "ഉണ്ട്! ഏത് ഇന്ധനം വേണം?"
    inbound = repo.list_messages("truechoice", CUSTOMER)[0]
    assert (inbound.id, inbound.source, inbound.text) == ("wamid.v", "voice", "എനിക്ക് പത്ത് ലക്ഷത്തിന് താഴെ ഒരു എസ്‌യുവി വേണം")


@pytest.mark.parametrize(("result", "expected"), [
    (Transcript("", "ml-IN", 0.9), "Didn't catch that"),
    (Transcript("hmm", None, 0.2), "Didn't catch that"),
    (STTError("too long", too_long=True), "a bit long"),
    (STTError("Sarvam HTTP 500"), "Can't play voice notes"),
])
def test_voice_problems_get_a_helpful_reply(env, stt, result, expected) -> None:
    client, llm, repo, sent = env
    stt.script.append(result)
    post(client, payload(VOICE))
    assert llm.calls == []
    assert expected in sent_bodies(sent)[-1]["text"]["body"]
    assert repo.list_messages("truechoice", CUSTOMER)[0].text.startswith("[voice note:")


def test_voice_without_speech_to_text_key_asks_to_type(env_without_stt) -> None:
    client, llm, _, sent = env_without_stt
    post(client, payload(VOICE))
    assert llm.calls == [] and "can you type it" in sent_bodies(sent)[-1]["text"]["body"]


def test_images_get_text_or_voice_reply(env) -> None:
    client, llm, _, sent = env
    image = {"from": "919847012345", "id": "wamid.i", "timestamp": "1792219612", "type": "image",
             "image": {"id": "media-2", "mime_type": "image/jpeg"}}
    post(client, payload(image))
    assert llm.calls == [] and "send text or a voice note" in sent_bodies(sent)[0]["text"]["body"]


def test_failed_send_does_not_crash(env) -> None:
    client, llm, _, sent = env
    sent.mock(return_value=httpx.Response(400, json={"error": {"message": "Re-engagement message", "code": 131047}}))
    llm.script.append(MockLLM.text("Hello!"))
    assert post(client, payload(text_msg("Hi"))).status_code == 200


# --------------------------------------------------------------------------- unit pieces


def test_parse_button_interactive_and_bad_sender() -> None:
    button = {"from": "919847012345", "id": "b1", "timestamp": "1", "type": "button",
              "button": {"text": "Stop alerts", "payload": "STOP"}, "context": {"id": "wamid.alert"}}
    interactive = {"from": "971501234567", "id": "i1", "timestamp": "1", "type": "interactive",
                   "interactive": {"type": "button_reply", "button_reply": {"id": "x", "title": "Yes"}}}
    junk = {"from": "12", "id": "j1", "timestamp": "1", "type": "text", "text": {"body": "hi"}}
    parsed = parse_webhook(payload(button, interactive, junk), PHONE_ID)
    assert [(m.id, m.phone, m.text, m.is_text) for m in parsed] == [
        ("b1", "+919847012345", "Stop alerts", True), ("i1", "+971501234567", "Yes", True)]
    assert parsed[0].context_id == "wamid.alert" and parsed[0].profile_name == "Arun"


def test_signature_check() -> None:
    body = b'{"a": 1}'
    good = hmac.new(b"s", body, hashlib.sha256).hexdigest()
    assert verify_signature("s", body, f"sha256={good}")
    assert not verify_signature("s", body + b" ", f"sha256={good}")
    assert not verify_signature("s", body, good) and not verify_signature("s", body, None)


@respx.mock
def test_client_error_carries_graph_code_and_long_text_is_cut() -> None:
    route = respx.post(GRAPH).mock(return_value=httpx.Response(200, json={"messages": [{"id": "m"}]}))
    wa = WhatsAppClient(PHONE_ID, "t")
    wa.send_text(CUSTOMER, "x" * 5000)
    assert len(json.loads(route.calls[0].request.content)["text"]["body"]) == 4096
    route.mock(return_value=httpx.Response(400, json={"error": {"message": "outside window", "code": 131047}}))
    with pytest.raises(WhatsAppError) as info:
        wa.send_text(CUSTOMER, "hi")
    assert info.value.code == 131047 and info.value.status == 400
    assert wa.mark_read("wamid.1") is False  # best effort, never raises



def test_voice_note_gets_voice_only_reply(env_with_voice, stt) -> None:
    client, llm, _, sent, tts = env_with_voice
    stt.script.append(Transcript("Showroom Sunday open aano?", "en-IN", 0.95))
    llm.script += [MockLLM.text("Illa sir, Sunday closed aanu. Monday muthal varam."),
                   MockLLM.text("ഇല്ല സാർ, ഞായറാഴ്ച അവധിയാണ്. തിങ്കളാഴ്ച മുതൽ വരാം.")]
    post(client, payload(VOICE))
    bodies = sent_bodies(sent)
    assert [b.get("type", "read") for b in bodies] == ["read", "audio"]  # no duplicate text
    assert bodies[1]["audio"] == {"id": "uploaded-voice", "voice": True}
    assert tts.calls == [("ഇല്ല സാർ, ഞായറാഴ്ച അവധിയാണ്. തിങ്കളാഴ്ച മുതൽ വരാം.", "ml-IN")]
    assert "WHOLE reply" in llm.calls[1].system  # the voice says everything


def test_voice_note_with_car_details_gets_one_text_and_no_voice(env_with_voice, stt) -> None:
    client, llm, _, sent, tts = env_with_voice
    stt.script.append(Transcript("Swift undo 7 lakhinu thazhe?", "en-IN", 0.95))
    llm.script += [MockLLM.tool("search_cars", model="swift", budget_max=700000),
                   MockLLM.text("Undu sir, 7 lakh-inu thazhe Swift und:\n"
                                "*2021 Maruti Suzuki Swift ZXi AMT* · ₹6,95,000 (TC-1002)\nIthil ethu venam?"),
                   MockLLM.text("ഉണ്ട് സാർ, 2021 Swift ₹6,95,000. വിവരങ്ങൾ മെസ്സേജിൽ അയച്ചിട്ടുണ്ട്.")]
    post(client, payload(VOICE))
    bodies = sent_bodies(sent)
    assert [b.get("type", "read") for b in bodies] == ["read", "text"]  # text OR voice, never both
    assert "*2021 Maruti Suzuki Swift ZXi AMT*" in bodies[1]["text"]["body"] and "Ithil ethu venam?" in bodies[1]["text"]["body"]
    assert tts.calls == []  # no voice was even made for a car list


def test_failed_voice_note_falls_back_to_text(env_with_voice, stt) -> None:
    client, llm, _, sent, tts = env_with_voice
    tts.fail = __import__("app.providers.tts", fromlist=["TTSError"]).TTSError("both voices down")
    stt.script.append(Transcript("Sunday open aano?", "en-IN", 0.95))
    llm.script += [MockLLM.text("Sunday closed aanu sir."), MockLLM.text("ഞായറാഴ്ച അവധിയാണ് സാർ.")]
    post(client, payload(VOICE))
    bodies = sent_bodies(sent)
    assert [b.get("type", "read") for b in bodies] == ["read", "text"]
    assert bodies[1]["text"]["body"] == "Sunday closed aanu sir."


def test_profile_name_is_a_hint_for_sir_or_madam_but_never_written(env, stt) -> None:
    client, llm, _, sent = env
    llm.script.append(MockLLM.text("Hello Arun sir! Which car are you looking for?"))
    post(client, payload(text_msg("Which cars do you have?")))
    context = llm.calls[0].messages[-1].content
    assert "WhatsApp profile name Arun (NEVER write their name" in context
    assert sent_bodies(sent)[-1]["text"]["body"] == "Hello sir! Which car are you looking for?"  # the name is cut, sir stays


def test_voice_replies_are_off_by_default(monkeypatch, clients_dir, tmp_path, clock, stt) -> None:
    monkeypatch.delenv("VOICE_POLICY", raising=False)
    tts = MockTTS()
    for client, llm, _, sent in make_env(monkeypatch, clients_dir, tmp_path, clock, stt, tts):
        stt.script.append(Transcript("Swift undo?", "en-IN", 0.95))
        llm.script.append(MockLLM.text("Ethu budget-il aanu nokkunnath?"))
        post(client, payload(VOICE))
        assert [b.get("type", "read") for b in sent_bodies(sent)] == ["read", "text"] and tts.calls == []


def test_text_message_gets_text_only(env_with_voice) -> None:
    client, llm, _, sent, tts = env_with_voice
    llm.script.append(MockLLM.text("Hello!"))
    post(client, payload(text_msg("Hi")))
    assert [b.get("type", "read") for b in sent_bodies(sent)] == ["read", "text"] and tts.calls == []


def test_voice_problems_and_ai_outage_get_text_only(env_with_voice, stt) -> None:
    client, llm, _, sent, tts = env_with_voice
    stt.script.append(Transcript("", "ml-IN", 1.0))
    post(client, payload(VOICE))
    assert [b.get("type", "read") for b in sent_bodies(sent)] == ["read", "text"]
    from app.providers.llm import LLMError
    stt.script.append(Transcript("Swift undo?", "en-IN", 0.95))
    llm.script.append(LLMError("fallback", "all providers failed: 429"))
    post(client, payload({**VOICE, "id": "wamid.v2"}))
    assert [b.get("type", "read") for b in sent_bodies(sent)][2:] == ["read", "text"]
    assert tts.calls == []


def test_typed_request_for_voice_gets_a_voice_note(env_with_voice) -> None:
    client, llm, _, sent, tts = env_with_voice
    # Brezza and Ertiga weren't searched this turn: the code looks them up and asks for one rewrite with
    # the real cars (strict data rule, 2026-12-24); the rewrite keeps the same words here.
    llm.script += [MockLLM.text("Brezza diesel automatic aanu, city-il nalla economy. Ertiga family-kku nallathu."),
                   MockLLM.text("Brezza diesel automatic aanu, city-il nalla economy. Ertiga family-kku nallathu."),
                   MockLLM.text("Brezza ഡീസൽ ഓട്ടോമാറ്റിക് ആണ്, സിറ്റിയിൽ നല്ല ഇക്കോണമി. Ertiga ഫാമിലിക്ക് നല്ലതാണ്.")]
    post(client, payload(text_msg("voice itt paray")))
    assert [b.get("type", "read") for b in sent_bodies(sent)] == ["read", "audio"]  # spoken, no duplicate text
    assert "asked for a voice reply" in llm.calls[0].messages[-1].content
    assert len(tts.calls) == 1


def test_car_list_for_a_voice_customer_is_sent_once_as_text(env_with_voice, stt) -> None:
    client, llm, _, sent, tts = env_with_voice
    tts.fail = __import__("app.providers.tts", fromlist=["TTSError"]).TTSError("both voices down")
    stt.script.append(Transcript("Swift undo 7 lakhinu thazhe?", "en-IN", 0.95))
    llm.script += [MockLLM.tool("search_cars", model="swift", budget_max=700000),
                   MockLLM.text("Undu, 7 lakh-inu thazhe Swift und:\n"
                                "*2021 Maruti Suzuki Swift ZXi AMT* · ₹6,95,000 (TC-1002)\nIthil ethu venam?"),
                   MockLLM.text("ഉണ്ട്, 2021 Swift ₹6,95,000. വിവരങ്ങൾ മെസ്സേജിൽ അയച്ചിട്ടുണ്ട്.")]
    post(client, payload(VOICE))
    texts = [b["text"]["body"] for b in sent_bodies(sent) if b.get("type") == "text"]
    assert texts == ["Undu, 7 lakh-inu thazhe Swift und:\n*2021 Maruti Suzuki Swift ZXi AMT* · ₹6,95,000\n"
                     "Ithil ethu venam?"]  # one text message, nothing repeated; the car id never reaches the customer


@pytest.mark.parametrize("message", [
    text_msg("👍"),
    text_msg("🙏🙏"),
    text_msg("❤️"),
    {"from": "919847012345", "id": "wamid.1", "timestamp": "1792219612", "type": "reaction",
     "reaction": {"message_id": "wamid.out", "emoji": "👍"}},
    {"from": "919847012345", "id": "wamid.1", "timestamp": "1792219612", "type": "sticker",
     "sticker": {"id": "stk1", "mime_type": "image/webp"}},
])
def test_emoji_reaction_or_sticker_gets_no_reply(env, message) -> None:
    client, llm, repo, sent = env
    post(client, payload(message))
    assert sent_bodies(sent) == []  # no answer, not even a read receipt or an "I only understand text" line
    assert llm.calls == []  # and no AI tokens spent
    [stored] = repo.list_messages("truechoice", CUSTOMER)
    assert stored.direction == "in"


def test_a_picture_still_gets_the_polite_text_or_voice_line(env) -> None:
    client, llm, repo, sent = env
    post(client, payload({"from": "919847012345", "id": "wamid.1", "timestamp": "1792219612", "type": "image",
                          "image": {"id": "img1", "mime_type": "image/jpeg"}}))
    assert len(sent_bodies(sent)) == 1 and "text" in sent_bodies(sent)[0]


def test_several_numbers_one_bot_each_reply_from_its_own_number(monkeypatch, clients_dir, tmp_path, clock, stt) -> None:
    """Two showroom numbers share one bot: a customer is answered from the number they wrote to, the unknown
    third number is ignored, and the chat is filed under that number's showroom."""
    from app.core.client_config import WhatsAppNumber

    monkeypatch.setenv("TRUECHOICE_WHATSAPP_PHONE_NUMBER_ID", PHONE_ID)
    monkeypatch.setenv("TRUECHOICE_STAFF_NUMBERS", "")
    config = load_client_config("truechoice", clients_dir)
    config.whatsapp.numbers = [WhatsAppNumber(phone_number_id="555000111", label="Cochin", showroom="Cochin")]
    repo = SQLiteRepository(tmp_path / "multi.db")
    llm = MockLLM()
    runtime = Runtime({"truechoice": config}, repo, DictSecrets(), clock, llm=llm)
    with respx.mock(assert_all_called=False) as graph:
        main = graph.post(GRAPH).mock(return_value=httpx.Response(200, json={"messages": [{"id": "wamid.m"}]}))
        second = graph.post("https://graph.facebook.com/v25.0/555000111/messages").mock(
            return_value=httpx.Response(200, json={"messages": [{"id": "wamid.s"}]}))
        client = TestClient(create_app(runtime))
        llm.script.extend([MockLLM.text("Namaskaram!"), MockLLM.text("Namaskaram, Cochin!")])
        assert post(client, payload(text_msg("Hi", "wamid.a"))).json() == {"received": 1}
        assert post(client, payload(text_msg("Hi", "wamid.b"), phone_id="555000111")).json() == {"received": 1}
        assert post(client, payload(text_msg("Hi", "wamid.c"), phone_id="999")).json() == {"received": 0}
    assert any(b.get("type") == "text" for b in sent_bodies(main)) and any(
        b.get("type") == "text" for b in sent_bodies(second))
    assert repo.get_rating("truechoice", CUSTOMER).showroom == "Cochin"  # the Cochin number was used last
    repo.close()


def test_restart_makes_the_bot_forget_but_keeps_the_chat(env) -> None:
    client, llm, repo, sent = env
    llm.script.extend([MockLLM.text("Swift undo, 2019 model."), MockLLM.text("Which SUV would you like?")])
    post(client, payload(text_msg("Swift undo?", "wamid.r1")))
    restart = post(client, payload(text_msg("RESTART", "wamid.r2")))
    assert restart.status_code == 200
    assert any("start fresh" in (b.get("text") or {}).get("body", "") or "puthuthayi" in (b.get("text") or {}).get("body", "")
               for b in sent_bodies(sent))
    stored = [m.text for m in repo.list_messages("truechoice", CUSTOMER, limit=50)]
    assert "Swift undo?" in stored and "— conversation restarted —" in stored  # nothing deleted
    post(client, payload(text_msg("Any SUV options?", "wamid.r3")))
    seen = " ".join(m.content for m in llm.calls[-1].messages if isinstance(m.content, str))
    assert "Swift undo" not in seen  # the earlier chat is forgotten


def test_a_hello_with_a_question_sends_the_welcome_then_the_answer(env) -> None:
    # User, 2027-01-01: the dealer's welcome (with the app links) first, then the answer to their question.
    client, llm, _, sent = env
    llm.script.append(MockLLM.text("Yes, we have Swift cars. What's your budget?"))
    post(client, payload(text_msg("Hi, do you have a Swift?")))
    texts = [b["text"]["body"] for b in sent_bodies(sent) if "text" in b]
    assert texts[0].startswith("Hi! Welcome to True Choice.") and "play.google.com" in texts[0]
    assert texts[1] == "Yes, we have Swift cars. What's your budget?"
