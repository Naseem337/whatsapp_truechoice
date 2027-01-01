"""The agent's tools: JSON-schema specs for the LLM plus their implementations.

Every tool returns JSON text. Bad arguments come back as {"error": ...} with is_error set,
so the model can correct itself instead of the turn crashing. When the customer spoke a
voice note, save_enquiry / save_requirement don't write: they store a PendingAction and ask
the model to read the details back (see confirmation.py).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any

from app.agent.emi import estimate
from app.core.client_config import ClientConfig
from app.core.money import format_inr, format_lakh, parse_budget
from app.inventory import Car, CarQuery, InventoryAdapter, InventoryError
from app.inventory.aliases import closest_model
from app.inventory.base import plate_in_text
from app.providers.llm import ToolCall, ToolSpec
from app.storage.models import Enquiry, PendingAction, Requirement
from app.storage.repository import Repository

SEARCH_LIMIT = 10  # the reply lists every matching car, up to 10 (keeps WhatsApp messages short)


@dataclass
class HandoffRequest:
    reason: str
    summary: str


@dataclass
class ToolContext:
    config: ClientConfig
    repo: Repository
    inventory: InventoryAdapter
    phone: str
    now: datetime
    language: str = "en"
    source: str = "text"  # "voice" holds save_* for confirmation
    handoff: HandoffRequest | None = None
    saved: list[str] = field(default_factory=list)  # e.g. ["enquiry:<id>"], for logs/tests
    photos: list[str] = field(default_factory=list)  # car ids whose main photo the router sends
    gallery: tuple[str, list[str]] | None = None  # (car id, photo urls): "more photos" of one car, sent after
    showroom: str | None = None  # showroom of the car shown this turn: decides which salesman gets the lead
    enforce_language: bool = True  # check the reply is in `language` (off for a new customer's "Hi")
    number_id: str = ""
    recommended_vehicle_ids: list[str] = field(default_factory=list)
    interested_vehicle_id: str = ""
    # Car ids are never written to the customer (user, 2026-12-14), so the code keeps track of them:
    shown_cars: dict[str, Car] = field(default_factory=dict)  # cars the tools found this turn, in order
    recent_cars: list[str] = field(default_factory=list)  # ids of the cars in our last message that showed cars
    detailed: set[str] = field(default_factory=set)  # cars get_car_details showed this turn (their photo goes too)
    customer_text: str = ""  # this turn's message, to tell which of the recent cars they mean


@dataclass(frozen=True)
class ToolResult:
    content: str
    is_error: bool = False


class ToolArgError(ValueError):
    """Bad tool arguments; the message is shown to the model."""


# --------------------------------------------------------------------------- specs

_INT = {"type": "integer"}
_STR = {"type": "string"}

TOOL_SPECS: list[ToolSpec] = [
    ToolSpec(
        "search_cars",
        "Available cars, best 10 first. Filters optional; money in rupees.",
        {"type": "object", "properties": {
            "budget_max": _INT, "budget_min": _INT, "make": _STR, "model": _STR,
            "min_year": _INT, "max_year": _INT,
            "fuel": {"type": "string", "enum": ["petrol", "diesel", "cng", "electric", "hybrid"]},
            "transmission": {"type": "string", "enum": ["manual", "automatic"]},
            "body_type": {"type": "string", "enum": ["hatchback", "sedan", "suv", "muv"]},
            "max_km": _INT,
        }},
    ),
    ToolSpec(
        "get_car_details",
        "One car's details and availability, by id or by the number plate the customer gave.",
        {"type": "object", "properties": {"car_id": _STR}, "required": ["car_id"]},
    ),
    ToolSpec(
        "emi_estimate",
        "Indicative EMI range for a car_id or a price (rupees). Not a loan offer.",
        {"type": "object", "properties": {
            "car_id": _STR, "price": _INT, "down_payment": _INT,
            "tenure_months": {**_INT, "description": "omit for several tenures"},
        }},
    ),
    ToolSpec(
        "save_enquiry",
        "Record a visit, test drive, call back or booking request.",
        {"type": "object", "properties": {
            "name": _STR,
            "interest": {**_STR, "description": "e.g. 'test drive TC-1002 Swift'"},
            "budget": _INT,
            "notes": {**_STR, "description": "time, exchange car, …"},
        }, "required": ["interest"]},
    ),
    ToolSpec(
        "save_requirement",
        "Save a wish for an alert when a matching car arrives. consent=true only after a clear yes.",
        {"type": "object", "properties": {
            "consent": {"type": "boolean"},
            "budget_max": _INT,
            "min_year": _INT,
            "make": _STR,
            "model": _STR,
            "fuel": {"type": "string", "enum": ["petrol", "diesel", "cng", "electric", "hybrid"]},
            "max_km": _INT,
            "notes": _STR,
        }, "required": ["consent"]},
    ),
    ToolSpec(
        "send_car_photo",
        "Send the main photo of up to 3 cars (by id) right after your reply.",
        {"type": "object", "properties": {
            "car_ids": {"type": "array", "items": _STR},
            "all_photos": {"type": "boolean",
                           "description": "true when the customer asks for more/all photos of ONE car"},
            "part": {"type": "string", "enum": ["engine", "interior", "exterior", "tyres"],
                     "description": "photos of one part of ONE car (e.g. 'engine photo')"},
        }, "required": ["car_ids"]},
    ),
    ToolSpec(
        "handoff_to_human",
        "Pass the chat to the sales team.",
        {"type": "object", "properties": {
            "reason": {**_STR, "description": "short, e.g. 'wants discount'"},
            "summary": {**_STR, "description": "one line: what they want"},
        }, "required": ["reason", "summary"]},
    ),
    ToolSpec(
        "save_customer_name",
        "Save the name the customer told you, for the sales team.",
        {"type": "object", "properties": {"name": {**_STR, "description": "as they wrote it"}},
         "required": ["name"]},
    ),
]


# --------------------------------------------------------------------------- argument helpers


def _money(args: dict[str, Any], key: str) -> int | None:
    """Rupee amount; tolerates '8 lakh', '8L', 8.5 (lakh) or '800000'."""
    value = args.get(key)
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ToolArgError(f"{key} must be an amount in rupees")
    if isinstance(value, (int, float)):
        amount = value * 100_000 if 0 < value < 100 else value  # 8 or 8.5 means lakh
        return int(round(amount))
    parsed = parse_budget(str(value))
    if parsed is None:
        raise ToolArgError(f"{key} must be an amount in rupees, got {value!r}")
    return parsed


def _int(args: dict[str, Any], key: str, lo: int, hi: int) -> int | None:
    value = args.get(key)
    if value is None or value == "":
        return None
    try:
        number = int(float(str(value).replace(",", "").replace("km", "").strip()))
    except ValueError as exc:
        raise ToolArgError(f"{key} must be a number, got {value!r}") from exc
    if not lo <= number <= hi:
        raise ToolArgError(f"{key} must be between {lo} and {hi}")
    return number


def _text(args: dict[str, Any], key: str) -> str | None:
    value = args.get(key)
    return str(value).strip() or None if value is not None else None


def _dump(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False)


# --------------------------------------------------------------------------- tools


def search_cars(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    query = CarQuery(
        budget_min=_money(args, "budget_min"),
        budget_max=_money(args, "budget_max"),
        min_year=_int(args, "min_year", 1990, 2100),
        max_year=_int(args, "max_year", 1990, 2100),
        make=_text(args, "make"),
        model=_text(args, "model"),
        fuel=_text(args, "fuel"),
        transmission=_text(args, "transmission"),
        body_type=_text(args, "body_type"),
        max_km=_int(args, "max_km", 0, 2_000_000),
        limit=SEARCH_LIMIT,
    )
    cars = ctx.inventory.search_cars(query)
    matched = None
    if not cars and query.model:  # 'endevour' / 'fortunar': search again with the stock model it means
        stock_models = {c.model for c in ctx.inventory.list_all_cars()}
        fixed = " ".join(closest_model(w, stock_models) or w for w in query.model.split())
        if fixed.lower() != query.model.lower():
            cars = ctx.inventory.search_cars(replace(query, model=fixed))
            matched = fixed if cars else None
    if cars and cars[0].location:
        ctx.showroom = cars[0].location
    for c in cars:
        ctx.shown_cars.setdefault(c.id, c)
        vid = (getattr(c, "source_id", "") or c.id).strip()
        if vid and vid not in ctx.recommended_vehicle_ids:
            ctx.recommended_vehicle_ids.append(vid)
    # One line per car instead of a JSON object each: same facts, about a third of the tokens.
    result: dict[str, Any] = {"count": len(cars), "cars": [c.to_line() for c in cars]}
    if matched:
        result["note"] = f"'{query.model}' is how the customer spelled {matched}; these are the {matched} cars"
    return ToolResult(_dump(result))


def get_car_details(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    car_id = (_text(args, "car_id") or "").upper()
    car = ctx.inventory.get_car(car_id) if car_id else None
    plate = plate_in_text(car_id) if car is None else ""  # a real state code: our "TC-…" ids never count
    if plate:  # asked by number plate (user, 2026-12-30)
        car = ctx.inventory.find_car_by_plate(plate)
        if car is None:
            return ToolResult(_dump({"not_in_stock_list": car_id, "say": _PLATE_NOT_FOUND}))
    if car is None:
        return ToolResult(_dump({"error": f"no car with id {car_id or '(missing)'}"}), is_error=True)
    details = car.to_summary()
    ctx.detailed.add(car.id)
    ctx.shown_cars.setdefault(car.id, car)
    if car.location:
        ctx.showroom = car.location  # the car they ask about is more specific than a search result
    vid = (getattr(car, "source_id", "") or car.id).strip()
    if vid and vid not in ctx.recommended_vehicle_ids:
        ctx.recommended_vehicle_ids.append(vid)
    if not car.is_available:
        why = {"booked": "already booked by another customer", "sold": "sold",
               "coming_soon": "not ready for sale yet (under inspection); it may be available soon"}
        details["note"] = f"This car is {why.get(car.status, car.status)}. Do not offer it."
    elif _queue_main_photo(ctx, car):
        details["photo"] = ("Its photo is sent after your reply by itself: don't offer or describe a photo. "
                            "If they then want more photos, send_car_photo with this car and all_photos=true.")
    return ToolResult(_dump(details))


_PLATE_NOT_FOUND = ("that vehicle number isn't one of the cars we have now: say so politely in one short line and "
                    "ask for the model or budget, or give the sales team number (never mention lists or tools)")


def _queue_main_photo(ctx: ToolContext, car: Car) -> bool:
    """Details of one car → its main photo after the text (user, 2026-12-30), once per chat; more only when asked."""
    if not car.image_url or car.id in ctx.photos or len(ctx.photos) >= MAX_PHOTOS_PER_TURN:
        return car.id in ctx.photos
    if ctx.gallery is not None and ctx.gallery[0] == car.id:
        return True
    sent_cars, sent_urls = _sent_photos(ctx)
    if car.id in sent_cars or car.image_url in sent_urls:
        return False
    ctx.photos.append(car.id)
    return True


def emi_estimate(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    price = _money(args, "price")
    car_id = _text(args, "car_id")
    if car_id:
        car = ctx.inventory.get_car(car_id.upper())
        if car is None:
            raise ToolArgError(f"no car with id {car_id}")
        price = car.price
    if not price:
        raise ToolArgError("give a car_id or a price")
    rules = ctx.config.business_rules.emi
    est = estimate(price, rules, down_payment=_money(args, "down_payment"),
                   tenure_months=_int(args, "tenure_months", 6, 84))
    disclaimer = rules.disclaimer_ml if ctx.language == "ml" else rules.disclaimer_en
    return ToolResult(_dump({
        "price": est.price, "price_text": format_inr(est.price),
        "down_payment": est.down_payment, "down_payment_text": format_inr(est.down_payment),
        "loan_amount": est.loan_amount, "loan_amount_text": format_lakh(est.loan_amount),
        "interest_rate_range_pct": [est.rate_min_pct, est.rate_max_pct],
        "options": [
            {"tenure_months": o.tenure_months, "emi_min": o.emi_min, "emi_max": o.emi_max,
             "emi_text": f"{format_inr(o.emi_min)} – {format_inr(o.emi_max)} per month"}
            for o in est.options
        ],
        "disclaimer": disclaimer,
    }))


def _hold_for_voice(ctx: ToolContext, tool: str, args: dict[str, Any]) -> ToolResult:
    action = PendingAction(ctx.config.client_id, ctx.phone, tool, args, ctx.now)
    if ctx.number_id:
        ctx.repo.set_pending_action(action, number_id=ctx.number_id)
    else:
        ctx.repo.set_pending_action(action)
    return ToolResult(_dump({
        "status": "needs_confirmation",
        "instruction": "Not saved yet. Read these details back to the customer in one short "
                       "sentence and ask them to confirm with yes or no.",
        "details": args,
    }))


def save_enquiry(ctx: ToolContext, args: dict[str, Any], *, confirmed: bool = False) -> ToolResult:
    interest = _text(args, "interest")
    if not interest:
        raise ToolArgError("interest is required")
    budget = _money(args, "budget")
    if ctx.source == "voice" and not confirmed:
        return _hold_for_voice(ctx, "save_enquiry", args)
    name = _text(args, "name")
    if name:
        customer = ctx.repo.get_or_create_customer(ctx.config.client_id, ctx.phone, ctx.now)
        customer.name = name
        ctx.repo.save_customer(customer)
    enquiry = Enquiry(ctx.config.client_id, ctx.phone, ctx.now, name=name, interest=interest,
                budget=budget, notes=_text(args, "notes"), source=ctx.source, number_id=ctx.number_id)
    ctx.repo.create_enquiry(enquiry)
    ctx.saved.append(f"enquiry:{enquiry.id}")
    return ToolResult(_dump({"status": "saved", "message": "The sales team will contact the customer."}))


def save_requirement(ctx: ToolContext, args: dict[str, Any], *, confirmed: bool = False) -> ToolResult:
    if args.get("consent") is not True:
        raise ToolArgError("not saved: first ask the customer if we may WhatsApp them when a "
                           "matching car arrives, and call again with consent=true only if they agree")
    req = Requirement(
        ctx.config.client_id, ctx.phone, ctx.now,
        ctx.now + timedelta(days=ctx.config.business_rules.alerts.requirement_ttl_days),
        budget_max=_money(args, "budget_max"),
        min_year=_int(args, "min_year", 1990, 2100),
        make=_text(args, "make"),
        model=_text(args, "model"),
        fuel=_text(args, "fuel"),
        max_km=_int(args, "max_km", 0, 2_000_000),
        notes=_text(args, "notes"),
        source=ctx.source,
        number_id=ctx.number_id,
    )
    if not any([req.budget_max, req.min_year, req.make, req.model, req.fuel, req.max_km]):
        raise ToolArgError("give at least one of budget_max, model, make, fuel, min_year, max_km")
    if ctx.source == "voice" and not confirmed:
        return _hold_for_voice(ctx, "save_requirement", args)
    existing_reqs = (
        ctx.repo.list_requirements(ctx.config.client_id, "active", ctx.phone, number_id=ctx.number_id)
        if ctx.number_id
        else ctx.repo.list_requirements(ctx.config.client_id, "active", ctx.phone)
    )
    for existing in existing_reqs:
        if (existing.model, existing.make, existing.budget_max) == (req.model, req.make, req.budget_max):
            return ToolResult(_dump({"status": "already_saved"}))
    ctx.repo.set_consent(ctx.config.client_id, ctx.phone, source="voice" if ctx.source == "voice" else "chat",
                         recorded_by="customer", at=ctx.now)
    ctx.repo.create_requirement(req)
    ctx.saved.append(f"requirement:{req.id}")
    return ToolResult(_dump({
        "status": "saved",
        "message": f"We will WhatsApp the customer about matching cars for "
                   f"{ctx.config.business_rules.alerts.requirement_ttl_days} days. They can reply STOP anytime.",
    }))


MAX_PHOTOS_PER_TURN = 3  # cost control: one main photo per car, at most 3 cars per message
MAX_GALLERY_PHOTOS = 30  # safety cap for "send all photos" of one car (user, 2026-12-30)
_VIDEO_NOTE = ("A video → our sales team will send the video and details: give the sales team number. Mention a video "
               "call only if they asked for one.")
_PART_WORDS = {"engine": "engine", "interior": "interior", "exterior": "outside", "tyres": "tyre"}


def _sent_photos(ctx: ToolContext) -> tuple[set[str], set[str]]:
    """(car ids, photo urls) the bot already sent to this customer, from one read of the recent chat."""
    cars: set[str] = set()
    urls: set[str] = set()
    for msg in ctx.repo.list_messages(ctx.config.client_id, ctx.phone, limit=200):
        if msg.direction != "out":
            continue
        if msg.meta.get("photo"):
            cars.add(str(msg.meta["photo"]).upper())
        if msg.meta.get("photo_url"):
            urls.add(str(msg.meta["photo_url"]))
    return cars, urls


def _send_part_photos(ctx: ToolContext, ids: list[Any], part: str) -> ToolResult:
    """'Need engine photo' (user, 2027-01-01): the engine room photos of that car from the dealer's app, after the
    reply; none of that part → say so plainly, the sales team can send them."""
    if part not in _PART_WORDS:
        raise ToolArgError("part must be one of engine, interior, exterior, tyres")
    if len(ids) != 1:
        raise ToolArgError("part photos take exactly one car id; ask which car they mean")
    car = ctx.inventory.get_car(str(ids[0]).strip().upper())
    if car is None:
        raise ToolArgError(f"no car with id {ids[0]}")
    if not car.is_available:
        return ToolResult(_dump({"not_available_now": [car.id], "reply": "that car is no longer available"}))
    ctx.shown_cars.setdefault(car.id, car)
    _, sent_urls = _sent_photos(ctx)
    urls = [u for u in ctx.inventory.get_car_photos(car.id, part=part) if u not in sent_urls][:MAX_GALLERY_PHOTOS]
    word = _PART_WORDS[part]
    if not urls:
        return ToolResult(_dump({"will_send_photos": 0,
                                 "reply": f"there are no separate {word} photos of this car right now; our sales team "
                                          "can send them: give the sales team number (never mention tools or data)"}))
    ctx.gallery = (car.id, urls)
    return ToolResult(_dump({"will_send_photos": len(urls),
                             "note": f"{len(urls)} {word} photo(s) go after your reply: say they're coming in a few "
                                     "words, don't describe them."}))


def _send_all_photos(ctx: ToolContext, ids: list[Any]) -> ToolResult:
    """More photos of ONE car (user, 2026-12-30): every photo of it this chat hasn't had yet, after the reply.
    The inventory is asked for the photo list only here, once per turn per car (it costs a request)."""
    if len(ids) != 1:
        raise ToolArgError("all_photos=true takes exactly one car id; ask which car they mean")
    car_id = str(ids[0]).strip().upper()
    car = ctx.inventory.get_car(car_id)
    if car is None:
        raise ToolArgError(f"no car with id {car_id}")
    if car.status != "available":
        return ToolResult(_dump({"not_available_now": [car_id],
                                 "say": "tell the customer that car is no longer available; do not send its photos"}))
    ctx.shown_cars.setdefault(car.id, car)
    if ctx.gallery is not None and ctx.gallery[0] == car.id:  # asked twice this turn: no second request
        urls = list(ctx.gallery[1])
    else:
        _, sent_urls = _sent_photos(ctx)
        all_urls = list(dict.fromkeys(ctx.inventory.get_car_photos(car.id) or ([car.image_url] if car.image_url else [])))
        urls = [u for u in all_urls if u not in sent_urls][:MAX_GALLERY_PHOTOS]
        if not urls:
            say = ("all photos of this car were already sent above" if len(all_urls) > 1
                   else "this is the only photo of this car we have right now; our sales team can send more"
                   if all_urls else "we don't have photos of this car right now; our sales team can send them")
            return ToolResult(_dump({"will_send_photos": 0,
                                     "reply": f"{say} (say it in your own polite words, never mention tools or "
                                              f"data); {_VIDEO_NOTE}"}))
        ctx.gallery = (car.id, urls)
        if car.id in ctx.photos:  # the gallery already has its main photo
            ctx.photos.remove(car.id)
    return ToolResult(_dump({
        "will_send_photos": len(urls),
        "note": "These photos are sent after your reply: say they are coming in a few words, don't describe "
                f"them or repeat the car's details. {_VIDEO_NOTE}",
    }))


def send_car_photo(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    ids = args.get("car_ids")
    ids = [ids] if isinstance(ids, str) else ids
    if not isinstance(ids, list) or not ids:
        raise ToolArgError("give car_ids, e.g. ['TC-A72F0B']")
    part = str(args.get("part") or "").strip().lower()
    if part:
        return _send_part_photos(ctx, ids, part)
    if args.get("all_photos") is True or str(args.get("all_photos")).lower() == "true":
        return _send_all_photos(ctx, ids)
    queued, missing, already, unavailable = [], [], [], []
    sent_before, sent_urls = _sent_photos(ctx)
    if len(ids) == 1:  # asking again for a car whose photo they already have = they want more: send them all
        car = ctx.inventory.get_car(str(ids[0]).strip().upper())  # (user, 2026-12-30: send photos, never "already sent")
        if car is not None and car.is_available and (car.id in sent_before or car.image_url in sent_urls):
            return _send_all_photos(ctx, [car.id])
    for raw in ids:
        car_id = str(raw).strip().upper()
        car = ctx.inventory.get_car(car_id)
        if car is None or not car.image_url:
            missing.append(car_id)
        elif car.status != "available":  # get_car also returns booked/sold cars: never send their photos
            unavailable.append(car_id)
        elif car_id in sent_before or car.image_url in sent_urls:
            already.append(car_id)  # this chat already has its photo: never send it twice
        elif ctx.gallery and ctx.gallery[0] == car_id:
            queued.append(car_id)  # its whole gallery already goes out this turn
        elif car_id not in ctx.photos and len(ctx.photos) < MAX_PHOTOS_PER_TURN:
            ctx.photos.append(car_id)
            queued.append(car_id)
            ctx.shown_cars.setdefault(car.id, car)  # its photo shows it: the next turn can still name it
    return ToolResult(_dump({
        "will_send_photo_of": queued,
        **({"photo_already_sent_above": already,
            "say": "say these photos were already sent; for more photos of one of them, call again with just "
                   "that car"} if already else {}),
        **({"no_photo_for": missing} if missing else {}),
        **({"not_available_now": unavailable,
            "say": "tell the customer that car is no longer available; do not send its photo"} if unavailable else {}),
        "note": "One photo per car is sent after your reply; just say the photos are coming (never say 'main photo'); "
                "don't describe it or repeat its details. "
                "If they then want more photos of one car, call again with that car and all_photos=true. "
                + _VIDEO_NOTE,
    }))


def handoff_to_human(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    ctx.handoff = HandoffRequest(_text(args, "reason") or "customer request",
                                 _text(args, "summary") or "")
    return ToolResult(_dump({
        "status": "handed_off",
        "instruction": "The team is told. Don't say they will call. Ask in your own words, in one short line, "
                       "whether they'd like the sales team number (e.g. 'Shall I share our sales team number?'); "
                       "if they already asked for it, give it now.",
    }))


def save_customer_name(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """The name the customer gave (asked when the sales team number is shared, user 2026-12-30), shown to staff on
    the dashboard. Never written in a reply to the customer (`without_names`)."""
    name = " ".join((_text(args, "name") or "").split()).strip(" .,!")
    if not (1 <= len(name) <= 60) or not any(ch.isalpha() for ch in name) or any(ch.isdigit() for ch in name):
        raise ToolArgError("give the customer's name as they wrote it, e.g. 'Rasheed'")
    customer = ctx.repo.get_or_create_customer(ctx.config.client_id, ctx.phone, ctx.now)
    customer.name = name
    ctx.repo.save_customer(customer)
    ctx.saved.append("name")
    return ToolResult(_dump({"status": "saved", "say": "thank them in a few words; never write their name"}))


_TOOLS = {
    "search_cars": search_cars,
    "get_car_details": get_car_details,
    "emi_estimate": emi_estimate,
    "save_enquiry": save_enquiry,
    "save_requirement": save_requirement,
    "send_car_photo": send_car_photo,
    "handoff_to_human": handoff_to_human,
    "save_customer_name": save_customer_name,
}


def run_tool(ctx: ToolContext, call: ToolCall) -> ToolResult:
    """Run one tool call. Never raises for bad input or a broken inventory feed."""
    if call.arguments_error:
        return ToolResult(_dump({"error": call.arguments_error}), is_error=True)
    tool = _TOOLS.get(call.name)
    if tool is None:
        return ToolResult(_dump({"error": f"unknown tool {call.name}"}), is_error=True)
    try:
        return tool(ctx, call.arguments)
    except ToolArgError as exc:
        return ToolResult(_dump({"error": str(exc)}), is_error=True)
    except InventoryError:
        return ToolResult(_dump({"error": "stock list is unavailable right now; offer a call "
                                          "from the sales team instead"}), is_error=True)


def commit_pending(ctx: ToolContext, action: PendingAction) -> ToolResult:
    """The customer confirmed a voice read-back: really save it now."""
    tool = {"save_enquiry": save_enquiry, "save_lead": save_enquiry,  # pre-2026-10-20 name
            "save_requirement": save_requirement}[action.tool]
    try:
        return tool(ctx, action.args, confirmed=True)
    except ToolArgError as exc:
        return ToolResult(_dump({"error": str(exc)}), is_error=True)
