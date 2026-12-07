"""Hot / warm / cold lead rating (user, 2026-10-31). Pure code, zero AI tokens.

  hot  = needs a car now, or wants a salesman (handoff, visit, test drive, call back)
  warm = interested but not now (said later, wants alerts, asked about a specific car or EMI, yard visitor)
  cold = a plain enquiry

The AI's own tool choices are the "AI" signal (it decides when to call save_enquiry or
handoff_to_human); the rules here only read what it did and what the customer wrote. An automatic
rating only goes up. A salesman's choice (source="salesman") is never changed by the bot.
"""

from __future__ import annotations

import re
from datetime import datetime

from app.storage.models import CLOSED_STAGES, TEMPERATURES, LeadActivity, Rating, StaffUser, Temperature

SYSTEM_REASONS = frozenset({"llm_unavailable", "guardrail"})  # same as app.handoff: the bot's fault, not a salesman need

# "ippo venda", "next month", "pinne": interested, but not now. Checked BEFORE the hot words.
_LATER = re.compile(
    r"\b(later|next\s+(month|year|week)|after\s+(onam|vishu|eid|christmas|diwali|\d+\s+(days|months|weeks))|"
    r"just\s+(looking|checking|browsing)|thinking|not\s+now|pinne|pinneed|pinnae|ippo\s*venda|ippol\s*venda|"
    r"ippo\s+illa|ippol\s+illa|aduthu|adutha\s+(maasam|masam|aazhcha)|oru\s+maasam\s+kazhinj\w*|"
    r"salary\s+kittiyit\w*)\b|ഇപ്പോൾ\s*വേണ്ട|ഇപ്പോ\s*വേണ്ട|പിന്നെ|പിന്നീട്|അടുത്ത\s*മാസം|മാസം\s*കഴിഞ്ഞ്",
    re.IGNORECASE,
)
# Needs it now: urgent words and "today/tomorrow/this week" plans to buy or visit.
_NOW = re.compile(
    r"\b(urgent|urgently|immediately|asap|right\s+now|today|tonight|tomorrow|tmrw|this\s+(week|weekend)|"
    r"innu|inn[ue]|nale|naale|udane|udan|ippo\s+venam|ippol\s+venam|ippo\s+thanne|innu\s+thanne|"
    r"ee\s+aazhcha|ee\s+weekend|innu\s+varam|nale\s+varam|cash\s+ready|ready\s+to\s+buy|buy\s+now)\b|"
    r"ഇന്ന്|നാളെ|ഉടൻ|ഇപ്പോൾ\s*വേണം|ഇപ്പോ\s*വേണം|ഇപ്പോൾ\s*തന്നെ|ഈ\s*ആഴ്ച|അത്യാവശ്യം",
    re.IGNORECASE,
)

_VISIT_TOOLS = {"save_enquiry"}  # visit, test drive, call back or booking
_ENGAGED_TOOLS = {"get_car_details", "emi_estimate", "send_car_photo", "save_requirement"}


def rank(temp: str) -> int:
    return TEMPERATURES.index(temp) if temp in TEMPERATURES else 0


def classify_turn(text: str, tools_used: list[str], handoff_reason: str | None) -> tuple[Temperature, str]:
    """The temperature one customer turn shows on its own, with a short reason for the salesman."""
    if handoff_reason and handoff_reason not in SYSTEM_REASONS:
        return "hot", "Wants to talk to a salesman"
    if _VISIT_TOOLS & set(tools_used):
        return "hot", "Asked for a visit, test drive or call back"
    if _LATER.search(text):
        return "warm", "Interested, but not now"
    if _NOW.search(text):
        return "hot", "Needs a car now"
    if "save_requirement" in tools_used:
        return "warm", "Wants an alert when a matching car arrives"
    if _ENGAGED_TOOLS & set(tools_used):
        return "warm", "Asked about a specific car or EMI"
    return "cold", "Enquiry"


def update_rating(repo, client_id: str, phone: str, now: datetime, text: str, tools_used: list[str],
                  handoff_reason: str | None = None, showroom: str | None = None) -> Rating:
    """Rate this turn and save it if it is higher than what we had. Never touches a salesman's choice,
    but keeps learning the showroom while none is set. Leads are shared: every salesman sees them all."""
    current = repo.get_rating(client_id, phone)
    temp, reason = classify_turn(text, tools_used, handoff_reason)
    if current is None:
        rating = Rating(client_id, phone, now, temp, reason, "auto", showroom, now)
        repo.save_rating(rating)
        return rating
    changed = False
    if current.source == "auto" and rank(temp) > rank(current.temp):
        current.temp, current.reason, changed = temp, reason, True
    if showroom and showroom != current.showroom:
        current.showroom, changed = showroom, True
    if changed:
        current.updated_at = now
        repo.save_rating(current)
    return current


def rate_yard_visitor(repo, client_id: str, phone: str, now: datetime) -> Rating:
    """A yard visitor who didn't find their car and wants an alert: interested, but not now = warm."""
    return update_rating(repo, client_id, phone, now, "", ["save_requirement"], None)


def auto_assign_rating(repo, client_id: str, rating: Rating, now: datetime, *, by: str = "system") -> StaffUser | None:
    """Auto-assign a lead to an active sales executive matching the branch (least open leads first)."""
    active_staff = repo.list_staff(client_id, active_only=True)
    sales_staff = [
        u for u in active_staff
        if u.role in ("salesman", "sales_executive", "branch_manager") or u.department == "sales"
    ]
    pool = sales_staff or [u for u in active_staff if u.has_section("leads")]
    if not pool:
        return None
    if rating.showroom:
        branch_pool = [
            u for u in pool
            if u.showroom == rating.showroom or rating.showroom in u.assigned_branches
        ]
        if branch_pool:
            pool = branch_pool
    counts: dict[str, int] = {u.username: 0 for u in pool}
    for r in repo.list_ratings(client_id):
        if r.stage not in CLOSED_STAGES and r.assigned_to in counts:
            counts[r.assigned_to] += 1
    chosen = min(pool, key=lambda u: (counts[u.username], u.username))
    rating.assigned_to = chosen.username
    rating.updated_at = now
    repo.save_rating(rating)
    room_note = f" ({chosen.showroom})" if chosen.showroom else ""
    repo.add_activity(LeadActivity(
        client_id, rating.phone, "assign", by, now, f"Auto-assigned to {chosen.name}{room_note}",
    ))
    return chosen
