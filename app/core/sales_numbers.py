"""Sales team numbers the bot may share with a customer (user, 2026-12-30).

Admin sets them on the website (Settings): one default number and, optionally, one per showroom. They are
stored as one client setting (JSON). Until admin saves a number, the demo number below is used.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

SETTING_KEY = "sales_numbers"
DEMO_SALES_NUMBER = "+91 98765 43210"
_ALLOWED = re.compile(r"^\+?[0-9][0-9 \-]{6,18}[0-9]$")


def clean_number(raw: str) -> str:
    """A phone number as typed ('+91 98470 12345', '9847012345'), trimmed; '' stays ''. ValueError if not a phone."""
    value = " ".join((raw or "").split())
    if not value:
        return ""
    digits = re.sub(r"\D", "", value)
    if not _ALLOWED.match(value) or not 8 <= len(digits) <= 15:
        raise ValueError(f"'{raw}' is not a phone number")
    return value


def load(repo: Any, client_id: str) -> dict[str, Any]:
    """{'default': str, 'showrooms': {name: number}}; empty values when nothing is saved."""
    raw = repo.get_setting(client_id, SETTING_KEY) if hasattr(repo, "get_setting") else None
    try:
        data = json.loads(raw) if raw else {}
    except ValueError:
        data = {}
    showrooms = data.get("showrooms") if isinstance(data.get("showrooms"), dict) else {}
    return {"default": str(data.get("default") or ""),
            "showrooms": {str(k): str(v) for k, v in showrooms.items() if str(v).strip()}}


def save(repo: Any, client_id: str, default: str, showrooms: dict[str, str], at: datetime) -> dict[str, Any]:
    data = {"default": clean_number(default),
            "showrooms": {name.strip(): clean_number(num) for name, num in showrooms.items()
                          if name.strip() and (num or "").strip()}}
    repo.set_setting(client_id, SETTING_KEY, json.dumps(data, sort_keys=True), at)
    return data


def prompt_note(repo: Any, client_id: str) -> str:
    """The numbers for the AI's turn context, with when it may share them."""
    data = load(repo, client_id)
    default = data["default"] or DEMO_SALES_NUMBER
    parts = [f"{name} showroom: {num}" for name, num in sorted(data["showrooms"].items())]
    parts.append(f"{'any other showroom' if parts else 'all showrooms'}: {default}")
    return ("Sales team number (" + "; ".join(parts) + "). Share it only when the customer asks for a number, "
            "says yes to getting it, or asks a car detail we don't have (then give it at once, no question first); give the one for the showroom of the car they're discussing. When you share it "
            "and their name on record is unknown, also ask their name in the same message, so the team knows who is "
            "calling; when they tell it, call save_customer_name.")


def number_for(repo: Any, client_id: str, showroom: str = "") -> str:
    """The sales number for a showroom ("Makkaraparamba showroom" or "Makkaraparamba"), else the default/demo one."""
    data = load(repo, client_id)
    want = showroom.lower().removesuffix(" showroom").strip()
    for name, num in data["showrooms"].items():
        if name.lower().removesuffix(" showroom").strip() == want:
            return num
    return data["default"] or DEMO_SALES_NUMBER
