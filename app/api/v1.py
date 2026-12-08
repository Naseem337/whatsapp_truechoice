"""Versioned JSON API (/api/v1/{client_id}/...) for decoupled Next.js / SPA clients."""

from __future__ import annotations

from dataclasses import asdict
from datetime import date, datetime
from typing import Any

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.core.clock import to_ist
from app.core.money import format_lakh
from app.core.phone import normalize_phone
from app.dashboard.auth import ADMIN_USERNAME, LoginThrottle, Sessions, same_secret, verify_pin
from app.dashboard.inbox import InboxService, PermissionDeniedError, WindowClosedError
from app.dashboard.routes import (
    COOKIE,
    PAGE_SIZE,
    _client,
    _client_ip,
    _service,
    _trigger_call_retries,
    _trigger_car_alerts,
)
from app.dashboard.service import (
    PIPELINE_COLUMNS,
    STAGE_LABELS,
    TABS,
    DashboardError,
    DashboardService,
)
from app.inventory import yard_car_to_car
from app.settings import SecretNotFound
from app.storage.models import SALES_STAGES, TEMPERATURES, StaffUser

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


def _token_from_request(request: Request) -> str | None:
    auth = request.headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        tok = auth[7:].strip()
        if tok:
            return tok
    return request.cookies.get(COOKIE)


def _api_current(request: Request, client_id: str) -> tuple[DashboardService, Sessions, StaffUser]:
    service, sessions = _service(request, client_id)
    token = _token_from_request(request)
    username = sessions.read(token, client_id)
    user = service.user(username)
    if not user:
        raise HTTPException(401, "Authentication required.")
    return service, sessions, user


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
    token = sessions.make(client_id, clean_user)
    user = service.user(clean_user)
    resp = JSONResponse({"token": token, "user": _serialize_user(user) if user else None})
    resp.set_cookie(COOKIE, token, httponly=True, samesite="lax", max_age=30 * 86400)
    return resp


@router.post("/auth/logout")
def api_logout():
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
    try:
        phone = normalize_phone(body.phone)
        budget = int(float(body.budget_lakhs) * 100_000) if body.budget_lakhs.strip() else None
        year = int(body.min_year) if body.min_year.strip() else None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    try:
        message = runtime.leads.create_from_form(
            phone,
            name=body.name,
            models_text=body.models,
            budget_max=budget,
            min_year=year,
            fuel=body.fuel,
            gearbox=body.gearbox,
            body_type=body.body_type,
            notes=body.notes,
            consent=body.consent,
            username=user.username,
            showroom=body.showroom,
        )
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
        "can_undo_sale": user.role in ("admin", "boss", "sales_manager"),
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
    if user.role not in ("admin", "boss", "sales_manager"):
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
    search: str = "", limit: int = 80, offset: int = 0,
):
    _, _, user = _api_current(request, client_id)
    if not (user.has_section("inbox") or user.has_section("whatsapp")):
        raise HTTPException(403, "Forbidden")
    inbox = InboxService(_client(request, client_id), _service(request, client_id)[1]._signer.secret_key if False else __import__("app.settings", fromlist=["get_settings"]).get_settings().session_secret)
    return _json_val(inbox.list_conversations(user, filter_name=filter, search=search, limit=limit, offset=offset))


@router.get("/inbox/{key}/messages")
def api_inbox_messages(request: Request, client_id: str, key: str, mark_read: bool = True):
    _, _, user = _api_current(request, client_id)
    if not (user.has_section("inbox") or user.has_section("whatsapp")):
        raise HTTPException(403, "Forbidden")
    from app.settings import get_settings

    inbox = InboxService(_client(request, client_id), get_settings().session_secret)
    try:
        data = inbox.get_conversation(user, key, mark_read=mark_read)
    except PermissionDeniedError as exc:
        raise HTTPException(403, str(exc)) from exc
    if data is None:
        raise HTTPException(404, "Conversation not found.")
    return _json_val(data)


class _ReplyBody(BaseModel):
    text: str


@router.post("/inbox/{key}/reply")
def api_inbox_reply(request: Request, client_id: str, key: str, body: _ReplyBody):
    _, _, user = _api_current(request, client_id)
    if not (user.has_section("inbox") or user.has_section("whatsapp")) or not user.has_capability("whatsapp_reply"):
        raise HTTPException(403, "Forbidden")
    from app.settings import get_settings

    inbox = InboxService(_client(request, client_id), get_settings().session_secret)
    try:
        res = inbox.send_text(user, key, body.text)
    except PermissionDeniedError as exc:
        raise HTTPException(403, str(exc)) from exc
    except WindowClosedError as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _json_val(res)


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
    if showroom:
        yard_cars = [yc for yc in yard_cars if yc.branch == showroom]
        cars = [c for c in cars if c.location == showroom]
    needle = q.strip().lower()
    if needle:
        yard_cars = [
            yc for yc in yard_cars
            if needle in f"{yc.car_id} {yc.year} {yc.make} {yc.model} {yc.variant} {yc.color} {yc.fuel} {yc.branch}".lower()
        ]
        cars = [c for c in cars if needle in f"{c.id} {c.title} {c.color} {c.fuel} {c.location}".lower()]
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
        "cars": [c.model_dump() for c in cars[(page - 1) * PAGE_SIZE:page * PAGE_SIZE]],
        "yard_rows": yard_rows,
        "can_manage_stock": service.can_manage_stock(user),
        "all_rooms": service.filters(user),
        "rooms": rooms,
        "total": len(cars),
        "page": page,
        "pages": pages,
        "error": error,
    })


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


@router.post("/stock/add")
def api_stock_add(request: Request, client_id: str, background_tasks: BackgroundTasks, body: _YardAddBody):
    service, _, user = _api_current(request, client_id)
    try:
        car, matched = service.add_yard_car(
            user, branch=body.branch, make=body.make, model=body.model, variant=body.variant,
            year=body.year, fuel=body.fuel, transmission=body.transmission,
            km_driven=body.km_driven, color=body.color, owners=body.owners,
            price=body.price, body_type=body.body_type,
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


@router.get("/team")
def api_team(request: Request, client_id: str):
    service, _, user = _api_current(request, client_id)
    if not user.is_admin:
        raise HTTPException(403, "Boss access required.")
    return _json_val({
        "rows": service.team(user),
        "branches": service.filters(user),
        "roles": [{"key": r.key, "label": r.label} for r in _client(request, client_id).config.organization.roles],
    })


class _TeamAddBody(BaseModel):
    username: str
    name: str
    pin: str
    showroom: str = ""
    role: str = "sales_executive"


@router.post("/team/add")
def api_team_add(request: Request, client_id: str, body: _TeamAddBody):
    service, _, user = _api_current(request, client_id)
    if not user.is_admin:
        raise HTTPException(403, "Boss access required.")
    try:
        service.add_salesman(user, body.username, body.name, body.pin, body.showroom or None, role=body.role)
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
