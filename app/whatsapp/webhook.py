"""Meta webhook endpoints: GET /webhook/{client_id} (verification), POST (messages & coexistence events).

The POST answers 200 straight away and handles events in background tasks, because
Meta retries deliveries that aren't acknowledged quickly (retries are deduped anyway).
"""

from __future__ import annotations

import json
import logging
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

    # Record human mobile-app activity immediately so any concurrent AI turn sees it at once
    for echo in events.echoes:
        if echo.type not in ("edit", "revoke"):
            client.router.note_human_outbound(echo.phone, echo.timestamp)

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


def _tag_showroom(client: ClientRuntime, phone: str, number_id: str, ts) -> None:
    """A chat on a showroom's own number is filed under that showroom, unless a car already named one."""
    number = client.config.whatsapp.number(number_id)
    if not (number and number.showroom):
        return
    repo, cid = client.repo, client.config.client_id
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


def _handle_echo(client: ClientRuntime, echo: OutboundEcho) -> None:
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

        client.router.note_human_outbound(echo.phone, echo.timestamp)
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
        ))
        client.repo.add_activity(LeadActivity(
            cid, echo.phone, "staff_reply", "whatsapp_app", echo.timestamp,
            f"Replied via WhatsApp Business App: {echo.text[:140]}",
        ))
        log.info("Recorded WhatsApp Business App echo %s to %s", echo.id, mask_phone(echo.phone))
    except Exception:
        log.exception("Failed to handle coexistence echo %s for %s", echo.id, client.config.client_id)


def _handle_status(client: ClientRuntime, st: StatusEvent) -> None:
    """Update delivery / read / failed status on an existing outbound message."""
    try:
        cid, now = client.config.client_id, client.clock.now()
        dedupe_key = f"status:{st.id}:{st.status}"
        if not client.repo.mark_event_processed(cid, dedupe_key, now):
            return
        client.repo.update_message_delivery(cid, st.id, status=st.status, wa_id=st.id, error=st.error)
    except Exception:
        log.exception("Failed to handle status %s (%s) for %s", st.id, st.status, client.config.client_id)


def _handle_history(client: ClientRuntime, items: list[HistoryItem]) -> None:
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


def _handle_contacts(client: ClientRuntime, contacts: list[ContactSyncEvent]) -> None:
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
