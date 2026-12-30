"""Meta webhook endpoints: GET /webhook/{client_id} (verification), POST (messages & coexistence events).

The POST answers 200 straight away and handles events in background tasks, because
Meta retries deliveries that aren't acknowledged quickly (retries are deduped anyway).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import socket
from datetime import datetime
from typing import Any

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import PlainTextResponse

from app.core.phone import mask_phone
from app.runtime import ClientRuntime, Runtime
from app.settings import SecretNotFound
from app.storage.models import LeadActivity, Message, Rating
from app.whatsapp.parse import (
    ContactSyncEvent,
    HistoryItem,
    InboundMessage,
    OutboundEcho,
    StatusEvent,
    parse_webhook_events,
    verify_signature,
)

log = logging.getLogger(__name__)
router = APIRouter()


def _client(request: Request, client_id: str) -> ClientRuntime:
    runtime: Runtime = request.app.state.runtime
    client = runtime.get(client_id)
    if client is None:
        raise HTTPException(404, "unknown client")
    return client


def _secret(client: ClientRuntime, name: str) -> str:
    try:
        return client.secret(name)
    except SecretNotFound as exc:
        log.error("Webhook for %s can't run: %s", client.config.client_id, exc)
        raise HTTPException(500, "server not configured") from exc


@router.get("/webhook/{client_id}", response_class=PlainTextResponse)
def verify(client_id: str, request: Request) -> str:
    client = _client(request, client_id)
    params = request.query_params
    expected = _secret(client, client.config.whatsapp.verify_token_secret)
    if params.get("hub.mode") == "subscribe" and params.get("hub.verify_token") == expected:
        log.info("Webhook verified for %s", client_id)
        return params.get("hub.challenge", "")
    raise HTTPException(403, "verification failed")


@router.post("/webhook/{client_id}")
async def receive(client_id: str, request: Request, background: BackgroundTasks) -> dict[str, int]:
    client = _client(request, client_id)
    body = await request.body()
    app_secret = _secret(client, client.config.whatsapp.app_secret_secret)
    if not verify_signature(app_secret, body, request.headers.get("x-hub-signature-256")):
        log.warning("Rejected webhook POST for %s: bad signature", client_id)
        raise HTTPException(403, "bad signature")
    try:
        payload = json.loads(body)
    except ValueError as exc:
        raise HTTPException(400, "invalid JSON") from exc

    events = parse_webhook_events(payload, client.config.whatsapp.number_ids())
    if not (events.messages or events.echoes or events.statuses or events.history or events.contacts):
        log.info("Webhook POST for %s had nothing for us: %s", client_id, _payload_shape(payload))

    # Record human mobile-app activity immediately so any concurrent AI turn sees it at once
    for echo in events.echoes:
        if echo.type not in ("edit", "revoke"):
            client.router.note_human_outbound(echo.phone, echo.timestamp, number_id=echo.number_id)

    repo = client.repo
    cid = client.config.client_id
    now = client.clock.now()
    durable_ids: list[str] = []
    has_durable = hasattr(repo, "enqueue_inbound_webhook_event") and (
        type(repo).__name__ == "PostgresRepository"
        or (hasattr(repo, "has_durable_webhook_table") and repo.has_durable_webhook_table())
    )
    if has_durable:
        raw_body = body.decode("utf-8", errors="replace")
        try:
            for echo in events.echoes:
                eid = f"echo:{echo.id}:{echo.type}"
                if repo.enqueue_inbound_webhook_event(
                    cid,
                    event_id=eid,
                    event_kind="echo",
                    number_id=echo.number_id or "",
                    phone=echo.phone,
                    payload_json=raw_body,
                    now=now,
                ):
                    durable_ids.append(eid)
            for msg in events.messages:
                eid = f"msg:{msg.id}"
                if repo.enqueue_inbound_webhook_event(
                    cid,
                    event_id=eid,
                    event_kind="message",
                    number_id=msg.number_id or "",
                    phone=msg.phone,
                    payload_json=raw_body,
                    now=now,
                ):
                    durable_ids.append(eid)
            for st in events.statuses:
                eid = f"status:{st.id}:{st.status}"
                if repo.enqueue_inbound_webhook_event(
                    cid,
                    event_id=eid,
                    event_kind="status",
                    phone="",
                    payload_json=raw_body,
                    now=now,
                ):
                    durable_ids.append(eid)
            if events.history:
                h_hash = hashlib.sha256(
                    "|".join(sorted(h.id for h in events.history)).encode()
                ).hexdigest()[:16]
                eid = f"history:{h_hash}"
                if repo.enqueue_inbound_webhook_event(
                    cid,
                    event_id=eid,
                    event_kind="history",
                    payload_json=raw_body,
                    now=now,
                ):
                    durable_ids.append(eid)
            if events.contacts:
                c_hash = hashlib.sha256(
                    "|".join(sorted(c.phone for c in events.contacts)).encode()
                ).hexdigest()[:16]
                eid = f"contacts:{c_hash}"
                if repo.enqueue_inbound_webhook_event(
                    cid,
                    event_id=eid,
                    event_kind="contacts",
                    payload_json=raw_body,
                    now=now,
                ):
                    durable_ids.append(eid)
        except Exception as exc:
            log.exception("Failed to persist durable inbound webhook events for %s", cid)
            raise HTTPException(503, "durable event persistence unavailable") from exc

        if durable_ids:
            background.add_task(_drain_durable_events, client, durable_ids)
        return {"received": len(events.messages)}

    for echo in events.echoes:
        background.add_task(_handle_echo, client, echo)
    for msg in events.messages:
        background.add_task(_handle, client, msg)
    for st in events.statuses:
        background.add_task(_handle_status, client, st)
    if events.history:
        background.add_task(_handle_history, client, events.history)
    if events.contacts:
        background.add_task(_handle_contacts, client, events.contacts)
    return {"received": len(events.messages)}


def _payload_shape(payload: Any) -> list[dict[str, Any]]:
    """What an ignored webhook contained, without content or phone numbers: field, the last 4 digits of
    the number id, the keys under value, and per message its type and whether `from` / `from_user_id` are set."""
    shape: list[dict[str, Any]] = []
    entries = payload.get("entry") if isinstance(payload, dict) else None
    for entry in entries or []:
        for change in (entry or {}).get("changes") or []:
            value = change.get("value") or {}
            number_id = str((value.get("metadata") or {}).get("phone_number_id") or "")
            shape.append({
                "field": change.get("field"),
                "number_id_end": number_id[-4:],
                "keys": sorted(value.keys()),
                "messages": [
                    {"type": m.get("type"), "has_from": bool(m.get("from")),
                     "has_from_user_id": bool(m.get("from_user_id"))}
                    for m in value.get("messages") or []
                ],
            })
    return shape


def _lease_owner() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def _process_single_durable_event(client: ClientRuntime, row: dict[str, Any]) -> None:
    cid = client.config.client_id
    eid = str(row["event_id"])
    kind = str(row["event_kind"])
    payload = json.loads(row["payload_json"])
    events = parse_webhook_events(payload, client.config.whatsapp.number_ids())
    if kind == "message":
        target_id = eid.split(":", 1)[1]
        for msg in events.messages:
            if msg.id == target_id:
                with client.whatsapp.use(msg.number_id):
                    _tag_showroom(client, msg.phone, msg.number_id, msg.timestamp)
                    client.router.handle(msg)
    elif kind == "echo":
        _, target_id, target_type = eid.split(":", 2)
        for echo in events.echoes:
            if echo.id == target_id and echo.type == target_type:
                _handle_echo(client, echo, raise_on_error=True)
    elif kind == "status":
        _, target_id, target_status = eid.split(":", 2)
        for st in events.statuses:
            if st.id == target_id and st.status == target_status:
                _handle_status(client, st, raise_on_error=True)
    elif kind == "history" and events.history:
        _handle_history(client, events.history, raise_on_error=True)
    elif kind == "contacts" and events.contacts:
        _handle_contacts(client, events.contacts, raise_on_error=True)


def _drain_durable_events(client: ClientRuntime, event_ids: list[str]) -> int:
    repo = client.repo
    cid = client.config.client_id
    owner = _lease_owner()
    processed = 0
    for eid in event_ids:
        now = client.clock.now()
        claimed = repo.claim_inbound_webhook_event(cid, event_id=eid, lease_owner=owner, now=now)
        if not claimed:
            continue
        try:
            _process_single_durable_event(client, claimed)
            repo.complete_inbound_webhook_event(cid, event_id=eid, now=client.clock.now())
            processed += 1
        except Exception as exc:
            log.exception("Durable webhook event %s failed for %s", eid, cid)
            repo.fail_inbound_webhook_event(cid, event_id=eid, error=str(exc), now=client.clock.now())
    return processed


def recover_pending_webhook_events(client: ClientRuntime, *, limit: int = 25) -> int:
    """Recover pending retries or lease-expired inbound webhook events."""
    repo = client.repo
    if not hasattr(repo, "list_due_inbound_webhook_events"):
        return 0
    # SQLite only has this queue table after the v13 migration; without it there is nothing to recover.
    if hasattr(repo, "has_durable_webhook_table") and not repo.has_durable_webhook_table():
        return 0
    cid = client.config.client_id
    due = repo.list_due_inbound_webhook_events(cid, now=client.clock.now(), limit=limit)
    if not due:
        return 0
    return _drain_durable_events(client, [str(r["event_id"]) for r in due])


def _tag_showroom(client: ClientRuntime, phone: str, number_id: str, ts) -> None:
    """Record receiving number conversation in v2+, or tag legacy showroom in v1."""
    repo, cid = client.repo, client.config.client_id
    if number_id and hasattr(repo, "has_v2_schema") and repo.has_v2_schema():
        repo.get_or_create_conversation(cid, number_id, phone, ts)
        return
    number = client.config.whatsapp.number(number_id)
    if not (number and number.showroom):
        return
    rating = repo.get_rating(cid, phone)
    if rating is None:
        repo.save_rating(Rating(cid, phone, ts, "cold", "Enquiry", "auto", number.showroom, ts))
    elif not rating.showroom:
        rating.showroom, rating.updated_at = number.showroom, ts
        repo.save_rating(rating)


def _handle(client: ClientRuntime, msg: InboundMessage) -> None:
    try:
        with client.whatsapp.use(msg.number_id):  # reply from the number the customer wrote to
            _tag_showroom(client, msg.phone, msg.number_id, msg.timestamp)
            outcome = client.router.handle(msg)
        log.info("Message %s from %s: %s", msg.id, client.config.client_id, outcome)
    except Exception:  # a crash must not take down the server or lose the log line
        log.exception("Failed to handle message %s for %s", msg.id, client.config.client_id)


def _media_meta(kind: str, media_id: str | None, mime_type: str | None, filename: str | None,
                caption: str, voice: bool, number_id: str, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    meta: dict[str, Any] = dict(extra or {})
    if media_id:
        meta["media_id"] = media_id
        meta["media_type"] = kind
    elif kind != "text":
        meta["media_type"] = kind
    if mime_type:
        meta["mime_type"] = mime_type
    if filename:
        meta["filename"] = filename
    if caption:
        meta["caption"] = caption
    if voice:
        meta["voice"] = True
    if number_id:
        meta["number_id"] = number_id
    return meta


def _handle_echo(client: ClientRuntime, echo: OutboundEcho, *, raise_on_error: bool = False) -> None:
    """Process a message sent/edited/deleted by staff from the WhatsApp Business mobile app."""
    try:
        cid, now = client.config.client_id, client.clock.now()
        dedupe_key = f"echo:{echo.id}:{echo.type}"
        if not client.repo.mark_event_processed(cid, dedupe_key, now):
            return
        if echo.number_id:
            client.repo.set_customer_number(cid, echo.phone, echo.number_id, now)
            _tag_showroom(client, echo.phone, echo.number_id, echo.timestamp)

        if echo.type in ("edit", "revoke") and echo.original_message_id:
            client.repo.apply_echo_mutation(
                cid, echo.original_message_id, action=echo.type,  # type: ignore[arg-type]
                new_text=echo.text if echo.type == "edit" else None,
                at=echo.timestamp,
            )
            return

        # Never overwrite a message already saved by the Dashboard or AI Cloud API
        if client.repo.get_message(cid, echo.id) is not None:
            return

        client.router.note_human_outbound(echo.phone, echo.timestamp, number_id=echo.number_id)
        meta = _media_meta(echo.type, echo.media_id, echo.mime_type, echo.filename,
                           echo.caption, echo.voice, echo.number_id)
        client.repo.add_message(Message(
            client_id=cid,
            phone=echo.phone,
            direction="out",
            text=echo.text,
            ts=echo.timestamp,
            source="whatsapp_business_app",
            id=echo.id,
            wa_id=echo.id,
            status="sent",
            sender="whatsapp_app",
            meta=meta,
            number_id=echo.number_id or "",
        ))
        client.repo.add_activity(LeadActivity(
            cid, echo.phone, "staff_reply", "whatsapp_app", echo.timestamp,
            f"Replied via WhatsApp Business App: {echo.text[:140]}",
        ))
        log.info("Recorded WhatsApp Business App echo %s to %s", echo.id, mask_phone(echo.phone))
    except Exception:
        log.exception("Failed to handle coexistence echo %s for %s", echo.id, client.config.client_id)
        if raise_on_error:
            raise


def _handle_status(client: ClientRuntime, st: StatusEvent, *, raise_on_error: bool = False) -> None:
    """Update delivery / read / failed status on an existing outbound message."""
    try:
        cid, now = client.config.client_id, client.clock.now()
        dedupe_key = f"status:{st.id}:{st.status}"
        if not client.repo.mark_event_processed(cid, dedupe_key, now):
            return
        client.repo.update_message_delivery(cid, st.id, status=st.status, wa_id=st.id, error=st.error)
    except Exception:
        log.exception("Failed to handle status %s (%s) for %s", st.id, st.status, client.config.client_id)
        if raise_on_error:
            raise


def _handle_history(client: ClientRuntime, items: list[HistoryItem], *, raise_on_error: bool = False) -> None:
    """Persist historical messages from Coexistence `history` sync without triggering AI replies."""
    try:
        cid, now = client.config.client_id, client.clock.now()
        added = 0
        # Sort oldest-first so insertion sequence matches chronological order
        for item in sorted(items, key=lambda h: h.timestamp):
            if not client.repo.mark_event_processed(cid, f"history:{item.id}", now):
                continue
            if client.repo.get_message(cid, item.id) is not None:
                continue
            if item.number_id:
                client.repo.set_customer_number(cid, item.phone, item.number_id, item.timestamp)
            source = ("whatsapp_business_app" if item.direction == "out"
                      else ("voice" if item.type == "audio" and item.voice else "customer"))
            meta = _media_meta(
                item.type, item.media_id, item.mime_type, item.filename,
                item.caption, item.voice, item.number_id,
                extra={"history_sync": True, "history_read": item.is_read},
            )
            client.repo.add_message(Message(
                client_id=cid,
                phone=item.phone,
                direction=item.direction,
                text=item.text,
                ts=item.timestamp,
                source=source,  # type: ignore[arg-type]
                id=item.id,
                wa_id=item.id,
                status=item.status,
                sender="whatsapp_app" if item.direction == "out" else None,
                meta=meta,
            ))
            added += 1
        if added:
            log.info("Synced %d historical Coexistence message(s) for %s", added, cid)
    except Exception:
        log.exception("Failed to process coexistence history sync for %s", client.config.client_id)
        if raise_on_error:
            raise


def _handle_contacts(client: ClientRuntime, contacts: list[ContactSyncEvent], *, raise_on_error: bool = False) -> None:
    """Sync contact names from `smb_app_state_sync` for existing customers without creating fake chats."""
    try:
        cid = client.config.client_id
        for ev in contacts:
            if ev.action != "add" or not ev.full_name:
                continue
            customer = client.repo.get_customer(cid, ev.phone)
            if customer is not None and customer.name != ev.full_name:
                customer.name = ev.full_name
                client.repo.save_customer(customer)
    except Exception:
        log.exception("Failed to process coexistence contact sync for %s", client.config.client_id)
        if raise_on_error:
            raise
