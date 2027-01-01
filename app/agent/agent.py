"""One customer turn: message in → tools → guardrails → reply out.

Agent.handle() owns the whole turn so the WhatsApp router (step 6) and the terminal chat
(app.cli_chat) behave identically: it stores the inbound message, runs the LLM tool loop,
checks the reply, stores the outbound message and returns an AgentReply. Opt-outs,
staff commands and paused chats are handled by the router before the agent is called.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from app.agent import prompts
from app.core import sales_numbers
from app.agent.confirmation import resolve_pending
from app.agent.prefetch import MAX_MODELS, VAGUE_CAR_NOTE, stock_note, vague_car_request
from app.agent.guardrails import SourcedFacts, Violation, check_reply, facts_from, rounding_gap
from app.leads.parse import rule_based
from app.leads.rating import classify_turn, update_rating
from app.agent.spoken import invented_words, draft_spoken, to_speech
from app.agent.tools import (MAX_GALLERY_PHOTOS, MAX_PHOTOS_PER_TURN, SEARCH_LIMIT, TOOL_SPECS, HandoffRequest,
                             ToolContext, get_car_details, run_tool, search_cars, send_car_photo)
from app.inventory.aliases import ModelAliases
from app.inventory.base import plate_in_text
from app.core.client_config import ClientConfig
from app.core.clock import Clock, ist_today
from app.core.language import starts_with_greeting, asks_for_voice, detect_language, is_greeting, is_language_neutral, reply_language_problem
from app.core.money import extract_numbers, format_lakh
from app.inventory import Car, InventoryAdapter, InventoryError
from app.providers.llm import ChatMessage, LLMError, LLMProvider, LLMResponse
from app.storage.models import Message
from app.storage.repository import Repository

log = logging.getLogger(__name__)

_ODD_DASHES = str.maketrans({c: "-" for c in "‐‑‒−"})


_GREETING = r"(hi|hello|hey|dear|namaskaram|thanks|thank you|welcome)"
# A greeting counts as opening a conversation when the customer hasn't written for this long.
OPENING_GREETING_GAP = timedelta(hours=12)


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


def split_after_cars(text: str) -> tuple[str, str]:
    """(the text up to the last car block, the words after it). The question after the car list goes out as its
    own WhatsApp message (user, 2026-12-30). With no car block, or nothing after the last one: (text, "")."""
    lines = text.split("\n")
    end = None
    i = 0
    while i < len(lines):
        title = _car_title(lines[i])
        details: list[str] = []
        j = i + 1
        while title is not None and j < len(lines) and (detail := _car_detail(lines[j])) is not None:
            details.append(detail)
            j += 1
        if title is not None and any("₹" in d for d in details):
            end = i = j
            continue
        i += 1
    if end is None:
        return text, ""
    after = "\n".join(lines[end:]).strip()
    if not after:
        return text, ""
    return "\n".join(lines[:end]).strip(), after


def quoted_car_note(repo: Repository, ctx: ToolContext, reply_to: str) -> str | None:
    """The customer quoted (replied to) one of our messages: a car photo or a car message says which car they mean
    (user, 2026-12-31: "if replied to a car photo you have to know which car it is")."""
    if not reply_to:
        return None
    msg = next((m for m in repo.list_messages(ctx.config.client_id, ctx.phone, limit=200)
                if m.direction == "out" and reply_to in (m.wa_id, m.id)), None)
    if msg is None:
        return None
    if msg.meta.get("photo"):
        car = ctx.inventory.get_car(str(msg.meta["photo"]))
        if car is None:
            return None
        return (f"The customer replied to our photo of {car.title} (id {car.id}): their message is about that car; "
                "use this id in the tools.")
    cars = shown_car_ids(msg.meta)
    if not cars:
        return None
    if len(cars) == 1:
        car_id, title = next(iter(cars.items()))
        return (f"The customer replied to our message about {title} (id {car_id}): their message is about that car; "
                "use this id in the tools.")
    return ("The customer replied to our message that showed these cars: "
            + "; ".join(f"{t} = {i}" for i, t in cars.items()) + ". Use these ids in the tools.")


PHOTOS_DOWN_NOTE = ("Car photos could not be sent a moment ago (the photo server isn't working). Don't promise or "
                    "send photos now: if they ask, say in one short line the photos aren't available right now and "
                    "give the sales team number.")


def photos_down(history: list[Message], now: datetime, within: timedelta = timedelta(hours=1)) -> bool:
    """Our last photo attempt failed (router stored a `photo_failed` notice) within the hour, with no photo sent
    since: the next reply shouldn't promise photos again."""
    for m in reversed(history):
        if m.direction != "out":
            continue
        if m.meta.get("photo") or m.meta.get("photo_url"):
            return False
        if m.meta.get("photo_failed"):
            return now - m.ts < within
    return False


_MAIN_PHOTO = re.compile(r"\b(the )?main (photos?|pictures?|pics?|images?)\b", re.IGNORECASE)


def without_main_photo_words(text: str) -> str:
    """'main photo' is our own word (one photo per car first); customers just hear 'photo' (user, 2026-12-31)."""
    return _MAIN_PHOTO.sub(lambda m: (m.group(1) or "") + m.group(2), text)


_PLATE_WORDS = re.compile(r"\b(reg(istration|istation)?|number|no\.?|plate|vandi|car|vehicle)\b|വണ്ടി|നമ്പർ",
                          re.IGNORECASE)
_FOUR_DIGITS = re.compile(r"(?<![\d₹.,])(\d{4})(?![\d,]|\s*(lakh|lac|l\b|k\b|km|rs|/-))", re.IGNORECASE)


def _plate_found_note(ctx: ToolContext, car: Car) -> str:
    details = get_car_details(ctx, {"car_id": car.id}).content  # in code, so a rewrite can't lose the car
    return ("The customer asked about a car by its vehicle number; it is this car of ours (lookup already done, "
            f"don't call get_car_details again): {details}. Answer about this car only, as a polite senior sales "
            "executive, and show it with {{car:" + car.id + "}} on its own line.")


def number_plate_note(ctx: ToolContext, text: str, earlier: Iterable[str] = ()) -> str | None:
    """A customer asking by vehicle number (user, 2026-12-30; 2027-01-01: also by its last 4 digits, and a
    follow-up like "tell me with the registration number I asked" reuses the plate they just gave). The plate is
    matched in code; the customer already knows the number they typed, other cars' plates are never shown."""
    plate = plate_in_text(text)
    if not plate and _PLATE_WORDS.search(text):
        plate = next((p for p in map(plate_in_text, earlier) if p), "")
    if plate:
        car = ctx.inventory.find_car_by_plate(plate)
        if car is not None:
            return _plate_found_note(ctx, car)
        return ("The customer gave a vehicle number that isn't one of the cars we have now: say so politely in "
                "one short line and ask which model or budget they want, or give the sales team number. Never "
                "mention lists, data, systems or tools.")
    bare = text.strip()
    for m in _FOUR_DIGITS.finditer(text):
        digits = m.group(1)
        vehicle_words = bool(_PLATE_WORDS.search(text))
        if 1990 <= int(digits) <= 2035 and not vehicle_words:
            continue  # "2019" is a model year unless they say it's a number
        cars = ctx.inventory.find_cars_by_plate_end(digits)
        if len(cars) == 1:
            return _plate_found_note(ctx, cars[0])
        if len(cars) > 1:
            for car in cars:
                ctx.shown_cars.setdefault(car.id, car)
            return (f"The customer means a car whose vehicle number ends in {digits}; we have {len(cars)} such cars: "
                    + "; ".join(f"{c.title} = {c.id}" for c in cars[:6])
                    + ". Show each with {{car:ID}} on its own line and ask politely which one they mean.")
        if vehicle_words or bare == digits:
            return (f"The customer may mean a car whose vehicle number ends in {digits}: none of our cars now has "
                    "that number. Say so politely in one short line and ask for the full number, model or budget. "
                    "Never mention lists, data, systems or tools.")
    return None


def without_repeated_photo_cars(text: str, cars: Iterable[Car]) -> str:
    """The reply without the details of cars whose photo goes out now and whose block our last message
    already showed (user, 2026-12-30: "Pic" got the block again, a one-line summary and the photo caption).
    Their blocks go, and so does any sentence naming the car with its price; the rest stays."""
    cars = list(cars)
    if not cars:
        return text
    titles = {c.title.lower() for c in cars}
    prices = [format_lakh(c.price).lower() for c in cars]
    lines, out, i = text.split("\n"), [], 0
    while i < len(lines):
        title = _car_title(lines[i])
        if title is not None and title.lower() in titles:
            i += 1
            while i < len(lines) and _car_detail(lines[i]) is not None:
                i += 1
            continue
        sentences = re.split(r"(?<=[.!?])\s+", lines[i])
        kept = [x for x in sentences if not any(p in x.lower() for p in prices)
                and not any(t in x.lower().replace("*", "") for t in titles)]
        out.append(" ".join(kept))
        i += 1
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


# ---------------------------------------------------------------- photos and car ids
# Car ids are never written to the customer (user, 2026-12-14), so the model can't read them back from its
# own replies. Live 2026-12-22: "send both photos" got "The photos are on their way" and no photo, because
# the model had no ids for send_car_photo. The cars a reply shows are kept in its meta, the model gets them
# back as a note in the history, and a reply that promises photos the model didn't queue gets them in code.

_PHOTO_EN = r"(?:photos?|pictures?|pics?|images?)"
_PHOTO_PROMISE = re.compile(
    rf"\b{_PHOTO_EN}\b[^.!?\n]{{0,40}}?\b(?:on (?:its|their|the|your) way|coming|being sent)\b"
    rf"|\b(?:sending|i'?ll send|i will send|we'?ll send|we will send|let me send|here (?:is|are))\b"
    rf"[^.!?\n]{{0,30}}?\b{_PHOTO_EN}\b"
    r"|\b(?:photos?|fotos?|pics?|padam|padangal)\b[^.!?\n]{0,30}?"
    r"\b(?:ayakk(?:am|aam|unnu|unnund|unund|um)|ayach(?:u|ittu)\s*thar(?:am|aam))\b"
    r"|(?:ഫോട്ടോ|പടം|ചിത്രം)[^.!?\n]{0,30}?(?:അയക്കാം|അയയ്ക്കാം|അയക്കുന്നു|അയച്ചുതരാം|അയച്ചു തരാം|അയക്കും)",
    re.IGNORECASE)
# Before (or inside) the promise these make it something else: "our team can send more pictures or a video",
# "if you want, I'll send the photos", "photo venel ayakkam", "the photo is already on its way" (sent earlier).
# After it they don't: "Sending the photos now, our team can send a video too" is still a promise.
_NOT_A_PROMISE = re.compile(
    rf"\bteam\b|\bvideos?\b|\bmore {_PHOTO_EN}\b|\balready\b|\bif\b|kooduthal|nerathe|munne|venel|venam(?:en)?[kg]il"
    r"|ടീം|വീഡിയോ|കൂടുതൽ|നേരത്തെ|ഇതിനകം|വേണമെങ്കിൽ|വേണേൽ",
    re.IGNORECASE)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
CAR_IDS_NOTE = "[car ids, for your tools only, never write them to the customer: {cars}]"
_NOTE_COPY = re.compile(r"[ \t]*\n?[ \t]*\[car ids[^\]\n]*\]", re.IGNORECASE)


def _photo_promise(sentence: str) -> bool:
    match = _PHOTO_PROMISE.search(sentence)
    return match is not None and _NOT_A_PROMISE.search(sentence, 0, match.end()) is None


def promises_photos(text: str) -> bool:
    """Does the reply tell the customer photos are being sent now? ('The photos are on their way',
    'photos ippo ayakkam', 'ഫോട്ടോ അയക്കാം'). Offers, questions and 'the team can send more' are not."""
    return any(_photo_promise(s) for line in text.split("\n") for s in _SENTENCE_END.split(line))


def without_photo_promises(text: str) -> str:
    """The reply minus the sentences that say photos are coming (for when none can be sent)."""
    lines: list[str] = []
    for line in text.split("\n"):
        parts = _SENTENCE_END.split(line)
        kept = [p for p in parts if not _photo_promise(p)]
        if len(kept) == len(parts):
            lines.append(line)
        elif kept:
            lines.append(" ".join(kept))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


_SELF_BLAME = re.compile(
    r"thett?u?\s*patt|തെറ്റ്\s*പറ്റ|തെറ്റുപറ്റ|\bmy\s+(?:mistake|bad|error)\b|"
    r"\bi\s+(?:made\s+a\s+mistake|was\s+wrong|got\s+(?:it|that)\s+wrong)\b|"
    r"(?:\bsorry\b|\bapologi[sz]e\b|ക്ഷമിക്കണം|\bkshamikk\w*)[^.!?\n]{0,50}"
    r"(?:\bmistake|\bwrong\b|\berror\b|\bconfusion\b|\bthett\w*|തെറ്റ്)",
    re.IGNORECASE)


def without_self_blame(text: str) -> str:
    """Drop sentences where the bot apologises for its own mistake ('Sorry, ente bhaagathu oru thettu patti.').
    The customer never saw the draft that was wrong, and the user wants replies straight to the point
    (2026-12-24). A complaint apology ('sorry for the delay') stays. Never returns an empty reply."""
    lines: list[str] = []
    for line in text.split("\n"):
        parts = _SENTENCE_END.split(line)
        kept = [p for p in parts if not _SELF_BLAME.search(p)]
        if len(kept) == len(parts):
            lines.append(line)
        elif kept:
            lines.append(" ".join(kept))
    cleaned = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return cleaned or text


def _find(word: str, low: str) -> re.Match[str] | None:
    """This word at the start of one ('ciaz', 'ciaz-inte', 'ciazinte'); a short one ('go', 'x1') only as a
    whole word, so it isn't found inside 'good'."""
    return re.search(rf"\b{re.escape(word)}{'' if len(word) >= 3 else r'\b'}", low) if word else None


def _named(car: Car, low: str) -> bool:
    """The text names this car's model: 'Ciaz' for a Ciaz Zeta, 'i10' for a Grand i10 (short words other
    than the first, like 'AT', don't count)."""
    words = car.model.lower().split()
    return any(_find(w, low) for i, w in enumerate(words) if i == 0 or len(w) >= 3)


def cars_in_text(text: str, cars: Iterable[Car]) -> list[Car]:
    """The cars a reply talks about (its price, or its year and model name, are in the text), in the order the
    reply shows them."""
    low = text.lower()
    found: list[tuple[int, Car]] = []
    for c in cars:
        price, year = low.find(format_lakh(c.price).lower()), re.search(rf"\b{c.year}\b", low)
        if price >= 0:
            found.append((price, c))
        elif year and _named(c, low):
            found.append((year.start(), c))
    return [c for _, c in sorted(found, key=lambda spot: spot[0])]


# ---------------------------------------------------------------- car details are written by the code
# User, 2026-12-24: "no prediction, only valid data". Live: the backup model wrote "2020 Nexon XM, 5.95 lakh,
# 62,000 km, 1st owner, Makkaraparamba" for a 2021 Nexon XM at ₹5.98 lakh, 56,000 km, Pattambi: each number
# existed somewhere in the stock, so the per-number check passed. Now the model writes {{car:ID}} and the code
# writes that car's block from the stock list; figures the model still writes itself must all fit one real car.

CAR_MARK = re.compile(r"\{\{?\s*car\s*:\s*([A-Za-z0-9-]+)\s*\}\}?", re.IGNORECASE)  # {{car:ID}} or {car:ID}


def without_car_marks(text: str) -> str:
    """The model's own words, without the {{car:ID}} marks (what the checks read)."""
    return re.sub(r"\n{3,}", "\n\n", CAR_MARK.sub("", text)).strip()


def _ordinal(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def car_block(car: Car) -> str:
    """One car, laid out like the prompt's example, every word and number from the stock list."""
    lines = [f"*{car.title}*", f"Price: {format_lakh(car.price)}", f"Run: {car.km:,} km · {_ordinal(car.owners)} owner"]
    kind = [p for p in (car.fuel.capitalize(), (car.transmission or "").capitalize(), car.color) if p]
    if kind:
        lines.append(" · ".join(kind))
    if car.location:
        lines.append(f"Showroom: {re.sub(r'(?i)\s*showroom$', '', car.location)}")
    if car.insurance_valid_till:
        lines.append(f"Insurance till {car.insurance_valid_till:%b %Y}")
    return "\n".join(lines)


def _fits(car: Car, parsed: Any) -> bool:
    gap = rounding_gap(parsed.raw, parsed.value)
    near = (lambda real: abs(parsed.value - real) <= (gap if gap is not None else 0.01 * real) + 1e-6 * real)
    if parsed.unit == "inr":
        return near(car.price) or bool(car.max_loan and near(car.max_loan))
    if parsed.unit == "km":
        return near(car.km)
    return parsed.value == car.year


def _car_figure(parsed: Any) -> bool:
    return ((parsed.unit == "inr" and parsed.value >= 1000) or (parsed.unit == "km" and parsed.value >= 100)
            or (parsed.unit == "none" and parsed.value.is_integer() and 1990 <= parsed.value <= 2100))


def wrong_car_facts(text: str, cars: Iterable[Car], allowed: SourcedFacts) -> str | None:
    """The model's own words name a car and give figures that don't all belong to one real car of that model.
    A car's part runs from the sentence that names it to the next sentence that names a car. Figures the customer
    said or a tool other than the search gave (budget, EMI) are left alone."""
    cars = list(cars)
    parts: list[tuple[list[Car], str]] = []
    for line in text.split("\n"):
        for sentence in _SENTENCE_END.split(line):
            named = [c for c in cars if _named(c, sentence.lower())]
            if named:
                parts.append((named, sentence))
            elif parts:
                parts[-1] = (parts[-1][0], f"{parts[-1][1]} {sentence}")
    for named, part in parts:
        figures = [p for p in extract_numbers(part) if _car_figure(p)
                   and not allowed.allows(p.value, exact=p.unit == "none", gap=rounding_gap(p.raw, p.value))]
        # "2017 Trend ₹13.95 lakh, 85,000 km; 2018 Titanium ₹22.9 lakh": one car per group, a new group at each
        # year, or when a price or km comes that the group already has.
        groups: list[list[Any]] = []
        for p in figures:
            if not groups or p.unit == "none" or any(q.unit == p.unit for q in groups[-1]):
                groups.append([p])
            else:
                groups[-1].append(p)
        for group in groups:
            if not any(all(_fits(c, p) for p in group) for c in named):
                return (f"CAR FACTS: \"{part.strip()[:90]}\" mixes up details: no real {named[0].model} has all of "
                        f"{', '.join(p.raw for p in group)}. Never write car details yourself: put {{{{car:ID}}}} "
                        "on its own line for each car and the system writes its real details")
    return None


_MILEAGE_FIGURE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:km\s*/\s*l\b|kmpl\b|km\s*per\s*lit|കി\.?\s*മീ\.?\s*/)", re.IGNORECASE)
_MILEAGE_RANK = re.compile(
    r"\b(?:best|highest|top|better)\s+mileage|\bmileage\s+(?:is\s+)?(?:best|highest)|"
    r"\bettavum\s+(?:nalla|kooduthal|kuduthal)\s+mileage|ഏറ്റവും\s*(?:നല്ല|കൂടുതൽ)\s*മൈലേജ്",
    re.IGNORECASE)


# How the bot works is never the customer's business (live 2027-01-01: "I can't search cars by registration number
# from here", "Our stock list doesn't have km/l figures").
_INTERNAL_WORDS = re.compile(
    r"stock (list|details|data)|\bour (data|system|database|records)\b|\b(km/?l|kmpl) figures|\bfrom here\b"
    r"|\btools?\b|search(ing)? (cars )?by (registration|number)", re.IGNORECASE)


def internal_words_problem(text: str) -> str | None:
    text = re.sub(r"\[car ids[^\]]*\]", "", text, flags=re.IGNORECASE)  # a copied note of ours is cut later anyway
    if _INTERNAL_WORDS.search(text):
        return ("INTERNAL WORDS: the reply talks about how you work (stock list, data, system, tools, 'from here'). "
                "Say it in plain customer words: what we have, or that our sales team will confirm it, with the "
                "sales team number.")
    return None


def mileage_problem(text: str, cars: Iterable[Car]) -> str | None:
    """Our stock list has no km/l figures (Carlet gives none), so no km/l number and no 'best mileage in our stock'
    claim. Plain general facts stay (user, 2026-12-24, option b): 'diesel usually gives more mileage than petrol'."""
    known = {c.mileage_kmpl for c in cars if c.mileage_kmpl is not None}
    numbers = [float(m.group(1)) for m in _MILEAGE_FIGURE.finditer(text)]
    if any(n not in known for n in numbers) or (_MILEAGE_RANK.search(text) and not known):
        return ("MILEAGE: never give a km/l number or say which of our cars gives the best mileage. Say simply that "
                "our sales team will confirm the mileage and give the sales team number; plain general facts are fine "
                "(diesel usually gives more km/l than petrol)")
    return None


def cars_meant(recent: list[Car], shown: list[Car], text: str) -> list[Car]:
    """The cars a customer's photo request means. 'send both' = the cars of our last car message; 'Ciaz-inte
    photo', 'the 2019 one', 'the white one' narrow them; a model only this turn's search found ('Creta undo?
    photo') = those. [] when none fits, e.g. a year none of them has."""
    low = text.lower()
    pool = recent or shown
    if any(_named(c, low) for c in [*recent, *shown]):
        pool = [c for c in recent if _named(c, low)] or [c for c in shown if _named(c, low)]
    years = {int(y) for y in re.findall(r"\b(?:19|20)\d\d\b", low)}
    if years:
        pool = [c for c in pool if c.year in years]
    return [c for c in pool if c.color and _find(c.color.lower(), low)] or pool


def shown_car_ids(meta: dict[str, Any]) -> dict[str, str]:
    """The cars a stored message of ours showed, id → label. A reply keeps {id: 'title, price'}; a stock alert
    keeps a list of ids, its cars numbered in the text."""
    cars = meta.get("cars")
    if isinstance(cars, dict):
        return {str(k): str(v) for k, v in cars.items() if k}
    if isinstance(cars, list):
        return {str(car_id): f"car {n}" for n, car_id in enumerate(cars, 1) if car_id}
    return {}


def car_ids_note(cars: dict[str, str]) -> str:
    return CAR_IDS_NOTE.format(cars="; ".join(f"{title} = {car_id}" for car_id, title in cars.items()))


def without_car_ids(text: str, ids: Iterable[str]) -> str:
    """Take car ids (and a copied car-id note) out of a customer reply: they are for the tools only."""
    out = _NOTE_COPY.sub("", text)
    for car_id in sorted({i for i in ids if i}, key=len, reverse=True):
        out = re.sub(rf"[ \t]*[(\[]?\b{re.escape(car_id)}\b[)\]]?", "", out, flags=re.IGNORECASE)
    return out


MAX_TOOL_ROUNDS = 5
HISTORY_CHARS = 400
RECENT_CHARS = 1200  # the last two messages stay (nearly) whole: the customer is almost always answering them
DATA_TOOLS = frozenset({"search_cars", "get_car_details", "emi_estimate"})
MAX_REPLY_TOKENS = 700
REWRITE_CARS = 8  # real stock lines given to a rewrite (the cars found this turn + our last car message)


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
    gallery: tuple[str, list[str]] | None = None  # (car id, photo urls): "more photos" of one car, after `photos`
    message_id: str | None = None  # stored Message.id so the router can attach wamid / delivery status
    intro: str = ""  # the dealer's welcome, sent as its own message before `text` (already stored)
    intro_id: str | None = None

    @property
    def has_car_details(self) -> bool:
        """The reply carries stock data (cars, prices, EMI): it must also go out as text."""
        return bool(set(self.tools_used) & DATA_TOOLS) or self.guardrail == "data_only"


class _Meter:
    """Wraps the LLM for one customer turn and adds up what every call cost."""

    def __init__(self, llm: LLMProvider, *, on_event: Any = None) -> None:
        self.llm = llm
        self.name = getattr(llm, "name", "llm")
        self.totals = {"calls": 0, "tokens_in": 0, "tokens_out": 0, "tokens_cached": 0}
        self._on_event = on_event

    def complete(self, system, messages, tools=None, max_tokens=1024, allow_tool_calls=True) -> LLMResponse:
        import time as _time
        from app.providers.llm.fallback import FallbackLLM, reset_fallback_observer, set_fallback_observer

        is_chain = isinstance(self.llm, FallbackLLM)
        if is_chain and self._on_event is not None:
            tok = set_fallback_observer(self._on_event)
            try:
                response = self.llm.complete(system, messages, tools, max_tokens, allow_tool_calls)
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
            response = self.llm.complete(system, messages, tools, max_tokens, allow_tool_calls)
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
        fetch = history_limit + MAX_GALLERY_PHOTOS  # room for a "more photos" gallery, left out just below
        raw_history = (
            self.repo.list_messages(cid, phone, limit=fetch, number_id=number_id)
            if number_id
            else self.repo.list_messages(cid, phone, limit=fetch)
        )
        raw_history = [m for m in raw_history if not m.meta.get("extra_photo")][-history_limit:]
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

        # A bare "Hi" that opens a conversation gets an English hello and a welcome (user, 2026-12-30);
        # the customer's saved language is untouched, so the next replies follow their language again.
        opening_chat = source != "voice" and not any(
            m.direction == "in" and now - m.ts < OPENING_GREETING_GAP for m in history
        )
        opening_greeting = opening_chat and is_greeting(text)
        fixed_greeting = self.config.business_rules.opening_greeting.strip()  # the dealer's own welcome text
        greet_first = bool(fixed_greeting) and opening_chat and not opening_greeting and starts_with_greeting(text)
        if opening_greeting:
            language = "en"
        ctx = ToolContext(self.config, self.repo, self.inventory, phone, now, language, source, number_id=number_id)
        # A new customer's "Hi" doesn't show their language yet, so the reply language is only
        # enforced once this message or an earlier one does.
        ctx.enforce_language = not is_language_neutral(text) or any(m.direction == "in" for m in history)
        notes = [n for n in [resolve_pending(ctx, text)] if n]
        notes.append(sales_numbers.prompt_note(self.repo, cid))
        if opening_greeting and not fixed_greeting:
            notes.append(f"The customer just said hello to start a chat. Reply in English: say hi back, welcome them "
                         f"to {self.config.display_name}, and ask what car they are looking for, in one short message.")
        if greet_first:
            notes.append("Our welcome message was sent just before your reply: don't greet or welcome them again; "
                         "answer what they asked.")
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
        elif vague_car_request(text):
            notes.append(VAGUE_CAR_NOTE)
        plate_note = number_plate_note(ctx, text, [m.text for m in reversed(history) if m.direction == "in"][:3])
        if plate_note:
            notes.append(plate_note)
        quoted = quoted_car_note(self.repo, ctx, str((inbound_meta or {}).get("reply_to") or ""))
        if quoted:
            notes.append(quoted)
        if photos_down(history, now):
            notes.append(PHOTOS_DOWN_NOTE)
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
        # The last message of ours that showed cars: its car ids go to the model (never to the customer),
        # so "send both photos" or "test drive the 2019 one" can name the right cars to the tools.
        car_msg = next((m for m in reversed(history) if m.direction == "out" and shown_car_ids(m.meta)), None)
        ctx.recent_cars = list(shown_car_ids(car_msg.meta)) if car_msg else []
        ctx.customer_text = text
        # Old replies are cut to HISTORY_CHARS: a car list from 6 messages ago costs tokens on every
        # call but rarely matters (the agent can search again; guardrails still see the full text).
        # The last two messages are kept whole, so "evde?" right after a car list still has that list.
        messages = []
        for i, m in enumerate(history):
            limit = RECENT_CHARS if i >= len(history) - 2 else HISTORY_CHARS
            content = m.text if len(m.text) <= limit else m.text[:limit] + "…"
            if m is car_msg:
                content = f"{content}\n{car_ids_note(shown_car_ids(m.meta))}"
            messages.append(ChatMessage("user" if m.direction == "in" else "assistant", content))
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
        # What the customer said (budget, km wanted): a reply may repeat it next to a car's name.
        said = facts_from(texts=[m.text for m in history if m.direction == "in"] + [text])
        intro_id = None
        if greet_first:  # stored first, so the dashboard shows the welcome before the answer
            intro = Message(cid, phone, "out", fixed_greeting, self.clock.now(), source="ai_agent", sender="ai",
                            meta={"greeting": True, **({"number_id": number_id} if number_id else {})},
                            number_id=number_id)
            self.repo.add_message(intro)
            intro_id = intro.id
        if opening_greeting and fixed_greeting:  # a plain hello: the dealer's welcome as it is, no AI call
            reply = AgentReply(fixed_greeting, "en", provider="fixed")
        else:
            reply = self._run(messages, ctx, facts, language, meter, said)
        if intro_id:
            reply.intro, reply.intro_id = fixed_greeting, intro_id
        filled = self.fill_cars(ctx, reply.text, facts)  # car details are written from the stock list
        if filled != reply.text and not set(reply.tools_used) & DATA_TOOLS:
            reply.tools_used.append("search_cars")  # it shows car details: they go out as text, as usual
        reply.text = filled
        # User rules: never the customer's name; always sir/madam (user, 2026-10-27).
        if "name" in ctx.saved:  # save_customer_name ran this turn: never write that new name either
            fresh = self.repo.get_customer(cid, phone)
            customer.name = fresh.name if fresh else customer.name
        reply.text = without_names(reply.text, [customer.name, profile_name])
        reply.text = without_self_blame(reply.text)
        if invited and mentions_sulaimani(reply.text):
            reply.text = without_sulaimani(reply.text) or reply.text
        reply.text = without_car_ids(reply.text, [*ctx.shown_cars, *ctx.recent_cars, *ctx.photos,
                                                  *([ctx.gallery[0]] if ctx.gallery else [])])
        reply.text = without_main_photo_words(reply.text)
        reply.text = tidy_car_blocks(reply.text)  # the same car layout whichever model answered (user, 2026-12-22)
        if reply.guardrail in ("ok", "rewritten"):
            pictured = [*ctx.photos, *([ctx.gallery[0]] if ctx.gallery else [])]
            repeats = [c for c in map(ctx.inventory.get_car, [i for i in pictured if i in ctx.recent_cars
                                                              and i not in ctx.detailed]) if c]
            if repeats:  # their photo caption carries the summary: don't repeat the details we just sent
                reply.text = (without_repeated_photo_cars(reply.text, repeats)
                              or prompts.PHOTO_ONLY_REPLY.get(language, prompts.PHOTO_ONLY_REPLY["en"]))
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
        reply.gallery = ((ctx.gallery[0], list(ctx.gallery[1]))
                         if ctx.gallery and reply.guardrail in ("ok", "rewritten") else None)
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
        shown = (cars_in_text(reply.text, ctx.shown_cars.values())
                 if reply.guardrail in ("ok", "rewritten", "data_only") else [])
        shown += [ctx.shown_cars[i] for i in [*reply.photos, *([reply.gallery[0]] if reply.gallery else [])]
                  if i in ctx.shown_cars and ctx.shown_cars[i] not in shown]
        if shown:  # which cars this reply showed, by id: the next turn's model gets them back (car_ids_note)
            out_meta["cars"] = {c.id: f"{c.title}, {format_lakh(c.price)}" for c in shown[:SEARCH_LIMIT]}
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
             language: str, llm: LLMProvider, said: SourcedFacts | None = None) -> AgentReply:
        said = said if said is not None else SourcedFacts()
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
                    if call.name not in ("search_cars", "get_car_details"):  # EMI etc.: not a car's own details
                        said.add_json(result.content)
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

        # The checks read the model's own words; {{car:ID}} blocks are written later from the stock list.
        bare = without_car_marks(text)
        photo_problem = self._promised_photos(ctx, bare, tools_used)
        stock_problem = self._unchecked_stock(ctx, bare, facts)  # before check_reply: it adds the real figures
        problems: list[Any] = [*check_reply(bare, facts),
                               *[p for p in (stock_problem, self._car_problem(ctx, bare, said)) if p]]
        wrong_language = ((reply_language_problem(bare, language) if ctx.enforce_language else None)
                          or placeholder_problem(bare) or hedge_problem(bare) or internal_words_problem(bare))
        soft = [p for p in (wrong_language, photo_problem) if p]
        if not problems and not soft:
            return AgentReply(text, language, ctx.handoff, tools_used, "ok", provider=response.provider)
        if not problems:  # only the language or a photo promise is off: one rewrite, else send it (never a fallback)
            log.info("Language rewrite for %s: %s", ctx.phone, "; ".join(soft))
            rewritten = self._rewrite(ctx, messages, response, soft, llm, facts)
            if rewritten and not self._still_wrong(ctx, rewritten.text, facts, said, language):
                return AgentReply(self._honest(ctx, plain_dashes(rewritten.text.strip()), language), language,
                                  ctx.handoff, tools_used, "rewritten", soft, rewritten.provider)
            return AgentReply(self._honest(ctx, text, language), language, ctx.handoff, tools_used, "ok", soft,
                              response.provider)
        problems = [*problems, *soft]

        log.warning("Guardrail rewrite for %s: %s", ctx.phone, problems)
        rewritten = self._rewrite(ctx, messages, response, problems, llm, facts)
        if rewritten and not self._still_wrong(ctx, rewritten.text, facts, said, None):
            return AgentReply(self._honest(ctx, plain_dashes(rewritten.text.strip()), language), language,
                              ctx.handoff, tools_used, "rewritten", [str(p) for p in problems], rewritten.provider)
        data = self._data_reply(ctx, bare, language)  # the real cars from the stock list, instead of "ask the team"
        if data and not any(isinstance(p, Violation) and p.kind == "promise" for p in problems):
            log.warning("Rewrite still wrong for %s: sent the real car details from the stock list", ctx.phone)
            return AgentReply(data, language, ctx.handoff, tools_used, "data_only", [str(p) for p in problems],
                              response.provider)
        return self._fallback(ctx, language, tools_used, [str(p) for p in problems], response.provider)

    def _in_play(self, ctx: ToolContext) -> list[Car]:
        """The cars found this turn plus those of our last car message."""
        try:
            recent = [c for c in map(ctx.inventory.get_car, ctx.recent_cars) if c is not None]
        except InventoryError:
            recent = []
        return list({c.id: c for c in [*ctx.shown_cars.values(), *recent]}.values())

    def _car_problem(self, ctx: ToolContext, bare: str, said: SourcedFacts) -> str | None:
        cars = self._in_play(ctx)
        return wrong_car_facts(bare, cars, said) or mileage_problem(bare, cars)

    def _still_wrong(self, ctx: ToolContext, text: str, facts: SourcedFacts, said: SourcedFacts,
                     language: str | None) -> bool:
        bare = without_car_marks(text)
        return bool(check_reply(bare, facts) or self._car_problem(ctx, bare, said)
                    or (language and reply_language_problem(bare, language)))

    def _data_reply(self, ctx: ToolContext, bare: str, language: str) -> str | None:
        """The cars the draft talked about (else the cars found this turn), written from the stock list."""
        cars = self._in_play(ctx)
        named = [c for c in cars if _named(c, bare.lower())] or list(ctx.shown_cars.values())
        if not named:
            return None
        blocks = "\n\n".join(f"{{{{car:{c.id}}}}}" for c in named[:SEARCH_LIMIT])
        return f"{blocks}\n\n{prompts.WHICH_CAR[language]}"

    def fill_cars(self, ctx: ToolContext, text: str, facts: SourcedFacts) -> str:
        """{{car:ID}} → that car's block from the stock list (an unknown or sold car's mark is dropped)."""
        def block(match: re.Match[str]) -> str:
            car_id = match.group(1).upper()
            car = ctx.shown_cars.get(car_id)
            if car is None:
                try:
                    car = ctx.inventory.get_car(car_id)
                except InventoryError:
                    car = None
            if car is None or not car.is_available:
                return ""
            ctx.shown_cars.setdefault(car.id, car)
            rendered = car_block(car)
            facts.add_text(rendered)
            return f"\n{rendered}\n"
        if not CAR_MARK.search(text):
            return text
        return re.sub(r"\n{3,}", "\n\n", CAR_MARK.sub(block, text)).strip()

    def _promised_photos(self, ctx: ToolContext, text: str, tools_used: list[str]) -> str | None:
        """The reply says photos are coming but the model queued none (weaker models just say it): queue the
        photos of the cars it means, here in code. Returns the problem for a rewrite when nothing can be sent."""
        if ctx.photos or ctx.gallery or not promises_photos(text):
            return None
        try:
            recent = [c for c in map(ctx.inventory.get_car, ctx.recent_cars) if c is not None]
            shown = list(ctx.shown_cars.values())
            meant = [c.id for c in cars_meant(recent, shown, ctx.customer_text)]
            named = cars_in_text(text, {c.id: c for c in [*shown, *recent]}.values())  # the cars the reply names
            ids = [c.id for c in named if c.id in meant] or [c.id for c in named] or list(meant)
            if not ids or len(ids) > MAX_PHOTOS_PER_TURN:
                return ("PHOTO: the reply says photos are on their way, but it isn't clear which car they mean. "
                        "Don't say photos are coming; ask which car (name and year) they want a photo of")
            result = json.loads(send_car_photo(ctx, {"car_ids": ids}).content)
        except InventoryError:
            return ("PHOTO: the reply says photos are on their way, but the stock list can't be reached right now. "
                    "Don't say photos are coming; say the team will send them")
        tools_used.append("send_car_photo")
        if ctx.photos:
            log.info("Reply promised photos without the tool for %s: queued %s in code", ctx.phone, ctx.photos)
            return None
        if result.get("photo_already_sent_above"):
            why = "they were already sent above in this chat, so say that"
        elif result.get("not_available_now"):
            why = "that car is no longer available, so say that"
        else:
            why = "there is no photo of that car, so say the team can send pictures"
        return f"PHOTO: the reply says photos are on their way, but none can be sent ({why}). Don't say photos are coming"

    @staticmethod
    def _honest(ctx: ToolContext, text: str, language: str) -> str:
        """Never send 'the photos are on their way' when no photo goes out with this reply."""
        if ctx.photos or ctx.gallery or not promises_photos(text):
            return text
        return without_photo_promises(text) or prompts.PHOTO_QUESTION.get(language, prompts.PHOTO_QUESTION["en"])

    def _unchecked_stock(self, ctx: ToolContext, text: str, facts: SourcedFacts) -> str | None:
        """Strict data rule (user, 2026-12-24): every car model the reply talks about must have been looked
        up. A draft that names a stock model nobody searched this turn (live: an invented "2019 Endeavour,
        ₹13.85 lakh, 45,600 km", then "I'll tell you when an Endeavour comes" with 3 in stock) is searched
        here in code; the real cars go into the facts and, through the problem, into the rewrite."""
        aliases = self.config.business_rules.model_aliases
        try:
            known = sorted({c.model for c in ctx.inventory.list_all_cars()})
            covered = [*ctx.shown_cars.values(), *(c for c in map(ctx.inventory.get_car, ctx.recent_cars) if c)]
            models = rule_based(text, aliases, known).models
            if not models:
                return None
            matcher = ModelAliases(aliases)
            found: list[str] = []
            for model in models[:MAX_MODELS]:
                if any(matcher.car_matches(c.make, c.model, c.variant, model) for c in covered):
                    continue  # this model's cars were already found this turn or shown just before
                result = search_cars(ctx, {"model": model})
                facts.add_json(result.content)
                cars = json.loads(result.content).get("cars") or []
                if cars:
                    found.append(f"real {model} cars in stock now: " + "; ".join(cars))
        except InventoryError:
            return None
        if not found:
            return None
        log.info("Reply named stock models without a search for %s: searched in code", ctx.phone)
        return ("STOCK: the reply talks about cars without checking the stock list. " + " | ".join(found)
                + ". Answer from these cars only, with their exact figures; never say a model listed here "
                  "is not in stock (if none fits their budget or year, say that and name the closest one)")

    def _real_data(self, ctx: ToolContext) -> list[str]:
        """The cars in play this turn (found by the tools or shown in our last car message), as stock lines."""
        try:
            recent = [c for c in map(ctx.inventory.get_car, ctx.recent_cars) if c is not None]
        except InventoryError:
            recent = []
        cars = {c.id: c for c in [*ctx.shown_cars.values(), *recent]}
        return [c.to_line() for c in list(cars.values())[:REWRITE_CARS]]

    def _rewrite(self, ctx: ToolContext, messages: list[ChatMessage], draft: LLMResponse,
                 problems: list[Any], llm: LLMProvider, facts: SourcedFacts) -> LLMResponse | None:
        lines = self._real_data(ctx)
        for line in lines:  # real stock data: the rewrite may quote it
            facts.add_text(line)
        instruction = prompts.REWRITE_INSTRUCTION.format(
            problems="; ".join(str(p) for p in problems),
            stock="\n".join(lines) if lines else "(none found this turn)",
            missing=(prompts.REWRITE_MISSING_WITH_DATA if lines else prompts.REWRITE_MISSING_NO_DATA))
        try:
            # No tool calls on the rewrite: it must only rephrase what it already knows. The tools are still
            # listed so Claude accepts its earlier thinking (allow_tool_calls=False; other providers get none).
            response = llm.complete(self.system_prompt,
                                    [*messages, draft.to_message(), ChatMessage.user(instruction)],
                                    TOOL_SPECS, MAX_REPLY_TOKENS, allow_tool_calls=False)
        except LLMError as exc:
            log.warning("Guardrail rewrite failed: %s", exc)
            return None
        return response if response.text.strip() and not response.tool_calls else None

    def _fallback(self, ctx: ToolContext, language: str, tools_used: list[str], problems: list[str],
                  provider: str) -> AgentReply:
        ctx.handoff = ctx.handoff or HandoffRequest("guardrail", "Bot could not give a verified answer; please follow up.")
        return AgentReply(prompts.FALLBACK_REPLY[language], language, ctx.handoff, tools_used,
                          "fallback", problems, provider)
