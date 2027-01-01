"""MessageRouter: what happens to each inbound WhatsApp message (PLAN.md §1).

Order: dedupe → staff command (RESUME / LEAD, staff numbers only) → keywords (STOP, START,
YES to a lead's confirmation) → paused chat (store only; auto-resumes after 24 h)
→ staff-already-replied check (Coexistence race guard) → voice note (→ text, then keywords)
/ other media (polite "text or voice please") → agent → send reply → handoff if requested.

Staff messages that aren't commands go to the agent like a customer's, so staff can test
the bot (on Meta's test number, only registered numbers can message it at all).
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from threading import Lock, RLock
from typing import Any, Literal

from app.agent import Agent, AgentReply
from app.agent.agent import split_after_cars
from app.conversation.optout import opt_in_confirmation, opt_out_confirmation, reply_language
from app.conversation.photos import PhotoSender, caption
from app.conversation.voice_in import VOICE_PROBLEM_REPLY, VoiceIn
from app.conversation.voice_out import VoiceOut
from app.core.client_config import ClientConfig
from app.core.clock import Clock
from app.core.language import classify_confirmation, is_closer, is_emoji_only, is_opt_in, is_opt_out
from app.core import sales_numbers
from app.core.phone import mask_phone
from app.handoff.handoff import HandoffService
from app.handoff.staff_commands import StaffCommands
from app.leads.service import LeadService
from app.storage.models import Customer, Message
from app.storage.repository import Repository
from app.whatsapp.client import WhatsAppClient, WhatsAppError
from app.whatsapp.parse import InboundMessage

log = logging.getLogger(__name__)

Outcome = Literal[
    "duplicate", "staff_command", "opted_out", "opted_in", "lead_consent", "still_looking_extended",
    "alert_yes_hot", "paused", "ignored", "restarted", "unsupported", "voice_problem", "replied",
    "send_failed", "staff_replied",
]

SILENT_TYPES = frozenset({"reaction", "sticker"})  # never answered

# RESTART starts the conversation afresh (user, 2026-11-18): the bot forgets the earlier chat. Nothing is deleted:
# the dashboard keeps the whole chat, and leads, consent and opt-outs are untouched.
RESTART_WORDS = frozenset({"restart", "/restart", "reset", "/reset", "start over", "restart chat", "restart conversation"})
RESTART_REPLY = {
    "ml": "ശരി സാർ, പുതുതായി തുടങ്ങാം. ഏത് വണ്ടിയാണ് നോക്കുന്നത്?",
    "manglish": "Sheri sir, puthuthayi thudangaam. Ethu vandiyanu nokkunnath?",
    "en": "Sure, let's start fresh. Which car are you looking for?",
}

# Promised photos that could not be sent (the dealer's photo server refused them, live 2026-12-31).
PHOTOS_FAILED_REPLY = {
    "ml": "ക്ഷമിക്കണം, ഫോട്ടോ ഇപ്പോൾ അയക്കാൻ പറ്റുന്നില്ല. Sales team അയച്ചു തരും: {number}",
    "manglish": "Sorry, photos ippo ayakkan pattunnilla. Sales team ayachu tharum: {number}",
    "en": "Sorry, the photos won't send right now. Our sales team can send them to you: {number}",
}

UNSUPPORTED_REPLY = {
    "ml": "ഇത് തുറക്കാൻ പറ്റില്ല, ടെക്സ്റ്റോ വോയ്‌സോ അയക്കാമോ?",
    "manglish": "Ithu enikku kaanan pattilla, text-o voice-o ayakkamo?",
    "en": "I can't open this, can you send text or a voice note?",
}


_DETAIL_LINE = re.compile(r"₹|\(\s*[A-Z]{2,4}-[0-9A-Z]{3,}\s*\)")  # a price or a car id: car data, not talk


def car_details_text(text: str) -> str:
    """Just the lines that carry car data (car lines, prices, km, EMI), for the text that goes
    with a voice reply. The talking around them is in the voice note already."""
    return "\n".join(line for line in text.splitlines() if _DETAIL_LINE.search(line)).strip()


def _inbound_meta(msg: InboundMessage, *, duration_s: float | None = None) -> dict[str, Any]:
    meta: dict[str, Any] = {}
    if msg.media_id:
        meta["media_id"] = msg.media_id
        meta["media_type"] = msg.type
    elif msg.type not in ("text", "button", "interactive"):
        meta["media_type"] = msg.type
    if msg.mime_type:
        meta["mime_type"] = msg.mime_type
    if msg.filename:
        meta["filename"] = msg.filename
    if msg.caption:
        meta["caption"] = msg.caption
    if msg.voice:
        meta["voice"] = True
    if duration_s is not None:
        meta["duration_s"] = round(duration_s, 1)
    if msg.profile_name:
        meta["profile_name"] = msg.profile_name
    if msg.number_id:
        meta["number_id"] = msg.number_id
    if msg.context_id:
        meta["reply_to"] = msg.context_id  # the message they quoted (a car photo → that car)
    return meta


class CustomerCoordinator:
    """Serializes per-customer turns and coordinates human staff replies vs automated AI replies."""

    def __init__(self) -> None:
        self._guard = Lock()
        self._locks: dict[tuple[str, str, str], RLock] = {}
        self._human_activity: dict[tuple[str, str, str], tuple[datetime, float]] = {}

    def lock_for(self, client_id: str, phone: str, number_id: str = "") -> RLock:
        key = (client_id, number_id or "", phone)
        with self._guard:
            lock = self._locks.get(key)
            if lock is None:
                lock = RLock()
                self._locks[key] = lock
            return lock

    def note_human_outbound(self, client_id: str, phone: str, ts: datetime, *, number_id: str = "") -> None:
        key = (client_id, number_id or "", phone)
        now_mono = time.monotonic()
        with self._guard:
            prev = self._human_activity.get(key)
            best_ts = max(prev[0], ts) if prev else ts
            self._human_activity[key] = (best_ts, now_mono)

    def human_replied_since(self, repo: Repository, client_id: str, phone: str,
                            inbound_ts: datetime, started_mono: float | None = None,
                            *, number_id: str = "") -> bool:
        key = (client_id, number_id or "", phone)
        with self._guard:
            mem = self._human_activity.get(key)
        if mem is not None:
            if mem[0] >= inbound_ts:
                return True
            if started_mono is not None and mem[1] >= started_mono:
                return True
        if number_id and hasattr(repo, "latest_human_outbound_at_for_number"):
            db_ts = repo.latest_human_outbound_at_for_number(client_id, phone, number_id)
        else:
            db_ts = repo.latest_human_outbound_at(client_id, phone)
        return bool(db_ts is not None and db_ts >= inbound_ts)


class MessageRouter:
    def __init__(self, config: ClientConfig, repo: Repository, agent: Callable[[], Agent],
                 whatsapp: WhatsAppClient, clock: Clock,
                 voice_in: Callable[[], VoiceIn | None] = lambda: None,
                 voice_out: Callable[[], VoiceOut | None] = lambda: None, *,
                 staff: StaffCommands | None = None, leads: LeadService | None = None,
                 handoff: HandoffService | None = None,
                 photos: Callable[[], PhotoSender | None] = lambda: None,
                 coordinator: CustomerCoordinator | None = None) -> None:
        self.config = config
        self.repo = repo
        self._agent = agent  # built lazily, so a missing LLM key doesn't break the webhook
        self.whatsapp = whatsapp
        self.clock = clock
        self._voice_in = voice_in  # returns None when speech-to-text isn't configured
        self._voice_out = voice_out  # returns None when TTS or ffmpeg isn't available
        self.staff = staff
        self.leads = leads
        self.handoff = handoff
        self._photos = photos  # returns None without ffmpeg
        self.coordinator = coordinator or CustomerCoordinator()

    def note_human_outbound(self, phone: str, ts: datetime, *, number_id: str = "") -> None:
        self.coordinator.note_human_outbound(self.config.client_id, phone, ts, number_id=number_id)

    def handle(self, msg: InboundMessage) -> Outcome:
        cid, phone = self.config.client_id, msg.phone
        with self.coordinator.lock_for(cid, phone, msg.number_id or ""):
            return self._handle_locked(msg)

    def _handle_locked(self, msg: InboundMessage) -> Outcome:
        cid, phone, now = self.config.client_id, msg.phone, self.clock.now()
        started_mono = time.monotonic()
        if not self.repo.mark_event_processed(cid, msg.id, now):
            log.info("Duplicate delivery %s ignored", msg.id)
            return "duplicate"

        if msg.number_id:
            self.repo.set_customer_number(cid, phone, msg.number_id, now)

        if self.staff and msg.is_text and self.config.is_staff(phone):
            staff_reply = self.staff.handle(phone, msg.text)
            if staff_reply is not None:
                self.repo.add_message(Message(cid, phone, "in", msg.text, now, source="staff", id=msg.id, wa_id=msg.id))
                return "staff_command" if self._send(phone, staff_reply, store=True, source="system") else "send_failed"

        customer = self.repo.get_or_create_customer(cid, phone, now)
        conv_paused = False
        conv_id = ""
        if msg.number_id and hasattr(self.repo, "has_v2_schema") and self.repo.has_v2_schema():
            conv = self.repo.get_or_create_conversation(cid, msg.number_id, phone, now)
            conv_paused = bool(conv.get("bot_paused"))
            conv_id = str(conv.get("conversation_id") or "")
        self._reopen_nurture_if_needed(cid, phone, now)
        in_meta = _inbound_meta(msg)
        body_fallback = msg.text or msg.caption or (msg.filename if msg.type == "document" and msg.filename else f"[{msg.type}]")

        pending = (
            self.repo.get_pending_action(cid, phone, number_id=msg.number_id)
            if (msg.is_text and msg.number_id)
            else (self.repo.get_pending_action(cid, phone) if msg.is_text else None)
        )
        if msg.is_text and (outcome := self._try_template_yes_intercept(
            customer, msg.text, msg.id, now, "customer", in_meta, msg.context_id
        )):
            return outcome
        if msg.type in SILENT_TYPES or (msg.is_text and is_emoji_only(msg.text) and not pending):
            # A reaction, sticker or lone emoji needs no answer (user, 2026-10-21): keep a record, say nothing.
            self.repo.add_message(Message(cid, phone, "in", body_fallback, now, source="customer",
                                          id=msg.id, wa_id=msg.id, meta=in_meta,
                                          number_id=msg.number_id or "", conversation_id=conv_id))
            return "ignored"
        if msg.is_text and is_closer(msg.text) and not pending \
                and not self._we_asked_something(cid, phone, number_id=msg.number_id):
            # "ok" / "thanks" after our answer just ends the chat (user, 2026-10-31): no bot-like reply.
            self.repo.add_message(Message(cid, phone, "in", msg.text, now, source="customer",
                                          id=msg.id, wa_id=msg.id, meta=in_meta,
                                          number_id=msg.number_id or "", conversation_id=conv_id))
            return "ignored"
        if msg.is_text and (outcome := self._keywords(customer, msg.text, msg.id, now, "customer", in_meta)):
            return outcome
        is_paused = conv_paused if (msg.number_id and hasattr(self.repo, "has_v2_schema") and self.repo.has_v2_schema()) else customer.bot_paused
        if is_paused and not (self.handoff and self.handoff.resume_if_due(customer, now, number_id=msg.number_id or "")):
            # A salesperson owns this chat; keep the message for the dashboard only.
            self.repo.add_message(Message(cid, phone, "in", body_fallback, now,
                                          source="voice" if msg.type == "audio" else "customer",
                                          id=msg.id, wa_id=msg.id, meta=in_meta,
                                          number_id=msg.number_id or "", conversation_id=conv_id))
            return "paused"

        # Coexistence coordination: if a staff member already replied at/after this inbound message's timestamp
        # (e.g. out-of-order webhook delivery from WhatsApp Business App), store the customer message without double-replying.
        if self.coordinator.human_replied_since(self.repo, cid, phone, msg.timestamp, number_id=msg.number_id or ""):
            log.info("Skipping AI reply for %s (%s): human staff already replied", mask_phone(phone), msg.id)
            self.repo.add_message(Message(cid, phone, "in", body_fallback, now,
                                          source="voice" if msg.type == "audio" else "customer",
                                          id=msg.id, wa_id=msg.id, meta=in_meta,
                                          number_id=msg.number_id or "", conversation_id=conv_id))
            return "staff_replied"

        text, source = msg.text, "text"
        if msg.type == "audio":
            self.whatsapp.mark_read(msg.id, typing=True)
            voice = self._voice_in()
            import time as _time
            t0_stt = _time.monotonic()
            result = voice.process(msg.media_id) if voice else None
            stt_lat = int((_time.monotonic() - t0_stt) * 1000)
            if voice is not None:
                rec_fn = getattr(self.repo, "record_ai_usage_event", None)
                if rec_fn is not None and hasattr(self.repo, "has_v11_schema") and self.repo.has_v11_schema():
                    try:
                        dur_s = getattr(result, "duration_s", None) if result else None
                        stt_ok = bool(result and result.text is not None)
                        rec_fn(
                            client_id=cid,
                            provider=getattr(voice.stt, "name", "stt"),
                            model=getattr(voice.stt, "model", ""),
                            request_type="stt",
                            number_id=msg.number_id or "",
                            conversation_id=f"{msg.number_id}:{phone}" if msg.number_id else "",
                            request_id=msg.id,
                            status="success" if stt_ok else "failed",
                            error="" if stt_ok else f"voice stt {getattr(result, 'problem', 'failed')}",
                            billable_units=int(round(dur_s)) if dur_s is not None else None,
                            billable_unit_type="seconds",
                            latency_ms=stt_lat,
                            now=now,
                        )
                    except Exception:
                        pass
            if result is None or result.text is None:
                problem = result.problem if result else "failed"
                log.info("Voice note from %s not used: %s %s", mask_phone(phone), problem,
                         result.detail if result else "(speech-to-text not configured)")
                self.repo.add_message(Message(cid, phone, "in", f"[voice note: {problem}]", now,
                                              source="voice", id=msg.id, wa_id=msg.id, meta=in_meta))
                replies = VOICE_PROBLEM_REPLY[problem]
                ok = self._send(phone, replies.get(customer.language, replies["en"]), store=True, source="ai_agent",
                                number_id=msg.number_id or "")
                return "voice_problem" if ok else "send_failed"  # text only: no voice for problems
            in_meta = _inbound_meta(msg, duration_s=result.duration_s)
            text, source = result.text, "voice"
            if outcome := self._keywords(customer, text, msg.id, now, "voice", in_meta):
                return outcome
        elif not msg.is_text:
            self.repo.add_message(Message(cid, phone, "in", body_fallback, now, source="customer",
                                          id=msg.id, wa_id=msg.id, meta=in_meta))
            reply_text = UNSUPPORTED_REPLY.get(customer.language, UNSUPPORTED_REPLY["en"])
            return ("unsupported" if self._send(phone, reply_text, store=True, source="ai_agent",
                                                number_id=msg.number_id or "") else "send_failed")
        else:
            self.whatsapp.mark_read(msg.id, typing=True)

        voice_out = self._voice_out()
        want_voice = bool(voice_out and voice_out.wants_voice(source, text))
        extra_voice = False  # user, 2026-11-18: a reply is text OR voice, never both
        reply = self._agent().handle(phone, text, source=source, message_id=msg.id, want_voice=want_voice,
                                     profile_name=msg.profile_name, extra_voice=extra_voice,
                                     inbound_meta=in_meta)

        # Check again right after LLM completion in case staff replied via Mobile App or Dashboard while AI was thinking
        if self.coordinator.human_replied_since(self.repo, cid, phone, msg.timestamp, started_mono=started_mono, number_id=msg.number_id or ""):
            log.info("Suppressing in-flight AI reply for %s (%s): human staff replied during turn", mask_phone(phone), msg.id)
            if reply.message_id:
                self.repo.apply_echo_mutation(cid, reply.message_id, action="revoke", at=self.clock.now())
            return "staff_replied"

        if reply.handoff:
            if self.handoff:
                self.handoff.handle(customer, reply.handoff, msg.profile_name, number_id=msg.number_id or "")
            else:
                log.warning("Handoff requested for %s but no handoff service: %s", mask_phone(phone),
                            reply.handoff.reason)
        nid = msg.number_id or ""  # every message we store is tagged with the number the customer wrote to
        if reply.intro:  # the dealer's welcome before the answer (the agent already stored it)
            self._send(phone, reply.intro, store=False, number_id=nid)
        outcome, question = self._send_reply(phone, reply, voice_out, number_id=nid)
        failed: list[str] = []
        if outcome == "replied" and reply.photos:
            sender = self._photos()
            for car_id in reply.photos:  # after the words, like a salesman forwarding pictures
                if not (sender and sender.send(phone, car_id, number_id=nid)):
                    log.warning("Photo of %s not sent to %s", car_id, mask_phone(phone))
                    failed.append(car_id)
        if outcome == "replied" and reply.gallery and not self._send_gallery(phone, *reply.gallery, number_id=nid):
            failed.append(reply.gallery[0])
        if failed:  # never leave a promised photo hanging (live 2026-12-31: three promises, no photo)
            self._photos_failed(phone, failed, reply.language, number_id=nid)
        if outcome == "replied" and question:  # the question after the car list, as its own message, last
            self._send(phone, question, store=False)
        return outcome

    def _send_gallery(self, phone: str, car_id: str, urls: list[str], *, number_id: str = "") -> bool:
        """Send the "more photos" of one car (user, 2026-12-30) in order; only the first carries the caption.
        False when not one of them went out."""
        sender = self._photos()
        if sender is None:
            log.warning("Photos of %s not sent to %s: no photo sender", car_id, mask_phone(phone))
            return False
        car = sender.find_car(car_id)
        if car is None:
            log.warning("Photos of %s not sent to %s: car not found", car_id, mask_phone(phone))
            return False
        first = True
        for url in urls:
            if sender.send_url(phone, car, url, caption(car) if first else None, number_id=number_id):
                first = False
            else:
                log.warning("A photo of %s not sent to %s", car_id, mask_phone(phone))
        return not first

    def _photos_failed(self, phone: str, car_ids: list[str], language: str, *, number_id: str = "") -> None:
        """Photos we promised couldn't go out: say so once, with the sales number, so the bot stops promising
        (the next turn sees `photo_failed` in this message)."""
        sender = self._photos()
        car = sender.find_car(car_ids[0]) if sender else None
        number = sales_numbers.number_for(self.repo, self.config.client_id, (car.location or "") if car else "")
        text = PHOTOS_FAILED_REPLY.get(language, PHOTOS_FAILED_REPLY["en"]).format(number=number)
        self._send(phone, text, store=True, source="ai_agent", number_id=number_id,
                   meta={"photo_failed": list(car_ids)})

    def _we_asked_something(self, cid: str, phone: str, *, number_id: str | None = None) -> bool:
        """Did our last message end with a question? Then a short 'ok' is an answer, not a goodbye."""
        last = (
            self.repo.list_messages(cid, phone, limit=1, number_id=number_id)
            if number_id
            else self.repo.list_messages(cid, phone, limit=1)
        )
        if not last or last[-1].direction != "out":
            return True  # no recent message from us to close: let the agent handle it
        return "?" in last[-1].text[-160:]

    def _send_reply(self, phone: str, reply: AgentReply, voice_out: VoiceOut | None, *,
                    number_id: str = "") -> tuple[Outcome, str]:
        """One reply, one form (user, 2026-11-18): text OR voice, never both. Returns the outcome and the
        question after a car list (user, 2026-12-30), which the caller sends as its own message after the photos.
        The stored message keeps the whole text."""
        if voice_out and reply.spoken_text and not reply.has_car_details:
            if voice_out.send(phone, reply.spoken_text, reply.language, number_id=number_id):
                if reply.message_id:
                    self.repo.update_message_delivery(self.config.client_id, reply.message_id, status="sent")
                return "replied", ""
        cars, question = split_after_cars(reply.text) if reply.has_car_details else (reply.text, "")
        sent = self._send(phone, cars, store=False, message_id=reply.message_id)
        return ("replied" if sent else "send_failed"), question

    def _keywords(self, customer: Customer, text: str, msg_id: str, now: datetime, source: str,
                  in_meta: dict[str, Any] | None = None) -> Outcome | None:
        """STOP, START and YES-to-a-lead are handled here, before the agent (and even while paused)."""
        cid, phone = self.config.client_id, customer.phone
        language = reply_language(text, customer.language)

        def store_in() -> None:
            self.repo.add_message(Message(
                cid, phone, "in", text, now,
                source="voice" if source == "voice" else "customer",
                id=msg_id, wa_id=msg_id, meta=dict(in_meta or {}),
            ))

        if " ".join(text.lower().split()).strip(" .!") in RESTART_WORDS:
            store_in()
            nid = str((in_meta or {}).get("number_id") or "")
            if nid:
                self.repo.clear_pending_action(cid, phone, number_id=nid)
            else:
                self.repo.clear_pending_action(cid, phone)
            self.repo.set_bot_paused(cid, phone, False, at=now, reason="restart")
            restart_meta: dict[str, Any] = {"restart": True}
            if nid:
                restart_meta["number_id"] = nid
            self.repo.add_message(Message(cid, phone, "out", "— conversation restarted —", now, source="system",
                                          meta=restart_meta, number_id=nid))
            self._send(phone, RESTART_REPLY.get(language, RESTART_REPLY["en"]), store=True, source="ai_agent", number_id=nid)
            log.info("Conversation restarted by %s", mask_phone(phone))
            return "restarted"
        if is_opt_out(text, self.config.business_rules.opt_out_extra_phrases):
            store_in()
            first_time = not customer.opted_out
            if first_time:
                self.repo.set_opted_out(cid, phone, now)
            if self.leads:
                self.leads.opt_out_all(phone)
            log.info("Opt-out from %s (first time: %s)", mask_phone(phone), first_time)
            if first_time:  # confirmed once; a repeated STOP gets no reply
                self._send(phone, opt_out_confirmation(self.config, language), store=True, source="system")
            return "opted_out"
        if customer.opted_out and is_opt_in(text):
            store_in()
            self.repo.set_opted_out(cid, phone, None)
            if self.leads:
                self.leads.opt_in_again(phone)
            self._send(phone, opt_in_confirmation(self.config, language), store=True, source="system")
            return "opted_in"
        if self.leads and classify_confirmation(text) == "yes" and self.leads.has_pending_consent(phone):
            store_in()
            customer.language = language
            self._send(phone, self.leads.accept_consent(customer), store=True, source="system")
            return "lead_consent"
        return None

    def _try_template_yes_intercept(
        self, customer: Customer, text: str, msg_id: str, now: datetime,
        source: str, in_meta: dict[str, Any] | None, context_id: str | None,
    ) -> Outcome | None:
        if not self._is_yes_variation(text):
            return None
        cid, phone = self.config.client_id, customer.phone
        tpl_kind = self._matching_recent_template(cid, phone, customer, context_id)
        if tpl_kind is None:
            return None

        def store_in() -> None:
            self.repo.add_message(Message(
                cid, phone, "in", text, now,
                source="voice" if source == "voice" else "customer",
                id=msg_id, wa_id=msg_id, meta=dict(in_meta or {}),
            ))

        if tpl_kind == "still_looking":
            active = self.repo.list_requirements(cid, "active", phone)
            awaiting = [r for r in active if r.still_looking_sent_at is not None] or active
            if not awaiting:
                return None
            store_in()
            ttl_days = self.config.business_rules.alerts.requirement_ttl_days
            for req in awaiting:
                req.expires_at = now + timedelta(days=ttl_days)
                req.still_looking_sent_at = None
                req.unanswered_alerts = 0
                req.updated_at = now
                self.repo.save_requirement(req)
            self._mark_lead_hot(
                cid, phone, now,
                default_reason=f"Still looking for {awaiting[0].model or 'car'}",
                activity_text=f"Replied YES to 'still looking' — extended {ttl_days} days, marked HOT",
            )
            model_label = awaiting[0].model or "car"
            self._send(
                phone,
                f"Great! We've extended your search for {model_label} by {ttl_days} days and will WhatsApp you as soon as a match arrives.",
                store=True,
                source="system",
            )
            return "still_looking_extended"

        store_in()
        self._mark_lead_hot(
            cid, phone, now,
            default_reason="Auto-match stock alert",
            activity_text="Replied YES to auto-match alert — marked HOT",
        )
        self._send(
            phone,
            "Great! Our team will contact you with the car details.",
            store=True,
            source="system",
        )
        return "alert_yes_hot"

    def _is_yes_variation(self, text: str) -> bool:
        cleaned = (text or "").strip().casefold()
        if not cleaned:
            return False
        phrases = {p.strip().casefold() for p in self.config.leads.yes_phrases if p.strip()}
        return cleaned.rstrip("!. ") in phrases or classify_confirmation(text) == "yes"

    def _matching_recent_template(
        self, cid: str, phone: str, customer: Customer, context_id: str | None
    ) -> Literal["still_looking", "auto_match"] | None:
        now = self.clock.now()
        window_since = now - timedelta(days=self.config.leads.yes_reply_window_days)
        still_tpl = self.config.whatsapp.templates.get("still_looking", "tc_still_looking")
        alert_tpls = {
            self.config.whatsapp.templates.get(k)
            for k in ("car_alert_1", "car_alert_2", "car_alert_3")
            if self.config.whatsapp.templates.get(k)
        }
        recent_tpls: list[tuple[Message, Literal["still_looking", "auto_match"]]] = []
        for m in self.repo.list_messages(cid, phone, 30):
            if m.direction != "out" or m.source != "template" or m.ts < window_since:
                continue
            tpl_name = (m.meta or {}).get("template")
            if (m.meta or {}).get("kind") == "still_looking" or tpl_name == still_tpl:
                recent_tpls.append((m, "still_looking"))
            elif m.alert_id is not None or "cars" in (m.meta or {}) or tpl_name in alert_tpls:
                recent_tpls.append((m, "auto_match"))
        if not recent_tpls:
            return None
        if context_id:
            for m, kind in recent_tpls:
                if m.wa_id == context_id or m.id == context_id:
                    return kind
            return None
        latest_msg, latest_kind = max(recent_tpls, key=lambda pair: pair[0].ts)
        if customer.last_inbound_at is None or customer.last_inbound_at < latest_msg.ts:
            return latest_kind
        return None

    def _mark_lead_hot(
        self, cid: str, phone: str, now: datetime, *, default_reason: str, activity_text: str
    ) -> None:
        from app.storage.models import LeadActivity, Rating

        existing_rating = self.repo.get_rating(cid, phone)
        if existing_rating is not None:
            existing_rating.temp = "hot"
            if existing_rating.stage in ("sold", "lost", "nurture"):
                existing_rating.stage = "waiting_for_stock"
            existing_rating.updated_at = now
            self.repo.save_rating(existing_rating)
        else:
            self.repo.save_rating(Rating(
                cid, phone, now, temp="hot", reason=default_reason, stage="waiting_for_stock",
            ))
        self.repo.add_activity(LeadActivity(cid, phone, "rating", "customer", now, activity_text))

    def _reopen_nurture_if_needed(self, cid: str, phone: str, now: datetime) -> None:
        r = self.repo.get_rating(cid, phone)
        if r is not None and r.stage == "nurture":
            from app.storage.models import LeadActivity

            r.stage = "follow_up"
            r.call_attempts = 0
            r.next_retry_at = None
            r.updated_at = now
            self.repo.save_rating(r)
            self.repo.add_activity(LeadActivity(
                cid, phone, "stage", "customer", now,
                "Customer messaged on WhatsApp — reopened from Nurture to Follow-up (attempts reset)",
            ))

    def _send(self, phone: str, text: str, *, store: bool, message_id: str | None = None,
              source: str = "ai_agent", number_id: str = "", meta: dict[str, Any] | None = None) -> bool:
        cid = self.config.client_id
        try:
            wamid = self.whatsapp.send_text(phone, text)
        except WhatsAppError as exc:
            log.error("Could not send to %s: %s", mask_phone(phone), exc)
            if message_id:
                self.repo.update_message_delivery(cid, message_id, status="failed", error=str(exc))
            return False
        if store:  # agent replies are stored by the agent itself
            meta = {**(meta or {}), **({"number_id": number_id} if number_id else {})}
            self.repo.add_message(Message(
                cid, phone, "out", text, self.clock.now(),
                source=source,  # type: ignore[arg-type]
                id=wamid, wa_id=wamid, status="sent",
                sender="ai" if source == "ai_agent" else "system",
                meta=meta, number_id=number_id,
            ))
        elif message_id:
            self.repo.update_message_delivery(cid, message_id, status="sent", wa_id=wamid)
        return True
