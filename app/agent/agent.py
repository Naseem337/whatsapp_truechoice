"""One customer turn: message in → tools → guardrails → reply out.

Agent.handle() owns the whole turn so the WhatsApp router (step 6) and the terminal chat
(app.cli_chat) behave identically: it stores the inbound message, runs the LLM tool loop,
checks the reply, stores the outbound message and returns an AgentReply. Opt-outs,
staff commands and paused chats are handled by the router before the agent is called.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

from app.agent import prompts
from app.agent.confirmation import resolve_pending
from app.agent.prefetch import stock_note
from app.agent.guardrails import SourcedFacts, Violation, check_reply, facts_from
from app.leads.rating import classify_turn, update_rating
from app.agent.spoken import invented_words, draft_spoken, to_speech
from app.agent.tools import TOOL_SPECS, HandoffRequest, ToolContext, run_tool
from app.core.client_config import ClientConfig
from app.core.clock import Clock, ist_today
from app.core.language import asks_for_voice, detect_language, is_language_neutral, reply_language_problem
from app.inventory import InventoryAdapter
from app.providers.llm import ChatMessage, LLMError, LLMProvider, LLMResponse
from app.storage.models import Message
from app.storage.repository import Repository

log = logging.getLogger(__name__)

_ODD_DASHES = str.maketrans({c: "-" for c in "‐‑‒−"})


_GREETING = r"(hi|hello|hey|dear|namaskaram|thanks|thank you|welcome)"


def without_names(text: str, names: list[str | None]) -> str:
    """Remove the customer's name where a reply addresses them ('Hi Danish,' -> 'Hi,',
    'Danish, ...' -> '...', 'Thanks, Danish!' -> 'Thanks!'). Only address positions are touched,
    so a profile name that is also a normal word ('Swift') can't damage car talk."""
    words = sorted({w for n in names if n for w in re.findall(r"[A-Za-z]{3,}", n)}, key=len, reverse=True)
    if not words:
        return text
    one = "|".join(re.escape(w) for w in words)
    name = rf"(?:{one})(?:\s+(?:{one}))*"
    out = re.sub(rf"\b{_GREETING}\s+{name}\b", r"\1", text, flags=re.IGNORECASE)
    out = re.sub(rf"(?m)^([ \t]*){name}[ \t]*[,!][ \t]*", r"\1", out, flags=re.IGNORECASE)
    out = re.sub(rf",[ \t]*{name}\b(?=[ \t]*(?:[!?.,]|$))", "", out, flags=re.IGNORECASE | re.MULTILINE)
    return out


_PLACEHOLDER = re.compile(r"\[[^\]\n]{2,40}\]|\{\{?[^}\n]+\}\}?|<[A-Za-z ]{3,30}>")

_HEDGE = re.compile(
    r"\b(?:i guess|i suppose|i assume|i think|i believe|i'm not sure|probably|possibly|perhaps|maybe|might be|"
    r"may be|should be|looks like|seems like|seems to be|aayirikkum|aayirikkam|thonnunnu|ennu thonnum|"
    r"sheriyaakum|ayirikkum)\b|ഒരുപക്ഷേ|തോന്നുന്നു|ആയിരിക്കും|ആകാം",
    re.IGNORECASE)


def hedge_problem(text: str) -> str | None:
    """Guessing words ('I guess it's a new car'). Stock data is exact, so a reply states it plainly,
    or says the salesman will confirm (user, 2026-10-21)."""
    if _HEDGE.search(text):
        return ("The reply guesses or hedges (I guess / probably / maybe / തോന്നുന്നു). Our stock data is exact: "
                "state it plainly. If you don't have the fact, or the customer is unsure, say the salesman will "
                "contact them to confirm. Every car is pre-owned, never new.")
    return None


def placeholder_problem(text: str) -> str | None:
    """'[insert address]', '{name}', '<link>': a template slot the AI left unfilled."""
    if _PLACEHOLDER.search(text):
        return ("The reply contains a placeholder like [insert address]. Never write placeholders: "
                "if you don't have the fact, say the team will share it.")
    return None


_TITLES = re.compile(r"[ \t]*(?<!\w)(?:sir|madam|ma'am|maam|സാർ|സർ|മാഡം)(?!\w)", re.IGNORECASE)


def without_titles(text: str) -> str:
    """Drop sir / madam (English and Malayalam). Used when nothing tells us the customer's gender:
    the profile name is unknown and they said nothing about themselves, so any title is a guess.
    'Undu sir, 5 lakh' -> 'Undu, 5 lakh'; 'സാർ, വില...' -> 'വില...'; 'Hello madam!' -> 'Hello!'."""
    out = _TITLES.sub("", text)
    out = re.sub(r"(?m)^([ \t]*)[,!][ \t]*", r"\1", out)
    out = re.sub(r",[ \t]*([,.!?])", r"\1", out)
    return out


_SULAIMANI = re.compile(r"sulaimani|sulaimaani|സുലൈമാനി", re.IGNORECASE)


def mentions_sulaimani(text: str) -> bool:
    return bool(_SULAIMANI.search(text))


def without_sulaimani(text: str) -> str:
    """Cut the sentence(s) with the Sulaimani invitation: it is used once per customer (user, 2026-10-25)."""
    kept: list[str] = []
    for line in text.split("\n"):
        sentences = re.split(r"(?<=[.!?])\s+", line)
        kept.append(" ".join(s for s in sentences if not mentions_sulaimani(s)).strip())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()


def plain_dashes(text: str) -> str:
    """Some models write ids with a non-breaking hyphen ('TC‑2253AD'); car ids must use '-'
    so customers can copy them and the router can find car lines. Range dashes (–, —) stay."""
    return text.translate(_ODD_DASHES)


# Car details layout (user, 2026-12-22: "proper spaces and structure while sending car details"). Every model lays
# the car blocks out a little differently (live: Sarvam sent them with no bold title and no blank lines), so the
# layout is fixed here instead of being left to the model. Only line breaks, bullets and bold marks change: every
# word and number stays exactly as the model wrote it, so the guardrail checks still hold.
_YEAR_TITLE = re.compile(r"^(?:\d{1,2}[.)]\s*)?(?:19[89]\d|20\d\d)\s+(\S.*)$")
_CAR_DETAIL = re.compile(r"₹|\d\s?km\b|\d\s?%|\s[·|•]\s|\d(?:st|nd|rd|th)\s+owner|insurance|ഇൻഷുറൻസ്", re.IGNORECASE)
_DETAIL_LABEL = re.compile(r"^[^\s:]{1,20}\s?:\s*\S")  # "Showroom: Pattambi", "വില: ₹8.25 lakh"
_BULLET = re.compile(r"^(?:[-•–]|\*(?=\s))\s+")
_DOUBLE_BOLD = re.compile(r"\*\*(.+?)\*\*")


def _car_title(line: str) -> str | None:
    """'*2018 Hyundai Creta E+*' or '1. 2018 Hyundai Creta E+' → the title without bold marks, else None.
    A title starts with the year, names the car mostly in capitalised words or model codes (i20) and has no ₹
    and no sentence ending, so a line like '2019 model aanu nallath.' is never taken for one."""
    core = re.sub(r"^[^\w₹]+", "", line.strip().replace("*", "")).strip("_ ").rstrip(" :–—-")
    match = _YEAR_TITLE.match(core)
    if not match or "₹" in core or core.endswith((".", "?", "!", ",")) or len(core) > 70:
        return None
    words = match.group(1).split()
    named = sum(1 for w in words if w[0].isupper() or any(ch.isdigit() for ch in w))
    return core if len(words) <= 8 and named * 2 >= len(words) else None


def _car_detail(line: str) -> str | None:
    """A detail line under a car title (price, km, fuel, showroom, insurance), without a leading bullet; else None."""
    core = _BULLET.sub("", line.strip())
    if not core or _car_title(core) is not None:
        return None
    if _CAR_DETAIL.search(core) or (len(core) <= 40 and _DETAIL_LABEL.match(core)):
        return _DOUBLE_BOLD.sub(r"*\1*", core)
    return None


def tidy_car_blocks(text: str) -> str:
    """Lay the car blocks out the same way every time: the title in bold, its details on the lines right under
    it, and one blank line before, between and after the blocks. A block needs a title line and at least one
    detail line with a ₹ price. Text without a car block comes back unchanged."""
    lines = text.split("\n")
    out: list[str] = []
    found = False
    i = 0
    while i < len(lines):
        title = _car_title(lines[i])
        details: list[str] = []
        j = i + 1
        while title is not None and j < len(lines) and (detail := _car_detail(lines[j])) is not None:
            details.append(detail)
            j += 1
        if title is None or not any("₹" in d for d in details):
            out.append(lines[i].rstrip())
            i += 1
            continue
        found = True
        if out and out[-1]:
            out.append("")
        out += [f"*{title}*", *details, ""]
        i = j
    if not found:
        return text
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


MAX_TOOL_ROUNDS = 5
HISTORY_CHARS = 400
RECENT_CHARS = 1200  # the last two messages stay (nearly) whole: the customer is almost always answering them
DATA_TOOLS = frozenset({"search_cars", "get_car_details", "emi_estimate"})
MAX_REPLY_TOKENS = 700


@dataclass
class AgentReply:
    text: str
    language: str
    handoff: HandoffRequest | None = None
    tools_used: list[str] = field(default_factory=list)
    guardrail: str = "ok"  # ok | rewritten | fallback | llm_error
    problems: list[str] = field(default_factory=list)
    provider: str = ""
    saved: list[str] = field(default_factory=list)
    spoken_text: str | None = None  # set when a voice reply was requested and passed the checks
    voice_extra: bool = False  # spoken_text is a personal add-on AFTER the full text reply (text customers)
    usage: dict[str, int] = field(default_factory=dict)  # AI calls and tokens spent on this turn
    photos: list[str] = field(default_factory=list)  # car ids: send their main photo after the reply
    message_id: str | None = None  # stored Message.id so the router can attach wamid / delivery status

    @property
    def has_car_details(self) -> bool:
        """The reply carries stock data (cars, prices, EMI): it must also go out as text."""
        return bool(set(self.tools_used) & DATA_TOOLS)


class _Meter:
    """Wraps the LLM for one customer turn and adds up what every call cost."""

    def __init__(self, llm: LLMProvider, *, on_event: Any = None) -> None:
        self.llm = llm
        self.name = getattr(llm, "name", "llm")
        self.totals = {"calls": 0, "tokens_in": 0, "tokens_out": 0, "tokens_cached": 0}
        self._on_event = on_event

    def complete(self, system, messages, tools=None, max_tokens=1024) -> LLMResponse:
        import time as _time
        from app.providers.llm.fallback import FallbackLLM, reset_fallback_observer, set_fallback_observer

        is_chain = isinstance(self.llm, FallbackLLM)
        if is_chain and self._on_event is not None:
            tok = set_fallback_observer(self._on_event)
            try:
                response = self.llm.complete(system, messages, tools, max_tokens)
            finally:
                reset_fallback_observer(tok)
            self.totals["calls"] += 1
            u = getattr(response, "usage", None)
            if u is not None:
                self.totals["tokens_in"] += int(getattr(u, "input_tokens", 0) or 0)
                self.totals["tokens_out"] += int(getattr(u, "output_tokens", 0) or 0)
                self.totals["tokens_cached"] += int(getattr(u, "cached_input_tokens", 0) or 0)
            return response

        t0 = _time.monotonic()
        try:
            response = self.llm.complete(system, messages, tools, max_tokens)
        except LLMError as exc:
            if self._on_event is not None:
                try:
                    self._on_event(
                        provider=getattr(exc, "provider", self.name) or self.name,
                        model="",
                        status="failed",
                        error=str(exc),
                        latency_ms=int((_time.monotonic() - t0) * 1000),
                        attempt_number=self.totals["calls"] + 1,
                    )
                except Exception:
                    pass
            raise
        lat_ms = int((_time.monotonic() - t0) * 1000)
        self.totals["calls"] += 1
        u = getattr(response, "usage", None)
        if u is not None:
            self.totals["tokens_in"] += int(getattr(u, "input_tokens", 0) or 0)
            self.totals["tokens_out"] += int(getattr(u, "output_tokens", 0) or 0)
            self.totals["tokens_cached"] += int(getattr(u, "cached_input_tokens", 0) or 0)
        if self._on_event is not None:
            try:
                self._on_event(
                    provider=getattr(response, "provider", "") or self.name,
                    model=getattr(response, "model", "") or "",
                    status="success",
                    input_tokens=int(u.input_tokens) if u is not None else None,
                    output_tokens=int(u.output_tokens) if u is not None else None,
                    cached_input_tokens=int(u.cached_input_tokens) if u is not None else None,
                    latency_ms=lat_ms,
                    attempt_number=self.totals["calls"],
                )
            except Exception:
                pass
        return response


TOKEN_COUNTERS = ("calls", "tokens_in", "tokens_out", "tokens_cached")


class Agent:
    def __init__(self, config: ClientConfig, llm: LLMProvider, repo: Repository,
                 inventory: InventoryAdapter, clock: Clock) -> None:
        self.config = config
        self.llm = llm
        self.repo = repo
        self.inventory = inventory
        self.clock = clock
        self.system_prompt = prompts.build_system_prompt(config)

    @staticmethod
    def _since_restart(messages: list[Message]) -> list[Message]:
        """Only what was said after the customer's last RESTART (the older chat stays stored, but is forgotten)."""
        for i in range(len(messages) - 1, -1, -1):
            if messages[i].meta.get("restart"):
                return messages[i + 1:]
        return messages

    # ------------------------------------------------------------------ public

    def handle(self, phone: str, text: str, *, source: str = "text",
               message_id: str | None = None, want_voice: bool = False,
               profile_name: str | None = None, extra_voice: bool = False,
               inbound_meta: dict[str, str | bool | float | None] | None = None) -> AgentReply:
        now = self.clock.now()
        cid = self.config.client_id
        if profile_name and not re.search(r"[A-Za-zഀ-ൿ]", profile_name):
            profile_name = None  # '~', emoji or digits only: WhatsApp's 'no name', so no clue about gender
        customer = self.repo.get_or_create_customer(cid, phone, now)
        number_id = str((inbound_meta or {}).get("number_id") or "")
        history_limit = self.config.business_rules.bot.history_messages
        raw_history = (
            self.repo.list_messages(cid, phone, limit=history_limit, number_id=number_id)
            if number_id
            else self.repo.list_messages(cid, phone, limit=history_limit)
        )
        if number_id and hasattr(self.repo, "list_whatsapp_assignment_periods") and hasattr(self.repo, "has_v2_schema") and self.repo.has_v2_schema():
            periods = self.repo.list_whatsapp_assignment_periods(cid, number_id)
            active_periods = [p for p in periods if p.get("ended_at") is None]
            if active_periods:
                cur_p = active_periods[-1]
                cur_emp = str(cur_p.get("employee_id") or "")
                handovers = (
                    self.repo.list_historical_handovers(cid, number_id, active_only=True)
                    if hasattr(self.repo, "list_historical_handovers")
                    else []
                )
                emp_handovers = [h for h in handovers if cur_emp and h.get("to_employee_id") == cur_emp]
                if not cur_p.get("allow_historical_handover"):
                    started_at = str(cur_p.get("started_at") or "")
                    if started_at:
                        def _allowed_for_ai(m: Message) -> bool:
                            m_ts = m.ts.isoformat() if hasattr(m.ts, "isoformat") else str(m.ts)
                            if m_ts >= started_at:
                                return True
                            for ho in emp_handovers:
                                d_from = ho.get("date_from")
                                d_to = ho.get("date_to")
                                if d_from and m_ts < str(d_from):
                                    continue
                                if d_to and m_ts > str(d_to):
                                    continue
                                scope = ho.get("scope_type") or "period"
                                if scope == "conversation":
                                    if (ho.get("phone") and m.phone == ho.get("phone")) or (ho.get("conversation_id") and m.conversation_id == ho.get("conversation_id")):
                                        return True
                                elif scope in ("period", "date_range"):
                                    return True
                            return False
                        raw_history = [m for m in raw_history if _allowed_for_ai(m)]
        history = self._since_restart(raw_history)

        language = detect_language(text, default=customer.language)  # type: ignore[arg-type]
        if language != customer.language:
            customer.language = language
            self.repo.save_customer(customer)
        clean_in_meta = {k: v for k, v in (inbound_meta or {}).items() if v not in (None, "")}
        inbound = Message(
            cid, phone, "in", text, now,
            source="voice" if source == "voice" else "customer",
            meta=clean_in_meta,
            wa_id=message_id,
            number_id=number_id,
        )
        if message_id:
            inbound.id = message_id
        self.repo.add_message(inbound)
        self.repo.reset_unanswered(cid, phone, now)

        ctx = ToolContext(self.config, self.repo, self.inventory, phone, now, language, source, number_id=number_id)
        # A new customer's "Hi" doesn't show their language yet, so the reply language is only
        # enforced once this message or an earlier one does.
        ctx.enforce_language = not is_language_neutral(text) or any(m.direction == "in" for m in history)
        notes = [n for n in [resolve_pending(ctx, text)] if n]
        if want_voice and source != "voice" and asks_for_voice(text):
            notes.append("The customer asked for a voice reply: your reply WILL be sent as a voice note. Give "
                         "the answer they were waiting for (e.g. explain or compare the cars just discussed) "
                         "in the reply; don't ask what they mean and don't mention voice or audio.")
        invited = any(m.direction == "out" and mentions_sulaimani(m.text) for m in history)
        if not invited and history_limit > 0 and len(raw_history) == history_limit and len(history) == len(raw_history):
            invited = self.repo.has_sulaimani_since_restart(cid, phone, limit=300)
        if invited:
            notes.append("You ALREADY used the Sulaimani invitation with this customer: never say it again; "
                         "invite them in other plain words if needed.")
        stock = stock_note(ctx, text, self.config.business_rules.model_aliases) if source != "voice" or text else None
        if stock:
            notes.append(stock[0])
        facts_fn = getattr(self.repo, "get_customer_facing_opportunity_facts", None)
        if facts_fn is not None:
            opp_facts = facts_fn(cid, phone, number_id=number_id)
            if opp_facts:
                notes.append(
                    f"Active opportunity facts (only state confirmed/available facts; never promise unconfirmed appointments, reservations, or discounts): {opp_facts}"
                )
        context = prompts.turn_context(self.config, language=language, now=now,
                                       customer_name=customer.name, source=source, notes=notes,
                                       profile_name=profile_name)
        history = [m for m in history if not m.meta.get("voice_note")]  # voice copies of text replies
        # Old replies are cut to HISTORY_CHARS: a car list from 6 messages ago costs tokens on every
        # call but rarely matters (the agent can search again; guardrails still see the full text).
        # The last two messages are kept whole, so "evde?" right after a car list still has that list.
        messages = [ChatMessage("user" if m.direction == "in" else "assistant",
                                m.text if len(m.text) <= (RECENT_CHARS if i >= len(history) - 2 else HISTORY_CHARS)
                                else m.text[:RECENT_CHARS if i >= len(history) - 2 else HISTORY_CHARS] + "…")
                    for i, m in enumerate(history)]
        if messages and messages[0].role == "assistant":  # we wrote first, e.g. a car alert: keep it
            messages.insert(0, ChatMessage.user("(earlier conversation)"))
        messages.append(ChatMessage.user(f"{context}\n{text}"))
        facts = facts_from(texts=[m.text for m in history] + [text] + notes,
                           years=[now.year, now.year - 1])

        def _record_usage(**ev: Any) -> None:
            rec_fn = getattr(self.repo, "record_ai_usage_event", None)
            if rec_fn is not None and hasattr(self.repo, "has_v11_schema") and self.repo.has_v11_schema():
                rec_fn(
                    client_id=cid,
                    number_id=number_id or "",
                    conversation_id=f"{number_id}:{phone}" if number_id else "",
                    request_id=message_id or "",
                    now=self.clock.now(),
                    **ev,
                )

        meter = _Meter(self.llm, on_event=_record_usage)
        reply = self._run(messages, ctx, facts, language, meter)
        # User rules: never the customer's name; always sir/madam (user, 2026-10-27).
        reply.text = without_names(reply.text, [customer.name, profile_name])
        if invited and mentions_sulaimani(reply.text):
            reply.text = without_sulaimani(reply.text) or reply.text
        reply.text = tidy_car_blocks(reply.text)  # the same car layout whichever model answered (user, 2026-12-22)
        if stock and stock[1] and "search_cars" not in reply.tools_used:
            reply.tools_used.append("search_cars")  # the stock was searched in code: the car list goes out as usual
        reply.saved = list(ctx.saved)
        reply.saved = list(ctx.saved)
        if number_id and hasattr(self.repo, "has_v6_schema") and self.repo.has_v6_schema():
            temp, q_reason = classify_turn(text, reply.tools_used, reply.handoff.reason if reply.handoff else None)
            self.repo.upsert_conversation_qualification(
                client_id=cid,
                number_id=number_id,
                phone=phone,
                temperature=temp,
                reason=q_reason,
                now=now,
                supporting_event_id=message_id or "",
                interested_vehicle_id=ctx.interested_vehicle_id,
                recommended_vehicle_ids=ctx.recommended_vehicle_ids,
            )
        else:
            update_rating(self.repo, cid, phone, now, text, reply.tools_used,
                          reply.handoff.reason if reply.handoff else None, ctx.showroom)
        reply.photos = list(ctx.photos) if reply.guardrail in ("ok", "rewritten") else []
        if want_voice and not reply.has_car_details:  # car details go as text only, so no voice is made for them
            spoken = self._spoken(reply, facts, meter)
            reply.spoken_text = spoken
            if invited and reply.spoken_text and mentions_sulaimani(reply.spoken_text):
                reply.spoken_text = without_sulaimani(reply.spoken_text) or None
        elif extra_voice and (reply.handoff or "save_enquiry" in reply.tools_used):
            # Text customer, a salesman will call or a visit is booked: add a warm voice note after the text.
            reply.spoken_text = self._spoken(reply, facts, meter, extra=True)
            reply.voice_extra = reply.spoken_text is not None
        reply.usage = dict(meter.totals)
        day = ist_today(self.clock).isoformat()
        for name in TOKEN_COUNTERS:  # daily totals: python -m app.usage --client <id>
            if reply.usage[name]:
                self.repo.increment_counter(cid, f"llm_{name}", day, by=reply.usage[name])
        out_meta = {
            "provider": reply.provider, "tools": reply.tools_used, "guardrail": reply.guardrail,
            "problems": reply.problems, "handoff": reply.handoff.reason if reply.handoff else None,
            "spoken": reply.spoken_text is not None, "usage": reply.usage,
        }
        if reply.handoff and reply.handoff.summary:
            out_meta["handoff_summary"] = reply.handoff.summary
        if number_id:
            out_meta["number_id"] = number_id
        out_msg = Message(cid, phone, "out", reply.text, self.clock.now(), source="ai_agent",
                          sender="ai", meta=out_meta, number_id=number_id)
        self.repo.add_message(out_msg)
        reply.message_id = out_msg.id
        return reply

    # ------------------------------------------------------------------ internals

    def _spoken(self, reply: AgentReply, facts: SourcedFacts, llm: LLMProvider, extra: bool = False) -> str | None:
        """Voice-note script for the reply, or None to send text only.

        Apologies (AI down, "let me check with the team") stay text only: speaking them
        adds cost and nothing for the customer (user decision, 2026-10-19)."""
        if reply.guardrail in ("fallback", "llm_error"):
            return None
        draft = None
        for _ in range(2):  # a script that invents a car or fact gets one more try
            draft = draft_spoken(llm, reply.text, reply.language, self.config.business_rules.speaking_style,
                                 details_in_text=reply.has_car_details, extra=extra)
            if not draft:
                return None
            invented = invented_words(draft, reply.text)
            if not invented:
                break
            log.warning("Voice script invented words %s; %s", invented, "retrying" if _ == 0 else "text only")
            draft = None
        if not draft:
            return None
        problems = check_reply(draft, facts)
        if problems:
            log.warning("Spoken version failed guardrails, sending text only: %s", problems)
            return None
        return to_speech(draft, reply.language) or None

    def _run(self, messages: list[ChatMessage], ctx: ToolContext, facts: SourcedFacts,
             language: str, llm: LLMProvider) -> AgentReply:
        tools_used: list[str] = []

        def complete() -> LLMResponse:
            return llm.complete(self.system_prompt, messages, TOOL_SPECS, MAX_REPLY_TOKENS)

        try:
            response = complete()
            for _ in range(MAX_TOOL_ROUNDS):
                if not response.tool_calls:
                    break
                messages.append(response.to_message())
                for call in response.tool_calls:
                    result = run_tool(ctx, call)
                    tools_used.append(call.name)
                    facts.add_json(result.content)
                    messages.append(ChatMessage.tool_result(call.id, result.content, is_error=result.is_error))
                response = complete()
        except LLMError as exc:
            log.error("LLM unavailable for %s: %s", ctx.phone, exc)
            ctx.handoff = ctx.handoff or HandoffRequest("llm_unavailable", "The bot could not answer (AI service down).")
            return AgentReply(prompts.TECHNICAL_ISSUE_REPLY[language], language, ctx.handoff,
                              tools_used, "llm_error", [str(exc)])

        text = plain_dashes(response.text.strip())
        if response.tool_calls or response.stop_reason == "refusal" or not text:
            reason = "too many tool rounds" if response.tool_calls else response.stop_reason
            return self._fallback(ctx, language, tools_used, [f"no usable reply ({reason})"], response.provider)

        problems = check_reply(text, facts)
        wrong_language = ((reply_language_problem(text, language) if ctx.enforce_language else None)
                          or placeholder_problem(text) or hedge_problem(text))
        if not problems and not wrong_language:
            return AgentReply(text, language, ctx.handoff, tools_used, "ok", provider=response.provider)
        if not problems:  # only the language is off: one rewrite, else send it as it is (never a fallback)
            log.info("Language rewrite for %s: %s", ctx.phone, wrong_language)
            rewritten = self._rewrite(messages, response, [wrong_language], llm)
            if (rewritten and not check_reply(rewritten.text, facts)
                    and not reply_language_problem(rewritten.text, language)):
                return AgentReply(plain_dashes(rewritten.text.strip()), language, ctx.handoff, tools_used,
                                  "rewritten", [wrong_language], rewritten.provider)
            return AgentReply(text, language, ctx.handoff, tools_used, "ok", [wrong_language], response.provider)
        if wrong_language:
            problems = [*problems, wrong_language]

        log.warning("Guardrail rewrite for %s: %s", ctx.phone, problems)
        rewritten = self._rewrite(messages, response, problems, llm)
        if rewritten and not check_reply(rewritten.text, facts):
            return AgentReply(plain_dashes(rewritten.text.strip()), language, ctx.handoff, tools_used, "rewritten",
                              [str(p) for p in problems], rewritten.provider)
        return self._fallback(ctx, language, tools_used, [str(p) for p in problems], response.provider)

    def _rewrite(self, messages: list[ChatMessage], draft: LLMResponse,
                 problems: list[Violation], llm: LLMProvider) -> LLMResponse | None:
        instruction = prompts.REWRITE_INSTRUCTION.format(problems="; ".join(str(p) for p in problems))
        try:
            # No tools on the rewrite: it must only rephrase what it already knows.
            response = llm.complete(self.system_prompt,
                                         [*messages, draft.to_message(), ChatMessage.user(instruction)],
                                         None, MAX_REPLY_TOKENS)
        except LLMError as exc:
            log.warning("Guardrail rewrite failed: %s", exc)
            return None
        return response if response.text.strip() and not response.tool_calls else None

    def _fallback(self, ctx: ToolContext, language: str, tools_used: list[str], problems: list[str],
                  provider: str) -> AgentReply:
        ctx.handoff = ctx.handoff or HandoffRequest("guardrail", "Bot could not give a verified answer; please follow up.")
        return AgentReply(prompts.FALLBACK_REPLY[language], language, ctx.handoff, tools_used,
                          "fallback", problems, provider)
