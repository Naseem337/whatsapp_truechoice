"""WhatsApp Coexistence Inbox service: conversations, messages, sending, media, templates, profile, notes & activity."""

from __future__ import annotations

from collections import OrderedDict
import hashlib
import hmac
import logging
import re
import threading
from datetime import datetime, timedelta
from typing import Any

from app.core.clock import Clock, to_ist
from app.core.money import format_lakh
from app.dashboard.auth import ADMIN_USERNAME
from app.dashboard.service import STAGE_LABELS, DashboardError
from app.leads.service import SERVICE_WINDOW, in_service_window
from app.providers.audio import AudioError, find_ffmpeg, ogg_duration_seconds, wav_to_ogg_opus
from app.providers.images import ImageError, to_jpeg
from app.runtime import ClientRuntime
from app.settings import get_settings
from app.storage.models import (
    HUMAN_OUTBOUND_SOURCES,
    Customer,
    LeadActivity,
    Message,
    Rating,
    StaffUser,
    new_id,
)
from app.storage.repository import NotFound
from app.whatsapp.client import MAX_DOCUMENT_BYTES, MAX_MEDIA_BYTES, WhatsAppError

log = logging.getLogger(__name__)

INBOX_FILTERS = ("all", "unread", "read", "ai_active", "ai_paused", "handoff")
MAX_PAGE_ROWS = 200  # most rows one request returns: ?limit=1000000 or -1 (SQLite: no limit) can't pull a whole table
MAX_IMAGE_BYTES = 5 * 1024 * 1024
LANGUAGE_LABELS = {"ml": "Malayalam", "manglish": "Manglish", "en": "English"}
MANUAL_PAUSE_REASONS = frozenset({"", "dashboard", "dashboard_resume", "staff_resume", "auto_resume", "restart"})

IMAGE_MIMES = frozenset({"image/jpeg", "image/jpg", "image/png", "image/webp"})
AUDIO_MIMES = frozenset({
    "audio/ogg", "audio/opus", "audio/mpeg", "audio/mp3", "audio/mp4",
    "audio/aac", "audio/amr", "audio/wav", "audio/x-wav", "audio/webm",
})
_PLACEHOLDER_RE = re.compile(r"\{\{\s*(\d+)\s*\}\}")


from app.dashboard.authz import AuthContext, AuthPolicy, normalize_role


class WindowClosedError(DashboardError):
    """Raised when attempting a free-form send outside Meta's 24-hour customer service window."""


class PermissionDeniedError(DashboardError):
    """Raised when a user lacks role permission for an action."""


def format_phone_display(e164: str) -> str:
    if e164.startswith("+91") and len(e164) == 13:
        return f"+91 {e164[3:8]} {e164[8:]}"
    return e164


def format_bytes(size: int | None) -> str:
    if not size or size <= 0:
        return ""
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.1f} MB"


class InboxService:
    def __init__(self, runtime: ClientRuntime, secret: str) -> None:
        self.runtime = runtime
        self.config = runtime.config
        self.repo = runtime.repo
        self.clock: Clock = runtime.clock
        self.cid = self.config.client_id
        self._secret = secret
        self._staff_names: dict[str, str] | None = None

    def key(self, phone: str) -> str:
        return hmac.new(self._secret.encode(), phone.encode(), hashlib.sha256).hexdigest()[:16]

    _MAX_PHONE_CACHE_SIZE = 20_000

    def _phone_cache(self) -> tuple[threading.Lock, OrderedDict[str, str]]:
        """Return the tenant-scoped, lock-protected chat-key -> phone LRU cache."""
        lock = self.runtime._inbox_key_lock
        with lock:
            caches = self.runtime._inbox_key_caches
            cache = caches.get(self._secret)
            if cache is None:
                cache = OrderedDict()
                caches[self._secret] = cache
            return lock, cache

    def _cache_phones(self, phones: list[str]) -> None:
        if not phones:
            return
        lock, cache = self._phone_cache()
        with lock:
            for phone in phones:
                k = self.key(phone)
                cache[k] = phone
                cache.move_to_end(k)
            while len(cache) > self._MAX_PHONE_CACHE_SIZE:
                cache.popitem(last=False)

    def resolve_phone(self, key: str) -> str | None:
        lock, cache = self._phone_cache()
        with lock:
            phone = cache.get(key)
            if phone is not None:
                cache.move_to_end(key)
                return phone
        phones = self.repo.list_conversation_phones(self.cid)
        self._cache_phones(phones)
        with lock:
            return cache.get(key)

    def _staff_map(self) -> dict[str, str]:
        if self._staff_names is None:
            names = {u.username: u.name for u in self.repo.list_staff(self.cid, active_only=False)}
            names[ADMIN_USERNAME] = "Admin"
            self._staff_names = names
        return self._staff_names

    def staff_display_name(self, username: str | None) -> str:
        if not username:
            return "Staff"
        if username == "whatsapp_app":
            return "WhatsApp Business App"
        if username == "bot" or username == "ai":
            return f"AI Assistant ({self.config.bot_name})"
        return self._staff_map().get(username, username)

    def voice_recording_supported(self) -> bool:
        return bool(self.runtime._ffmpeg or find_ffmpeg())

    def _media_cache_dir(self):
        base = get_settings().sqlite_path.parent / "inbox_media" / self.cid
        base.mkdir(parents=True, exist_ok=True)
        return base

    def _safe_media_filename(self, media_id: str) -> str:
        return re.sub(r"[^A-Za-z0-9_.-]", "_", media_id)[:120]

    def _cache_local_media(self, media_id: str, data: bytes, mime_type: str, filename: str = "") -> None:
        try:
            folder = self._media_cache_dir()
            safe = self._safe_media_filename(media_id)
            (folder / f"{safe}.bin").write_bytes(data)
            (folder / f"{safe}.meta").write_text(f"{mime_type}\n{filename}", encoding="utf-8")
        except OSError:
            pass

    def _read_local_media(self, media_id: str) -> tuple[bytes, str, str] | None:
        try:
            folder = self._media_cache_dir()
            safe = self._safe_media_filename(media_id)
            bin_path = folder / f"{safe}.bin"
            meta_path = folder / f"{safe}.meta"
            if bin_path.is_file() and meta_path.is_file():
                lines = meta_path.read_text(encoding="utf-8").splitlines()
                mime = lines[0] if lines else "application/octet-stream"
                fname = lines[1] if len(lines) > 1 else ""
                return bin_path.read_bytes(), mime, fname
        except OSError:
            pass
        return None

    # ------------------------------------------------------------------ time & state helpers

    def _smart_time(self, dt: datetime | None, now: datetime) -> str:
        if not dt:
            return ""
        ist_dt = to_ist(dt)
        ist_now = to_ist(now)
        if ist_dt.date() == ist_now.date():
            return ist_dt.strftime("%I:%M %p").lstrip("0")
        if ist_dt.date() == (ist_now - timedelta(days=1)).date():
            return "Yesterday"
        if ist_dt.year == ist_now.year:
            return ist_dt.strftime("%d %b").lstrip("0")
        return ist_dt.strftime("%d %b %Y").lstrip("0")

    def _day_label(self, dt: datetime, now: datetime) -> str:
        ist_dt = to_ist(dt)
        ist_now = to_ist(now)
        if ist_dt.date() == ist_now.date():
            return "Today"
        if ist_dt.date() == (ist_now - timedelta(days=1)).date():
            return "Yesterday"
        return ist_dt.strftime("%d %B %Y").lstrip("0")

    def _ai_state(self, customer: Customer | None, now: datetime) -> tuple[str, bool, str | None, datetime | None]:
        """Returns (ai_state, effectively_paused, paused_reason, auto_resume_at)."""
        if customer is None or not customer.bot_paused:
            return "ai_active", False, None, None
        hours = self.config.business_rules.bot.auto_resume_hours
        resume_at = (customer.paused_at + timedelta(hours=hours)) if customer.paused_at else None
        if resume_at and now >= resume_at:
            return "ai_active", False, None, None
        reason = customer.paused_reason or ""
        if reason not in MANUAL_PAUSE_REASONS:
            return "handoff", True, reason, resume_at
        return "ai_paused", True, reason or "Paused manually", resume_at

    def _origin_label(self, msg: Message) -> str:
        origin = msg.origin
        if origin == "customer":
            return "Customer · Voice" if (msg.source == "voice" or msg.meta.get("voice")) else "Customer"
        if origin == "ai_agent":
            return f"AI Assistant · {self.config.bot_name}"
        if origin == "whatsapp_business_app":
            return "WhatsApp Business App"
        if origin == "dashboard_admin":
            return "Dashboard Admin"
        if origin == "dashboard_salesman":
            who = self.staff_display_name(msg.sender) if msg.sender else ""
            return f"{who} · Salesman" if who and who != "Staff" else "Dashboard Salesman"
        if origin == "template":
            tpl = msg.meta.get("template")
            return f"Template · {tpl}" if tpl else "WhatsApp Template"
        if origin == "staff":
            return "Staff Command"
        return "System"

    def _short_origin_prefix(self, msg: Message) -> str:
        origin = msg.origin
        if origin == "ai_agent":
            return "AI: "
        if origin == "whatsapp_business_app":
            return "App: "
        if origin == "dashboard_admin":
            return "Admin: "
        if origin == "dashboard_salesman":
            who = self.staff_display_name(msg.sender).split()[0] if msg.sender else "Staff"
            return f"{who}: "
        if origin == "template":
            return "Template: "
        return ""

    def _number_label(self, number_id: str | None) -> str | None:
        if not number_id:
            return None
        num = self.config.whatsapp.number(number_id)
        if num and (num.label or num.showroom):
            return num.label or num.showroom
        return None

    def _serialize_message(self, msg: Message, now: datetime) -> dict[str, Any]:
        meta = msg.meta or {}
        media_obj: dict[str, Any] | None = None
        media_id = meta.get("media_id")
        if media_id:
            mtype = meta.get("media_type") or ("audio" if msg.source == "voice" else "document")
            fsize = meta.get("file_size")
            media_obj = {
                "type": mtype,
                "media_id": media_id,
                "url": f"/api/v1/{self.cid}/inbox/media/{media_id}",
                "mime_type": meta.get("mime_type"),
                "filename": meta.get("filename"),
                "file_size": fsize,
                "file_size_label": format_bytes(int(fsize)) if fsize else "",
                "caption": meta.get("caption") or "",
                "voice": bool(meta.get("voice") or msg.source == "voice"),
                "duration_s": meta.get("duration_s"),
            }
        elif msg.direction == "out" and msg.source == "voice" and meta.get("voice_note"):
            cached_id = self.repo.get_cached_media(self.cid, f"msg_media:{msg.id}", now)
            media_obj = {
                "type": "audio",
                "media_id": cached_id,
                "url": f"/api/v1/{self.cid}/inbox/media/msg/{msg.id}" if cached_id else None,
                "voice": True,
                "caption": "",
            }
        elif meta.get("photo") or meta.get("photo_url"):
            car_id = str(meta.get("photo") or meta.get("car_id") or "")
            car_url = meta.get("photo_url")  # the exact photo sent ("more photos" send several of one car)
            if not car_url:
                try:
                    car = self.runtime.inventory.get_car(car_id)
                    car_url = car.image_url if car else None
                except Exception:
                    car_url = None
            media_obj = {
                "type": "image",
                "url": car_url,
                "caption": msg.text.removeprefix("[photo]").strip(),
                "car_id": car_id,
            }

        origin = msg.origin
        can_retry = bool(
            msg.direction == "out"
            and msg.status == "failed"
            and origin in ("dashboard_admin", "dashboard_salesman", "template")
        )
        ist_dt = to_ist(msg.ts)
        return {
            "seq": msg.seq,
            "id": msg.id,
            "wa_id": msg.wa_id,
            "direction": msg.direction,
            "text": msg.text,
            "ts": msg.ts.isoformat(),
            "time_ist": ist_dt.strftime("%I:%M %p").lstrip("0"),
            "full_ist": ist_dt.strftime("%d %b %Y, %I:%M %p").lstrip("0"),
            "date_key": ist_dt.strftime("%Y-%m-%d"),
            "date_label": self._day_label(msg.ts, now),
            "origin": origin,
            "origin_label": self._origin_label(msg),
            "sender": msg.sender,
            "status": msg.status,
            "error": msg.error,
            "can_retry": can_retry,
            "edited": bool(meta.get("edited")),
            "revoked": bool(meta.get("revoked")),
            "template_name": meta.get("template"),
            "media": media_obj,
        }

    def _window_info(self, customer: Customer | None, now: datetime) -> dict[str, Any]:
        is_open = in_service_window(customer, now)
        closes_at = (customer.last_inbound_at + SERVICE_WINDOW) if (customer and customer.last_inbound_at) else None
        remaining_minutes = int((closes_at - now).total_seconds() // 60) if (is_open and closes_at) else 0
        if is_open:
            reason = ""
        elif customer and customer.last_inbound_at:
            last_str = to_ist(customer.last_inbound_at).strftime("%d %b, %I:%M %p").lstrip("0")
            reason = (f"More than 24 hours have passed since the customer's last WhatsApp message ({last_str}). "
                      "Meta policy only allows approved WhatsApp templates until the customer replies.")
        else:
            reason = ("This customer has not sent an inbound WhatsApp message yet. "
                      "Meta policy only allows approved WhatsApp templates to initiate or re-open a conversation.")
        return {
            "open": is_open,
            "closes_at": closes_at.isoformat() if (is_open and closes_at) else None,
            "remaining_minutes": max(0, remaining_minutes),
            "reason": reason,
        }

    # ------------------------------------------------------------------ conversation list

    def _fallback_name_for_phone(self, phone: str) -> str | None:
        """Fallback customer name from leads and enquiries for one phone."""
        for lead in self.repo.list_leads(self.cid, phone=phone, limit=5):
            if lead.name:
                return lead.name
        for enq in self.repo.list_enquiries(self.cid, limit=5, phone=phone):
            if enq.name:
                return enq.name
        return None

    def display_name(self, phone: str, cust: Customer | None) -> str:
        """One name rule for the list and the open chat (audit 2027-01-01: they disagreed): the name the customer
        gave us, else the name staff saved on a lead/enquiry, else their latest WhatsApp profile name, else the
        number. ("~" and other names without a letter are not names.)"""
        if cust and cust.name:
            return cust.name
        saved = self._fallback_name_for_phone(phone)
        if saved:
            return saved
        for m in reversed(self.repo.list_messages(self.cid, phone, limit=60)):
            hint = str((m.meta or {}).get("profile_name") or "").strip()
            if m.direction == "in" and any(ch.isalpha() for ch in hint):
                return hint
        return format_phone_display(phone)

    def list_conversations(
        self,
        user: StaffUser,
        *,
        filter_name: str = "all",
        search: str = "",
        limit: int = 80,
        offset: int = 0,
        number_id: str | None = None,
    ) -> dict[str, Any]:
        """Return filtered/searched conversations ordered by recent activity."""
        now = self.clock.now()
        limit, offset = max(1, min(int(limit), MAX_PAGE_ROWS)), max(0, int(offset))
        filter_name = filter_name if filter_name in INBOX_FILTERS else "all"
        empty_counts = {"all": 0, "unread": 0, "read": 0, "ai_active": 0, "ai_paused": 0, "handoff": 0}
        if normalize_role(user.role) not in ("admin", "marketing_manager"):
            return {
                "conversations": [],
                "total": 0,
                "counts": empty_counts,
                "total_unread_messages": 0,
                "filter": filter_name,
                "search": search,
            }
        ctx = self._auth_context(user)
        if ctx.role == "marketing_manager":
            if number_id and number_id not in ctx.assigned_number_ids:
                raise PermissionDeniedError("You are not authorized to access this WhatsApp account.")
            if not ctx.assigned_number_ids:
                return {
                    "conversations": [],
                    "total": 0,
                    "counts": empty_counts,
                    "total_unread_messages": 0,
                    "filter": filter_name,
                    "search": search,
                    "account_unassigned": True,
                }

        cutoff = now - timedelta(hours=self.config.business_rules.bot.auto_resume_hours)
        if hasattr(self.repo, "list_inbox_conversations_v2") and hasattr(self.repo, "has_v2_schema") and self.repo.has_v2_schema():
            v2_rows, total_filtered, counts = self.repo.list_inbox_conversations_v2(
                ctx,
                self.cid,
                filter_name=filter_name,
                search=search,
                number_id=number_id or "",
                limit=limit,
                offset=offset,
                auto_resume_cutoff=cutoff,
                manual_reasons=MANUAL_PAUSE_REASONS,
            )
            self._cache_phones([r["phone"] for r in v2_rows])
            v2_items: list[dict[str, Any]] = []
            total_unread_v2 = 0
            for r in v2_rows:
                phone = r["phone"]
                cust: Customer | None = r["customer"]
                unread = r["unread_count"]
                total_unread_v2 += unread
                last_msg: Message | None = r["last_message"]
                display_name = self.display_name(phone, cust)
                last_at = (
                    (last_msg.ts if last_msg else None)
                    or (cust.last_inbound_at if cust else None)
                    or (cust.last_outbound_at if cust else None)
                    or (cust.created_at if cust else None)
                )
                preview = ""
                msg_origin = None
                msg_status = None
                msg_media_type = None
                if last_msg is not None:
                    msg_origin = last_msg.origin
                    msg_status = last_msg.status
                    msg_media_type = (last_msg.meta or {}).get("media_type") or (
                        "audio" if last_msg.source == "voice" else ("image" if (last_msg.meta or {}).get("photo") else None)
                    )
                    clean_text = " ".join((last_msg.text or "").split())[:95]
                    preview = f"{self._short_origin_prefix(last_msg)}{clean_text}"
                initials_src = display_name if not display_name.startswith("+") else "WA"
                words = [w for w in initials_src.replace(".", " ").split() if w[:1].isalpha()]
                initials = ("".join(w[0] for w in words[:2]) or "WA").upper()
                hue = sum(ord(c) * (i + 1) for i, c in enumerate(display_name)) % 360
                qual = (
                    self.repo.get_conversation_qualification_for_user(ctx, self.cid, r["number_id"], phone)
                    if hasattr(self.repo, "get_conversation_qualification_for_user")
                    else None
                )
                v2_items.append({
                    "key": self.key(phone),
                    "conversation_id": r["conversation_id"],
                    "number_id": r["number_id"],
                    "phone": phone,
                    "phone_display": format_phone_display(phone),
                    "name": display_name,
                    "initials": initials,
                    "hue": hue,
                    "preview": preview,
                    "last_at": last_at.isoformat() if last_at else None,
                    "last_at_label": self._smart_time(last_at, now),
                    "unread_count": unread,
                    "window_open": in_service_window(cust, now),
                    "ai_state": "handoff" if r["handoff"] else ("ai_paused" if r["bot_paused"] else "ai_active"),
                    "bot_paused": r["bot_paused"],
                    "paused_reason": r["paused_reason"],
                    "handoff": r["handoff"],
                    "msg_origin": msg_origin,
                    "msg_status": msg_status,
                    "msg_media_type": msg_media_type,
                    "temperature": qual["temperature"] if qual else None,
                    "qualification_reason": qual["reason"] if qual else None,
                })
            if not number_id:  # all numbers: one row per customer (the chat shows every message anyway)
                merged: dict[str, dict[str, Any]] = {}
                for it in v2_items:
                    first = merged.get(it["phone"])
                    if first is None:
                        merged[it["phone"]] = it
                    else:
                        first["unread_count"] += it["unread_count"]
                removed = len(v2_items) - len(merged)
                v2_items = list(merged.values())
                total_filtered -= removed
                if removed and "all" in counts:
                    counts = {**counts, "all": max(0, counts["all"] - removed)}
            return {
                "conversations": v2_items,
                "total": total_filtered,
                "counts": counts,
                "total_unread_messages": total_unread_v2,
                "filter": filter_name,
                "search": search,
            }

        counts = self.repo.inbox_filter_counts(
            self.cid, auto_resume_cutoff=cutoff, manual_reasons=MANUAL_PAUSE_REASONS,
        )
        matched_rows, total_filtered = self.repo.list_inbox_conversations(
            self.cid,
            filter_name=filter_name,
            search=search,
            limit=limit,
            offset=offset,
            auto_resume_cutoff=cutoff,
            manual_reasons=MANUAL_PAUSE_REASONS,
        )
        if ctx.role == "marketing_manager":
            matched_rows = [
                r for r in matched_rows
                if r.get("customer") and AuthPolicy.can_access_whatsapp_inbox(ctx, self.cid, r["customer"].number_id)
            ]
            # Filter out any restricted historical last_message snippets/previews
            for r in matched_rows:
                lm = r.get("last_message")
                if lm is not None and not self._filter_messages_for_user(user, [lm]):
                    r["last_message"] = None
            total_filtered = len(matched_rows)
            counts = {
                "all": total_filtered,
                "unread": sum(1 for r in matched_rows if r.get("unread_count", 0) > 0),
                "read": sum(1 for r in matched_rows if r.get("unread_count", 0) == 0),
                "ai_active": sum(1 for r in matched_rows if self._ai_state(r.get("customer"), now)[0] == "ai_active"),
                "ai_paused": sum(1 for r in matched_rows if self._ai_state(r.get("customer"), now)[0] == "ai_paused"),
                "handoff": sum(1 for r in matched_rows if self._ai_state(r.get("customer"), now)[0] == "handoff"),
            }
        elif number_id:
            matched_rows = [
                r for r in matched_rows
                if r.get("customer") and r["customer"].number_id == number_id
            ]
            total_filtered = len(matched_rows)
        self._cache_phones([r["phone"] for r in matched_rows])

        items: list[dict[str, Any]] = []
        total_unread_messages = 0
        for r in matched_rows:
            phone = r["phone"]
            cust: Customer | None = r["customer"]
            unread = r["unread_count"]
            total_unread_messages += unread
            ai_state, paused, paused_reason, _ = self._ai_state(cust, now)

            last_msg: Message | None = r["last_message"]
            display_name = (cust.name if cust and cust.name else None) or r.get("fallback_name") \
                or self.display_name(phone, cust)
            last_at = (
                (last_msg.ts if last_msg else None)
                or (cust.last_inbound_at if cust else None)
                or (cust.last_outbound_at if cust else None)
                or r["rating_at"]
                or (cust.created_at if cust else None)
            )
            preview = ""
            msg_origin = None
            msg_status = None
            msg_media_type = None
            if last_msg is not None:
                msg_origin = last_msg.origin
                msg_status = last_msg.status
                msg_media_type = (last_msg.meta or {}).get("media_type") or (
                    "audio" if last_msg.source == "voice" else ("image" if (last_msg.meta or {}).get("photo") else None)
                )
                clean_text = " ".join((last_msg.text or "").split())[:95]
                preview = f"{self._short_origin_prefix(last_msg)}{clean_text}"
            elif r["rating_reason"] and ctx.role != "marketing_manager":
                preview = r["rating_reason"]

            initials_src = display_name if not display_name.startswith("+") else "WA"
            words = [w for w in initials_src.replace(".", " ").split() if w[:1].isalpha()]
            initials = ("".join(w[0] for w in words[:2]) or "WA").upper()
            hue = sum(ord(c) * (i + 1) for i, c in enumerate(display_name)) % 360

            items.append({
                "key": self.key(phone),
                "phone": phone,
                "phone_display": format_phone_display(phone),
                "name": display_name,
                "initials": initials,
                "hue": hue,
                "preview": preview,
                "last_at": last_at.isoformat() if last_at else None,
                "last_at_label": self._smart_time(last_at, now),
                "unread_count": unread,
                "window_open": in_service_window(cust, now),
                "ai_state": ai_state,
                "bot_paused": paused,
                "paused_reason": paused_reason,
                "handoff": ai_state == "handoff",
                "last_origin": msg_origin,
                "last_status": msg_status,
                "last_media_type": msg_media_type,
                "temp": r["rating_temp"],
                "stage": r["rating_stage"],
                "showroom": r["rating_showroom"] or self._number_label(cust.number_id if cust else None),
                "number_label": self._number_label(cust.number_id if cust else None),
            })

        return {
            "conversations": items,
            "total": total_filtered,
            "counts": counts,
            "total_unread_messages": total_unread_messages,
            "filter": filter_name,
            "search": search,
        }

    def total_unread_conversations(self) -> int:
        return self.repo.count_unread_conversations(self.cid)

    # ------------------------------------------------------------------ messages & header

    def _auth_context(self, user: StaffUser) -> AuthContext:
        assigned_nums: list[str] = []
        if hasattr(self.repo, "get_assigned_number_ids"):
            assigned_nums = self.repo.get_assigned_number_ids(
                self.cid,
                username=user.username,
                employee_id=getattr(user, "employee_id", "") or "",
            )
        return AuthPolicy.context_from_user(user, assigned_number_ids=assigned_nums)

    def _filter_messages_for_user(self, user: StaffUser, msgs: list[Message]) -> list[Message]:
        ctx = self._auth_context(user)
        if ctx.role == "admin":
            return msgs
        if ctx.role != "marketing_manager":
            return []
        periods = (
            self.repo.list_whatsapp_assignment_periods(self.cid)
            if hasattr(self.repo, "list_whatsapp_assignment_periods")
            else []
        )
        handovers = (
            self.repo.list_historical_handovers(self.cid, active_only=True)
            if hasattr(self.repo, "list_historical_handovers")
            else []
        )
        out: list[Message] = []
        for m in msgs:
            row = {
                "client_id": m.client_id,
                "phone": m.phone,
                "conversation_id": getattr(m, "conversation_id", ""),
                "number_id": m.number_id or (m.meta or {}).get("number_id", ""),
                "ts": m.ts.isoformat() if hasattr(m.ts, "isoformat") else str(m.ts),
                "number_attribution_status": getattr(m, "number_attribution_status", "resolved"),
                "meta": m.meta,
            }
            if AuthPolicy.can_access_message(ctx, self.cid, row, assignment_periods=periods, handovers=handovers):
                out.append(m)
        return out

    def _can_access_phone(self, user: StaffUser, phone: str) -> bool:
        ctx = self._auth_context(user)
        if not ctx.is_valid:
            return False
        if ctx.role == "admin":
            return True
        if ctx.role != "marketing_manager":
            return False
        cust = self.repo.get_customer(self.cid, phone)
        nid = cust.number_id if cust else None
        return AuthPolicy.can_access_whatsapp_inbox(ctx, self.cid, nid)

    def _require_phone(self, key: str, user: StaffUser | None = None) -> str:
        phone = self.resolve_phone(key)
        if not phone:
            raise DashboardError("Conversation not found.")
        if user is not None and not self._can_access_phone(user, phone):
            raise PermissionDeniedError("You do not have permission to access this conversation.")
        return phone

    def _pause_ai_on_reply(self, phone: str, cust: Customer | None, now: datetime) -> None:
        if cust and cust.number_id and hasattr(self.repo, "set_conversation_paused_v2") and hasattr(self.repo, "has_v2_schema") and self.repo.has_v2_schema():
            conv = self.repo.get_or_create_conversation(self.cid, cust.number_id, phone, now)
            if not conv.get("bot_paused") or conv.get("paused_reason") == "dashboard_reply":
                self.repo.set_conversation_paused_v2(self.cid, cust.number_id, phone, True, at=now, reason="dashboard_reply")
            return
        if cust is None or not cust.bot_paused or cust.paused_reason == "dashboard_reply":
            self.repo.set_bot_paused(self.cid, phone, True, at=now, reason="dashboard_reply")

    def _handoff_and_staff_details(self, phone: str, user: StaffUser | None = None) -> dict[str, str | None]:
        """Extract latest handoff summary, staff notification status, and latest staff sender from authorized records."""
        handoffs = self.repo.list_activity(self.cid, phone, limit=1, kind="handoff")

        handoff_summary: str | None = None
        staff_notify: str | None = None
        if handoffs and (user is None or normalize_role(user.role) == "admin"):
            act = handoffs[0]
            m = re.search(r"\[([^\]]+)\]\s*$", act.text)
            if m:
                staff_notify = m.group(1)
            s = re.search(r"—\s*(.+?)(?:\s*\[[^\]]+\])?\s*$", act.text)
            if s:
                handoff_summary = s.group(1).strip()

        if not handoff_summary:
            if user is not None and normalize_role(user.role) == "marketing_manager":
                auth_msgs = self._filter_messages_for_user(user, self.repo.list_messages(self.cid, phone, limit=50))
                for am in reversed(auth_msgs):
                    hs = (am.meta or {}).get("handoff_summary")
                    if hs:
                        handoff_summary = str(hs)
                        break
            else:
                handoff_summary = self.repo.latest_handoff_summary_message(self.cid, phone)

        latest_staff_sender: str | None = None
        latest_staff_msg = self.repo.latest_staff_outbound_message(self.cid, phone)
        if latest_staff_msg is not None and user is not None and normalize_role(user.role) == "marketing_manager":
            if not self._filter_messages_for_user(user, [latest_staff_msg]):
                latest_staff_msg = None
        if latest_staff_msg is not None:
            if latest_staff_msg.source == "whatsapp_business_app":
                latest_staff_sender = "WhatsApp Business App"
            elif latest_staff_msg.sender and latest_staff_msg.sender != "system":
                latest_staff_sender = self.staff_display_name(latest_staff_msg.sender)

        return {
            "handoff_summary": handoff_summary,
            "staff_notification_status": staff_notify,
            "latest_staff_sender": latest_staff_sender,
        }

    def conversation_header(
        self,
        user: StaffUser,
        phone: str,
        *,
        cust: Customer | None = None,
        rating: Rating | None = None,
        _prefetched: bool = False,
    ) -> dict[str, Any]:
        now = self.clock.now()
        if not _prefetched:
            cust = self.repo.get_customer(self.cid, phone)
            rating = self.repo.get_rating(self.cid, phone)
        display_name = self.display_name(phone, cust)
        words = [w for w in (display_name if not display_name.startswith("+") else "WA").replace(".", " ").split()
                 if w[:1].isalpha()]
        initials = ("".join(w[0] for w in words[:2]) or "WA").upper()
        hue = sum(ord(c) * (i + 1) for i, c in enumerate(display_name)) % 360

        eff_cust = cust
        if cust and cust.number_id and hasattr(self.repo, "has_v2_schema") and self.repo.has_v2_schema():
            conv = self.repo.get_or_create_conversation(self.cid, cust.number_id, phone, now)
            if conv.get("bot_paused"):
                from dataclasses import replace as _dc_replace
                p_at_raw = conv.get("paused_at")
                p_at = datetime.fromisoformat(str(p_at_raw)) if isinstance(p_at_raw, str) and p_at_raw else cust.paused_at
                eff_cust = _dc_replace(cust, bot_paused=True, paused_at=p_at, paused_reason=conv.get("paused_reason"))
        ai_state, paused, paused_reason, resume_at = self._ai_state(eff_cust, now)
        extra = self._handoff_and_staff_details(phone, user=user)
        return {
            "key": self.key(phone),
            "phone": phone,
            "phone_display": format_phone_display(phone),
            "name": display_name,
            "initials": initials,
            "hue": hue,
            "ai_state": ai_state,
            "bot_paused": paused,
            "paused_at": to_ist(cust.paused_at).strftime("%d %b, %I:%M %p").lstrip("0") if (cust and cust.paused_at and paused) else None,
            "paused_reason": paused_reason,
            "auto_resume_at": to_ist(resume_at).strftime("%d %b, %I:%M %p").lstrip("0") if resume_at else None,
            "handoff": ai_state == "handoff",
            "handoff_summary": extra["handoff_summary"],
            "staff_notification_status": extra["staff_notification_status"],
            "latest_staff_sender": extra["latest_staff_sender"],
            "window": self._window_info(cust, now),
            "opted_out": bool(cust and cust.opted_out),
            "temp": rating.temp if rating else None,
            "stage": rating.stage if rating else "new",
            "showroom": (rating.showroom if rating else None) or self._number_label(cust.number_id if cust else None),
            "number_label": self._number_label(cust.number_id if cust else None),
            "lead_url": f"/lead/?key={self.key(phone)}" if rating else None,
        }

    def get_messages(
        self,
        user: StaffUser,
        key: str,
        *,
        limit: int = 50,
        before_seq: int | None = None,
        after_seq: int | None = None,
    ) -> dict[str, Any]:
        phone = self._require_phone(key, user)
        now = self.clock.now()
        msgs, has_more = self.repo.list_messages_page(
            self.cid, phone, limit=max(1, min(int(limit), MAX_PAGE_ROWS)), before_seq=before_seq, after_seq=after_seq,
        )
        msgs = self._filter_messages_for_user(user, msgs)
        serialized = [self._serialize_message(m, now) for m in msgs]
        return {
            "conversation": self.conversation_header(user, phone),
            "messages": serialized,
            "has_more": has_more,
            "oldest_seq": serialized[0]["seq"] if serialized else None,
            "newest_seq": serialized[-1]["seq"] if serialized else None,
        }

    # ------------------------------------------------------------------ sending messages, templates & media

    def _resolve_send_number_id(self, ctx: AuthContext, cust: Customer | None, selected_number_id: str | None = None) -> str:
        if selected_number_id:
            if not AuthPolicy.can_send_whatsapp(ctx, self.cid, selected_number_id):
                raise PermissionDeniedError("You are not authorized to send messages on this WhatsApp number.")
            return selected_number_id
        number_id = cust.number_id if cust else None
        if not number_id:
            # Never guess a default number in multi-number environments; only allow single-number legacy fallback for Admin.
            configured_nids = self.runtime.config.whatsapp.number_ids()
            if ctx.role == "admin" and len(configured_nids) <= 1:
                number_id = self.runtime.config.whatsapp.phone_number_id
        if not AuthPolicy.can_send_whatsapp(ctx, self.cid, number_id):
            raise PermissionDeniedError("You are not authorized to send messages on this WhatsApp number.")
        return str(number_id)

    def send_message(
        self,
        user: StaffUser,
        key: str,
        text: str,
        *,
        client_msg_id: str = "",
        number_id: str | None = None,
    ) -> dict[str, Any]:
        if not (user.has_section("whatsapp") or user.has_section("inbox")) or not user.has_capability("whatsapp_reply"):
            raise PermissionDeniedError("You do not have permission to send WhatsApp replies.")
        phone = self._require_phone(key, user)
        body = (text or "").strip()
        if not body:
            raise DashboardError("Message cannot be empty.")
        if len(body) > 4096:
            raise DashboardError("Message is too long (maximum 4,096 characters).")

        now = self.clock.now()
        if client_msg_id:
            dedupe = f"dash_send:{user.username}:{client_msg_id[:64]}"
            if not self.repo.mark_event_processed(self.cid, dedupe, now):
                raise DashboardError("This message was already submitted.")

        cust = self.repo.get_customer(self.cid, phone)
        if not in_service_window(cust, now):
            raise WindowClosedError(self._window_info(cust, now)["reason"])

        source = "dashboard_admin" if user.is_admin else "dashboard_salesman"
        self.runtime.router.note_human_outbound(phone, now)
        self._pause_ai_on_reply(phone, cust, now)
        ctx = self._auth_context(user)
        eff_nid = self._resolve_send_number_id(ctx, cust, number_id)

        try:
            with self.runtime.whatsapp.use(eff_nid):
                wamid = self.runtime.whatsapp.send_text(phone, body)
        except WhatsAppError as exc:
            if exc.code == 131047:
                raise WindowClosedError(
                    "WhatsApp rejected free-form message because the 24-hour customer service window is closed. "
                    "Please send an approved template instead."
                ) from exc
            failed_msg = Message(
                client_id=self.cid, phone=phone, direction="out", text=body, ts=now,
                source=source,  # type: ignore[arg-type]
                id=new_id(), status="failed", sender=user.username, error=str(exc),
                meta={"retry_kind": "text"},
            )
            self.repo.add_message(failed_msg)
            raise DashboardError(f"Could not send WhatsApp message: {exc}") from exc

        out_meta = {
            "actor_id": user.username,
            "role": user.display_role,
            "department": user.department,
            "section": "whatsapp",
        }
        if eff_nid:
            out_meta["number_id"] = eff_nid
        msg = Message(
            client_id=self.cid, phone=phone, direction="out", text=body, ts=now,
            source=source,  # type: ignore[arg-type]
            id=wamid, wa_id=wamid, status="sent", sender=user.username,
            meta=out_meta, number_id=eff_nid,
        )
        self.repo.add_message(msg)
        self.repo.add_activity(LeadActivity(
            self.cid, phone, "staff_reply", user.username, now,
            f"Sent WhatsApp message from dashboard: {body[:140]}",
        ))
        return self._serialize_message(msg, now)

    def list_approved_templates(self, *, force_refresh: bool = False) -> dict[str, Any]:
        """Return ONLY templates actually approved in the connected Meta WABA."""
        try:
            templates = self.runtime.whatsapp.list_approved_templates(force_refresh=force_refresh)
            return {"templates": templates, "available": True, "reason": ""}
        except Exception as exc:
            return {
                "templates": [],
                "available": False,
                "reason": f"Could not load approved templates from Meta WhatsApp Business Account: {exc}",
            }

    def send_template(
        self,
        user: StaffUser,
        key: str,
        *,
        template_name: str,
        language: str,
        body_params: list[str],
        header_image_id: str | None = None,
        car_id: str | None = None,
        client_msg_id: str = "",
    ) -> dict[str, Any]:
        phone = self._require_phone(key, user)
        template_name = template_name.strip()
        language = (language or "en").strip()
        if not template_name:
            raise DashboardError("Please select an approved WhatsApp template.")

        cleaned_params = [str(p).strip() for p in body_params]
        if any("\n" in p or "\r" in p for p in cleaned_params):
            raise DashboardError("Template parameters cannot contain line breaks.")

        approved_resp = self.list_approved_templates()
        if not approved_resp["available"]:
            raise DashboardError(approved_resp["reason"])
        matched = next(
            (t for t in approved_resp["templates"] if t["name"] == template_name and t["language"] == language),
            None,
        )
        if matched is None:
            raise DashboardError(f"Template '{template_name}' ({language}) is not approved for this WhatsApp Business Account.")
        expected_count = matched.get("param_count", 0)
        if len(cleaned_params) != expected_count or any(not p for p in cleaned_params):
            raise DashboardError(f"Please fill in all {expected_count} template parameter(s).")

        if matched.get("header_type") == "IMAGE" and not header_image_id:
            if car_id:
                photos = self.runtime.photos
                if photos is None:
                    raise DashboardError("Image header conversion requires ffmpeg on the server.")
                car = self.runtime.inventory.get_car(car_id.strip().upper())
                if car is None:
                    raise DashboardError(f"Car '{car_id}' not found in stock.")
                try:
                    header_image_id = photos.media_id(car)
                except (ImageError, WhatsAppError) as exc:
                    raise DashboardError(f"Could not prepare car image header: {exc}") from exc
            else:
                raise DashboardError("This template requires an image header (provide an uploaded image or stock car ID).")

        now = self.clock.now()
        if client_msg_id:
            dedupe = f"dash_tpl:{user.username}:{client_msg_id[:64]}"
            if not self.repo.mark_event_processed(self.cid, dedupe, now):
                raise DashboardError("This template message was already submitted.")

        cust = self.repo.get_customer(self.cid, phone)
        ctx = self._auth_context(user)
        eff_nid = self._resolve_send_number_id(ctx, cust, None)
        self.runtime.router.note_human_outbound(phone, now)
        self._pause_ai_on_reply(phone, cust, now)

        rendered = matched.get("body_text") or f"[Template: {template_name}]"
        for idx, val in enumerate(cleaned_params, 1):
            rendered = re.sub(rf"\{{\{{\s*{idx}\s*\}}\}}", val, rendered)

        meta: dict[str, Any] = {
            "template": template_name,
            "language": language,
            "params": cleaned_params,
        }
        if header_image_id:
            meta["header_image_id"] = header_image_id

        try:
            with self.runtime.whatsapp.use(eff_nid):
                wamid = self.runtime.whatsapp.send_template(
                    phone, template_name, language, cleaned_params, header_image_id=header_image_id,
                )
        except WhatsAppError as exc:
            failed = Message(
                client_id=self.cid, phone=phone, direction="out", text=rendered, ts=now,
                source="template", id=new_id(), status="failed", sender=user.username,
                error=str(exc), meta={**meta, "retry_kind": "template"},
            )
            self.repo.add_message(failed)
            raise DashboardError(f"Could not send template: {exc}") from exc

        if eff_nid:
            meta["number_id"] = eff_nid
        msg = Message(
            client_id=self.cid, phone=phone, direction="out", text=rendered, ts=now,
            source="template", id=wamid, wa_id=wamid, status="sent", sender=user.username,
            meta=meta, number_id=eff_nid,
        )
        self.repo.add_message(msg)
        self.repo.add_activity(LeadActivity(
            self.cid, phone, "staff_reply", user.username, now,
            f"Sent approved WhatsApp template '{template_name}'",
        ))
        return self._serialize_message(msg, now)

    def send_attachment(
        self,
        user: StaffUser,
        key: str,
        *,
        filename: str,
        content_type: str,
        data: bytes,
        caption: str = "",
        is_voice: bool = False,
    ) -> dict[str, Any]:
        phone = self._require_phone(key, user)
        if not data:
            raise DashboardError("Uploaded file is empty.")
        now = self.clock.now()
        cust = self.repo.get_customer(self.cid, phone)
        if not in_service_window(cust, now):
            raise WindowClosedError(self._window_info(cust, now)["reason"])

        mime = (content_type or "application/octet-stream").split(";")[0].strip().lower()
        caption = caption.strip()[:1024]
        filename = (filename or "attachment").strip()[:240]
        ffmpeg = self.runtime._ffmpeg or find_ffmpeg()
        ctx = self._auth_context(user)
        eff_nid = self._resolve_send_number_id(ctx, cust, None)
        source = "dashboard_admin" if user.is_admin else "dashboard_salesman"

        upload_bytes = data
        upload_mime = mime
        media_kind = "document"
        duration_s: float | None = None

        if is_voice:
            if len(data) > MAX_MEDIA_BYTES:
                raise DashboardError("Voice recording is too large (max 16 MB).")
            if data.startswith(b"OggS") and b"OpusHead" in data[:256]:
                upload_bytes = data
                upload_mime = "audio/ogg"
            elif ffmpeg:
                try:
                    upload_bytes = wav_to_ogg_opus(data, ffmpeg)
                    upload_mime = "audio/ogg"
                except AudioError as exc:
                    raise DashboardError(f"Could not encode voice note: {exc}") from exc
            else:
                raise DashboardError("Voice note encoding requires ffmpeg on the server.")
            filename = "voice.ogg"
            media_kind = "audio"
            duration_s = ogg_duration_seconds(upload_bytes)
        elif mime in IMAGE_MIMES:
            if mime == "image/webp":
                if not ffmpeg:
                    raise DashboardError("WebP images require ffmpeg to convert to JPEG; please upload JPEG or PNG.")
                try:
                    upload_bytes = to_jpeg(data, ffmpeg)
                    upload_mime = "image/jpeg"
                    filename = re.sub(r"\.webp$", ".jpg", filename, flags=re.IGNORECASE) or "image.jpg"
                except ImageError as exc:
                    raise DashboardError(f"Could not convert image: {exc}") from exc
            elif mime == "image/jpg":
                upload_mime = "image/jpeg"
            if len(upload_bytes) > MAX_IMAGE_BYTES:
                raise DashboardError("Image is too large for WhatsApp (maximum 5 MB).")
            media_kind = "image"
        elif mime in AUDIO_MIMES:
            if len(data) > MAX_MEDIA_BYTES:
                raise DashboardError("Audio file is too large for WhatsApp (maximum 16 MB).")
            if mime in ("audio/wav", "audio/x-wav", "audio/webm") and ffmpeg:
                try:
                    upload_bytes = wav_to_ogg_opus(data, ffmpeg)
                    upload_mime = "audio/ogg"
                    filename = "audio.ogg"
                except AudioError:
                    pass
            elif mime == "audio/mp3":
                upload_mime = "audio/mpeg"
            media_kind = "audio"
            duration_s = ogg_duration_seconds(upload_bytes)
        else:
            if len(data) > MAX_DOCUMENT_BYTES:
                raise DashboardError("Document is too large (maximum 25 MB).")
            media_kind = "document"

        self.runtime.router.note_human_outbound(phone, now)
        self._pause_ai_on_reply(phone, cust, now)
        try:
            with self.runtime.whatsapp.use(eff_nid):
                media_id = self.runtime.whatsapp.upload_media(upload_bytes, upload_mime, filename)
                if media_kind == "image":
                    wamid = self.runtime.whatsapp.send_image(phone, media_id, caption)
                elif media_kind == "audio":
                    wamid = self.runtime.whatsapp.send_audio(phone, media_id, voice=is_voice)
                else:
                    wamid = self.runtime.whatsapp.send_document(phone, media_id, filename, caption)
        except WhatsAppError as exc:
            if exc.code == 131047:
                raise WindowClosedError(
                    "WhatsApp rejected attachment because the 24-hour customer service window is closed."
                ) from exc
            raise DashboardError(f"Could not send attachment: {exc}") from exc

        self._cache_local_media(media_id, upload_bytes, upload_mime, filename)
        display_text = (
            caption
            or (filename if media_kind == "document" else ("[Voice note]" if is_voice else f"[{media_kind.title()}]"))
        )
        meta: dict[str, Any] = {
            "media_id": media_id,
            "media_type": media_kind,
            "mime_type": upload_mime,
            "filename": filename,
            "file_size": len(upload_bytes),
        }
        if caption:
            meta["caption"] = caption
        if is_voice:
            meta["voice"] = True
        if duration_s is not None:
            meta["duration_s"] = round(duration_s, 1)
        if eff_nid:
            meta["number_id"] = eff_nid

        msg = Message(
            client_id=self.cid, phone=phone, direction="out", text=display_text, ts=now,
            source=source,  # type: ignore[arg-type]
            id=wamid, wa_id=wamid, status="sent", sender=user.username,
            meta=meta, number_id=eff_nid,
        )
        self.repo.add_message(msg)
        self.repo.add_activity(LeadActivity(
            self.cid, phone, "staff_reply", user.username, now,
            f"Sent {('voice note' if is_voice else media_kind)} from dashboard: {display_text[:100]}",
        ))
        return self._serialize_message(msg, now)

    def retry_message(self, user: StaffUser, key: str, message_id: str) -> dict[str, Any]:
        phone = self._require_phone(key, user)
        msg = self.repo.get_message(self.cid, message_id)
        if msg is None or msg.phone != phone:
            raise DashboardError("Message not found.")
        if msg.direction != "out" or msg.status != "failed":
            raise DashboardError("Only failed outgoing messages can be retried.")

        now = self.clock.now()
        cust = self.repo.get_customer(self.cid, phone)
        ctx = self._auth_context(user)
        eff_nid = self._resolve_send_number_id(ctx, cust, (msg.meta or {}).get("number_id") or getattr(msg, "number_id", None))
        meta = msg.meta or {}
        self.runtime.router.note_human_outbound(phone, now)

        try:
            with self.runtime.whatsapp.use(eff_nid):
                if msg.source == "template" or meta.get("retry_kind") == "template":
                    wamid = self.runtime.whatsapp.send_template(
                        phone,
                        meta.get("template", ""),
                        meta.get("language", "en"),
                        list(meta.get("params") or []),
                        header_image_id=meta.get("header_image_id"),
                    )
                else:
                    if not in_service_window(cust, now):
                        raise WindowClosedError(self._window_info(cust, now)["reason"])
                    wamid = self.runtime.whatsapp.send_text(phone, msg.text)
        except WhatsAppError as exc:
            self.repo.update_message_delivery(self.cid, msg.id, status="failed", error=str(exc))
            raise DashboardError(f"Retry failed: {exc}") from exc

        updated = self.repo.update_message_delivery(self.cid, msg.id, status="sent", wa_id=wamid, error=None)
        return self._serialize_message(updated or msg, now)

    def fetch_media(self, media_id: str, *, by_message_id: bool = False, user: StaffUser | None = None) -> tuple[bytes, str, str]:
        """Download media bytes safely scoped to this tenant and authorized inbox/period."""
        now = self.clock.now()
        number_id: str | None = None
        filename = ""
        msg: Message | None = None
        if by_message_id:
            msg = self.repo.get_message(self.cid, media_id)
            if msg is None:
                raise DashboardError("Media not found.")
            cached = self.repo.get_cached_media(self.cid, f"msg_media:{msg.id}", now)
            if not cached:
                raise DashboardError("Voice media has expired.")
            media_id = cached
            cust = self.repo.get_customer(self.cid, msg.phone)
            number_id = (msg.meta or {}).get("number_id") or (cust.number_id if cust else None)
            filename = "voice.ogg"
        else:
            msg = self.repo.find_message_by_media(self.cid, media_id)
            if msg is None:
                raise DashboardError("Media not found for this client.")
            filename = (msg.meta or {}).get("filename") or ""
            number_id = (msg.meta or {}).get("number_id")
            if not number_id:
                cust = self.repo.get_customer(self.cid, msg.phone)
                number_id = cust.number_id if cust else None

        eff_nid = number_id or self.runtime.config.whatsapp.phone_number_id
        if user is not None:
            ctx = self._auth_context(user)
            if ctx.role not in ("admin", "marketing_manager"):
                raise PermissionDeniedError("You are not authorized to access WhatsApp media.")
            if ctx.role == "marketing_manager":
                periods = (
                    self.repo.list_whatsapp_assignment_periods(self.cid)
                    if hasattr(self.repo, "list_whatsapp_assignment_periods")
                    else []
                )
                row = {
                    "client_id": msg.client_id,
                    "number_id": number_id or "",
                    "ts": msg.ts.isoformat() if hasattr(msg.ts, "isoformat") else str(msg.ts),
                    "number_attribution_status": getattr(msg, "number_attribution_status", "resolved"),
                    "meta": msg.meta,
                }
                if not AuthPolicy.can_access_message(ctx, self.cid, row, assignment_periods=periods):
                    raise PermissionDeniedError("You are not authorized to access this WhatsApp attachment.")
            eff_nid = number_id or (self.runtime.config.whatsapp.phone_number_id if ctx.role == "admin" else None)

        local = self._read_local_media(media_id)
        if local is not None:
            data, mime, cached_name = local
            return data, mime, (filename or cached_name)

        try:
            with self.runtime.whatsapp.use(eff_nid):
                data, mime = self.runtime.whatsapp.download_media(media_id, max_bytes=MAX_DOCUMENT_BYTES)
        except WhatsAppError as exc:
            raise DashboardError(f"Media unavailable from WhatsApp: {exc}") from exc

        clean_mime = (mime or "application/octet-stream").split(";")[0].strip()
        self._cache_local_media(media_id, data, clean_mime, filename)
        return data, clean_mime, filename

    # ------------------------------------------------------------------ AI controls & read state

    def set_ai_paused(self, user: StaffUser, key: str, paused: bool) -> dict[str, Any]:
        phone = self._require_phone(key, user)
        now = self.clock.now()
        cust = self.repo.get_or_create_customer(self.cid, phone, now)
        v2_conv = (
            self.repo.get_or_create_conversation(self.cid, cust.number_id, phone, now)
            if (cust.number_id and hasattr(self.repo, "set_conversation_paused_v2") and hasattr(self.repo, "has_v2_schema") and self.repo.has_v2_schema())
            else None
        )
        currently_paused = bool(v2_conv.get("bot_paused")) if v2_conv is not None else cust.bot_paused
        if currently_paused != paused:
            reason = "dashboard" if paused else "dashboard_resume"
            if v2_conv is not None and cust.number_id:
                self.repo.set_conversation_paused_v2(self.cid, cust.number_id, phone, paused, at=now, reason=reason)
            else:
                self.repo.set_bot_paused(self.cid, phone, paused, at=now, reason=reason)
            self.repo.add_activity(LeadActivity(
                self.cid, phone, "ai", user.username, now,
                f"AI {'paused' if paused else 'resumed'} by {user.name}",
            ))
        return self.conversation_header(user, phone)

    def mark_read(self, user: StaffUser, key: str, *, number_id: str = "") -> dict[str, Any]:
        phone = self._require_phone(key, user)
        now = self.clock.now()
        cleared = self.repo.mark_conversation_read(self.cid, phone, now)
        if hasattr(self.repo, "mark_conversation_read_v2") and hasattr(self.repo, "has_v6_schema") and self.repo.has_v6_schema():
            eff_num = (number_id or "").strip()
            if not eff_num:
                ctx = self._auth_context(user)
                if ctx.role == "marketing_manager" and len(ctx.assigned_number_ids) == 1:
                    eff_num = next(iter(ctx.assigned_number_ids))
                else:
                    cust = self.repo.get_customer(self.cid, phone)
                    eff_num = (cust.number_id if cust else "") or ""
            if eff_num:
                self.repo.mark_conversation_read_v2(self.cid, eff_num, phone, now)
        return {"key": key, "cleared": cleared, "unread_count": 0}

    # ------------------------------------------------------------------ right panel: profile, notes, activity

    def get_profile(self, user: StaffUser, key: str) -> dict[str, Any]:
        phone = self._require_phone(key, user)
        now = self.clock.now()
        cust = self.repo.get_customer(self.cid, phone)
        rating = self.repo.get_rating(self.cid, phone)
        header = self.conversation_header(user, phone, cust=cust, rating=rating, _prefetched=True)
        enquiries = self.repo.list_enquiries(self.cid, limit=100, phone=phone)
        leads = self.repo.list_leads(self.cid, phone=phone, limit=20)
        reqs = self.repo.list_requirements(self.cid, phone=phone)
        activities = self.repo.list_activity(self.cid, phone, limit=100)

        first_date = (cust.created_at if cust else None) or (rating.created_at if rating else None)
        last_candidates = [
            t for t in (
                cust.last_inbound_at if cust else None,
                cust.last_outbound_at if cust else None,
                rating.updated_at if rating else None,
            ) if t is not None
        ]
        last_interaction = max(last_candidates, default=first_date)

        # Gather real preferred models, budget, and structured requirements (never fake data)
        models: list[str] = []
        budgets: list[str] = []
        req_lines: list[str] = []
        for l in leads:
            if not l.requirement.is_empty():
                req_lines.append(f"{l.requirement.summary()} ({l.status.replace('_', ' ')})")
            for m in l.requirement.models or l.requirement.makes:
                if m.title() not in models:
                    models.append(m.title())
            if l.requirement.budget_max:
                b = format_lakh(l.requirement.budget_max)
                if b not in budgets:
                    budgets.append(b)
        for q in reqs:
            parts = [p for p in (q.make, q.model, q.fuel) if p]
            line = " · ".join(parts)
            if q.budget_max:
                b = format_lakh(q.budget_max)
                if b not in budgets:
                    budgets.append(b)
                line = f"{line} · ≤ {b}" if line else f"≤ {b}"
            if q.model and q.model.title() not in models:
                models.append(q.model.title())
            if line:
                req_lines.append(f"{line} ({q.status})")
        for e in enquiries:
            if e.interest:
                req_lines.append(f"Enquiry: {e.interest}" + (f" · {format_lakh(e.budget)}" if e.budget else ""))
            if e.budget:
                b = format_lakh(e.budget)
                if b not in budgets:
                    budgets.append(b)

        # AI conversation summary (only when real summary/enquiry/requirement facts exist)
        summary_parts: list[str] = []
        if header["handoff_summary"]:
            summary_parts.append(str(header["handoff_summary"]))
        elif enquiries and enquiries[0].interest:
            summary_parts.append(enquiries[0].interest + (f" ({enquiries[0].notes})" if enquiries[0].notes else ""))
        elif req_lines:
            summary_parts.append(req_lines[0])
        if rating and rating.reason and rating.reason != "Enquiry" and rating.reason not in " ".join(summary_parts):
            summary_parts.append(rating.reason)
        ai_summary = " — ".join(summary_parts) if summary_parts else None

        caller = next((a for a in activities if a.kind == "call"), None)

        # Internal staff notes (strictly separated from customer messages and bot system logs)
        notes_list: list[dict[str, Any]] = []
        for a in activities:
            if a.kind == "note" and a.by != "bot":
                can_edit = user.role == "admin" or a.by == user.username
                can_delete = user.role == "admin"
                notes_list.append({
                    "id": a.id,
                    "text": a.text,
                    "author": self.staff_display_name(a.by),
                    "author_username": a.by,
                    "created_at": to_ist(a.created_at).strftime("%d %b %Y, %I:%M %p").lstrip("0"),
                    "updated_at": to_ist(a.updated_at).strftime("%d %b, %I:%M %p").lstrip("0") if a.updated_at else None,
                    "can_edit": can_edit,
                    "can_delete": can_delete,
                })

        return {
            "header": header,
            "profile": {
                "name": cust.name if (cust and cust.name) else header["name"],
                "phone": phone,
                "phone_display": format_phone_display(phone),
                "language": LANGUAGE_LABELS.get(cust.language, cust.language) if cust else None,
                "first_conversation_at": to_ist(first_date).strftime("%d %b %Y, %I:%M %p").lstrip("0") if first_date else None,
                "last_interaction_at": to_ist(last_interaction).strftime("%d %b %Y, %I:%M %p").lstrip("0") if last_interaction else None,
                "consent": bool(cust and cust.consent),
                "consent_detail": (
                    f"Granted ({cust.consent_source or 'recorded'}) on {to_ist(cust.consent_at).strftime('%d %b %Y').lstrip('0')}"
                    if (cust and cust.consent and cust.consent_at)
                    else ("Granted" if (cust and cust.consent) else "Not recorded")
                ),
                "opted_out": bool(cust and cust.opted_out),
                "opted_out_detail": (
                    f"Opted out on {to_ist(cust.opted_out_at).strftime('%d %b %Y').lstrip('0')}"
                    if (cust and cust.opted_out and cust.opted_out_at)
                    else "Active (not opted out)"
                ),
                "ai_state": header["ai_state"],
                "ai_summary": ai_summary,
                "lead_rating": rating.temp.title() if rating else None,
                "lead_rating_raw": rating.temp if rating else None,
                "lead_reason": rating.reason if rating else None,
                "lead_stage": STAGE_LABELS.get(rating.stage, rating.stage) if rating else None,
                "preferred_models": ", ".join(models) if models else None,
                "budget": ", ".join(budgets) if budgets else None,
                "requirements": req_lines,
                "showroom": header["showroom"],
                "follow_up_at": to_ist(rating.follow_up_at).strftime("%d %b %Y").lstrip("0") if (rating and rating.follow_up_at) else None,
                "last_call": (
                    f"{self.staff_display_name(caller.by)} · {to_ist(rating.last_call_at).strftime('%d %b, %I:%M %p').lstrip('0')}"
                    if (rating and rating.last_call_at and caller)
                    else None
                ),
            },
            "notes": notes_list,
        }

    def add_note(self, user: StaffUser, key: str, text: str) -> dict[str, Any]:
        phone = self._require_phone(key, user)
        clean = (text or "").strip()[:1000]
        if not clean:
            raise DashboardError("Note cannot be empty.")
        now = self.clock.now()
        act = LeadActivity(self.cid, phone, "note", user.username, now, clean)
        self.repo.add_activity(act)
        return {
            "id": act.id,
            "text": act.text,
            "author": user.name,
            "author_username": user.username,
            "created_at": to_ist(now).strftime("%d %b %Y, %I:%M %p").lstrip("0"),
            "updated_at": None,
            "can_edit": True,
            "can_delete": user.role == "admin",
        }

    def edit_note(self, user: StaffUser, key: str, note_id: str, text: str) -> dict[str, Any]:
        phone = self._require_phone(key, user)
        existing = self.repo.get_activity(self.cid, note_id)
        if existing is None or existing.phone != phone or existing.kind != "note" or existing.by == "bot":
            raise DashboardError("Note not found.")
        if user.role != "admin" and existing.by != user.username:
            raise PermissionDeniedError("You can only edit notes that you created.")
        clean = (text or "").strip()[:1000]
        if not clean:
            raise DashboardError("Note cannot be empty.")
        now = self.clock.now()
        try:
            updated = self.repo.update_activity(self.cid, note_id, clean, now)
        except NotFound as exc:
            raise DashboardError("Note not found.") from exc
        return {
            "id": updated.id,
            "text": updated.text,
            "author": self.staff_display_name(updated.by),
            "author_username": updated.by,
            "created_at": to_ist(updated.created_at).strftime("%d %b %Y, %I:%M %p").lstrip("0"),
            "updated_at": to_ist(now).strftime("%d %b, %I:%M %p").lstrip("0"),
            "can_edit": True,
            "can_delete": user.role == "admin",
        }

    def delete_note(self, user: StaffUser, key: str, note_id: str) -> bool:
        if user.role != "admin":
            raise PermissionDeniedError("Only an admin can delete customer notes.")
        phone = self._require_phone(key, user)
        existing = self.repo.get_activity(self.cid, note_id)
        if existing is None or existing.phone != phone or existing.kind != "note" or existing.by == "bot":
            raise DashboardError("Note not found.")
        return self.repo.delete_activity(self.cid, note_id)

    def get_activity_feed(self, user: StaffUser, key: str, *, limit: int = 80) -> dict[str, Any]:
        """Unified activity timeline without mixing raw customer messages and internal staff notes."""
        limit = max(1, min(int(limit), MAX_PAGE_ROWS))
        phone = self._require_phone(key, user)
        events: list[tuple[datetime, dict[str, Any]]] = []

        # 1. Lead, AI pause/resume, handoff, call & staff events (excluding internal staff notes)
        for act in self.repo.list_activity(self.cid, phone, limit=100):
            if act.kind == "note" and act.by != "bot":
                continue
            category = act.kind
            events.append((act.created_at, {
                "id": f"act:{act.id}",
                "kind": category,
                "actor": self.staff_display_name(act.by),
                "summary": act.text,
                "ts": act.created_at.isoformat(),
                "ts_label": to_ist(act.created_at).strftime("%d %b, %I:%M %p").lstrip("0"),
            }))

        # 2. Alert history from `alerts` log
        for al in self.repo.list_alerts(self.cid, phone=phone, limit=50):
            events.append((al.created_at, {
                "id": f"alert:{al.car_id}:{al.created_at.isoformat()}",
                "kind": "alert",
                "actor": "Alert Engine",
                "summary": f"Stock alert ({al.kind}) for car {al.car_id} — {al.status}",
                "ts": al.created_at.isoformat(),
                "ts_label": to_ist(al.created_at).strftime("%d %b, %I:%M %p").lstrip("0"),
            }))

        # 3. Structured incoming/outgoing/AI/staff message interaction events (metadata & milestones, not note bodies)
        for m in self.repo.list_messages(self.cid, phone, limit=60):
            origin = m.origin
            meta = m.meta or {}
            if origin == "customer":
                mtype = meta.get("media_type") or ("voice note" if m.source == "voice" else "text message")
                events.append((m.ts, {
                    "id": f"msg:{m.id}",
                    "kind": "incoming",
                    "actor": "Customer",
                    "summary": f"Received {mtype} on WhatsApp",
                    "ts": m.ts.isoformat(),
                    "ts_label": to_ist(m.ts).strftime("%d %b, %I:%M %p").lstrip("0"),
                }))
            elif origin == "ai_agent":
                tools = meta.get("tools") or []
                tool_str = f" (tools: {', '.join(tools)})" if tools else ""
                status_str = f" · {m.status}" if m.status else ""
                events.append((m.ts, {
                    "id": f"msg:{m.id}",
                    "kind": "ai_interaction",
                    "actor": f"AI ({self.config.bot_name})",
                    "summary": f"Sent automated reply{tool_str}{status_str}",
                    "ts": m.ts.isoformat(),
                    "ts_label": to_ist(m.ts).strftime("%d %b, %I:%M %p").lstrip("0"),
                }))
            elif origin in HUMAN_OUTBOUND_SOURCES:
                channel = "WhatsApp Business App" if origin == "whatsapp_business_app" else "Dashboard"
                status_str = f" · {m.status}" if m.status else ""
                events.append((m.ts, {
                    "id": f"msg:{m.id}",
                    "kind": "outgoing_staff",
                    "actor": self.staff_display_name(m.sender),
                    "summary": f"Sent manual reply via {channel}{status_str}",
                    "ts": m.ts.isoformat(),
                    "ts_label": to_ist(m.ts).strftime("%d %b, %I:%M %p").lstrip("0"),
                }))
            elif origin == "template":
                tpl = meta.get("template") or "template"
                events.append((m.ts, {
                    "id": f"msg:{m.id}",
                    "kind": "outgoing_template",
                    "actor": self.staff_display_name(m.sender),
                    "summary": f"Sent WhatsApp template '{tpl}'" + (f" · {m.status}" if m.status else ""),
                    "ts": m.ts.isoformat(),
                    "ts_label": to_ist(m.ts).strftime("%d %b, %I:%M %p").lstrip("0"),
                }))

        events.sort(key=lambda pair: pair[0], reverse=True)
        # Deduplicate overlapping staff_reply activity entries vs message entries if needed
        items = [ev for _, ev in events[:limit]]
        return {"activity": items}
