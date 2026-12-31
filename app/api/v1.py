"""Versioned JSON API (/api/v1/{client_id}/...) for decoupled Next.js / SPA clients."""

from __future__ import annotations

from dataclasses import asdict
from datetime import date, datetime
import json
import re
from typing import Any

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel

from app.core import sales_numbers
from app.core.clock import to_ist
from app.core.money import format_lakh
from app.core.phone import normalize_phone
from app.dashboard.auth import ADMIN_USERNAME, LoginThrottle, Sessions, same_secret, verify_pin
from app.dashboard.authz import CANONICAL_ROLES, AuthPolicy, normalize_role
from app.dashboard.inbox import InboxService, PermissionDeniedError, WindowClosedError
from app.api.common import (
    COOKIE,
    PAGE_SIZE,
    _api_current,
    _client,
    _client_ip,
    _service,
    _token_from_request,
    _trigger_call_retries,
    _trigger_car_alerts,
)
from app.dashboard.service import (
    PIPELINE_COLUMNS,
    REMOVED_ROLES,
    STAGE_LABELS,
    TABS,
    DashboardError,
    DashboardService,
)
from app.inventory import yard_car_to_car
from app.inventory.base import format_plate
from app.settings import SecretNotFound
from app.storage.models import SALES_STAGES, TEMPERATURES, StaffUser
from app.storage.sqlite_repo_v2 import DuplicateOpportunityError, SchemaNotMigratedError

router = APIRouter(prefix="/api/v1/{client_id}", tags=["api-v1"])


def _json_val(v: Any) -> Any:
    if isinstance(v, datetime):
        return v.isoformat()
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, dict):
        return {k: _json_val(val) for k, val in v.items()}
    if isinstance(v, (list, tuple)):
        return [_json_val(item) for item in v]
    if hasattr(v, "__dataclass_fields__"):
        return _json_val(asdict(v))
    return v




def _serialize_user(user: StaffUser) -> dict[str, Any]:
    return {
        "username": user.username,
        "name": user.name,
        "role": user.role,
        "display_role": user.display_role,
        "is_admin": user.is_admin,
        "showroom": user.showroom,
        "department": user.department,
        "sections": list(user.allowed_sections),
        "capabilities": list(user.capabilities),
        "assigned_branches": list(user.assigned_branches),
    }


class _LoginBody(BaseModel):
    username: str
    pin: str


@router.post("/auth/login")
def api_login(request: Request, client_id: str, body: _LoginBody):
    runtime = _client(request, client_id)
    service, sessions = _service(request, client_id)
    throttle = LoginThrottle(runtime.repo)
    ip = _client_ip(request)
    clean_user = body.username.strip().lower()
    key = (ip, clean_user)
    if throttle.locked(key):
        raise HTTPException(429, "Too many attempts, try later.")

    ok = False
    if clean_user == ADMIN_USERNAME:
        try:
            expected = runtime.secret(runtime.config.dashboard.password_secret)
            ok = same_secret(body.pin, expected)
        except SecretNotFound:
            ok = False
    else:
        staff = runtime.repo.get_staff(client_id, clean_user)
        if staff and staff.active and verify_pin(body.pin, staff.pin_hash):
            ok = True

    if not ok:
        throttle.failed(key)
        raise HTTPException(401, "Wrong username or PIN.")

    throttle.ok(key)
    auth_ver = runtime.repo.get_auth_version(client_id, clean_user) if hasattr(runtime.repo, "get_auth_version") else 1
    token = sessions.make(client_id, clean_user, auth_version=auth_ver)
    user = service.user(clean_user)
    resp = JSONResponse({"token": token, "user": _serialize_user(user) if user else None})
    secure = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    resp.set_cookie(COOKIE, token, httponly=True, samesite="lax", max_age=30 * 86400, secure=secure)
    return resp


@router.post("/auth/logout")
def api_logout(request: Request, client_id: str):
    token = _token_from_request(request)
    if token:
        try:
            service, sessions = _service(request, client_id)
            parsed = sessions.read_session(token, client_id)
            username = parsed[0] if parsed else ""
            revoke_fn = getattr(service.repo, "revoke_session_token", None)
            if callable(revoke_fn):
                revoke_fn(client_id, token, username=username)
        except Exception:
            pass
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE)
    return resp


@router.get("/auth/me")
def api_me(request: Request, client_id: str):
    runtime = _client(request, client_id)
    service, _, user = _api_current(request, client_id)
    return _json_val({
        "user": _serialize_user(user),
        "shop": runtime.config.display_name,
        "counts": service.sidebar_counts(user),
        "unread_chats": runtime.repo.count_unread_conversations(client_id),
        "branches": service.filters(user),
        "stages": list(SALES_STAGES),
        "stage_labels": STAGE_LABELS,
        "temperatures": list(TEMPERATURES),
    })


@router.get("/overview")
def api_overview(request: Request, client_id: str):
    service, _, user = _api_current(request, client_id)
    if not user.has_section("overview"):
        raise HTTPException(403, "Forbidden")
    data = service.overview(user)
    counts = service.sidebar_counts(user)
    return _json_val({"overview": data, "counts": counts})


@router.get("/leads")
def api_leads(
    request: Request, client_id: str, tab: str = "hot", showroom: str = "",
    assigned: str = "", ftype: str = "", q: str = "", page: int = 1,
):
    service, _, user = _api_current(request, client_id)
    if not (user.has_section("leads") or user.has_section("calls")):
        raise HTTPException(403, "Forbidden")
    cards, total, page, pages, counts, rooms = service.board_page(
        user, tab, showroom, page=page, page_size=PAGE_SIZE,
        assigned_to=assigned, forward_type=ftype, q=q,
    )
    return _json_val({
        "cards": cards,
        "total": total,
        "page": page,
        "pages": pages,
        "counts": counts,
        "rooms": rooms,
        "assignees": [{"username": u.username, "name": u.name, "role": u.display_role, "showroom": u.showroom} for u in service.assignable_staff(user)],
    })


class _NewLeadBody(BaseModel):
    phone: str
    name: str = ""
    models: str = ""
    budget_lakhs: str = ""
    min_year: str = ""
    fuel: str = ""
    gearbox: str = ""
    body_type: str = ""
    notes: str = ""
    showroom: str = ""
    consent: bool = False


@router.post("/leads")
def api_new_lead(request: Request, client_id: str, body: _NewLeadBody):
    runtime = _client(request, client_id)
    _, _, user = _api_current(request, client_id)
    if not user.has_section("new_lead"):
        raise HTTPException(403, "Forbidden")
    if not user.has_capability("edit"):
        raise HTTPException(403, "Permission denied.")
    # Only the admin picks the branch; everyone else's lead is filed under their own showroom.
    showroom = (body.showroom or None) if user.is_admin else user.showroom
    try:
        message = runtime.leads.create_from_form(
            username=user.username, name=body.name, phone_raw=body.phone, models_text=body.models,
            budget_lakh=body.budget_lakhs, fuel=body.fuel, gearbox=body.gearbox, body_type=body.body_type,
            notes=body.notes, consent=body.consent, showroom=showroom,
        )
        phone = normalize_phone(body.phone)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    service, _, _ = _api_current(request, client_id)
    return {"ok": True, "message": message, "lead_key": service.key(phone)}


@router.get("/pipeline")
def api_pipeline(request: Request, client_id: str, showroom: str = ""):
    service, _, user = _api_current(request, client_id)
    if not (user.has_section("leads") or user.has_section("calls")):
        raise HTTPException(403, "Forbidden")
    cols, rooms = service.pipeline_board(user, showroom=showroom)
    return _json_val({
        "columns": [{"key": k, "label": lbl} for k, lbl in PIPELINE_COLUMNS],
        "cols": cols,
        "rooms": rooms,
    })


@router.get("/lead/{key}")
def api_lead_detail(request: Request, client_id: str, key: str):
    service, _, user = _api_current(request, client_id)
    if not (user.has_section("leads") or user.has_section("calls")):
        raise HTTPException(403, "Forbidden")
    detail = service.detail(user, key)
    if detail is None:
        raise HTTPException(404, "Lead not found.")
    return _json_val({
        "card": detail.card,
        "messages": detail.messages,
        "activity": detail.activity,
        "can_call": detail.can_call,
        "last_call_by": detail.last_call_by,
        "yard_choices": service.selectable_yard_cars_for_lead(user, detail.card.showroom),
        "assignees": [{"username": u.username, "name": u.name, "role": u.display_role, "showroom": u.showroom} for u in service.assignable_staff(user)],
        "can_undo_sale": normalize_role(user.role) in ("admin", "branch_manager"),
        "rooms": service.filters(user),
    })


class _LeadUpdateBody(BaseModel):
    temp: str | None = None
    stage: str | None = None
    comment: str = ""
    follow_up: str | None = None
    call_outcome: str | None = None


@router.post("/lead/{key}/update")
def api_lead_update(
    request: Request, client_id: str, key: str,
    background_tasks: BackgroundTasks, body: _LeadUpdateBody,
):
    service, _, user = _api_current(request, client_id)
    try:
        updated = service.update(
            user, key, temp=body.temp or None, stage=body.stage or None,
            comment=body.comment, follow_up=body.follow_up,
            call_outcome=body.call_outcome or None,
        )
    except DashboardError as exc:
        raise HTTPException(400, str(exc)) from exc
    if body.call_outcome in ("no_answer", "busy", "switched_off") and updated.call_attempts == 1:
        background_tasks.add_task(_trigger_call_retries, _client(request, client_id))
    return {"ok": True}


class _StageBody(BaseModel):
    stage: str
    reason: str = ""


@router.post("/lead/{key}/stage")
def api_lead_stage(request: Request, client_id: str, key: str, body: _StageBody):
    service, _, user = _api_current(request, client_id)
    try:
        service.move_stage(user, key, body.stage, reason=body.reason)
    except DashboardError as exc:
        status = 404 if "not found" in str(exc).lower() else 400
        raise HTTPException(status, str(exc)) from exc
    return {"ok": True, "stage": body.stage}


class _ForwardBody(BaseModel):
    note: str = ""
    showroom: str = ""
    follow_up: str = ""
    forward_type: str = ""


@router.post("/lead/{key}/forward")
def api_lead_forward(request: Request, client_id: str, key: str, body: _ForwardBody):
    service, _, user = _api_current(request, client_id)
    try:
        service.forward_to_sales(
            user, key, body.note, showroom=body.showroom,
            follow_up=body.follow_up or None, forward_type=body.forward_type,
        )
    except DashboardError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True}


@router.post("/lead/{key}/accept")
def api_lead_accept(request: Request, client_id: str, key: str):
    service, _, user = _api_current(request, client_id)
    try:
        service.accept_ownership(user, key)
    except DashboardError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True}


class _AssignBody(BaseModel):
    assigned_to: str = ""


@router.post("/lead/{key}/assign")
def api_lead_assign(request: Request, client_id: str, key: str, body: _AssignBody):
    service, _, user = _api_current(request, client_id)
    try:
        target = service.assign_lead(user, key, body.assigned_to or None)
    except DashboardError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True, "assigned_to": target.username if target else None}


class _SellBody(BaseModel):
    car_id: str
    sold_price: int
    sale_date: str = ""
    other_make: str = ""
    other_model: str = ""
    other_year: int | None = None
    other_reg: str = ""


@router.post("/lead/{key}/sell")
def api_lead_sell(request: Request, client_id: str, key: str, body: _SellBody):
    service, _, user = _api_current(request, client_id)
    try:
        service.sell_lead(
            user, key, car_id=body.car_id, sold_price=body.sold_price, sale_date=body.sale_date,
            other_make=body.other_make, other_model=body.other_model,
            other_year=body.other_year, other_reg=body.other_reg,
        )
    except DashboardError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "ok": True,
        "message": "Marked Sold. Remember to remove this car from the Google Sheet." if body.car_id.strip() == "__other__" else "Marked Sold and updated stock.",
    }


class _ReasonBody(BaseModel):
    reason: str


@router.post("/lead/{key}/undo-sale")
def api_lead_undo_sale(request: Request, client_id: str, key: str, body: _ReasonBody):
    service, _, user = _api_current(request, client_id)
    if normalize_role(user.role) not in ("admin", "branch_manager"):
        raise HTTPException(403, "Only Boss or Sales Manager can undo a sale.")
    try:
        service.undo_sale(user, key, reason=body.reason)
    except DashboardError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True}


class _ReserveBody(BaseModel):
    car_id: str


@router.post("/lead/{key}/reserve")
def api_lead_reserve(request: Request, client_id: str, key: str, body: _ReserveBody):
    service, _, user = _api_current(request, client_id)
    try:
        yc = service.reserve_car(user, key, car_id=body.car_id)
    except DashboardError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True, "car_id": yc.car_id}


class _CarFoundBody(BaseModel):
    stage: str = "test_drive"


@router.post("/lead/{key}/car-found")
def api_lead_car_found(request: Request, client_id: str, key: str, body: _CarFoundBody):
    service, _, user = _api_current(request, client_id)
    try:
        service.car_found_continue(user, key, body.stage)
    except DashboardError as exc:
        status = 404 if "not found" in str(exc).lower() else 400
        raise HTTPException(status, str(exc)) from exc
    return {"ok": True, "stage": body.stage}


@router.post("/lead/{key}/call")
def api_lead_call(request: Request, client_id: str, key: str):
    service, _, user = _api_current(request, client_id)
    try:
        phone = service.start_call(user, key)
    except DashboardError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True, "tel": f"tel:{phone}", "phone": phone}


class _AiBody(BaseModel):
    paused: bool


@router.post("/lead/{key}/ai")
def api_lead_ai(request: Request, client_id: str, key: str, body: _AiBody):
    service, _, user = _api_current(request, client_id)
    try:
        service.set_ai_paused(user, key, body.paused)
    except DashboardError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True, "paused": body.paused}


@router.get("/inbox/conversations")
def api_inbox_conversations(
    request: Request, client_id: str, filter: str = "all",
    search: str = "", limit: int = 80, offset: int = 0, number_id: str = "",
):
    _, _, user = _api_current(request, client_id)
    if normalize_role(user.role) not in ("admin", "marketing_manager"):
        raise HTTPException(403, "WhatsApp inbox access is restricted to Admin and Marketing Manager.")
    if not (user.has_section("inbox") or user.has_section("whatsapp")):
        raise HTTPException(403, "Forbidden")
    from app.settings import get_settings

    inbox = InboxService(_client(request, client_id), get_settings().session_secret)
    try:
        return _json_val(inbox.list_conversations(
            user, filter_name=filter, search=search, limit=limit, offset=offset, number_id=number_id or None,
        ))
    except PermissionDeniedError as exc:
        raise HTTPException(403, str(exc)) from exc


@router.get("/inbox/{key}/messages")
def api_inbox_messages(request: Request, client_id: str, key: str, limit: int = 50,
                       before_seq: int | None = None, after_seq: int | None = None):
    _, _, user = _api_current(request, client_id)
    if normalize_role(user.role) not in ("admin", "marketing_manager"):
        raise HTTPException(403, "WhatsApp inbox access is restricted to Admin and Marketing Manager.")
    if not (user.has_section("inbox") or user.has_section("whatsapp")):
        raise HTTPException(403, "Forbidden")
    from app.settings import get_settings

    inbox = InboxService(_client(request, client_id), get_settings().session_secret)
    try:
        data = inbox.get_messages(user, key, limit=limit, before_seq=before_seq, after_seq=after_seq)
    except PermissionDeniedError as exc:
        raise HTTPException(403, str(exc)) from exc
    except DashboardError as exc:
        raise HTTPException(404, str(exc)) from exc
    return _json_val(data)


class _ReplyBody(BaseModel):
    text: str
    number_id: str | None = None
    client_msg_id: str = ""


@router.post("/inbox/{key}/reply")
def api_inbox_reply(request: Request, client_id: str, key: str, body: _ReplyBody):
    _, _, user = _api_current(request, client_id)
    if normalize_role(user.role) not in ("admin", "marketing_manager"):
        raise HTTPException(403, "WhatsApp inbox access is restricted to Admin and Marketing Manager.")
    if not (user.has_section("inbox") or user.has_section("whatsapp")) or not user.has_capability("whatsapp_reply"):
        raise HTTPException(403, "Forbidden")
    from app.settings import get_settings

    inbox = InboxService(_client(request, client_id), get_settings().session_secret)
    try:
        res = inbox.send_message(user, key, body.text, client_msg_id=body.client_msg_id, number_id=body.number_id)
    except PermissionDeniedError as exc:
        raise HTTPException(403, str(exc)) from exc
    except WindowClosedError as exc:  # the code tells the site to offer an approved template instead
        return JSONResponse({"detail": str(exc), "error": str(exc), "code": "window_closed"}, status_code=409)
    except (ValueError, DashboardError) as exc:
        raise HTTPException(400, str(exc)) from exc
    return _json_val({"message": res})


# --- Phase 4: Admin WhatsApp Account Management, Handovers & Unresolved Messages ---


def _auth_ctx(runtime, user: StaffUser):
    assigned = (
        runtime.repo.get_assigned_number_ids(
            runtime.config.client_id,
            username=user.username,
            employee_id=getattr(user, "employee_id", "") or "",
        )
        if hasattr(runtime.repo, "get_assigned_number_ids")
        else []
    )
    return AuthPolicy.context_from_user(user, assigned_number_ids=assigned)


@router.get("/whatsapp/accounts")
def api_whatsapp_accounts(request: Request, client_id: str):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    if ctx.is_admin:
        try:
            accounts = runtime.repo.list_whatsapp_accounts_with_stats(ctx, client_id)
            return _json_val({"accounts": accounts, "is_admin": True})
        except Exception as exc:
            raise HTTPException(400, str(exc)) from exc
    if ctx.role == "marketing_manager":
        accounts = runtime.repo.list_whatsapp_accounts(client_id, ctx=ctx)
        return _json_val({
            "accounts": accounts,
            "is_admin": False,
            "account_unassigned": len(accounts) == 0,
        })
    raise HTTPException(403, "WhatsApp accounts are restricted to Admin and Marketing Manager.")


class _LabelBody(BaseModel):
    label: str


@router.post("/whatsapp/accounts/{number_id}/label")
def api_whatsapp_label(request: Request, client_id: str, number_id: str, body: _LabelBody):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        runtime.repo.update_whatsapp_account_label(ctx, client_id, number_id, body.label)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {"ok": True}


class _AssignNumberBody(BaseModel):
    username: str
    reason: str = ""


@router.post("/whatsapp/accounts/{number_id}/assign")
def api_whatsapp_assign(request: Request, client_id: str, number_id: str, body: _AssignNumberBody):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        assign_id = runtime.repo.assign_whatsapp_number_strict(
            ctx, client_id, number_id, body.username.strip().lower(), reason=body.reason, at=runtime.clock.now(),
        )
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True, "assignment_id": assign_id}


class _ReasonBody(BaseModel):
    reason: str = ""


@router.post("/whatsapp/accounts/{number_id}/unassign")
def api_whatsapp_unassign(request: Request, client_id: str, number_id: str, body: _ReasonBody):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        count = runtime.repo.unassign_whatsapp_number(ctx, client_id, number_id, reason=body.reason, at=runtime.clock.now())
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    return {"ok": True, "closed": count}


@router.get("/whatsapp/accounts/{number_id}/history")
def api_whatsapp_history(request: Request, client_id: str, number_id: str):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    if not ctx.is_admin:
        raise HTTPException(403, "Admin access required.")
    return _json_val({
        "periods": runtime.repo.list_whatsapp_assignment_periods(client_id, number_id),
        "handovers": runtime.repo.list_historical_handovers(client_id, number_id),
    })


class _HandoverBody(BaseModel):
    to_username: str
    scope_type: str = "conversation"
    phone: str = ""
    conversation_id: str = ""
    date_from: str | None = None
    date_to: str | None = None
    reason: str = ""


@router.post("/whatsapp/accounts/{number_id}/handovers")
def api_whatsapp_grant_handover(request: Request, client_id: str, number_id: str, body: _HandoverBody):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        ho = runtime.repo.grant_historical_handover(
            ctx, client_id, number_id, body.to_username.strip().lower(),
            scope_type=body.scope_type, phone=body.phone, conversation_id=body.conversation_id,
            date_from=body.date_from, date_to=body.date_to, reason=body.reason, at=runtime.clock.now(),
        )
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _json_val(ho)


@router.post("/whatsapp/handovers/{handover_id}/revoke")
def api_whatsapp_revoke_handover(request: Request, client_id: str, handover_id: str, body: _ReasonBody):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        runtime.repo.revoke_historical_handover(ctx, client_id, handover_id, reason=body.reason, at=runtime.clock.now())
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {"ok": True}


@router.get("/whatsapp/unresolved")
def api_whatsapp_unresolved(request: Request, client_id: str, limit: int = 100):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        return _json_val({"messages": runtime.repo.list_unresolved_messages(ctx, client_id, limit=limit)})
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc


class _ReconcileBody(BaseModel):
    target_number_id: str
    reason: str = ""


@router.post("/whatsapp/unresolved/{message_id}/reconcile")
def api_whatsapp_reconcile(request: Request, client_id: str, message_id: str, body: _ReconcileBody):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        runtime.repo.reconcile_unresolved_message(
            ctx, client_id, message_id, body.target_number_id, reason=body.reason, at=runtime.clock.now(),
        )
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True}


@router.get("/stock")
def api_stock(request: Request, client_id: str, showroom: str = "", q: str = "", page: int = 1):
    service, _, user = _api_current(request, client_id)
    if not user.has_section("stock"):
        raise HTTPException(403, "Forbidden")
    try:
        cars = [c for c in _client(request, client_id).inventory.list_all_cars() if c.status == "available"]
        error = None
    except Exception:
        cars, error = [], "The stock list is not available right now."
    yard_cars = service.list_yard_cars_for_user(user)
    if normalize_role(user.role) in ("branch_manager", "sales_executive"):
        if not user.showroom:
            raise HTTPException(403, "Branch assignment required.")
        if showroom and showroom.strip().lower() != user.showroom.strip().lower():
            raise HTTPException(403, "Cannot access another branch's inventory.")
        cars = [c for c in cars if (c.location or "").strip().lower() == user.showroom.strip().lower()]
    elif showroom:
        yard_cars = [yc for yc in yard_cars if yc.branch == showroom]
        cars = [c for c in cars if c.location == showroom]
    needle = q.strip().lower()
    if needle:
        yard_cars = [
            yc for yc in yard_cars
            if needle in f"{yc.car_id} {yc.year} {yc.make} {yc.model} {yc.variant} {yc.color} {yc.fuel} {yc.branch}".lower()
        ]
    plates = _app_plates(_client(request, client_id))
    if needle:
        plate_needle = re.sub(r"[^a-z0-9]", "", needle)  # "kl 10 ab" finds KL10AB1234
        cars = [c for c in cars if needle in f"{c.id} {c.title} {c.color} {c.fuel} {c.location}".lower()
                or (plate_needle and plate_needle in plates.get(c.source_id or c.id, "").lower())]
    yard_rows = [
        {
            "car": yc,
            "waiting_count": service.count_matching_requirements(yc.make, yc.model, yc.year, yc.fuel, yc.price) if yc.status == "available" else 0,
        }
        for yc in yard_cars
    ]
    rooms = sorted({c.location for c in cars if c.location} | {yc.branch for yc in yard_cars if yc.branch})
    cars.sort(key=lambda c: (c.listed_on is None, c.listed_on), reverse=True)
    pages = max(1, -(-len(cars) // PAGE_SIZE))
    page = min(max(page, 1), pages)
    return _json_val({
        "cars": [{**c.model_dump(), "reg_no": format_plate(plates.get(c.source_id or c.id, ""))}
                 for c in cars[(page - 1) * PAGE_SIZE:page * PAGE_SIZE]],
        "yard_rows": yard_rows,
        "can_manage_stock": service.can_manage_stock(user),
        "all_rooms": service.filters(user),
        "rooms": rooms,
        "total": len(cars),
        "page": page,
        "pages": pages,
        "error": error,
    })


def _app_plates(client_rt) -> dict[str, str]:
    """Carlet id → cleaned plate of app cars, for staff screens only (the Stock page shows the car number)."""
    fn = getattr(client_rt.inventory, "plates_by_source", None)
    try:
        return fn() if fn else {}
    except Exception:
        return {}


def _listed_plates(client_rt) -> set[str]:
    fn = getattr(client_rt.inventory, "listed_plates", None)
    try:
        return fn() if fn else set()
    except Exception:
        return set()


class _YardAddBody(BaseModel):
    branch: str = ""
    make: str
    model: str
    variant: str = ""
    year: int = 2020
    fuel: str = "petrol"
    transmission: str = ""
    km_driven: int = 0
    color: str = ""
    owners: int = 1
    price: int
    body_type: str = ""
    reg_no: str = ""  # number plate, required (checked in the service)


@router.post("/stock/add")
def api_stock_add(request: Request, client_id: str, background_tasks: BackgroundTasks, body: _YardAddBody):
    service, _, user = _api_current(request, client_id)
    try:
        car, matched = service.add_yard_car(
            user, branch=body.branch, make=body.make, model=body.model, variant=body.variant,
            year=body.year, fuel=body.fuel, transmission=body.transmission,
            km_driven=body.km_driven, color=body.color, owners=body.owners,
            price=body.price, body_type=body.body_type, reg_no=body.reg_no,
            listed_plates=_listed_plates(_client(request, client_id)),
        )
    except DashboardError as exc:
        raise HTTPException(400, str(exc)) from exc
    background_tasks.add_task(_trigger_car_alerts, _client(request, client_id), yard_car_to_car(car))
    return _json_val({"ok": True, "car": car, "matched": matched})


@router.get("/waiting-stock")
def api_waiting_stock(
    request: Request, client_id: str, model: str = "", budget: str = "",
    showroom: str = "", page: int = 1,
):
    service, _, user = _api_current(request, client_id)
    if not DashboardService.is_marketing_or_boss(user):
        raise HTTPException(403, "Forbidden")
    budget_max = int(budget) if budget.strip().isdigit() else None
    rows, total, rooms = service.waiting_stock_page(
        user, model=model, budget_max=budget_max, showroom=showroom, page=page, page_size=PAGE_SIZE,
    )
    pages = max(1, -(-total // PAGE_SIZE))
    return _json_val({"rows": rows, "total": total, "page": min(max(page, 1), pages), "pages": pages, "rooms": rooms})


class _ReqEditBody(BaseModel):
    model: str = ""
    min_year: int | None = None
    budget_max: int | None = None
    fuel: str = ""
    notes: str = ""


@router.post("/waiting-stock/{req_id}/edit")
def api_waiting_stock_edit(request: Request, client_id: str, req_id: str, body: _ReqEditBody):
    service, _, user = _api_current(request, client_id)
    if not DashboardService.is_marketing_or_boss(user):
        raise HTTPException(403, "Forbidden")
    try:
        service.edit_requirement_profile(
            user, req_id, model=body.model, min_year=body.min_year,
            budget_max=body.budget_max, fuel=body.fuel, notes=body.notes,
        )
    except DashboardError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True}


@router.post("/waiting-stock/{req_id}/close")
def api_waiting_stock_close(request: Request, client_id: str, req_id: str):
    service, _, user = _api_current(request, client_id)
    if not DashboardService.is_marketing_or_boss(user):
        raise HTTPException(403, "Forbidden")
    try:
        service.close_requirement_profile(user, req_id)
    except DashboardError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True}


@router.post("/waiting-stock/{req_id}/check")
def api_waiting_stock_check(request: Request, client_id: str, req_id: str):
    _, _, user = _api_current(request, client_id)
    if not DashboardService.is_marketing_or_boss(user):
        raise HTTPException(403, "Forbidden")
    report = _client(request, client_id).alerts.run_for_requirement(req_id)
    return _json_val({
        "ok": not report.aborted,
        "sent": report.sent,
        "aborted": report.aborted,
        "deferred": report.deferred,
        "skipped": dict(report.skipped),
    })


@router.get("/auto-match-log")
def api_auto_match_log(
    request: Request, client_id: str, date: str = "", status: str = "",
    showroom: str = "", page: int = 1,
):
    service, _, user = _api_current(request, client_id)
    if not DashboardService.is_marketing_or_boss(user):
        raise HTTPException(403, "Forbidden")
    rows, total, rooms = service.auto_match_log_page(
        user, date_str=date, status=status, showroom=showroom, page=page, page_size=PAGE_SIZE,
    )
    pages = max(1, -(-total // PAGE_SIZE))
    return _json_val({"rows": rows, "total": total, "page": min(max(page, 1), pages), "pages": pages, "rooms": rooms})


@router.get("/reports")
def api_reports(request: Request, client_id: str, date_from: str = "", date_to: str = ""):
    service, _, user = _api_current(request, client_id)
    if not DashboardService.can_view_reports(user):
        raise HTTPException(403, "Forbidden")
    return _json_val(service.reports_data(user, date_from=date_from, date_to=date_to))


class _SalesNumbersBody(BaseModel):
    default: str = ""
    showrooms: dict[str, str] = {}


def _showroom_names(runtime: Any) -> list[str]:
    try:
        cars = runtime.inventory.list_all_cars()
    except Exception:  # stock unreachable: the page still works with the saved names
        cars = []
    return sorted({re.sub(r"(?i)\s*showroom$", "", c.location).strip() for c in cars if c.location})


@router.get("/settings/sales-numbers")
def api_sales_numbers(request: Request, client_id: str):
    _, _, user = _api_current(request, client_id)
    if not user.is_admin:
        raise HTTPException(403, "Boss access required.")
    runtime = _client(request, client_id)
    data = sales_numbers.load(runtime.repo, client_id)
    names = sorted(set(_showroom_names(runtime)) | set(data["showrooms"]))
    return {**data, "showroom_names": names, "demo_number": sales_numbers.DEMO_SALES_NUMBER}


@router.put("/settings/sales-numbers")
def api_save_sales_numbers(request: Request, client_id: str, body: _SalesNumbersBody):
    _, _, user = _api_current(request, client_id)
    if not user.is_admin:
        raise HTTPException(403, "Boss access required.")
    runtime = _client(request, client_id)
    try:
        data = sales_numbers.save(runtime.repo, client_id, body.default, body.showrooms, runtime.clock.now())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return data


@router.get("/team")
def api_team(request: Request, client_id: str):
    service, _, user = _api_current(request, client_id)
    if not user.is_admin:
        raise HTTPException(403, "Boss access required.")
    rows = _json_val(service.team(user))
    for row in rows:  # never send PIN hashes to the browser
        row.get("user", {}).pop("pin_hash", None)
    return _json_val({
        "rows": rows,
        "branches": service.filters(user),
        "roles": [{"key": r.key, "label": r.label} for r in _client(request, client_id).config.organization.roles],
        "removed_roles": sorted(REMOVED_ROLES),
    })


class _TeamAddBody(BaseModel):
    username: str
    name: str
    pin: str
    showroom: str = ""
    role: str = "sales_executive"
    role_label: str = ""
    department: str = ""
    reports_to: str = ""
    phone: str = ""
    assigned_branches: list[str] = []
    allowed_sections: list[str] = []
    capabilities: list[str] = []


@router.post("/team/add")
def api_team_add(request: Request, client_id: str, body: _TeamAddBody):
    service, _, user = _api_current(request, client_id)
    if not user.is_admin:
        raise HTTPException(403, "Boss access required.")
    try:
        service.add_salesman(
            user, body.username, body.name, body.pin, body.showroom or None, role=body.role,
            role_label=body.role_label, department=body.department, reports_to=body.reports_to,
            phone=body.phone, assigned_branches=body.assigned_branches,
            allowed_sections=body.allowed_sections, capabilities=body.capabilities,
        )
    except DashboardError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True}


@router.post("/team/{username}/unlock")
def api_team_unlock(request: Request, client_id: str, username: str):
    service, _, user = _api_current(request, client_id)
    if not user.is_admin:
        raise HTTPException(403, "Boss access required.")
    try:
        service.unlock_account(user, username)
    except DashboardError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True}


@router.post("/team/{username}/toggle")
def api_team_toggle(request: Request, client_id: str, username: str):
    service, _, user = _api_current(request, client_id)
    if not user.is_admin:
        raise HTTPException(403, "Boss access required.")
    try:
        service.toggle_salesman(user, username)
    except DashboardError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True}


# --- Phase 5: Direct Vehicle-Based Hot Lead Assignment & Canonical Opportunities ---


def _car_branch(c: Any) -> str:
    return (getattr(c, "location", None) or getattr(c, "branch", None) or "").strip()


def _car_title(c: Any) -> str:
    t = getattr(c, "title", None)
    if isinstance(t, str) and t.strip():
        return t.strip()
    if callable(t):
        return str(t()).strip()
    return f"{getattr(c, 'year', '')} {getattr(c, 'make', '')} {getattr(c, 'model', '')}".strip()


def _resolve_live_vehicle(runtime, vehicle_id: str):
    """Look up vehicle from live inventory adapter (and yard_cars), checking for conflicts."""
    clean_id = (vehicle_id or "").strip()
    if not clean_id:
        return None
    try:
        cars = runtime.inventory.list_all_cars()
    except Exception:
        cars = []
    matches = [c for c in cars if c.id == clean_id or getattr(c, "source_id", "") == clean_id]
    if len(matches) > 1:
        branches = {_car_branch(c).lower() for c in matches if _car_branch(c)}
        if len(branches) > 1:
            raise ValueError(f"Conflicting branch locations found for vehicle '{clean_id}'.")
    if matches:
        return matches[0]
    yc = runtime.repo.get_yard_car(runtime.config.client_id, clean_id)
    if yc:
        return yard_car_to_car(yc)
    return None


@router.get("/inventory/eligible")
def api_eligible_inventory(
    request: Request, client_id: str, q: str = "", page: int = 1, page_size: int = 250
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    if ctx.role not in ("admin", "marketing_manager"):
        raise HTTPException(403, "Only Admin and Marketing Managers can search vehicles for assignment.")
    try:
        cars = runtime.inventory.list_all_cars()
    except Exception as exc:
        raise HTTPException(502, f"Inventory unavailable: {exc}") from exc
    needle = q.strip().lower()
    items: list[dict[str, Any]] = []
    exec_cache: dict[str, list[dict[str, Any]]] = {}
    bm_cache: dict[str, dict[str, Any] | None] = {}
    for c in cars:
        if (c.status or "available").lower() != "available":
            continue
        branch_name = _car_branch(c)
        if not branch_name:
            continue
        title = _car_title(c)
        if needle:
            hay = f"{c.id} {title} {c.variant} {branch_name} {c.fuel}".lower()
            if needle not in hay:
                continue
        bkey = branch_name.lower()
        if bkey not in exec_cache:
            exec_cache[bkey] = runtime.repo.list_eligible_executives_for_branch(client_id, branch_name=branch_name)
            bm_cache[bkey] = runtime.repo.get_branch_manager_for_branch(client_id, branch_name=branch_name)
        vid = (getattr(c, "source_id", "") or c.id).strip()
        items.append({
            "vehicle_id": vid,
            "title": title,
            "make": c.make,
            "model": c.model,
            "variant": c.variant,
            "year": c.year,
            "fuel": c.fuel,
            "transmission": c.transmission,
            "price": c.price,
            "price_text": format_lakh(c.price),
            "status": c.status,
            "branch": branch_name,
            "eligible_executives": exec_cache[bkey],
            "branch_manager": bm_cache[bkey],
        })
    items.sort(key=lambda it: (0 if str(it["vehicle_id"]).startswith("YD-") or not str(it["vehicle_id"]).startswith("TC-") else 1, it["branch"], it["title"]))
    total = len(items)
    psize = max(1, min(page_size, 250))
    total_pages = max(1, -(-total // psize))
    cur_page = min(max(page, 1), total_pages)
    return _json_val({
        "vehicles": items[(cur_page - 1) * psize:cur_page * psize],
        "total": total,
        "page": cur_page,
        "page_size": psize,
        "total_pages": total_pages,
    })


@router.get("/opportunities/check-duplicate")
def api_check_duplicate_opportunity(request: Request, client_id: str, phone: str, vehicle_id: str):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    if ctx.role not in ("admin", "marketing_manager"):
        raise HTTPException(403, "Forbidden")
    try:
        norm_p = normalize_phone(phone) or phone.strip()
        return _json_val(runtime.repo.check_duplicate_opportunity(ctx, client_id, norm_p, vehicle_id.strip()))
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc


class _AssignHotLeadBody(BaseModel):
    conversation_key: str = ""
    phone: str = ""
    customer_name: str = ""
    source_number_id: str = ""
    vehicle_id: str
    target_exec_username: str
    requirements_text: str = ""
    conversation_summary: str = ""
    notes: str = ""
    idempotency_key: str = ""
    expected_branch: str = ""


@router.post("/opportunities/assign-hot")
def api_assign_hot_lead(request: Request, client_id: str, body: _AssignHotLeadBody):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    if ctx.role not in ("admin", "marketing_manager"):
        raise HTTPException(403, "Only Marketing Managers or Admin can assign hot leads.")

    from app.settings import get_settings

    inbox = InboxService(runtime, get_settings().session_secret)
    phone = (body.phone or "").strip()
    if body.conversation_key:
        try:
            phone = inbox._require_phone(body.conversation_key, user)
        except PermissionDeniedError as exc:
            raise HTTPException(403, str(exc)) from exc
        except DashboardError as exc:
            raise HTTPException(404, str(exc)) from exc
    else:
        phone = normalize_phone(phone) or phone
    if not phone:
        raise HTTPException(400, "Customer phone or conversation_key is required.")

    cust = runtime.repo.get_customer(client_id, phone)
    source_nid = (body.source_number_id or (cust.number_id if cust else "") or "").strip()
    if ctx.role == "marketing_manager":
        # Marketing manager cannot spoof or override source_number_id outside their assigned inbox
        if not source_nid or source_nid not in ctx.assigned_number_ids:
            raise HTTPException(403, "Not authorized to assign leads from this WhatsApp number.")

    try:
        car = _resolve_live_vehicle(runtime, body.vehicle_id)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    if car is None:
        raise HTTPException(404, "Selected vehicle not found in inventory.")

    actual_branch = _car_branch(car)
    if not actual_branch:
        raise HTTPException(409, "Selected vehicle does not have a valid physical branch location.")
    if body.expected_branch and body.expected_branch.strip().lower() != actual_branch.lower():
        raise HTTPException(
            409,
            f"Vehicle branch changed to '{actual_branch}' (was '{body.expected_branch}'). Please refresh executives.",
        )

    title = _car_title(car)
    vid = (getattr(car, "source_id", "") or car.id).strip()
    try:
        opp = runtime.repo.assign_hot_lead_from_conversation(
            ctx,
            client_id=client_id,
            phone=phone,
            customer_name=body.customer_name,
            source_number_id=source_nid,
            vehicle_id=vid,
            vehicle_title=title,
            vehicle_price=car.price,
            vehicle_branch_name=actual_branch,
            vehicle_status=car.status or "available",
            target_exec_username=body.target_exec_username,
            requirements_text=body.requirements_text,
            conversation_summary=body.conversation_summary,
            notes=body.notes,
            idempotency_key=body.idempotency_key,
            now=runtime.clock.now(),
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except DuplicateOpportunityError as exc:
        raise HTTPException(409, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _json_val({"opportunity": opp})


@router.get("/opportunities")
def api_list_opportunities(
    request: Request,
    client_id: str,
    status: str = "",
    branch_id: str = "",
    exec_username: str = "",
    mm_username: str = "",
    vehicle_id: str = "",
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    items = runtime.repo.list_opportunities_enriched(
        ctx, client_id, status=status, branch_id=branch_id,
        exec_username=exec_username, mm_username=mm_username, vehicle_id=vehicle_id,
    )
    return _json_val({"opportunities": items})


@router.get("/opportunities/{lead_id}")
def api_get_opportunity(request: Request, client_id: str, lead_id: str):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    detail = runtime.repo.get_opportunity_detail(ctx, client_id, lead_id)
    if not detail:
        raise HTTPException(404, "Opportunity not found.")
    return _json_val(detail)


class _ReassignOppBody(BaseModel):
    target_exec_username: str
    reason: str


@router.post("/opportunities/{lead_id}/reassign")
def api_reassign_opportunity(request: Request, client_id: str, lead_id: str, body: _ReassignOppBody):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    if not (body.reason or "").strip():
        raise HTTPException(400, "Reason is required for lead reassignment.")
    try:
        opp = runtime.repo.assign_sales_opportunity(
            ctx,
            client_id=client_id,
            lead_id=lead_id,
            vehicle_id="",
            target_exec_username=body.target_exec_username.strip().lower(),
            reason=body.reason.strip(),
            now=runtime.clock.now(),
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    return _json_val({"opportunity": opp})


@router.get("/notifications")
def api_list_notifications(
    request: Request,
    client_id: str,
    status: str = "all",
    kind: str = "",
    date_from: str = "",
    date_to: str = "",
    page: int = 1,
    page_size: int = 25,
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    res = runtime.repo.list_notifications_paginated(
        ctx,
        client_id,
        status=status,
        kind=kind,
        date_from=date_from,
        date_to=date_to,
        page=page,
        page_size=page_size,
    )
    return _json_val(res)


@router.post("/notifications/read-all")
def api_mark_all_notifications_read(request: Request, client_id: str):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    updated = runtime.repo.mark_all_notifications_read(ctx, client_id)
    return _json_val({"ok": True, "updated": updated})


@router.post("/notifications/{notification_id}/read")
def api_mark_notification_read(request: Request, client_id: str, notification_id: str):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        ok = runtime.repo.mark_notification_read(ctx, client_id, notification_id)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    return _json_val({"ok": ok})


@router.get("/notifications/summary")
def api_notifications_summary(request: Request, client_id: str):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    items = runtime.repo.list_notifications_scoped(ctx, client_id)
    unread = sum(1 for n in items if not int(n.get("is_read") or 0))
    return _json_val({"unread_count": unread, "items": items[:10]})


@router.get("/notifications/stream")
async def api_notifications_stream(
    request: Request,
    client_id: str,
    last_event_id: int | None = None,
    once: int = 0,
):
    _, _, initial_user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    bus = getattr(request.app.state.runtime, "events", None)
    header_id = request.headers.get("last-event-id")
    if last_event_id is None and header_id and header_id.isdigit():
        last_event_id = int(header_id)

    async def _stream():
        # Initial reconciliation frame
        try:
            _, _, live_user = _api_current(request, client_id)
        except HTTPException:
            return
        ctx = _auth_ctx(runtime, live_user)
        items = runtime.repo.list_notifications_scoped(ctx, client_id)
        unread = sum(1 for n in items if not int(n.get("is_read") or 0))
        init_payload = json.dumps({"type": "notification_sync", "unread_count": unread}, ensure_ascii=False)
        yield f"event: notification_sync\ndata: {init_payload}\n\n"
        if once or bus is None:
            return
        async for chunk in bus.stream(
            client_id,
            last_event_id=last_event_id,
            is_disconnected=request.is_disconnected,
            once=False,
        ):
            # Re-validate session revocation, auth_version, active status, and role on every frame
            try:
                _, _, cur_user = _api_current(request, client_id)
            except HTTPException:
                break
            if normalize_role(cur_user.role) != normalize_role(initial_user.role) or cur_user.branch_id != initial_user.branch_id:
                break
            cur_ctx = _auth_ctx(runtime, cur_user)
            cur_items = runtime.repo.list_notifications_scoped(cur_ctx, client_id)
            cur_unread = sum(1 for n in cur_items if not int(n.get("is_read") or 0))
            sync_payload = json.dumps({"type": "notification_sync", "unread_count": cur_unread}, ensure_ascii=False)
            yield f"event: notification_sync\ndata: {sync_payload}\n\n"

    return StreamingResponse(
        _stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store, no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/search")
def api_global_search(
    request: Request,
    client_id: str,
    q: str = "",
    limit_per_group: int = 8,
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        result = runtime.repo.global_search_scoped(
            ctx, client_id, q=q, limit_per_group=limit_per_group
        )
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    return _json_val(result)


# --- Phase 6: Branch Manager Operational Endpoints ---


@router.get("/branch/overview")
def api_branch_overview(
    request: Request,
    client_id: str,
    branch_id: str = "",
    date_from: str = "",
    date_to: str = "",
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        data = runtime.repo.get_branch_overview(
            ctx,
            client_id,
            runtime_inventory=runtime.inventory,
            branch_id=branch_id,
            date_from=date_from,
            date_to=date_to,
            now=runtime.clock.now(),
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    return _json_val(data)


@router.get("/branch/opportunities")
def api_branch_opportunities(
    request: Request,
    client_id: str,
    branch_id: str = "",
    search: str = "",
    priority: str = "",
    status: str = "",
    exec_username: str = "",
    mm_username: str = "",
    date_from: str = "",
    date_to: str = "",
    conversion_status: str = "",
    page: int = 1,
    page_size: int = 25,
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        data = runtime.repo.list_branch_opportunities_paginated(
            ctx,
            client_id,
            branch_id=branch_id,
            search=search,
            priority=priority,
            status=status,
            exec_username=exec_username,
            mm_username=mm_username,
            date_from=date_from,
            date_to=date_to,
            conversion_status=conversion_status,
            page=page,
            page_size=page_size,
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    return _json_val(data)


@router.get("/branch/opportunities/export")
def api_branch_opportunities_export(
    request: Request,
    client_id: str,
    format: str = "csv",
    branch_id: str = "",
    search: str = "",
    priority: str = "",
    status: str = "",
    exec_username: str = "",
    mm_username: str = "",
    date_from: str = "",
    date_to: str = "",
):
    from app.dashboard.exports import mask_phone, stream_export_response

    service, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        res = runtime.repo.list_branch_opportunities_paginated(
            ctx,
            client_id,
            branch_id=branch_id,
            search=search,
            priority=priority,
            status=status,
            exec_username=exec_username,
            mm_username=mm_username,
            date_from=date_from,
            date_to=date_to,
            page=1,
            page_size=5000,
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc

    full_phone = AuthPolicy.can_export_full_phone(ctx, client_id)

    def _rows():
        for o in res["opportunities"]:
            ph = o.get("phone") or ""
            yield [
                o["lead_id"],
                o.get("customer_name") or "",
                ph if full_phone else mask_phone(ph),
                o.get("vehicle_title") or "",
                o.get("vehicle_id") or "",
                o.get("branch_name") or "",
                o.get("priority") or "",
                o.get("status") or "",
                o.get("original_mm_name") or "",
                o.get("initial_exec_name") or "",
                o.get("current_exec_name") or "",
                o.get("assigned_at") or "",
                o.get("conversion_status") or "",
            ]

    return stream_export_response(
        filename=f"{client_id}-branch-opportunities",
        fmt=format,
        headers=[
            "Opportunity ID", "Customer", "Phone", "Vehicle", "Vehicle ID",
            "Branch", "Priority", "Status", "Forwarding MM", "Initial Exec",
            "Current Exec", "Assigned At", "Conversion Status",
        ],
        rows_iter=_rows(),
        on_complete=lambda n: service.record_export_audit(
            user, what="branch_opportunities", fmt=format,
            filters=f"branch={res['branch_name']}&status={status}&priority={priority}", row_count=n,
        ),
    )


@router.get("/branch/activity")
def api_branch_activity(
    request: Request,
    client_id: str,
    branch_id: str = "",
    date_from: str = "",
    date_to: str = "",
    limit: int = 50,
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        items = runtime.repo.list_branch_activity_feed(
            ctx, client_id, branch_id=branch_id, date_from=date_from, date_to=date_to, limit=limit
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    return _json_val({"activity": items})


@router.get("/branch/executives")
def api_branch_executives(request: Request, client_id: str, branch_id: str = ""):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        items = runtime.repo.list_branch_executives_workload(ctx, client_id, branch_id=branch_id)
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    return _json_val({"executives": items})


@router.get("/branch/inventory")
def api_branch_inventory(
    request: Request,
    client_id: str,
    branch_id: str = "",
    q: str = "",
    status: str = "",
    page: int = 1,
    page_size: int = 25,
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        data = runtime.repo.list_branch_inventory(
            ctx,
            client_id,
            runtime_inventory=runtime.inventory,
            branch_id=branch_id,
            q=q,
            status=status,
            page=page,
            page_size=page_size,
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    plates = _app_plates(runtime)  # the car number for staff (user, 2026-12-31)
    list_yard = getattr(runtime.repo, "list_yard_cars", None)
    yard_plates = {yc.car_id: yc.reg_no for yc in list_yard(client_id)} if list_yard else {}
    for it in data.get("items", []):
        raw = yard_plates.get(it["vehicle_id"], "") if it.get("source") == "yard" else plates.get(it["vehicle_id"], "")
        it["reg_no"] = format_plate(raw) or (raw or "")
    return _json_val(data)


@router.get("/branch/reports")
def api_branch_reports(
    request: Request,
    client_id: str,
    branch_id: str = "",
    date_from: str = "",
    date_to: str = "",
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        data = runtime.repo.get_branch_reports(
            ctx, client_id, branch_id=branch_id, date_from=date_from, date_to=date_to
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    return _json_val(data)


@router.get("/branch/reports/export")
def api_branch_reports_export(
    request: Request,
    client_id: str,
    table: str = "opportunities_by_status",
    format: str = "csv",
    branch_id: str = "",
    date_from: str = "",
    date_to: str = "",
):
    from app.dashboard.exports import stream_export_response

    service, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        data = runtime.repo.get_branch_reports(
            ctx, client_id, branch_id=branch_id, date_from=date_from, date_to=date_to
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc

    headers_map = {
        "opportunities_by_priority": ["Priority", "Count"],
        "opportunities_by_status": ["Status", "Count"],
        "assignments_by_mm": ["Marketing Manager", "Assignments"],
        "assignments_by_exec": ["Sales Executive", "Assigned"],
        "executive_workload": ["Executive", "Active Opportunities", "Hot Opportunities", "Verified Conversions"],
        "assignment_activity_over_time": ["Date", "Assignments"],
        "verified_conversions": ["Sale ID", "Opportunity ID", "Vehicle ID", "Value (INR)", "Verified At"],
        "lost_opportunities": ["Opportunity ID", "Customer", "Vehicle", "Notes", "Date"],
    }
    if table not in headers_map:
        raise HTTPException(400, "Unknown branch report table.")
    return stream_export_response(
        filename=f"{client_id}-branch-report-{table}",
        fmt=format,
        headers=headers_map[table],
        rows_iter=iter(data[table]),
        on_complete=lambda n: service.record_export_audit(
            user, what=f"branch_report:{table}", fmt=format,
            filters=f"branch={data['branch_name']}&date_from={date_from}&date_to={date_to}", row_count=n,
        ),
    )


@router.get("/qualifications/summary")
def api_qualification_summary(request: Request, client_id: str):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        return _json_val(runtime.repo.get_mm_dashboard_summary(ctx, client_id))
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc


@router.get("/qualifications")
def api_list_qualifications(
    request: Request,
    client_id: str,
    number_id: str = "",
    temperature: str = "",
    source: str = "",
    review_state: str = "",
    search: str = "",
    date_from: str = "",
    date_to: str = "",
    assigned_state: str = "",
    human_attention: str = "",
    ai_state: str = "",
    page: int = 1,
    page_size: int = 25,
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    if ctx.role not in ("admin", "marketing_manager"):
        raise HTTPException(403, "Only Admin and Marketing Managers can view the AI lead qualification queue.")
    if number_id and not AuthPolicy.can_access_whatsapp_inbox(ctx, client_id, number_id):
        raise HTTPException(403, "Not authorized to access this WhatsApp account.")
    res = runtime.repo.list_qualifications_enriched_paginated(
        ctx,
        client_id,
        number_id=number_id,
        temperature=temperature,
        source=source,
        review_state=review_state,
        search=search,
        date_from=date_from,
        date_to=date_to,
        assigned_state=assigned_state,
        human_attention=human_attention,
        ai_state=ai_state,
        page=page,
        page_size=page_size,
    )
    return _json_val({
        "qualifications": res["items"],
        "total": res["total"],
        "page": res["page"],
        "page_size": res["page_size"],
        "total_pages": res["total_pages"],
    })


@router.get("/qualifications/{qualification_id}")
def api_get_qualification_detail(request: Request, client_id: str, qualification_id: str):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    if ctx.role not in ("admin", "marketing_manager"):
        raise HTTPException(403, "Only Admin and Marketing Managers can view qualification details.")
    detail = runtime.repo.get_qualification_detail(ctx, client_id, qualification_id)
    if not detail:
        raise HTTPException(404, "Qualification not found.")
    return _json_val(detail)


class _ReviewQualBody(BaseModel):
    review_state: str = "reviewed"


@router.post("/qualifications/{qualification_id}/review")
def api_review_qualification(request: Request, client_id: str, qualification_id: str, body: _ReviewQualBody):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        qual = runtime.repo.mark_qualification_reviewed(
            ctx,
            client_id,
            qualification_id,
            review_state=body.review_state.strip().lower(),
            now=runtime.clock.now(),
        )
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _json_val({"qualification": qual})


class _OverrideQualBody(BaseModel):
    number_id: str
    phone: str
    temperature: str
    reason: str = ""
    interested_vehicle_id: str = ""


@router.post("/qualifications/override")
def api_override_qualification(request: Request, client_id: str, body: _OverrideQualBody):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    if not (body.reason or "").strip():
        raise HTTPException(400, "Override reason is required.")
    try:
        qual = runtime.repo.override_conversation_qualification(
            ctx,
            client_id,
            body.number_id.strip(),
            normalize_phone(body.phone) or body.phone.strip(),
            temperature=body.temperature.strip().lower(),
            reason=body.reason,
            interested_vehicle_id=body.interested_vehicle_id.strip(),
            now=runtime.clock.now(),
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _json_val({"qualification": qual})


# --- Phase 7: Sales Executive CRM, Follow-ups, Appointments & Activity ---


@router.get("/exec/dashboard")
def api_exec_dashboard(
    request: Request,
    client_id: str,
    date_from: str = "",
    date_to: str = "",
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        data = runtime.repo.get_exec_dashboard_summary(
            ctx, client_id, date_from=date_from, date_to=date_to, now=runtime.clock.now()
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    return _json_val(data)


@router.get("/exec/opportunities")
def api_exec_opportunities(
    request: Request,
    client_id: str,
    search: str = "",
    priority: str = "",
    status: str = "",
    date_from: str = "",
    date_to: str = "",
    page: int = 1,
    page_size: int = 25,
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        data = runtime.repo.list_exec_opportunities_paginated(
            ctx, client_id, search=search, priority=priority, status=status,
            date_from=date_from, date_to=date_to, page=page, page_size=page_size,
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    return _json_val(data)


class _ContactLogBody(BaseModel):
    contact_method: str = "phone_call"
    contact_outcome: str
    notes: str = ""
    idempotency_key: str = ""


@router.post("/opportunities/{lead_id}/contact")
def api_log_opportunity_contact(
    request: Request, client_id: str, lead_id: str, body: _ContactLogBody
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        act = runtime.repo.log_opportunity_contact(
            ctx, client_id, lead_id,
            contact_method=body.contact_method,
            contact_outcome=body.contact_outcome,
            notes=body.notes,
            idempotency_key=body.idempotency_key,
            now=runtime.clock.now(),
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _json_val({"activity": act})


class _NoteOrNegBody(BaseModel):
    activity_type: str = "note"
    summary: str
    details: dict[str, Any] = {}
    idempotency_key: str = ""


@router.post("/opportunities/{lead_id}/notes")
def api_record_opportunity_note(
    request: Request, client_id: str, lead_id: str, body: _NoteOrNegBody
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        act = runtime.repo.record_opportunity_note_or_negotiation(
            ctx, client_id, lead_id,
            activity_type=body.activity_type,
            summary=body.summary,
            details=body.details,
            idempotency_key=body.idempotency_key,
            now=runtime.clock.now(),
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _json_val({"activity": act})


class _LifecycleBody(BaseModel):
    status: str
    notes: str = ""


@router.post("/opportunities/{lead_id}/lifecycle")
def api_update_opportunity_lifecycle(
    request: Request, client_id: str, lead_id: str, body: _LifecycleBody
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        opp = runtime.repo.update_opportunity_lifecycle(
            ctx, client_id, lead_id, new_status=body.status, notes=body.notes, now=runtime.clock.now()
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _json_val({"opportunity": opp})


@router.get("/followups")
def api_list_followups(
    request: Request,
    client_id: str,
    bucket: str = "",
    search: str = "",
    priority: str = "",
    followup_type: str = "",
    date_from: str = "",
    date_to: str = "",
    page: int = 1,
    page_size: int = 25,
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        data = runtime.repo.list_followups_scoped(
            ctx, client_id, bucket=bucket, search=search, priority=priority,
            followup_type=followup_type, date_from=date_from, date_to=date_to,
            page=page, page_size=page_size, now=runtime.clock.now(),
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    return _json_val(data)


class _CreateFollowupBody(BaseModel):
    due_at: str
    followup_type: str = "call"
    purpose: str
    notes: str = ""
    idempotency_key: str = ""


@router.post("/opportunities/{lead_id}/followups")
def api_create_followup(
    request: Request, client_id: str, lead_id: str, body: _CreateFollowupBody
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        fu = runtime.repo.create_opportunity_followup(
            ctx, client_id, lead_id,
            due_at=body.due_at, followup_type=body.followup_type,
            purpose=body.purpose, notes=body.notes,
            idempotency_key=body.idempotency_key, now=runtime.clock.now(),
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _json_val({"followup": fu})


class _CompleteFollowupBody(BaseModel):
    outcome_notes: str = ""


@router.post("/followups/{followup_id}/complete")
def api_complete_followup(
    request: Request, client_id: str, followup_id: str, body: _CompleteFollowupBody
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        fu = runtime.repo.complete_opportunity_followup(
            ctx, client_id, followup_id, outcome_notes=body.outcome_notes, now=runtime.clock.now()
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _json_val({"followup": fu})


class _RescheduleFollowupBody(BaseModel):
    new_due_at: str
    reason: str = ""


@router.post("/followups/{followup_id}/reschedule")
def api_reschedule_followup(
    request: Request, client_id: str, followup_id: str, body: _RescheduleFollowupBody
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        fu = runtime.repo.reschedule_opportunity_followup(
            ctx, client_id, followup_id, new_due_at=body.new_due_at, reason=body.reason, now=runtime.clock.now()
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _json_val({"followup": fu})


@router.post("/followups/{followup_id}/cancel")
def api_cancel_followup(
    request: Request, client_id: str, followup_id: str, body: _ReasonBody
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        fu = runtime.repo.cancel_opportunity_followup(
            ctx, client_id, followup_id, reason=body.reason, now=runtime.clock.now()
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _json_val({"followup": fu})


@router.get("/appointments")
def api_list_appointments(
    request: Request,
    client_id: str,
    bucket: str = "",
    appointment_type: str = "",
    status: str = "",
    date_from: str = "",
    date_to: str = "",
    page: int = 1,
    page_size: int = 25,
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        data = runtime.repo.list_appointments_scoped(
            ctx, client_id, bucket=bucket, appointment_type=appointment_type,
            status=status, date_from=date_from, date_to=date_to,
            page=page, page_size=page_size, now=runtime.clock.now(),
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    return _json_val(data)


class _CreateApptBody(BaseModel):
    appointment_type: str
    scheduled_at: str
    vehicle_id: str = ""
    notes: str = ""
    idempotency_key: str = ""


@router.post("/opportunities/{lead_id}/appointments")
def api_create_appointment(
    request: Request, client_id: str, lead_id: str, body: _CreateApptBody
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        ap = runtime.repo.create_opportunity_appointment(
            ctx, client_id, lead_id,
            appointment_type=body.appointment_type, scheduled_at=body.scheduled_at,
            vehicle_id=body.vehicle_id, notes=body.notes,
            idempotency_key=body.idempotency_key, runtime_inventory=runtime.inventory,
            now=runtime.clock.now(),
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _json_val({"appointment": ap})


class _ApptActionBody(BaseModel):
    action: str
    scheduled_at: str = ""
    outcome_notes: str = ""
    reason: str = ""


@router.post("/appointments/{appointment_id}/action")
def api_appointment_action(
    request: Request, client_id: str, appointment_id: str, body: _ApptActionBody
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        ap = runtime.repo.update_opportunity_appointment(
            ctx, client_id, appointment_id,
            action=body.action, scheduled_at=body.scheduled_at,
            outcome_notes=body.outcome_notes, reason=body.reason,
            now=runtime.clock.now(),
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _json_val({"appointment": ap})


# --- Phase 8: Support, Appointment Responsibility, Closure, Reopening & WhatsApp Assistance ---


@router.get("/support")
def api_list_support(
    request: Request,
    client_id: str,
    status: str = "",
    priority: str = "",
    category: str = "",
    exec_username: str = "",
    search: str = "",
    date_from: str = "",
    date_to: str = "",
    page: int = 1,
    page_size: int = 25,
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        data = runtime.repo.list_support_requests_paginated(
            ctx, client_id, status=status, priority=priority, category=category,
            exec_username=exec_username, search=search, date_from=date_from,
            date_to=date_to, page=page, page_size=page_size,
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    return _json_val(data)


class _CreateSupportBody(BaseModel):
    category: str
    subject: str
    description: str
    priority: str = "normal"
    idempotency_key: str = ""


@router.post("/opportunities/{lead_id}/support")
def api_create_support(
    request: Request, client_id: str, lead_id: str, body: _CreateSupportBody
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        req = runtime.repo.create_support_request(
            ctx, client_id, lead_id,
            category=body.category, subject=body.subject, description=body.description,
            priority=body.priority, idempotency_key=body.idempotency_key,
            now=runtime.clock.now(),
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _json_val({"request": req})


@router.get("/support/{request_id}")
def api_support_detail(request: Request, client_id: str, request_id: str):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        det = runtime.repo.get_support_request_detail(ctx, client_id, request_id)
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    if not det:
        raise HTTPException(404, "Support request not found.")
    return _json_val(det)


class _SupportRespondBody(BaseModel):
    message: str
    response_type: str = "response"
    new_status: str = ""


@router.post("/support/{request_id}/respond")
def api_respond_support(
    request: Request, client_id: str, request_id: str, body: _SupportRespondBody
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        req = runtime.repo.respond_to_support_request(
            ctx, client_id, request_id,
            message=body.message, response_type=body.response_type,
            new_status=body.new_status, now=runtime.clock.now(),
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _json_val({"request": req})


@router.get("/appointments/pending-review")
def api_pending_appointment_reviews(request: Request, client_id: str, branch_id: str = ""):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        items = runtime.repo.list_pending_appointment_reviews(ctx, client_id, branch_id=branch_id)
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    return _json_val({"appointments": items})


class _ConfirmRespBody(BaseModel):
    expected_exec_employee_id: str = ""
    notes: str = ""


@router.post("/appointments/{appointment_id}/confirm-responsibility")
def api_confirm_appointment_responsibility(
    request: Request, client_id: str, appointment_id: str, body: _ConfirmRespBody
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        ap = runtime.repo.confirm_appointment_responsibility(
            ctx, client_id, appointment_id,
            expected_exec_employee_id=body.expected_exec_employee_id,
            notes=body.notes, now=runtime.clock.now(),
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _json_val({"appointment": ap})


@router.get("/closures")
def api_list_closures(request: Request, client_id: str, status: str = ""):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        items = runtime.repo.list_closure_requests_scoped(ctx, client_id, status=status)
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    return _json_val({"closures": items})


class _ClosureReqBody(BaseModel):
    requested_outcome: str
    reason: str


@router.post("/opportunities/{lead_id}/closure-request")
def api_request_closure(
    request: Request, client_id: str, lead_id: str, body: _ClosureReqBody
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        cr = runtime.repo.request_opportunity_closure(
            ctx, client_id, lead_id,
            requested_outcome=body.requested_outcome, reason=body.reason, now=runtime.clock.now(),
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _json_val({"closure": cr})


class _ClosureDecideBody(BaseModel):
    decision: str
    reason: str


@router.post("/closures/{closure_id}/decide")
def api_decide_closure(
    request: Request, client_id: str, closure_id: str, body: _ClosureDecideBody
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        cr = runtime.repo.decide_closure_request(
            ctx, client_id, closure_id,
            decision=body.decision, reason=body.reason, now=runtime.clock.now(),
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _json_val({"closure": cr})


@router.post("/opportunities/{lead_id}/reopen")
def api_reopen_opportunity(
    request: Request, client_id: str, lead_id: str, body: _ReasonBody
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        opp = runtime.repo.reopen_closed_opportunity(
            ctx, client_id, lead_id, reason=body.reason, now=runtime.clock.now(),
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _json_val({"opportunity": opp})


@router.get("/whatsapp-assistance")
def api_list_whatsapp_assistance(request: Request, client_id: str, status: str = ""):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        items = runtime.repo.list_whatsapp_assistance_scoped(ctx, client_id, status=status)
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    return _json_val({"assistance_requests": items})


class _WaAssistBody(BaseModel):
    reason: str
    requested_action: str = ""
    idempotency_key: str = ""


@router.post("/opportunities/{lead_id}/whatsapp-assistance")
def api_create_whatsapp_assistance(
    request: Request, client_id: str, lead_id: str, body: _WaAssistBody
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        req = runtime.repo.create_whatsapp_assistance_request(
            ctx, client_id, lead_id,
            reason=body.reason, requested_action=body.requested_action,
            idempotency_key=body.idempotency_key, now=runtime.clock.now(),
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _json_val({"assistance_request": req})


class _WaAssistStatusBody(BaseModel):
    status: str
    resolution_notes: str = ""


@router.post("/whatsapp-assistance/{assistance_id}/status")
def api_update_whatsapp_assistance_status(
    request: Request, client_id: str, assistance_id: str, body: _WaAssistStatusBody
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        req = runtime.repo.update_whatsapp_assistance_status(
            ctx, client_id, assistance_id,
            status=body.status, resolution_notes=body.resolution_notes,
            now=runtime.clock.now(),
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _json_val({"assistance_request": req})


# ── Phase 9A: Canonical Sale Submission, Immediate Sold & BM Verification ──


class _SaleSubmitBody(BaseModel):
    vehicle_id: str
    sale_date: str
    actual_sale_amount_paise: int | None = None
    external_reference: str = ""
    notes: str = ""
    replacement_reason: str = ""
    idempotency_key: str = ""


class _SaleVerifyBody(BaseModel):
    note: str = ""


class _SaleRejectBody(BaseModel):
    reason: str


class _SaleResubmitBody(BaseModel):
    sale_date: str = ""
    actual_sale_amount_paise: int | None = None
    external_reference: str = ""
    notes: str = ""
    vehicle_id: str = ""
    idempotency_key: str = ""


@router.get("/opportunities/{lead_id}/eligible-vehicles")
def api_list_eligible_replacement_vehicles(
    request: Request,
    client_id: str,
    lead_id: str,
    q: str = "",
    page: int = 1,
    page_size: int = 20,
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        data = runtime.repo.list_eligible_replacement_vehicles(
            ctx, client_id, lead_id,
            runtime_inventory=runtime.inventory,
            q=q, page=page, page_size=page_size,
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    return _json_val(data)


@router.post("/opportunities/{lead_id}/sales/submit")
def api_submit_canonical_sale(
    request: Request, client_id: str, lead_id: str, body: _SaleSubmitBody
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        sale = runtime.repo.submit_canonical_sale(
            ctx, client_id, lead_id,
            vehicle_id=body.vehicle_id,
            sale_date=body.sale_date,
            actual_sale_amount_paise=body.actual_sale_amount_paise,
            external_reference=body.external_reference,
            notes=body.notes,
            replacement_reason=body.replacement_reason,
            idempotency_key=body.idempotency_key,
            runtime_inventory=runtime.inventory,
            now=runtime.clock.now(),
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _json_val({"sale": sale})


@router.get("/sales")
def api_list_sales(
    request: Request,
    client_id: str,
    status: str = "",
    branch_id: str = "",
    exec_id: str = "",
    q: str = "",
    page: int = 1,
    page_size: int = 25,
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        data = runtime.repo.list_sales_scoped(
            ctx, client_id,
            status=status, branch_id=branch_id, exec_id=exec_id, q=q,
            page=page, page_size=page_size,
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    return _json_val(data)


@router.get("/sales/{sale_id}")
def api_get_sale_detail(request: Request, client_id: str, sale_id: str):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        sale = runtime.repo.get_sale_detail(ctx, client_id, sale_id)
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    return _json_val({"sale": sale})


@router.post("/sales/{sale_id}/verify")
def api_verify_canonical_sale(
    request: Request, client_id: str, sale_id: str, body: _SaleVerifyBody | None = None
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        sale = runtime.repo.verify_canonical_sale(
            ctx, client_id, sale_id,
            note=body.note if body else "",
            now=runtime.clock.now(),
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _json_val({"sale": sale})


@router.post("/sales/{sale_id}/reject")
def api_reject_canonical_sale(
    request: Request, client_id: str, sale_id: str, body: _SaleRejectBody
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        sale = runtime.repo.reject_canonical_sale(
            ctx, client_id, sale_id,
            reason=body.reason,
            now=runtime.clock.now(),
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _json_val({"sale": sale})


@router.post("/sales/{sale_id}/resubmit")
def api_resubmit_canonical_sale(
    request: Request, client_id: str, sale_id: str, body: _SaleResubmitBody
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        sale = runtime.repo.resubmit_canonical_sale(
            ctx, client_id, sale_id,
            sale_date=body.sale_date,
            actual_sale_amount_paise=body.actual_sale_amount_paise,
            external_reference=body.external_reference,
            notes=body.notes,
            vehicle_id=body.vehicle_id,
            idempotency_key=body.idempotency_key,
            now=runtime.clock.now(),
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _json_val({"sale": sale})


# ── Phase 10: Admin BI, Employee Performance, AI Analytics, Operational Alerts & Audit ──


@router.get("/analytics/overview")
def api_analytics_overview(
    request: Request,
    client_id: str,
    preset: str = "last_30_days",
    date_from: str = "",
    date_to: str = "",
    branch_id: str = "",
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        data = runtime.repo.get_analytics_overview(
            ctx, client_id,
            preset=preset, date_from=date_from, date_to=date_to, branch_id=branch_id,
            runtime_inventory=runtime.inventory, now=runtime.clock.now(),
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _json_val(data)


@router.get("/analytics/branches")
def api_analytics_branches(
    request: Request,
    client_id: str,
    preset: str = "last_30_days",
    date_from: str = "",
    date_to: str = "",
    q: str = "",
    sort_by: str = "verified_sales",
    page: int = 1,
    page_size: int = 25,
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        data = runtime.repo.list_branch_analytics(
            ctx, client_id,
            preset=preset, date_from=date_from, date_to=date_to, q=q, sort_by=sort_by,
            page=page, page_size=page_size, runtime_inventory=runtime.inventory, now=runtime.clock.now(),
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _json_val(data)


@router.get("/analytics/branches/{branch_id}")
def api_analytics_branch_detail(
    request: Request,
    client_id: str,
    branch_id: str,
    preset: str = "last_30_days",
    date_from: str = "",
    date_to: str = "",
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        data = runtime.repo.get_branch_analytics_detail(
            ctx, client_id, branch_id,
            preset=preset, date_from=date_from, date_to=date_to,
            runtime_inventory=runtime.inventory, now=runtime.clock.now(),
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    return _json_val(data)


@router.get("/analytics/employees")
def api_analytics_employees(
    request: Request,
    client_id: str,
    role_filter: str = "",
    branch_id: str = "",
    preset: str = "last_30_days",
    date_from: str = "",
    date_to: str = "",
    q: str = "",
    page: int = 1,
    page_size: int = 50,
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        data = runtime.repo.list_employee_analytics(
            ctx, client_id,
            role_filter=role_filter, branch_id=branch_id,
            preset=preset, date_from=date_from, date_to=date_to, q=q,
            page=page, page_size=page_size, now=runtime.clock.now(),
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _json_val(data)


@router.get("/analytics/employees/{employee_id}")
def api_analytics_employee_detail(
    request: Request,
    client_id: str,
    employee_id: str,
    preset: str = "last_30_days",
    date_from: str = "",
    date_to: str = "",
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        data = runtime.repo.get_employee_analytics_detail(
            ctx, client_id, employee_id,
            preset=preset, date_from=date_from, date_to=date_to, now=runtime.clock.now(),
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    return _json_val(data)


@router.get("/analytics/me")
def api_analytics_me(
    request: Request,
    client_id: str,
    preset: str = "last_30_days",
    date_from: str = "",
    date_to: str = "",
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        data = runtime.repo.get_personal_analytics(
            ctx, client_id, preset=preset, date_from=date_from, date_to=date_to, now=runtime.clock.now(),
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _json_val(data)


@router.get("/analytics/conversions")
def api_analytics_conversions(
    request: Request,
    client_id: str,
    preset: str = "last_30_days",
    date_from: str = "",
    date_to: str = "",
    branch_id: str = "",
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        data = runtime.repo.get_conversion_analytics(
            ctx, client_id, preset=preset, date_from=date_from, date_to=date_to, branch_id=branch_id, now=runtime.clock.now(),
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _json_val(data)


@router.get("/analytics/inventory")
def api_analytics_inventory(request: Request, client_id: str, branch_id: str = ""):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        data = runtime.repo.get_inventory_analytics(
            ctx, client_id, branch_id=branch_id, runtime_inventory=runtime.inventory,
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    return _json_val(data)


@router.get("/analytics/whatsapp")
def api_analytics_whatsapp(
    request: Request,
    client_id: str,
    number_id: str = "",
    preset: str = "last_30_days",
    date_from: str = "",
    date_to: str = "",
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        data = runtime.repo.get_whatsapp_monitoring(
            ctx, client_id, number_id=number_id, preset=preset, date_from=date_from, date_to=date_to, now=runtime.clock.now(),
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _json_val(data)


@router.get("/analytics/ai")
def api_analytics_ai(
    request: Request,
    client_id: str,
    number_id: str = "",
    provider: str = "",
    model: str = "",
    preset: str = "last_30_days",
    date_from: str = "",
    date_to: str = "",
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        data = runtime.repo.get_ai_analytics(
            ctx, client_id,
            number_id=number_id, provider=provider, model=model,
            preset=preset, date_from=date_from, date_to=date_to, now=runtime.clock.now(),
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _json_val(data)


@router.get("/operational-alerts")
def api_list_operational_alerts(
    request: Request,
    client_id: str,
    status: str = "",
    category: str = "",
    page: int = 1,
    page_size: int = 25,
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        data = runtime.repo.list_operational_alerts_scoped(
            ctx, client_id, status=status, category=category, page=page, page_size=page_size,
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    return _json_val(data)


@router.post("/operational-alerts/{alert_id}/acknowledge")
def api_acknowledge_operational_alert(request: Request, client_id: str, alert_id: str):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        alert = runtime.repo.acknowledge_operational_alert(ctx, client_id, alert_id, now=runtime.clock.now())
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    return _json_val({"alert": alert})


@router.get("/audit-logs")
def api_list_audit_logs(
    request: Request,
    client_id: str,
    actor: str = "",
    action: str = "",
    branch_id: str = "",
    date_from: str = "",
    date_to: str = "",
    q: str = "",
    page: int = 1,
    page_size: int = 50,
):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        data = runtime.repo.list_audit_logs_scoped(
            ctx, client_id,
            actor=actor, action=action, branch_id=branch_id,
            date_from=date_from, date_to=date_to, q=q, page=page, page_size=page_size,
        )
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _json_val(data)


@router.get("/analytics/export")
def api_analytics_export(
    request: Request,
    client_id: str,
    dataset: str = "branches",
    format: str = "csv",
    preset: str = "last_30_days",
    date_from: str = "",
    date_to: str = "",
    branch_id: str = "",
    role_filter: str = "",
):
    from app.dashboard.exports import stream_export_response

    service, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    try:
        if dataset == "branches":
            res = runtime.repo.list_branch_analytics(
                ctx, client_id, preset=preset, date_from=date_from, date_to=date_to,
                page=1, page_size=100, runtime_inventory=runtime.inventory, now=runtime.clock.now(),
            )
            headers = ["Branch ID", "Branch Name", "Responsible BM", "Active Execs", "Active Opps", "Period Assignments", "Verified Sales", "Verified Amount (INR)", "Missing Amount Count", "Available Vehicles"]
            rows = [
                [
                    b["branch_id"], b["branch_name"],
                    (b.get("responsible_bm") or {}).get("name", ""),
                    b["active_executives"], b["current_assigned_opportunities"],
                    b["period_assignments"], b["verified_sales"],
                    round((b["verified_sale_amount_paise"] or 0) / 100, 2) if b["verified_sales"] else 0,
                    b["missing_amount_count"], b["available_vehicles"],
                ]
                for b in res["items"]
            ]
        elif dataset == "employees":
            if ctx.role in ("marketing_manager", "sales_executive"):
                if branch_id:
                    raise PermissionError("Forbidden")
                me_data = runtime.repo.get_personal_analytics(
                    ctx, client_id, preset=preset, date_from=date_from, date_to=date_to, now=runtime.clock.now(),
                )
                emp_items = [me_data]
            else:
                res = runtime.repo.list_employee_analytics(
                    ctx, client_id, role_filter=role_filter, branch_id=branch_id,
                    preset=preset, date_from=date_from, date_to=date_to,
                    page=1, page_size=100, now=runtime.clock.now(),
                )
                emp_items = res["items"]
            headers = ["Employee ID", "Name", "Role", "Branch", "Active", "Key Outcome Metric", "Verified Sales / Attributed"]
            rows = []
            for e in emp_items:
                m = e["metrics"]
                vs = m.get("verified_sales", m.get("attributed_verified_sales", m.get("sales_verified_by_bm", 0)))
                key_m = m.get("contact_attempts", m.get("unique_opportunities_forwarded", m.get("support_resolved", 0)))
                rows.append([e["employee_id"], e["name"], e["role"], e["branch_name"], e["active"], key_m, vs])
        elif dataset == "ai_providers":
            res = runtime.repo.get_ai_analytics(
                ctx, client_id, preset=preset, date_from=date_from, date_to=date_to, now=runtime.clock.now(),
            )
            headers = ["Provider", "Model", "Requests", "Success", "Failed", "Input Tokens", "Output Tokens", "Estimated Cost (USD)"]
            rows = [
                [
                    p["provider"], p["model"], p["requests"], p["success"], p["failed"],
                    p["input_tokens"], p["output_tokens"],
                    round(p["estimated_cost_usd_micros"] / 1_000_000, 6) if p["estimated_cost_usd_micros"] is not None else "Unknown",
                ]
                for p in res["providers"]
            ]
        elif dataset == "sales":
            from app.dashboard.exports import export_phone
            res = runtime.repo.list_sales_scoped(ctx, client_id, branch_id=branch_id, page=1, page_size=100)
            headers = ["Sale ID", "Lead ID", "Customer Phone", "Branch", "Vehicle ID", "Sale Date", "Status", "Amount (INR)", "Selling Exec", "Original MM"]
            rows = [
                [
                    s["sale_id"], s["lead_id"], export_phone(s.get("customer_phone") or "", user),
                    s["branch_name"], s["vehicle_id"], s["sale_date"], s["status"],
                    round(s["actual_sale_amount_paise"] / 100, 2) if s["actual_sale_amount_paise"] is not None else "Unknown",
                    s["selling_exec_name"], s["original_mm_name"],
                ]
                for s in res["items"]
            ]
        elif dataset == "operational_alerts":
            res = runtime.repo.list_operational_alerts_scoped(ctx, client_id, page=1, page_size=100)
            headers = ["Alert ID", "Category", "Severity", "Status", "Title", "Summary", "Branch ID", "Occurrences", "First Detected", "Last Detected"]
            rows = [
                [a["alert_id"], a["category"], a["severity"], a["status"], a["title"], a["summary"], a["branch_id"], a["occurrence_count"], a["first_detected_at"], a["last_detected_at"]]
                for a in res["items"]
            ]
        elif dataset == "audit_logs":
            res = runtime.repo.list_audit_logs_scoped(ctx, client_id, branch_id=branch_id, date_from=date_from, date_to=date_to, page=1, page_size=100)
            headers = ["Audit ID", "Timestamp", "Actor", "Role", "Action", "Branch ID", "Lead ID", "Vehicle ID", "Previous", "Updated", "Remarks"]
            rows = [
                [a["audit_id"], a["created_at"], a["actor_name"], a["actor_role"], a["action"], a["branch_id"], a["lead_id"], a["vehicle_id"], a["previous_value"], a["updated_value"], a["remarks"]]
                for a in res["items"]
            ]
        else:
            raise HTTPException(400, f"Unknown export dataset '{dataset}'.")
    except SchemaNotMigratedError as exc:
        raise HTTPException(503, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    return stream_export_response(
        filename=f"{client_id}-{dataset}",
        fmt=format,
        headers=headers,
        rows_iter=iter(rows),
        on_complete=lambda n: service.record_export_audit(
            user, what=f"analytics:{dataset}", fmt=format,
            filters=f"preset={preset},branch={branch_id},role={role_filter}", row_count=n,
        ),
    )


@router.get("/admin/system-health")
def api_admin_system_health(request: Request, client_id: str):
    _, _, user = _api_current(request, client_id)
    runtime = _client(request, client_id)
    ctx = _auth_ctx(runtime, user)
    if ctx.role != "admin":
        raise HTTPException(403, "Only Admin may view system health and backup telemetry.")
    from app.settings import get_settings
    from app.storage.pg_backup import collect_system_health

    return collect_system_health(runtime.repo, get_settings(), client_id=client_id, include_global=False)
