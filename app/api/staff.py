"""Staff website features under /api/v1/<client>/ that the old server-rendered dashboard had and the JSON API
lacked: CSV/Excel exports, the full WhatsApp inbox, yard car edits, team admin and bulk lead actions."""

from __future__ import annotations

import json
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel

from app.api.common import _api_current, _client, _inbox_service, _require_marketing_or_boss, _trigger_car_alerts
from app.dashboard.authz import AuthPolicy, normalize_role
from app.dashboard.inbox import PermissionDeniedError, WindowClosedError
from app.dashboard.exports import stream_export_response
from app.dashboard.service import DashboardError, DashboardService
from app.inventory import yard_car_to_car
from app.settings import SecretNotFound

router = APIRouter(prefix="/api/v1/{client_id}", tags=["api-v1-staff"])


def _filters(**kw: str) -> str:
    return ", ".join(f"{k}={v}" for k, v in kw.items() if v)


# --------------------------------------------------------------------------- exports


@router.get("/leads/export")
def leads_export(request: Request, client_id: str, format: str = "csv", tab: str = "hot",
                 showroom: str = "", assigned: str = "", ftype: str = "", q: str = ""):
    service, _, user = _api_current(request, client_id)
    if not (user.has_section("leads") or user.has_section("calls")):
        raise HTTPException(403, "Forbidden")
    f_str = _filters(tab=tab, showroom=showroom, assigned=assigned, ftype=ftype, q=q)
    return stream_export_response(
        filename=f"{client_id}-leads", fmt=format,
        headers=["Name", "Phone", "Temp", "Stage", "Reason", "Showroom", "Assigned", "Attempts", "Follow-up", "Created"],
        rows_iter=service.iter_leads_export(user, tab=tab, showroom=showroom, assigned_to=assigned,
                                            forward_type=ftype, q=q),
        on_complete=lambda n: service.record_export_audit(user, what="leads", fmt=format, filters=f_str, row_count=n),
    )


@router.get("/pipeline/export")
def pipeline_export(request: Request, client_id: str, format: str = "csv", showroom: str = ""):
    service, _, user = _api_current(request, client_id)
    if not (user.has_section("leads") or user.has_section("calls")):
        raise HTTPException(403, "Forbidden")
    f_str = _filters(showroom=showroom)
    return stream_export_response(
        filename=f"{client_id}-pipeline", fmt=format,
        headers=["Name", "Phone", "Column", "Stage", "Temp", "Reason", "Showroom", "Assigned", "Days in stage"],
        rows_iter=service.iter_pipeline_export(user, showroom=showroom),
        on_complete=lambda n: service.record_export_audit(user, what="pipeline", fmt=format, filters=f_str, row_count=n),
    )


@router.get("/stock/export")
def stock_export(request: Request, client_id: str, format: str = "csv", showroom: str = "", q: str = ""):
    service, _, user = _api_current(request, client_id)
    if not user.has_section("stock"):
        raise HTTPException(403, "Forbidden")
    try:
        cars = [c for c in _client(request, client_id).inventory.list_all_cars() if c.status == "available"]
    except Exception:
        cars = []
    if showroom:
        cars = [c for c in cars if c.location == showroom]
    needle = q.strip().lower()
    if needle:
        cars = [c for c in cars if needle in f"{c.id} {c.title} {c.color} {c.fuel} {c.location}".lower()]
    if normalize_role(user.role) in ("branch_manager", "sales_executive"):
        if not user.showroom:
            raise HTTPException(403, "Branch assignment required.")
        if showroom and showroom.strip().lower() != user.showroom.strip().lower():
            raise HTTPException(403, "Forbidden")
        cars = [c for c in cars if (c.location or "").strip().lower() == user.showroom.strip().lower()]
    f_str = _filters(showroom=showroom, q=q)
    return stream_export_response(
        filename=f"{client_id}-stock", fmt=format,
        headers=["ID", "Car", "Price", "KM", "Fuel", "Gearbox", "Owners", "Showroom"],
        rows_iter=([c.id, c.title, c.price, c.km, c.fuel, c.transmission or "", c.owners, c.location or ""]
                   for c in cars),
        on_complete=lambda n: service.record_export_audit(user, what="stock", fmt=format, filters=f_str, row_count=n),
    )


@router.get("/waiting-stock/export")
def waiting_stock_export(request: Request, client_id: str, format: str = "csv",
                         model: str = "", budget: str = "", showroom: str = ""):
    service, _, user = _api_current(request, client_id)
    _require_marketing_or_boss(user)
    budget_max = int(budget) if budget.strip().isdigit() else None
    f_str = _filters(model=model, budget=budget, showroom=showroom)
    return stream_export_response(
        filename=f"{client_id}-waiting-stock", fmt=format,
        headers=["Customer", "Phone", "Model", "Min year", "Max budget", "Fuel", "Branch", "Days waiting", "Expires"],
        rows_iter=service.iter_waiting_stock_export(user, model=model, budget_max=budget_max, showroom=showroom),
        on_complete=lambda n: service.record_export_audit(user, what="waiting_stock", fmt=format, filters=f_str,
                                                          row_count=n),
    )


@router.get("/auto-match-log/export")
def auto_match_log_export(request: Request, client_id: str, format: str = "csv",
                          date: str = "", status: str = "", showroom: str = ""):
    service, _, user = _api_current(request, client_id)
    _require_marketing_or_boss(user)
    f_str = _filters(date=date, status=status, showroom=showroom)
    return stream_export_response(
        filename=f"{client_id}-auto-match-log", fmt=format,
        headers=["Customer", "Phone", "Car ID", "Branch", "Sent at", "Status", "Delivered", "Read", "Replied",
                 "Reopened HOT", "Opted out", "Car Sold"],
        rows_iter=service.iter_auto_match_log_export(user, date_str=date, status=status, showroom=showroom),
        on_complete=lambda n: service.record_export_audit(user, what="auto_match_log", fmt=format, filters=f_str,
                                                          row_count=n),
    )


REPORT_TABLES = {
    "leads_source_score": ["Source", "Score", "Count"],
    "marketing_calls": ["Calls made", "Connected", "Connect rate %", "Avg first call (min)"],
    "conversion_funnel": ["Stage", "Count"],
    "sales_breakdown": ["Branch", "Executive", "Model", "Sold", "Revenue"],
    "lost_reasons": ["Reason", "Count"],
    "stock_aging": ["Car ID", "Branch", "Car", "Status", "Price", "Days in stock"],
    "auto_match_funnel": ["Step", "Count"],
}


@router.get("/reports/export")
def reports_export(request: Request, client_id: str, table: str = "leads_source_score",
                   format: str = "csv", date_from: str = "", date_to: str = ""):
    service, _, user = _api_current(request, client_id)
    if not DashboardService.can_view_reports(user):
        raise HTTPException(403, "Reports access is restricted to Admin.")
    if table not in REPORT_TABLES:
        raise HTTPException(400, "Unknown report table")
    data = service.reports_data(user, date_from=date_from, date_to=date_to)
    f_str = _filters(table=table, date_from=data["date_from"], date_to=data["date_to"])
    return stream_export_response(
        filename=f"{client_id}-report-{table}", fmt=format, headers=REPORT_TABLES[table],
        rows_iter=iter(data[table]),
        on_complete=lambda n: service.record_export_audit(user, what=f"report:{table}", fmt=format, filters=f_str,
                                                          row_count=n),
    )


# --------------------------------------------------------------------------- WhatsApp inbox (full)
# The basic list / messages / reply routes live in v1.py; these add what the old inbox page had:
# templates (to write after the 24-hour window), attachments and voice notes, retry, AI pause,
# read receipts, profile, notes, activity, media and the live event stream.


def _inbox_auth(request: Request, client_id: str, *, capability: str | None = None):
    """Inbox access: Admin and Marketing Manager with the inbox section (same rules as the old page)."""
    _, _, user = _api_current(request, client_id)
    if normalize_role(user.role) not in ("admin", "marketing_manager"):
        raise HTTPException(403, "WhatsApp inbox access is restricted to Admin and Marketing Manager.")
    if not (user.has_section("inbox") or user.has_section("whatsapp")):
        raise HTTPException(403, "Section access denied.")
    if capability and not user.has_capability(capability):
        raise HTTPException(403, "Permission denied.")
    return _inbox_service(request, client_id), user


async def _json_body(request: Request) -> dict:
    try:
        data = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "Invalid JSON body.") from exc
    return data if isinstance(data, dict) else {}


def _fail(exc: Exception, default: int = 400) -> JSONResponse:
    if isinstance(exc, PermissionDeniedError):
        return JSONResponse({"error": str(exc)}, status_code=403)
    if isinstance(exc, WindowClosedError):
        return JSONResponse({"error": str(exc), "code": "window_closed"}, status_code=409)
    return JSONResponse({"error": str(exc)}, status_code=default)


@router.get("/inbox/events")
async def inbox_events(request: Request, client_id: str, last_event_id: int | None = None, once: int = 0):
    """Live inbox updates (server-sent events). The site reads it with fetch + Authorization header."""
    inbox, _ = _inbox_auth(request, client_id)
    header_id = request.headers.get("last-event-id")
    if last_event_id is None and header_id and header_id.isdigit():
        last_event_id = int(header_id)
    bus = request.app.state.runtime.events

    async def guarded():
        async for chunk in bus.stream(client_id, last_event_id=last_event_id,
                                      is_disconnected=request.is_disconnected, once=bool(once)):
            try:  # re-check the login on every frame: a revoked or demoted user stops receiving
                _, _, live = _api_current(request, client_id)
            except HTTPException:
                break
            role = normalize_role(live.role)
            if role not in ("admin", "marketing_manager"):
                break
            if role == "marketing_manager":
                data_line = next((ln for ln in chunk.splitlines() if ln.startswith("data:")), None)
                if data_line is not None:
                    try:
                        payload = json.loads(data_line[5:].strip())
                        ctx = inbox._auth_context(live)
                        if payload.get("number_id") and not AuthPolicy.can_access_whatsapp_inbox(
                                ctx, client_id, payload["number_id"]):
                            continue
                        if payload.get("phone") and not inbox._can_access_phone(live, payload["phone"]):
                            continue
                    except Exception:
                        continue
            yield chunk

    return StreamingResponse(guarded(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "Connection": "keep-alive",
                                      "X-Accel-Buffering": "no"})


@router.get("/inbox/templates")
def inbox_templates(request: Request, client_id: str, refresh: int = 0):
    inbox, _ = _inbox_auth(request, client_id)
    return JSONResponse(inbox.list_approved_templates(force_refresh=bool(refresh)))


@router.post("/inbox/{key}/templates")
async def inbox_send_template(request: Request, client_id: str, key: str):
    inbox, user = _inbox_auth(request, client_id, capability="whatsapp_reply")
    payload = await _json_body(request)
    params = payload.get("body_params") or []
    if not isinstance(params, list):
        return JSONResponse({"error": "body_params must be a list of strings."}, status_code=400)
    try:
        sent = inbox.send_template(
            user, key,
            template_name=str(payload.get("template_name") or ""),
            language=str(payload.get("language") or "en"),
            body_params=[str(p) for p in params],
            header_image_id=(str(payload["header_image_id"]) if payload.get("header_image_id") else None),
            car_id=(str(payload["car_id"]) if payload.get("car_id") else None),
            client_msg_id=str(payload.get("client_msg_id") or ""),
        )
    except DashboardError as exc:
        return _fail(exc)
    return JSONResponse({"message": sent})


@router.post("/inbox/{key}/attachments")
async def inbox_attachment(request: Request, client_id: str, key: str, file: UploadFile = File(...),
                           caption: str = Form(""), voice: str = Form("0")):
    inbox, user = _inbox_auth(request, client_id, capability="whatsapp_reply")
    data = await file.read()
    try:
        sent = inbox.send_attachment(user, key, filename=file.filename or "attachment",
                                     content_type=file.content_type or "application/octet-stream",
                                     data=data, caption=caption, is_voice=(voice == "1"))
    except DashboardError as exc:
        return _fail(exc)
    return JSONResponse({"message": sent})


@router.post("/inbox/{key}/retry/{message_id}")
def inbox_retry(request: Request, client_id: str, key: str, message_id: str):
    inbox, user = _inbox_auth(request, client_id, capability="whatsapp_reply")
    try:
        sent = inbox.retry_message(user, key, message_id)
    except DashboardError as exc:
        return _fail(exc)
    return JSONResponse({"message": sent})


@router.post("/inbox/{key}/ai")
async def inbox_ai(request: Request, client_id: str, key: str):
    """Body {"paused": true|false}: a salesperson takes the chat over, or hands it back to the bot."""
    inbox, user = _inbox_auth(request, client_id)
    payload = await _json_body(request)
    try:
        header = inbox.set_ai_paused(user, key, bool(payload.get("paused", True)))
    except DashboardError as exc:
        return _fail(exc, 404)
    return JSONResponse({"conversation": header})


@router.post("/inbox/{key}/read")
def inbox_read(request: Request, client_id: str, key: str):
    inbox, user = _inbox_auth(request, client_id)
    try:
        return JSONResponse(inbox.mark_read(user, key))
    except DashboardError as exc:
        return _fail(exc, 404)


@router.get("/inbox/{key}/profile")
def inbox_profile(request: Request, client_id: str, key: str):
    inbox, user = _inbox_auth(request, client_id)
    try:
        return JSONResponse(_json_safe(inbox.get_profile(user, key)))
    except DashboardError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("/inbox/{key}/activity")
def inbox_activity(request: Request, client_id: str, key: str, limit: int = 80):
    inbox, user = _inbox_auth(request, client_id)
    try:
        return JSONResponse(_json_safe(inbox.get_activity_feed(user, key, limit=limit)))
    except DashboardError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/inbox/{key}/notes")
async def inbox_add_note(request: Request, client_id: str, key: str):
    inbox, user = _inbox_auth(request, client_id)
    payload = await _json_body(request)
    try:
        return JSONResponse({"note": inbox.add_note(user, key, str(payload.get("text") or ""))})
    except DashboardError as exc:
        return _fail(exc)


@router.patch("/inbox/{key}/notes/{note_id}")
async def inbox_edit_note(request: Request, client_id: str, key: str, note_id: str):
    inbox, user = _inbox_auth(request, client_id)
    payload = await _json_body(request)
    try:
        return JSONResponse({"note": inbox.edit_note(user, key, note_id, str(payload.get("text") or ""))})
    except DashboardError as exc:
        return _fail(exc)


@router.delete("/inbox/{key}/notes/{note_id}")
def inbox_delete_note(request: Request, client_id: str, key: str, note_id: str):
    inbox, user = _inbox_auth(request, client_id)
    try:
        inbox.delete_note(user, key, note_id)
    except DashboardError as exc:
        return _fail(exc, 404)
    return JSONResponse({"deleted": True})


def _media_response(inbox, user, ref: str, *, by_message_id: bool, download: bool = False) -> Response:
    if ".." in ref or "/" in ref or "\\" in ref:
        raise HTTPException(400, "Invalid media reference")
    try:
        data, mime, filename = inbox.fetch_media(ref, by_message_id=by_message_id, user=user)
    except PermissionDeniedError as exc:
        raise HTTPException(403, str(exc)) from exc
    except DashboardError as exc:
        raise HTTPException(404, str(exc)) from exc
    active = any(x in (mime or "").lower() for x in ("html", "svg", "xml", "javascript"))
    headers = {"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"}
    if filename or active:
        disp = "attachment" if (download or active) else "inline"
        headers["Content-Disposition"] = f"{disp}; filename*=UTF-8''{quote(filename or 'attachment')}"
    return Response(content=data, media_type=mime, headers=headers)


@router.get("/inbox/media/msg/{message_id}")
def inbox_media_by_message(request: Request, client_id: str, message_id: str):
    inbox, user = _inbox_auth(request, client_id)
    return _media_response(inbox, user, message_id, by_message_id=True)


@router.get("/inbox/media/{media_id}")
def inbox_media(request: Request, client_id: str, media_id: str, download: int = 0):
    inbox, user = _inbox_auth(request, client_id)
    return _media_response(inbox, user, media_id, by_message_id=False, download=bool(download))


@router.get("/inbox/coexistence-status")
def inbox_coexistence_status(request: Request, client_id: str):
    _, user = _inbox_auth(request, client_id)
    if normalize_role(user.role) != "admin":
        raise HTTPException(403, "Admin access required.")
    runtime = _client(request, client_id)
    try:
        app_secret = runtime.secret(runtime.config.whatsapp.app_secret_secret)
    except SecretNotFound:
        app_secret = ""
    try:
        info = runtime.whatsapp.inspect_coexistence(app_secret=app_secret)
    except Exception as exc:
        info = {"configured": False, "error": str(exc)}
    return JSONResponse(info)


def _json_safe(v):
    """Dates and dataclasses to JSON-friendly values."""
    from dataclasses import asdict, is_dataclass
    from datetime import date, datetime

    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, dict):
        return {k: _json_safe(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_json_safe(x) for x in v]
    if is_dataclass(v) and not isinstance(v, type):
        return _json_safe(asdict(v))
    return v


# --------------------------------------------------------------------------- yard cars: edit / remove


class _YardUpdateBody(BaseModel):
    price: int | None = None
    status: str = ""


@router.post("/stock/{car_id}/update")
def yard_car_update(request: Request, client_id: str, car_id: str, body: _YardUpdateBody,
                    background_tasks: BackgroundTasks):
    service, _, user = _api_current(request, client_id)
    try:
        car, matched, should_trigger = service.update_yard_car(user, car_id, price=body.price or None, status=body.status)
    except DashboardError as exc:
        raise HTTPException(400, str(exc)) from exc
    if should_trigger:  # back to available or a lower price: tell waiting customers
        background_tasks.add_task(_trigger_car_alerts, _client(request, client_id), yard_car_to_car(car))
    return {"ok": True, "car_id": car.car_id, "status": car.status, "price": car.price, "matched": matched}


@router.post("/stock/{car_id}/delete")
def yard_car_delete(request: Request, client_id: str, car_id: str):
    service, _, user = _api_current(request, client_id)
    try:
        car = service.delete_yard_car(user, car_id)
    except DashboardError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True, "car_id": car.car_id}


# --------------------------------------------------------------------------- team administration (Admin)


@router.get("/team/options")
def team_options(request: Request, client_id: str):
    """Choices for the team screen: sections, capabilities, roles and the organisation summary."""
    service, _, user = _api_current(request, client_id)
    if not user.is_admin:
        raise HTTPException(403, "Admin access required.")
    return _json_safe({
        "sections": service.available_sections(),
        "capabilities": service.available_capabilities(),
        "roles": service.available_roles(),
        "branches": service.filters(user),
        "staff": [{"username": r.user.username, "name": r.user.name} for r in service.team(user)],
    })


class _AccessBody(BaseModel):
    role_label: str = ""
    department: str = ""
    reports_to: str = ""
    showroom: str = ""
    phone: str = ""
    assigned_branches: list[str] = []
    allowed_sections: list[str] = []
    capabilities: list[str] = []


@router.post("/team/{username}/access")
def team_access(request: Request, client_id: str, username: str, body: _AccessBody):
    service, _, user = _api_current(request, client_id)
    try:
        service.update_access(user, username, **body.model_dump())
    except DashboardError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True}


class _RoleBody(BaseModel):
    role: str
    showroom: str = ""


@router.post("/team/{username}/role")
def team_role(request: Request, client_id: str, username: str, body: _RoleBody):
    service, _, user = _api_current(request, client_id)
    try:
        service.update_role(user, username, body.role, body.showroom)
    except DashboardError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True}


class _PinBody(BaseModel):
    pin: str


@router.post("/team/{username}/pin")
def team_pin(request: Request, client_id: str, username: str, body: _PinBody):
    service, _, user = _api_current(request, client_id)
    try:
        service.reset_pin(user, username, body.pin)
    except DashboardError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True}


class _ActiveBody(BaseModel):
    active: bool


@router.post("/team/{username}/active")
def team_active(request: Request, client_id: str, username: str, body: _ActiveBody):
    service, _, user = _api_current(request, client_id)
    try:
        service.set_active(user, username, body.active)
    except DashboardError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True}


# --------------------------------------------------------------------------- bulk lead actions


class _BulkBody(BaseModel):
    keys: list[str]
    temp: str = ""
    stage: str = ""
    assign_to: str = ""  # "__unassign__" clears the assignee


@router.post("/leads/bulk")
def leads_bulk(request: Request, client_id: str, body: _BulkBody):
    """Set the rating, stage or assignee of up to 100 leads at once (checkboxes in the leads table)."""
    service, _, user = _api_current(request, client_id)
    if not (body.temp or body.stage or body.assign_to):
        raise HTTPException(400, "Pick a rating, stage or person to apply.")
    done, failed = 0, []
    for key in body.keys[:100]:
        try:
            if body.assign_to:
                service.assign_lead(user, key, None if body.assign_to == "__unassign__" else body.assign_to)
            if body.temp or body.stage:
                service.update(user, key, temp=body.temp or None, stage=body.stage or None, comment="", follow_up=None)
            done += 1
        except DashboardError as exc:
            failed.append(str(exc))
    return {"ok": True, "updated": done, "failed": len(failed), "errors": sorted(set(failed))[:5]}
