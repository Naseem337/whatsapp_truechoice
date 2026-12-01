"""WhatsApp Cloud API & Coexistence webhook payloads → structured events, plus signature check."""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

from app.core.phone import try_normalize_phone
from app.storage.models import MessageStatus

TEXT_LIKE = ("text", "button", "interactive")
VALID_STATUSES: frozenset[str] = frozenset({"sent", "delivered", "read", "failed"})
HISTORY_STATUS_MAP: dict[str, MessageStatus] = {
    "SENT": "sent",
    "DELIVERED": "delivered",
    "READ": "read",
    "PLAYED": "read",
    "FAILED": "failed",
    "ERROR": "failed",
}


@dataclass(frozen=True)
class InboundMessage:
    id: str  # wamid…, used for dedupe and read receipts
    phone: str  # sender, E.164
    type: str  # text | button | interactive | audio | image | document | sticker | location | …
    timestamp: datetime
    text: str = ""  # message text, caption, or the tapped button's title
    media_id: str | None = None  # audio / image / document / video
    profile_name: str | None = None
    context_id: str | None = None  # the message this one replies to (e.g. an alert)
    number_id: str = ""  # which of the dealer's WhatsApp numbers it was sent to
    caption: str = ""
    mime_type: str | None = None
    filename: str | None = None
    voice: bool = False
    sha256: str | None = None

    @property
    def is_text(self) -> bool:
        return self.type in TEXT_LIKE and bool(self.text.strip())


@dataclass(frozen=True)
class OutboundEcho:
    """Coexistence `smb_message_echoes` event: message sent/edited/revoked from the WhatsApp Business App."""

    id: str  # wamid… of the echoed message or mutation event
    phone: str  # customer recipient phone, E.164
    type: str  # text | image | document | audio | video | edit | revoke | …
    timestamp: datetime
    text: str = ""
    media_id: str | None = None
    mime_type: str | None = None
    filename: str | None = None
    caption: str = ""
    voice: bool = False
    original_message_id: str | None = None  # set when type is 'edit' or 'revoke'
    number_id: str = ""


@dataclass(frozen=True)
class StatusEvent:
    """Delivery / read / failed status update for an outbound WhatsApp message."""

    id: str  # wamid…
    status: MessageStatus
    timestamp: datetime
    recipient_phone: str | None = None
    error: str | None = None
    number_id: str = ""


@dataclass(frozen=True)
class HistoryItem:
    """Historical message delivered during WhatsApp Coexistence `history` synchronization."""

    id: str  # wamid…
    phone: str  # customer phone, E.164
    direction: Literal["in", "out"]
    type: str
    timestamp: datetime
    text: str = ""
    media_id: str | None = None
    mime_type: str | None = None
    filename: str | None = None
    caption: str = ""
    voice: bool = False
    status: MessageStatus | None = None
    is_read: bool = True
    number_id: str = ""


@dataclass(frozen=True)
class ContactSyncEvent:
    """Coexistence `smb_app_state_sync` contact book update from the WhatsApp Business App."""

    phone: str
    action: Literal["add", "remove"]
    full_name: str | None = None
    number_id: str = ""


@dataclass
class WebhookEvents:
    messages: list[InboundMessage] = field(default_factory=list)
    echoes: list[OutboundEcho] = field(default_factory=list)
    statuses: list[StatusEvent] = field(default_factory=list)
    history: list[HistoryItem] = field(default_factory=list)
    contacts: list[ContactSyncEvent] = field(default_factory=list)


def verify_signature(app_secret: str, body: bytes, header: str | None) -> bool:
    """Meta signs every POST: X-Hub-Signature-256: sha256=<hex HMAC of the raw body>."""
    if not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.removeprefix("sha256="))


def _ts(raw: Any) -> datetime:
    try:
        return datetime.fromtimestamp(int(raw or 0), tz=timezone.utc)
    except (TypeError, ValueError, OSError):
        return datetime.fromtimestamp(0, tz=timezone.utc)


def _norm_wa_phone(raw: Any) -> str | None:
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    return try_normalize_phone(s if s.startswith("+") else "+" + s)


def _text_of(msg: dict[str, Any]) -> str:
    kind = msg.get("type")
    if kind == "text":
        return (msg.get("text") or {}).get("body", "")
    if kind == "button":  # quick-reply button on a template
        return (msg.get("button") or {}).get("text", "")
    if kind == "interactive":
        inner = msg.get("interactive") or {}
        reply = inner.get("button_reply") or inner.get("list_reply") or {}
        if reply.get("title"):
            return reply["title"]
        body = (inner.get("body") or {}).get("text")
        return body or ""
    if kind == "location":
        loc = msg.get("location") or {}
        parts = [loc.get("name"), loc.get("address")]
        coords = f"{loc.get('latitude')}, {loc.get('longitude')}" if loc.get("latitude") is not None else ""
        return " · ".join(str(p) for p in [*parts, coords] if p) or "[location]"
    if kind == "template":
        tpl = msg.get("template") or {}
        return f"[Template: {tpl.get('name', 'message')}]"
    return ""


def _media_fields(msg: dict[str, Any]) -> tuple[str | None, str | None, str | None, str, bool, str | None]:
    """(media_id, mime_type, filename, caption, voice, sha256) for media messages."""
    kind = msg.get("type", "unknown")
    media = msg.get(kind) if isinstance(msg.get(kind), dict) else {}
    return (
        media.get("id"),
        media.get("mime_type"),
        media.get("filename"),
        media.get("caption") or "",
        bool(media.get("voice")),
        media.get("sha256"),
    )


def _display_body(kind: str, text: str, caption: str, filename: str | None, voice: bool) -> str:
    if text:
        return text
    if caption:
        return caption
    if kind == "document" and filename:
        return filename
    if kind == "audio":
        return "[Voice note]" if voice else "[Audio]"
    if kind == "image":
        return "[Image]"
    if kind == "video":
        return "[Video]"
    if kind == "document":
        return "[Document]"
    return f"[{kind}]"


def _parse_echo_obj(echo: dict[str, Any], number_id: str, fallback_to: str | None = None) -> OutboundEcho | None:
    msg_id = echo.get("id")
    phone = _norm_wa_phone(echo.get("to") or fallback_to)
    if not msg_id or not phone:
        return None
    kind = echo.get("type", "unknown")
    ts = _ts(echo.get("timestamp"))
    if kind == "revoke":
        orig = (echo.get("revoke") or {}).get("original_message_id")
        return OutboundEcho(id=msg_id, phone=phone, type="revoke", timestamp=ts,
                            text="[Message deleted on WhatsApp]", original_message_id=orig, number_id=number_id)
    if kind == "edit":
        edit = echo.get("edit") or {}
        orig = edit.get("original_message_id")
        inner = edit.get("message") or {}
        inner_kind = inner.get("type", "text")
        edited_text = _text_of(inner) or ((inner.get(inner_kind) or {}).get("caption")
                                          if isinstance(inner.get(inner_kind), dict) else "") or ""
        return OutboundEcho(id=msg_id, phone=phone, type="edit", timestamp=ts,
                            text=edited_text, original_message_id=orig, number_id=number_id)
    media_id, mime_type, filename, caption, voice, _ = _media_fields(echo)
    raw_text = _text_of(echo)
    body = _display_body(kind, raw_text, caption, filename, voice)
    return OutboundEcho(
        id=msg_id, phone=phone, type=kind, timestamp=ts, text=body,
        media_id=media_id, mime_type=mime_type, filename=filename,
        caption=caption, voice=voice, number_id=number_id,
    )


def _parse_status_obj(st: dict[str, Any], number_id: str) -> StatusEvent | None:
    msg_id = st.get("id")
    status_raw = str(st.get("status") or "").lower()
    if not msg_id or status_raw not in VALID_STATUSES:
        return None
    error_text: str | None = None
    if status_raw == "failed":
        errs = st.get("errors") or []
        if errs and isinstance(errs[0], dict):
            e0 = errs[0]
            detail = (e0.get("error_data") or {}).get("details") or e0.get("message") or e0.get("title") or "Delivery failed"
            code = e0.get("code")
            error_text = f"{detail} (code {code})" if code else str(detail)
        else:
            error_text = "Message delivery failed"
    return StatusEvent(
        id=msg_id,
        status=status_raw,  # type: ignore[arg-type]
        timestamp=_ts(st.get("timestamp")),
        recipient_phone=_norm_wa_phone(st.get("recipient_id")),
        error=error_text,
        number_id=number_id,
    )


def _parse_history_chunk(chunk: dict[str, Any], number_id: str, biz_phone: str | None) -> list[HistoryItem]:
    items: list[HistoryItem] = []
    for thread in chunk.get("threads") or []:
        thread_phone = _norm_wa_phone(thread.get("id"))
        for msg in thread.get("messages") or []:
            msg_id = msg.get("id")
            if not msg_id:
                continue
            ctx = msg.get("history_context") or {}
            sender_norm = _norm_wa_phone(msg.get("from"))
            to_norm = _norm_wa_phone(msg.get("to"))
            from_me = bool(ctx.get("from_me")) or bool(biz_phone and sender_norm == biz_phone)
            phone = (to_norm or thread_phone) if from_me else (sender_norm or thread_phone)
            if not phone:
                continue
            direction: Literal["in", "out"] = "out" if from_me else "in"
            kind = msg.get("type", "unknown")
            media_id, mime_type, filename, caption, voice, _ = _media_fields(msg)
            raw_text = _text_of(msg)
            body = _display_body(kind, raw_text, caption, filename, voice)
            raw_status = str(ctx.get("status") or "").upper()
            mapped_status = HISTORY_STATUS_MAP.get(raw_status) if direction == "out" else None
            items.append(HistoryItem(
                id=msg_id, phone=phone, direction=direction, type=kind,
                timestamp=_ts(msg.get("timestamp")), text=body,
                media_id=media_id, mime_type=mime_type, filename=filename,
                caption=caption, voice=voice, status=mapped_status,
                is_read=True, number_id=number_id,
            ))
        for echo in thread.get("message_echoes") or []:
            msg_id = echo.get("id")
            phone = _norm_wa_phone(echo.get("to")) or thread_phone
            if not msg_id or not phone:
                continue
            kind = echo.get("type", "unknown")
            media_id, mime_type, filename, caption, voice, _ = _media_fields(echo)
            raw_text = _text_of(echo)
            body = _display_body(kind, raw_text, caption, filename, voice)
            ctx = echo.get("history_context") or {}
            raw_status = str(ctx.get("status") or "").upper()
            items.append(HistoryItem(
                id=msg_id, phone=phone, direction="out", type=kind,
                timestamp=_ts(echo.get("timestamp")), text=body,
                media_id=media_id, mime_type=mime_type, filename=filename,
                caption=caption, voice=voice,
                status=HISTORY_STATUS_MAP.get(raw_status),
                is_read=True, number_id=number_id,
            ))
    return items


def parse_webhook_events(payload: dict[str, Any], phone_number_id: str | Iterable[str]) -> WebhookEvents:
    """Extract all supported Cloud API and Coexistence events for this client's numbers."""
    mine = {phone_number_id} if isinstance(phone_number_id, str) else set(phone_number_id)
    out = WebhookEvents()
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            field_name = change.get("field")
            value = change.get("value") or {}
            metadata = value.get("metadata") or {}
            number_id = metadata.get("phone_number_id")
            if number_id not in mine:
                continue
            biz_phone = _norm_wa_phone(metadata.get("display_phone_number"))

            if field_name == "messages":
                names = {c.get("wa_id"): (c.get("profile") or {}).get("name")
                         for c in value.get("contacts") or []}
                for msg in value.get("messages") or []:
                    phone = _norm_wa_phone(msg.get("from"))
                    if not phone or not msg.get("id"):
                        continue
                    # Defensive Coexistence guard: never treat a message from our own business number as inbound customer chat
                    if biz_phone and phone == biz_phone and msg.get("to"):
                        parsed_echo = _parse_echo_obj(msg, number_id)
                        if parsed_echo:
                            out.echoes.append(parsed_echo)
                        continue
                    kind = msg.get("type", "unknown")
                    media_id, mime_type, filename, caption, voice, sha256 = _media_fields(msg)
                    out.messages.append(InboundMessage(
                        id=msg["id"],
                        phone=phone,
                        type=kind,
                        timestamp=_ts(msg.get("timestamp")),
                        text=_text_of(msg),
                        media_id=media_id,
                        profile_name=names.get(msg.get("from")),
                        context_id=(msg.get("context") or {}).get("id"),
                        number_id=number_id,
                        caption=caption,
                        mime_type=mime_type,
                        filename=filename,
                        voice=voice,
                        sha256=sha256,
                    ))
                for st in value.get("statuses") or []:
                    parsed_st = _parse_status_obj(st, number_id)
                    if parsed_st:
                        out.statuses.append(parsed_st)
                for echo in value.get("message_echoes") or []:
                    parsed_echo = _parse_echo_obj(echo, number_id)
                    if parsed_echo:
                        out.echoes.append(parsed_echo)

            elif field_name in ("smb_message_echoes", "message_echoes"):
                for echo in value.get("message_echoes") or []:
                    parsed_echo = _parse_echo_obj(echo, number_id)
                    if parsed_echo:
                        out.echoes.append(parsed_echo)

            elif field_name == "history":
                for chunk in value.get("history") or []:
                    out.history.extend(_parse_history_chunk(chunk, number_id, biz_phone))

            elif field_name == "smb_app_state_sync":
                for item in value.get("state_sync") or []:
                    if item.get("type") != "contact":
                        continue
                    action = item.get("action")
                    if action not in ("add", "remove"):
                        continue
                    contact = item.get("contact") or {}
                    phone = _norm_wa_phone(contact.get("phone_number"))
                    if not phone:
                        continue
                    full_name = (contact.get("full_name") or contact.get("first_name") or "").strip() or None
                    out.contacts.append(ContactSyncEvent(
                        phone=phone, action=action, full_name=full_name, number_id=number_id,
                    ))
    return out


def parse_webhook(payload: dict[str, Any], phone_number_id: str | Iterable[str]) -> list[InboundMessage]:
    """Customer messages sent to this client's number. Delivery/read statuses, echoes, other
    numbers' events and senders we can't parse are skipped."""
    return parse_webhook_events(payload, phone_number_id).messages
