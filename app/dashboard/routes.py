"""Dashboard web pages (server-rendered, installable as a PWA): /d/<client>/...

Mobile first. Login: a salesman uses username + PIN; the admin uses username "admin" and the client's
dashboard password. Every state change is a POST behind a SameSite cookie.
"""

from __future__ import annotations

import hmac
import json
import logging
from datetime import datetime
from urllib.parse import quote
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.templating import Jinja2Templates
from jinja2 import pass_context
from markupsafe import Markup, escape

from app.core.clock import to_ist
from app.core.money import format_lakh
from app.core.phone import normalize_phone
from app.dashboard.auth import ADMIN_USERNAME, LoginThrottle, Sessions, same_secret, verify_pin
from app.dashboard.authz import CANONICAL_ROLES, AuthPolicy, normalize_role
from app.dashboard.inbox import InboxService, PermissionDeniedError, WindowClosedError
from app.dashboard.service import (
    PIPELINE_COLUMNS, REMOVED_ROLES, STAGE_LABELS, TABS, DashboardError, DashboardService, quick_follow_up,
)
from app.inventory import yard_car_to_car
from app.settings import SecretNotFound, get_settings
from app.storage.models import SALES_STAGES, TEMPERATURES, StaffUser

log = logging.getLogger(__name__)

HERE = Path(__file__).parent
STATIC = HERE / "static"
COOKIE = "tc_session"
THEME = "#18181B"  # Shakuro/Linear deep charcoal primary accent; a client can override via config
BRAND_CONTRAST = "#FFFFFF"

router = APIRouter(prefix="/d/{client_id}")
templates = Jinja2Templates(directory=str(HERE / "templates"))
_throttle = LoginThrottle()


class CsrfError(Exception):
    """Raised when an HTML form POST lacks a valid session-bound CSRF token."""

    def __init__(self, client_id: str) -> None:
        self.client_id = client_id
        super().__init__("Session expired, please reload the page")


@pass_context
def _csrf_field(ctx: dict) -> Markup:
    token = escape(str(ctx.get("csrf_token") or ""))
    return Markup(f'<input type="hidden" name="csrf_token" value="{token}">')


templates.env.globals["csrf_field"] = _csrf_field


def verify_form_csrf(request: Request, client_id: str, csrf_token: str = Form("")) -> None:
    """Validate the hidden form CSRF token against the session cookie using hmac.compare_digest."""
    _, sessions = _service(request, client_id)
    cookie = request.cookies.get(COOKIE)
    username = sessions.read(cookie, client_id)
    if not username:
        return  # Unauthenticated requests fall through to _current() -> login redirect
    expected = sessions.csrf_token(cookie or "", client_id, username)
    if not csrf_token or not hmac.compare_digest(expected, csrf_token.strip()):
        raise CsrfError(client_id)


def _ist(value: datetime | None, fmt: str = "%d %b, %I:%M %p") -> str:
    return to_ist(value).strftime(fmt).lstrip("0") if value else ""


def _day(value: datetime | None) -> str:
    return to_ist(value).strftime("%d %b") if value else ""


def _ago(value: datetime | None, now: datetime) -> str:
    if not value:
        return ""
    seconds = int((now - value).total_seconds())
    if seconds < 90:
        return "just now"
    for size, label in ((86400, "d"), (3600, "h"), (60, "m")):
        if seconds >= size:
            return f"{seconds // size}{label} ago"
    return "just now"


def _initials(name: str) -> str:
    words = [w for w in (name or "").replace(".", " ").split() if w[:1].isalpha()]
    return ("".join(w[0] for w in words[:2]) or "?").upper()


def _hue(name: str) -> int:
    """A steady soft colour per person (the same name always gets the same hue)."""
    return sum(ord(c) * (i + 1) for i, c in enumerate(name or "?")) % 360


templates.env.filters.update(ist=_ist, day=_day, initials=_initials, hue=_hue, lakh=lambda v: format_lakh(v))


def _client(request: Request, client_id: str):
    runtime = request.app.state.runtime.get(client_id)
    if runtime is None:
        raise HTTPException(404)
    return runtime


def _service(request: Request, client_id: str) -> tuple[DashboardService, Sessions]:
    runtime = _client(request, client_id)
    secret = get_settings().session_secret
    return DashboardService(runtime.config, runtime.repo, runtime.clock, secret), Sessions(secret)


def _inbox_service(request: Request, client_id: str) -> InboxService:
    runtime = _client(request, client_id)
    return InboxService(runtime, get_settings().session_secret)


def _page(request: Request, name: str, client_id: str, **context) -> HTMLResponse:
    runtime = _client(request, client_id)
    logo = next((f"/dash-static/{n}" for n in (f"logo-{client_id}.svg", f"logo-{client_id}.png")
                 if (STATIC / n).exists()), None)  # drop logo-<client>.svg into static/ to re-skin a client
    user = context.get("user")
    if user is not None:
        service, sessions = _service(request, client_id)
        if not context.get("counts"):
            context["counts"] = service.sidebar_counts(user)
        if "unread_chats" not in context:
            context["unread_chats"] = runtime.repo.count_unread_conversations(client_id)
        if "csrf_token" not in context:
            cookie = request.cookies.get(COOKIE) or ""
            context["csrf_token"] = sessions.csrf_token(cookie, client_id, user.username) if cookie else ""
    context.setdefault("csrf_token", "")
    status_code = int(context.pop("status_code", 200))
    context.update(client_id=client_id, base=f"/d/{client_id}", shop=runtime.config.display_name,
                   theme=THEME, brand_contrast=BRAND_CONTRAST, logo_url=logo, now=runtime.clock.now())
    return templates.TemplateResponse(request, name, context, status_code=status_code)


def _resolve_user(service: DashboardService, sessions: Sessions, token: str | None, client_id: str) -> StaffUser | None:
    parsed = sessions.read_session(token, client_id)
    if not parsed:
        return None
    username, token_ver = parsed
    user = service.user(username)
    if user is None or not user.active:
        return None
    if normalize_role(user.role) not in CANONICAL_ROLES:
        return None
    get_ver = getattr(service.repo, "get_auth_version", None)
    if callable(get_ver) and get_ver(client_id, user.username) != token_ver:
        return None
    is_revoked = getattr(service.repo, "is_session_revoked", None)
    if token and callable(is_revoked) and is_revoked(token):
        return None
    return user


def _current(request: Request, client_id: str):
    """(service, user) for a logged-in request, or (service, None)."""
    service, sessions = _service(request, client_id)
    token = request.cookies.get(COOKIE)
    if not token:
        auth = request.headers.get("authorization") or ""
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip() or None
    return service, _resolve_user(service, sessions, token, client_id)


def _api_auth(
    request: Request,
    client_id: str,
    *,
    require_csrf: bool = False,
    sections: tuple[str, ...] = ("inbox", "whatsapp"),
    capability: str | None = None,
):
    """Authenticate an Inbox API request, enforce CSRF protection, and check section/capability access."""
    service, sessions = _service(request, client_id)
    token = request.cookies.get(COOKIE)
    user = _resolve_user(service, sessions, token, client_id)
    if not user:
        raise HTTPException(401, "Authentication required.")
    if sections and not any(user.has_section(s) for s in sections):
        raise HTTPException(403, "Section access denied.")
    if ("inbox" in sections or "whatsapp" in sections) and normalize_role(user.role) not in ("admin", "marketing_manager"):
        raise HTTPException(403, "WhatsApp inbox access is restricted to Admin and Marketing Manager.")
    if capability and not user.has_capability(capability):
        raise HTTPException(403, "Permission denied.")
    if require_csrf:
        provided = request.headers.get("x-csrf-token")
        if not sessions.verify_csrf(token, client_id, user.username, provided):
            raise HTTPException(403, "Invalid or missing CSRF token.")
    return _inbox_service(request, client_id), user, sessions, token or ""


def _section_landing(client_id: str, user: StaffUser) -> str | None:
    mapping = (
        ("overview", f"/d/{client_id}/"),
        ("inbox", f"/d/{client_id}/inbox"),
        ("whatsapp", f"/d/{client_id}/inbox"),
        ("leads", f"/d/{client_id}/leads?tab=hot"),
        ("calls", f"/d/{client_id}/leads?tab=hot"),
        ("stock", f"/d/{client_id}/stock"),
        ("new_lead", f"/d/{client_id}/new-lead"),
        ("team", f"/d/{client_id}/team"),
    )
    for sec, url in mapping:
        if user.has_section(sec):
            return url
    return None


def _require_section(client_id: str, user: StaffUser, *sections: str) -> RedirectResponse | None:
    if any(user.has_section(s) for s in sections):
        return None
    target = _section_landing(client_id, user)
    if target:
        return RedirectResponse(target, status_code=303)
    raise HTTPException(403, "Section access denied.")


def _login_redirect(client_id: str) -> RedirectResponse:
    return RedirectResponse(f"/d/{client_id}/login", status_code=303)


# --------------------------------------------------------------------------- PWA files


@router.get("/manifest.webmanifest")
def manifest(request: Request, client_id: str) -> JSONResponse:
    runtime = _client(request, client_id)
    base = f"/d/{client_id}"
    return JSONResponse({
        "name": f"{runtime.config.display_name} Leads", "short_name": "Leads",
        "start_url": f"{base}/", "scope": f"{base}/", "display": "standalone", "orientation": "portrait",
        "background_color": "#f5f6f4", "theme_color": THEME,
        "icons": [{"src": "/dash-static/icon-192.png", "sizes": "192x192", "type": "image/png"},
                  {"src": "/dash-static/icon-512.png", "sizes": "512x512", "type": "image/png"},
                  {"src": "/dash-static/icon-maskable-512.png", "sizes": "512x512", "type": "image/png",
                   "purpose": "maskable"}],
    }, media_type="application/manifest+json")


@router.get("/sw.js")
def service_worker(client_id: str) -> Response:
    body = (STATIC / "sw.js").read_text(encoding="utf-8").replace("__BASE__", f"/d/{client_id}")
    return Response(body, media_type="application/javascript", headers={"Cache-Control": "no-cache"})


# --------------------------------------------------------------------------- login


@router.get("/login", response_class=HTMLResponse)
def login_form(request: Request, client_id: str):
    _, user = _current(request, client_id)
    if user:
        return RedirectResponse(f"/d/{client_id}/", status_code=303)
    return _page(request, "login.html", client_id, error=None)


def _client_ip(request: Request) -> str:
    xff = request.headers.get("x-forwarded-for", "").strip()
    if xff:
        parts = [p.strip() for p in xff.split(",") if p.strip()]
        if parts:
            hops = max(1, get_settings().trusted_proxy_hops)
            idx = max(0, len(parts) - hops)
            return parts[idx]
    return request.client.host if request.client else "?"


@router.post("/login")
def login(request: Request, client_id: str, username: str = Form(""), pin: str = Form("")):
    runtime = _client(request, client_id)
    service, sessions = _service(request, client_id)
    username = username.strip().lower()
    key = (_client_ip(request), username)
    throttle = LoginThrottle(repo=runtime.repo)
    if throttle.locked(key):
        return _page(request, "login.html", client_id, error="Too many attempts, try later.")
    good = False
    if username == ADMIN_USERNAME:
        try:
            good = same_secret(pin, runtime.secret(runtime.config.dashboard.password_secret))
        except SecretNotFound:
            log.warning("Admin login impossible: dashboard password secret is not set")
    else:
        staff = service.user(username)
        good = bool(staff and verify_pin(pin, staff.pin_hash))
    if not good:
        throttle.failed(key)
        return _page(request, "login.html", client_id, error="Wrong name or PIN.")
    throttle.ok(key)
    response = RedirectResponse(f"/d/{client_id}/", status_code=303)
    secure = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    auth_ver = runtime.repo.get_auth_version(client_id, username) if hasattr(runtime.repo, "get_auth_version") else 1
    response.set_cookie(COOKIE, sessions.make(client_id, username, auth_version=auth_ver), max_age=30 * 86400, httponly=True,
                        samesite="lax", secure=secure, path=f"/d/{client_id}")
    return response


@router.post("/logout", dependencies=[Depends(verify_form_csrf)])
def logout(request: Request, client_id: str):
    token = request.cookies.get(COOKIE)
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
    response = _login_redirect(client_id)
    response.delete_cookie(COOKIE, path=f"/d/{client_id}")
    return response


# --------------------------------------------------------------------------- lead board


@router.get("/", response_class=HTMLResponse)
def home(request: Request, client_id: str, tab: str | None = None, showroom: str = "", page: int = 1,
         msg: str | None = None):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    if tab is not None:  # older links: /?tab=hot is the lead list
        return _leads_page(request, client_id, service, user, tab, showroom, page, msg)
    if redir := _require_section(client_id, user, "overview"):
        return redir
    data = service.overview(user)
    hour = to_ist(service.clock.now()).hour
    greeting = "Good morning" if hour < 12 else "Good afternoon" if hour < 17 else "Good evening"
    return _page(request, "overview.html", client_id, user=user, active="home", counts=data["counts"], data=data,
                 msg=msg, greeting=greeting, today=_ist(service.clock.now(), "%A, %d %B"),
                 ago=lambda v: _ago(v, service.clock.now()))


@router.get("/pipeline", response_class=HTMLResponse)
def pipeline(request: Request, client_id: str, showroom: str = "", msg: str | None = None):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    if redir := _require_section(client_id, user, "leads", "calls"):
        return redir
    cols, rooms = service.pipeline_board(user, showroom=showroom)
    return _page(
        request, "pipeline.html", client_id,
        user=user, active="pipeline", msg=msg,
        columns=PIPELINE_COLUMNS, cols=cols, rooms=rooms, f_room=showroom,
        ago=lambda v: _ago(v, service.clock.now()),
    )


def _require_marketing_or_boss(user) -> None:
    if not DashboardService.is_marketing_or_boss(user):
        raise HTTPException(403, "Forbidden")


@router.get("/waiting-stock", response_class=HTMLResponse)
def waiting_stock(
    request: Request, client_id: str, model: str = "", budget: str = "",
    showroom: str = "", page: int = 1, msg: str | None = None,
):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    _require_marketing_or_boss(user)
    budget_max = int(budget) if budget.strip().isdigit() else None
    rows, total, rooms = service.waiting_stock_page(
        user, model=model, budget_max=budget_max, showroom=showroom, page=page, page_size=PAGE_SIZE,
    )
    pages = max(1, -(-total // PAGE_SIZE))
    page = min(max(page, 1), pages)
    return _page(
        request, "waiting_stock.html", client_id,
        user=user, active="waiting_stock", msg=msg,
        rows=rows, total=total, page=page, pages=pages,
        rooms=rooms, f_model=model, f_budget=budget, f_room=showroom,
    )


@router.post("/waiting-stock/{req_id}/edit", dependencies=[Depends(verify_form_csrf)])
def waiting_stock_edit(
    request: Request, client_id: str, req_id: str,
    model: str = Form(""), min_year: str = Form(""), budget_max: str = Form(""),
    fuel: str = Form(""), notes: str = Form(""),
):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    _require_marketing_or_boss(user)
    yr = int(min_year) if min_year.strip().isdigit() else None
    bmax = int(budget_max) if budget_max.strip().isdigit() else None
    try:
        service.edit_requirement_profile(
            user, req_id, model=model, min_year=yr, budget_max=bmax, fuel=fuel, notes=notes,
        )
        note = "Requirement profile updated."
    except DashboardError as exc:
        note = str(exc)
    return RedirectResponse(f"/d/{client_id}/waiting-stock?msg={quote(note)}", status_code=303)


@router.post("/waiting-stock/{req_id}/close", dependencies=[Depends(verify_form_csrf)])
def waiting_stock_close(request: Request, client_id: str, req_id: str):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    _require_marketing_or_boss(user)
    try:
        service.close_requirement_profile(user, req_id)
        note = "Requirement profile closed."
    except DashboardError as exc:
        note = str(exc)
    return RedirectResponse(f"/d/{client_id}/waiting-stock?msg={quote(note)}", status_code=303)


@router.post("/waiting-stock/{req_id}/check", dependencies=[Depends(verify_form_csrf)])
def waiting_stock_check(request: Request, client_id: str, req_id: str):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    _require_marketing_or_boss(user)
    report = _client(request, client_id).alerts.run_for_requirement(req_id)
    if report.aborted:
        note = f"Match check aborted: {report.aborted}"
    elif report.deferred:
        note = f"Match check deferred: {report.deferred}"
    elif report.sent:
        note = f"Sent {report.sent} match alert."
    elif report.skipped:
        reasons = ", ".join(report.skipped.keys())
        note = f"No alert sent ({reasons})."
    else:
        note = "No matching available cars found right now."
    return RedirectResponse(f"/d/{client_id}/waiting-stock?msg={quote(note)}", status_code=303)


@router.get("/auto-match-log", response_class=HTMLResponse)
def auto_match_log(
    request: Request, client_id: str, date: str = "", status: str = "",
    showroom: str = "", page: int = 1, msg: str | None = None,
):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    _require_marketing_or_boss(user)
    rows, total, rooms = service.auto_match_log_page(
        user, date_str=date, status=status, showroom=showroom, page=page, page_size=PAGE_SIZE,
    )
    pages = max(1, -(-total // PAGE_SIZE))
    page = min(max(page, 1), pages)
    return _page(
        request, "auto_match_log.html", client_id,
        user=user, active="auto_match_log", msg=msg,
        rows=rows, total=total, page=page, pages=pages,
        rooms=rooms, f_date=date, f_status=status, f_room=showroom,
    )


def _export_filters_str(**kw: str) -> str:
    return ", ".join(f"{k}={v}" for k, v in kw.items() if v)


@router.get("/leads/export")
def leads_export(
    request: Request, client_id: str, format: str = "csv", tab: str = "hot",
    showroom: str = "", assigned: str = "", ftype: str = "", q: str = "",
):
    from app.dashboard.exports import stream_export_response

    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    if not (user.has_section("leads") or user.has_section("calls")):
        raise HTTPException(403, "Forbidden")
    headers = ["Name", "Phone", "Temp", "Stage", "Reason", "Showroom", "Assigned", "Attempts", "Follow-up", "Created"]
    rows_iter = service.iter_leads_export(user, tab=tab, showroom=showroom, assigned_to=assigned, forward_type=ftype, q=q)
    f_str = _export_filters_str(tab=tab, showroom=showroom, assigned=assigned, ftype=ftype, q=q)
    return stream_export_response(
        filename=f"{client_id}-leads",
        fmt=format,
        headers=headers,
        rows_iter=rows_iter,
        on_complete=lambda n: service.record_export_audit(user, what="leads", fmt=format, filters=f_str, row_count=n),
    )


@router.get("/pipeline/export")
def pipeline_export(request: Request, client_id: str, format: str = "csv", showroom: str = ""):
    from app.dashboard.exports import stream_export_response

    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    if not (user.has_section("leads") or user.has_section("calls")):
        raise HTTPException(403, "Forbidden")
    headers = ["Name", "Phone", "Column", "Stage", "Temp", "Reason", "Showroom", "Assigned", "Days in stage"]
    rows_iter = service.iter_pipeline_export(user, showroom=showroom)
    f_str = _export_filters_str(showroom=showroom)
    return stream_export_response(
        filename=f"{client_id}-pipeline",
        fmt=format,
        headers=headers,
        rows_iter=rows_iter,
        on_complete=lambda n: service.record_export_audit(user, what="pipeline", fmt=format, filters=f_str, row_count=n),
    )


@router.get("/stock/export")
def stock_export(request: Request, client_id: str, format: str = "csv", showroom: str = "", q: str = ""):
    from app.dashboard.exports import stream_export_response

    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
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

    def _rows():
        for c in cars:
            yield [c.id, c.title, c.price, c.km, c.fuel, c.transmission or "", c.owners, c.location or ""]

    f_str = _export_filters_str(showroom=showroom, q=q)
    return stream_export_response(
        filename=f"{client_id}-stock",
        fmt=format,
        headers=["ID", "Car", "Price", "KM", "Fuel", "Gearbox", "Owners", "Showroom"],
        rows_iter=_rows(),
        on_complete=lambda n: service.record_export_audit(user, what="stock", fmt=format, filters=f_str, row_count=n),
    )


@router.get("/waiting-stock/export")
def waiting_stock_export(
    request: Request, client_id: str, format: str = "csv",
    model: str = "", budget: str = "", showroom: str = "",
):
    from app.dashboard.exports import stream_export_response

    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    _require_marketing_or_boss(user)
    budget_max = int(budget) if budget.strip().isdigit() else None
    rows_iter = service.iter_waiting_stock_export(user, model=model, budget_max=budget_max, showroom=showroom)
    f_str = _export_filters_str(model=model, budget=budget, showroom=showroom)
    return stream_export_response(
        filename=f"{client_id}-waiting-stock",
        fmt=format,
        headers=["Customer", "Phone", "Model", "Min year", "Max budget", "Fuel", "Branch", "Days waiting", "Expires"],
        rows_iter=rows_iter,
        on_complete=lambda n: service.record_export_audit(user, what="waiting_stock", fmt=format, filters=f_str, row_count=n),
    )


@router.get("/auto-match-log/export")
def auto_match_log_export(
    request: Request, client_id: str, format: str = "csv",
    date: str = "", status: str = "", showroom: str = "",
):
    from app.dashboard.exports import stream_export_response

    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    _require_marketing_or_boss(user)
    rows_iter = service.iter_auto_match_log_export(user, date_str=date, status=status, showroom=showroom)
    f_str = _export_filters_str(date=date, status=status, showroom=showroom)
    return stream_export_response(
        filename=f"{client_id}-auto-match-log",
        fmt=format,
        headers=["Customer", "Phone", "Car ID", "Branch", "Sent at", "Status", "Delivered", "Read", "Replied", "Reopened HOT", "Opted out", "Car Sold"],
        rows_iter=rows_iter,
        on_complete=lambda n: service.record_export_audit(user, what="auto_match_log", fmt=format, filters=f_str, row_count=n),
    )


@router.get("/reports", response_class=HTMLResponse)
def reports(request: Request, client_id: str, date_from: str = "", date_to: str = "", msg: str | None = None):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    if not DashboardService.can_view_reports(user):
        return _page(request, "403.html", client_id, user=user, active="home", detail="Reports access is restricted to Admin.", status_code=403)
    data = service.reports_data(user, date_from=date_from, date_to=date_to)
    return _page(request, "reports.html", client_id, user=user, active="reports", msg=msg, data=data)


@router.get("/reports/export")
def reports_export(
    request: Request, client_id: str, table: str = "leads_source_score",
    format: str = "csv", date_from: str = "", date_to: str = "",
):
    from app.dashboard.exports import stream_export_response

    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    if not DashboardService.can_view_reports(user):
        return _page(request, "403.html", client_id, user=user, active="home", detail="Reports access is restricted to Admin.", status_code=403)
    data = service.reports_data(user, date_from=date_from, date_to=date_to)
    table_headers = {
        "leads_source_score": ["Source", "Score", "Count"],
        "marketing_calls": ["Calls made", "Connected", "Connect rate %", "Avg first call (min)"],
        "conversion_funnel": ["Stage", "Count"],
        "sales_breakdown": ["Branch", "Executive", "Model", "Sold", "Revenue"],
        "lost_reasons": ["Reason", "Count"],
        "stock_aging": ["Car ID", "Branch", "Car", "Status", "Price", "Days in stock"],
        "auto_match_funnel": ["Step", "Count"],
    }
    if table not in table_headers:
        raise HTTPException(400, "Unknown report table")
    rows = data[table]
    f_str = _export_filters_str(table=table, date_from=data["date_from"], date_to=data["date_to"])
    return stream_export_response(
        filename=f"{client_id}-report-{table}",
        fmt=format,
        headers=table_headers[table],
        rows_iter=iter(rows),
        on_complete=lambda n: service.record_export_audit(user, what=f"report:{table}", fmt=format, filters=f_str, row_count=n),
    )


@router.get("/leads", response_class=HTMLResponse)
def leads(request: Request, client_id: str, tab: str = "hot", showroom: str = "", assigned: str = "",
          ftype: str = "", q: str = "", page: int = 1, msg: str | None = None):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    return _leads_page(request, client_id, service, user, tab, showroom, page, msg, assigned, ftype, q)


@router.post("/leads/bulk", dependencies=[Depends(verify_form_csrf)])
def leads_bulk(request: Request, client_id: str, keys: list[str] = Form([]), temp: str = Form(""),
               stage: str = Form(""), assign_to: str = Form(""), back: str = Form("")):
    """Set the rating, stage, or assignee of several leads at once (the checkboxes in the leads table)."""
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    done = 0
    for key in keys[:100]:
        try:
            if assign_to:
                service.assign_lead(user, key, None if assign_to == "__unassign__" else assign_to)
            if temp or stage:
                service.update(user, key, temp=temp or None, stage=stage or None, comment="", follow_up=None)
            if assign_to or temp or stage:
                done += 1
        except DashboardError:
            continue
    target = back if back.startswith(f"/d/{client_id}/") else f"/d/{client_id}/leads?tab=hot"
    note = f"Updated {done} lead{'s' if done != 1 else ''}." if done else "Pick at least one lead first."
    return RedirectResponse(f"{target}{'&' if '?' in target else '?'}msg={quote(note)}", status_code=303)


PAGE_SIZE = 12


def _leads_page(request, client_id, service, user, tab, showroom, page=1, msg=None, assigned="", ftype="", q=""):
    if redir := _require_section(client_id, user, "leads", "calls"):
        return redir
    tab = tab if tab in TABS else "hot"
    cards, total, page, pages, counts, rooms = service.board_page(
        user, tab, showroom, page, PAGE_SIZE, assigned_to=assigned, forward_type=ftype, q=q
    )
    return _page(request, "leads.html", client_id, user=user, active="leads", tab=tab, msg=msg,
                 cards=cards, total=total, page=page, pages=pages,
                 counts=counts, tabs=TABS, rooms=rooms, f_room=showroom, f_assigned=assigned, f_type=ftype,
                 f_q=q, auto_assign=service.auto_assign_enabled(),
                 assignees=service.assignable_staff(user),
                 ago=lambda v: _ago(v, service.clock.now()))


# --------------------------------------------------------------------------- team (manager only)


def _team_redirect(client_id: str, msg: str) -> RedirectResponse:
    return RedirectResponse(f"/d/{client_id}/team?msg={msg}", status_code=303)


@router.get("/team", response_class=HTMLResponse)
def team(request: Request, client_id: str, msg: str | None = None):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    if not user.is_admin or not user.has_section("team"):
        raise HTTPException(404)
    rooms = service.filters(user)
    return _page(request, "team.html", client_id, user=user, active="team", rows=service.team(user), rooms=rooms,
                 org=service.org_summary(), sections=service.available_sections(),
                 capabilities=service.available_capabilities(), roles=service.available_roles(),
                 removed_roles=REMOVED_ROLES, msg=msg, counts={}, ago=lambda v: _ago(v, service.clock.now()))


@router.post("/team/add", dependencies=[Depends(verify_form_csrf)])
def team_add(request: Request, client_id: str, username: str = Form(""), name: str = Form(""),
             pin: str = Form(""), showroom: str = Form(""), role: str = Form("salesman"),
             role_label: str = Form(""), department: str = Form(""), reports_to: str = Form(""),
             phone: str = Form(""), assigned_branches: list[str] = Form([]),
             allowed_sections: list[str] = Form([]), capabilities: list[str] = Form([])):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    try:
        service.add_salesman(
            user, username, name, pin, showroom,
            role=role, role_label=role_label, department=department, reports_to=reports_to,
            phone=phone, assigned_branches=assigned_branches,
            allowed_sections=allowed_sections, capabilities=capabilities,
        )
    except DashboardError as exc:
        return _team_redirect(client_id, str(exc))
    return _team_redirect(client_id, "Section login saved.")


@router.post("/team/{username}/access", dependencies=[Depends(verify_form_csrf)])
def team_access(request: Request, client_id: str, username: str,
                role_label: str = Form(""), department: str = Form(""), reports_to: str = Form(""),
                showroom: str = Form(""), phone: str = Form(""),
                assigned_branches: list[str] = Form([]),
                allowed_sections: list[str] = Form([]), capabilities: list[str] = Form([])):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    try:
        service.update_access(
            user, username,
            role_label=role_label, department=department, reports_to=reports_to,
            showroom=showroom, phone=phone, assigned_branches=assigned_branches,
            allowed_sections=allowed_sections, capabilities=capabilities,
        )
    except DashboardError as exc:
        return _team_redirect(client_id, str(exc))
    return _team_redirect(client_id, "Section permissions updated.")


@router.post("/team/{username}/role", dependencies=[Depends(verify_form_csrf)])
def team_role(request: Request, client_id: str, username: str, role: str = Form(""), showroom: str = Form("")):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    try:
        service.update_role(user, username, role, showroom)
    except DashboardError as exc:
        return _team_redirect(client_id, str(exc))
    return _team_redirect(client_id, "Role updated.")


@router.post("/team/{username}/unlock", dependencies=[Depends(verify_form_csrf)])
def team_unlock(request: Request, client_id: str, username: str):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    try:
        service.unlock_account(user, username)
    except DashboardError as exc:
        return _team_redirect(client_id, str(exc))
    return _team_redirect(client_id, "Account unlocked.")


@router.post("/team/{username}/active", dependencies=[Depends(verify_form_csrf)])
def team_active(request: Request, client_id: str, username: str, active: str = Form("1")):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    try:
        service.set_active(user, username, active == "1")
    except DashboardError as exc:
        return _team_redirect(client_id, str(exc))
    return _team_redirect(client_id, "Done.")


@router.post("/team/{username}/pin", dependencies=[Depends(verify_form_csrf)])
def team_pin(request: Request, client_id: str, username: str, pin: str = Form("")):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    try:
        service.reset_pin(user, username, pin)
    except DashboardError as exc:
        return _team_redirect(client_id, str(exc))
    return _team_redirect(client_id, "PIN changed.")


@router.get("/lead/{key}", response_class=HTMLResponse)
def lead(request: Request, client_id: str, key: str, stage: str = "", msg: str | None = None):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    if redir := _require_section(client_id, user, "leads", "calls"):
        return redir
    detail = service.detail(user, key)
    if detail is None:
        raise HTTPException(404)
    if stage in SALES_STAGES and stage != "sold":
        detail.card.stage = stage
    tab = "closed" if detail.card.stage in ("sold", "lost") else detail.card.temp
    return _page(request, "lead.html", client_id, user=user, active="leads", tab=tab, d=detail, msg=msg,
                 stages=SALES_STAGES, stage_labels=STAGE_LABELS, temps=TEMPERATURES,
                 rooms=service.filters(user),
                 auto_assign=service.auto_assign_enabled(),
                 assignees=service.assignable_staff(user),
                 yard_choices=service.selectable_yard_cars_for_lead(user, detail.card.showroom),
                 today_ist=to_ist(service.clock.now()).strftime("%Y-%m-%d"),
                 stage_param=stage,
                 can_undo_sale=(normalize_role(user.role) in ("admin", "branch_manager")),
                 tomorrow=quick_follow_up(service.clock, 1), in3=quick_follow_up(service.clock, 3),
                 in7=quick_follow_up(service.clock, 7),
                 follow_value=(to_ist(detail.card.follow_up_at).strftime("%Y-%m-%d")
                               if detail.card.follow_up_at else ""))


def _back(client_id: str, key: str, msg: str) -> RedirectResponse:
    return RedirectResponse(f"/d/{client_id}/lead/{key}?msg={quote(msg)}", status_code=303)


@router.post("/lead/{key}/sell", dependencies=[Depends(verify_form_csrf)])
def lead_sell(
    request: Request, client_id: str, key: str,
    car_id: str = Form(""), sold_price: str = Form(""), sale_date: str = Form(""),
    other_make: str = Form(""), other_model: str = Form(""),
    other_year: str = Form(""), other_reg: str = Form(""),
):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    price_int = int(sold_price) if sold_price.strip().isdigit() else None
    yr_int = int(other_year) if other_year.strip().isdigit() else None
    try:
        service.sell_lead(
            user, key, car_id=car_id, sold_price=price_int, sale_date=sale_date,
            other_make=other_make, other_model=other_model, other_year=yr_int, other_reg=other_reg,
        )
    except DashboardError as exc:
        err = str(exc)
        wants_json = "application/json" in (request.headers.get("accept") or "")
        status = 404 if "not found" in err.lower() else 400
        if wants_json:
            return JSONResponse({"error": err}, status_code=status)
        return _back(client_id, key, err)
    if car_id.strip() == "__other__":
        return _back(client_id, key, "Marked Sold. Remember to remove this car from the Google Sheet.")
    return _back(client_id, key, "Marked Sold and updated stock.")


@router.post("/lead/{key}/undo-sale", dependencies=[Depends(verify_form_csrf)])
def lead_undo_sale(request: Request, client_id: str, key: str, reason: str = Form("")):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    if normalize_role(user.role) not in ("admin", "branch_manager"):
        raise HTTPException(403, "Only Boss or Sales Manager can undo a sale.")
    try:
        service.undo_sale(user, key, reason=reason)
    except DashboardError as exc:
        err = str(exc)
        status = 404 if "not found" in err.lower() else 400
        wants_json = "application/json" in (request.headers.get("accept") or "")
        if wants_json:
            return JSONResponse({"error": err}, status_code=status)
        return _back(client_id, key, err)
    return _back(client_id, key, "Sale undone — car returned to available stock.")


@router.post("/lead/{key}/reserve", dependencies=[Depends(verify_form_csrf)])
def lead_reserve(request: Request, client_id: str, key: str, car_id: str = Form("")):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    try:
        yc = service.reserve_car(user, key, car_id=car_id)
    except DashboardError as exc:
        return _back(client_id, key, str(exc))
    return _back(client_id, key, f"Reserved {yc.year} {yc.make} {yc.model} for 3 days.")


@router.post("/lead/{key}/forward", dependencies=[Depends(verify_form_csrf)])
def lead_forward(request: Request, client_id: str, key: str, note: str = Form(""),
                 showroom: str = Form(""), follow_up: str = Form(""), forward_type: str = Form("")):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    try:
        service.forward_to_sales(
            user, key, note, showroom=showroom, follow_up=follow_up or None, forward_type=forward_type
        )
    except DashboardError as exc:
        return _back(client_id, key, str(exc))
    return _back(client_id, key, "Forwarded to Sales Manager for assignment.")


@router.post("/lead/{key}/accept", dependencies=[Depends(verify_form_csrf)])
def lead_accept(request: Request, client_id: str, key: str, back: str = Form("")):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    try:
        service.accept_ownership(user, key)
    except DashboardError as exc:
        if back.startswith(f"/d/{client_id}/"):
            return RedirectResponse(f"{back}{'&' if '?' in back else '?'}msg={quote(str(exc))}", status_code=303)
        return _back(client_id, key, str(exc))
    note = f"Ownership accepted by {user.name}."
    if back.startswith(f"/d/{client_id}/"):
        return RedirectResponse(f"{back}{'&' if '?' in back else '?'}msg={quote(note)}", status_code=303)
    return _back(client_id, key, note)


@router.post("/lead/{key}/stage", dependencies=[Depends(verify_form_csrf)])
def lead_stage(request: Request, client_id: str, key: str, stage: str = Form(""),
               reason: str = Form(""), back: str = Form("")):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    wants_json = "application/json" in (request.headers.get("accept") or "")
    try:
        service.move_stage(user, key, stage, reason=reason)
    except DashboardError as exc:
        err = str(exc)
        status = 404 if "not found" in err.lower() else 400
        if wants_json:
            return JSONResponse({"error": err}, status_code=status)
        if status == 404:
            raise HTTPException(404, err) from exc
        if back.startswith(f"/d/{client_id}/"):
            return RedirectResponse(f"{back}{'&' if '?' in back else '?'}msg={quote(err)}", status_code=303)
        raise HTTPException(status, err) from exc
    if wants_json:
        return JSONResponse({"ok": True, "stage": stage})
    note = f"Moved to {STAGE_LABELS.get(stage, stage)}."
    if back.startswith(f"/d/{client_id}/"):
        return RedirectResponse(f"{back}{'&' if '?' in back else '?'}msg={quote(note)}", status_code=303)
    return _back(client_id, key, note)


@router.post("/lead/{key}/car-found", dependencies=[Depends(verify_form_csrf)])
def lead_car_found(request: Request, client_id: str, key: str, stage: str = Form("test_drive"),
                   back: str = Form("")):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    wants_json = "application/json" in (request.headers.get("accept") or "")
    try:
        service.car_found_continue(user, key, stage)
    except DashboardError as exc:
        err = str(exc)
        status = 404 if "not found" in err.lower() else 400
        if wants_json:
            return JSONResponse({"error": err}, status_code=status)
        if status == 404:
            raise HTTPException(404, err) from exc
        if back.startswith(f"/d/{client_id}/"):
            return RedirectResponse(f"{back}{'&' if '?' in back else '?'}msg={quote(err)}", status_code=303)
        raise HTTPException(status, err) from exc
    if wants_json:
        return JSONResponse({"ok": True, "stage": stage})
    note = f"Car found — moved to {STAGE_LABELS.get(stage, stage)}."
    if back.startswith(f"/d/{client_id}/"):
        return RedirectResponse(f"{back}{'&' if '?' in back else '?'}msg={quote(note)}", status_code=303)
    return _back(client_id, key, note)


@router.post("/lead/{key}/assign", dependencies=[Depends(verify_form_csrf)])
def lead_assign(request: Request, client_id: str, key: str, assigned_to: str = Form(""), back: str = Form("")):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    try:
        target = service.assign_lead(user, key, assigned_to or None)
    except DashboardError as exc:
        if back.startswith(f"/d/{client_id}/"):
            return RedirectResponse(f"{back}{'&' if '?' in back else '?'}msg={quote(str(exc))}", status_code=303)
        return _back(client_id, key, str(exc))
    note = f"Assigned to {target.name}." if target else "Lead unassigned."
    if back.startswith(f"/d/{client_id}/"):
        return RedirectResponse(f"{back}{'&' if '?' in back else '?'}msg={quote(note)}", status_code=303)
    return _back(client_id, key, note)


@router.post("/lead/{key}/ai", dependencies=[Depends(verify_form_csrf)])
def ai_switch(request: Request, client_id: str, key: str, paused: str = Form("1")):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    try:
        service.set_ai_paused(user, key, paused == "1")
    except DashboardError as exc:
        return _back(client_id, key, str(exc))
    return _back(client_id, key, "AI paused. The bot will not reply to this customer." if paused == "1"
                 else "AI resumed. The bot will reply to this customer again.")


@router.post("/lead/{key}/call", response_class=HTMLResponse, dependencies=[Depends(verify_form_csrf)])
def call(request: Request, client_id: str, key: str):
    """Logs the call and opens the phone's dialer. The number is only on this page, never in a list."""
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    try:
        phone = service.start_call(user, key)
    except DashboardError as exc:
        return _back(client_id, key, str(exc))
    return _page(request, "call.html", client_id, key=key, tel=f"tel:{phone}")


def _trigger_call_retries(client_rt) -> None:
    try:
        client_rt.alerts.process_call_retries()
    except Exception:
        log.exception("Background call-retry messaging failed")


@router.post("/lead/{key}/update", dependencies=[Depends(verify_form_csrf)])
def update(request: Request, client_id: str, key: str, background_tasks: BackgroundTasks,
           temp: str = Form(""), stage: str = Form(""),
           comment: str = Form(""), follow_up: str | None = Form(None), call_outcome: str = Form("")):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    try:
        updated = service.update(
            user, key, temp=temp or None, stage=stage or None, comment=comment,
            follow_up=follow_up, call_outcome=call_outcome or None,
        )
    except DashboardError as exc:
        return _back(client_id, key, str(exc))
    if call_outcome in ("no_answer", "busy", "switched_off") and updated.call_attempts == 1:
        background_tasks.add_task(_trigger_call_retries, _client(request, client_id))
    return _back(client_id, key, "Saved.")


# --------------------------------------------------------------------------- new lead (what the customer wants)


def _new_lead_page(request, client_id, service, user, error=None, form=None, status_code=200):
    rooms = service.filters(user)
    response = _page(request, "newlead.html", client_id, user=user, active="new", rooms=rooms,
                     error=error, f=form or {})
    response.status_code = status_code
    return response


@router.get("/new-lead", response_class=HTMLResponse)
def new_lead_form(request: Request, client_id: str):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    if redir := _require_section(client_id, user, "new_lead"):
        return redir
    return _new_lead_page(request, client_id, service, user)


@router.post("/new-lead", response_class=HTMLResponse, dependencies=[Depends(verify_form_csrf)])
def new_lead(request: Request, client_id: str, name: str = Form(""), phone: str = Form(""),
             models: str = Form(""), budget: str = Form(""), fuel: str = Form(""), gearbox: str = Form(""),
             body_type: str = Form(""), notes: str = Form(""), consent: str = Form(""),
             showroom: str = Form("")):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    if redir := _require_section(client_id, user, "new_lead"):
        return redir
    if not user.has_capability("edit"):
        raise HTTPException(403, "Permission denied.")
    form = dict(name=name, phone=phone, models=models, budget=budget, fuel=fuel, gearbox=gearbox,
                body_type=body_type, notes=notes, consent=bool(consent), showroom=showroom)
    if user.is_admin:
        showroom = showroom or None
    else:  # a salesman's lead is filed under their own showroom
        showroom = user.showroom
    try:
        message = _client(request, client_id).leads.create_from_form(
            username=user.username, name=name, phone_raw=phone, models_text=models, budget_lakh=budget, fuel=fuel,
            gearbox=gearbox, body_type=body_type, notes=notes, consent=bool(consent), showroom=showroom)
    except ValueError as exc:
        return _new_lead_page(request, client_id, service, user, error=str(exc), form=form, status_code=422)
    key = service.key(normalize_phone(phone))
    return RedirectResponse(f"/d/{client_id}/lead/{key}?msg={quote(message)}", status_code=303)


# --------------------------------------------------------------------------- stock (+ yard cars)


@router.get("/stock", response_class=HTMLResponse)
def stock(request: Request, client_id: str, showroom: str = "", q: str = "", page: int = 1, msg: str | None = None):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    if redir := _require_section(client_id, user, "stock"):
        return redir
    try:
        cars = [c for c in _client(request, client_id).inventory.list_all_cars() if c.status == "available"]
        error = None
    except Exception:  # the stock source is down: say so instead of a blank page
        cars, error = [], "The stock list is not available right now. Please try again in a minute."
    rooms = sorted({c.location for c in cars if c.location})
    if showroom:
        cars = [c for c in cars if c.location == showroom]
    needle = q.strip().lower()
    if needle:
        cars = [c for c in cars if needle in f"{c.id} {c.title} {c.color} {c.fuel} {c.location}".lower()]
    cars.sort(key=lambda c: (c.listed_on is None, c.listed_on), reverse=True)
    pages = max(1, -(-len(cars) // PAGE_SIZE))
    page = min(max(page, 1), pages)
    # Yard cars: staff add them before the car is in the app; each is deleted once its plate shows up there.
    yard = [yc for yc in service.list_yard_cars_for_user(user) if (yc.status or "").lower() != "sold"]
    return _page(
        request, "stock.html", client_id, user=user, active="stock",
        cars=cars[(page - 1) * PAGE_SIZE:page * PAGE_SIZE],
        msg=msg,
        total=len(cars), page=page, pages=pages, rooms=rooms, f_room=showroom, q=q, error=error,
        yard=yard, can_manage_stock=service.can_manage_stock(user),
        yard_rooms=_yard_rooms(service, user, rooms),
    )


def _yard_rooms(service: DashboardService, user: StaffUser, stock_rooms: list[str]) -> list[str]:
    """Showrooms a yard car can be added to: own showroom for branch staff, else the app's showroom names (so a
    yard car and the app agree), or the configured branches when the stock list is down."""
    own = service._own_branch_only(user)
    if own:
        return [own]
    names = {r.removesuffix(" showroom") for r in stock_rooms if r} or set(service.filters(user) or [])
    return sorted(n for n in names if n)


def _app_plates(request: Request, client_id: str) -> set[str]:
    fn = getattr(_client(request, client_id).inventory, "listed_plates", None)
    try:
        return fn() if fn else set()
    except Exception:
        return set()


@router.post("/stock/add", dependencies=[Depends(verify_form_csrf)])
def stock_add(
    request: Request, client_id: str, background_tasks: BackgroundTasks,
    reg_no: str = Form(""), branch: str = Form(""), make: str = Form(""), model: str = Form(""),
    variant: str = Form(""), year: int = Form(2020), fuel: str = Form("petrol"), transmission: str = Form(""),
    km_driven: int = Form(0), color: str = Form(""), owners: int = Form(1), price: int = Form(0),
    body_type: str = Form(""),
):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    try:
        car, matched = service.add_yard_car(
            user, branch=branch, make=make, model=model, variant=variant, year=year, fuel=fuel,
            transmission=transmission, km_driven=km_driven, color=color, owners=owners, price=price,
            body_type=body_type, reg_no=reg_no, listed_plates=_app_plates(request, client_id),
        )
    except DashboardError as exc:
        return RedirectResponse(f"/d/{client_id}/stock?msg={quote(str(exc))}#yard", status_code=303)
    background_tasks.add_task(_trigger_car_alerts, _client(request, client_id), yard_car_to_car(car))
    note = f"Added {car.year} {car.make} {car.model} ({car.car_id}) to the {car.branch} yard."  # never the plate: URLs are logged
    if matched:
        note += f" {matched} waiting customer{'s' if matched != 1 else ''} will be told."
    return RedirectResponse(f"/d/{client_id}/stock?msg={quote(note)}#yard", status_code=303)


@router.post("/stock/{car_id}/update", dependencies=[Depends(verify_form_csrf)])
def stock_update(request: Request, client_id: str, car_id: str, background_tasks: BackgroundTasks,
                 price: int = Form(0), status: str = Form("")):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    try:
        car, matched, should_trigger = service.update_yard_car(user, car_id, price=price or None, status=status)
    except DashboardError as exc:
        return RedirectResponse(f"/d/{client_id}/stock?msg={quote(str(exc))}#yard", status_code=303)
    if should_trigger:
        background_tasks.add_task(_trigger_car_alerts, _client(request, client_id), yard_car_to_car(car))
    note = f"Saved {car.make} {car.model} ({car.car_id}): {car.status}."
    return RedirectResponse(f"/d/{client_id}/stock?msg={quote(note)}#yard", status_code=303)


@router.post("/stock/{car_id}/delete", dependencies=[Depends(verify_form_csrf)])
def stock_delete(request: Request, client_id: str, car_id: str):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    try:
        car = service.delete_yard_car(user, car_id)
    except DashboardError as exc:
        return RedirectResponse(f"/d/{client_id}/stock?msg={quote(str(exc))}#yard", status_code=303)
    note = f"Removed {car.year} {car.make} {car.model} ({car.car_id}) from the yard list."
    return RedirectResponse(f"/d/{client_id}/stock?msg={quote(note)}#yard", status_code=303)


def _trigger_car_alerts(client_rt, car) -> None:
    """Used by the /api/v1 yard endpoints (the dashboard no longer adds yard cars)."""
    try:
        client_rt.alerts.run_for_car(car)
    except Exception:
        log.exception("Background alert matching failed for %s", car.id)


# --------------------------------------------------------------------------- WhatsApp Coexistence Inbox


@router.get("/chats")
def chats_alias(client_id: str):
    return RedirectResponse(f"/d/{client_id}/inbox", status_code=303)


@router.get("/inbox", response_class=HTMLResponse)
@router.get("/inbox/{key}", response_class=HTMLResponse)
def inbox_page(request: Request, client_id: str, key: str = "", filter: str = "all", q: str = ""):
    service, sessions = _service(request, client_id)
    cookie = request.cookies.get(COOKIE) or ""
    user = _resolve_user(service, sessions, cookie, client_id)
    if not user:
        return _login_redirect(client_id)
    if normalize_role(user.role) not in ("admin", "marketing_manager"):
        return _page(request, "403.html", client_id, user=user, active="home", detail="WhatsApp inbox access is restricted to Admin and Marketing Manager.", status_code=403)
    if redir := _require_section(client_id, user, "inbox", "whatsapp"):
        return redir
    inbox = _inbox_service(request, client_id)
    initial_list = inbox.list_conversations(user, filter_name=filter, search=q, limit=80)
    selected_key = key or ""
    if selected_key and not any(c["key"] == selected_key for c in initial_list["conversations"]):
        if inbox.resolve_phone(selected_key) is None:
            selected_key = ""
    csrf = sessions.csrf_token(cookie, client_id, user.username)
    boot_data = {
        "client_id": client_id,
        "base": f"/d/{client_id}",
        "csrf_token": csrf,
        "user": {"username": user.username, "name": user.name, "role": user.role, "showroom": user.showroom},
        "voice_recording_supported": inbox.voice_recording_supported(),
        "selected_key": selected_key,
        "initial": initial_list,
        "seq": request.app.state.runtime.events.current_seq,
    }
    return _page(
        request, "inbox.html", client_id,
        user=user, active="inbox", csrf_token=csrf,
        boot_json=json.dumps(boot_data, ensure_ascii=False).replace("</", "<\\/"),
        unread_chats=initial_list["counts"]["unread"],
    )


@router.get("/api/events")
async def inbox_events(request: Request, client_id: str, last_event_id: int | None = None, once: int = 0):
    inbox, user, sessions, token = _api_auth(request, client_id, require_csrf=False)
    header_id = request.headers.get("last-event-id")
    if last_event_id is None and header_id and header_id.isdigit():
        last_event_id = int(header_id)
    bus = request.app.state.runtime.events
    service, _ = _service(request, client_id)

    async def _guarded_stream():
        async for chunk in bus.stream(
            client_id,
            last_event_id=last_event_id,
            is_disconnected=request.is_disconnected,
            once=bool(once),
        ):
            # Re-validate live user session/auth_version on each event frame
            live_user = _resolve_user(service, sessions, token, client_id)
            if live_user is None or normalize_role(live_user.role) not in ("admin", "marketing_manager"):
                break
            if normalize_role(live_user.role) == "marketing_manager":
                # Parse data: line from single- or multi-line SSE frame
                data_line = next((ln for ln in chunk.splitlines() if ln.startswith("data:")), None)
                if data_line is not None:
                    try:
                        payload = json.loads(data_line[5:].strip())
                        ev_phone = payload.get("phone")
                        ev_nid = payload.get("number_id")
                        ctx = inbox._auth_context(live_user)
                        if ev_nid and not AuthPolicy.can_access_whatsapp_inbox(ctx, client_id, ev_nid):
                            continue
                        if ev_phone and not inbox._can_access_phone(live_user, ev_phone):
                            continue
                    except Exception:
                        continue
            yield chunk

    return StreamingResponse(
        _guarded_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/api/conversations")
def api_list_conversations(
    request: Request,
    client_id: str,
    filter: str = "all",
    q: str = "",
    limit: int = 80,
    offset: int = 0,
    number_id: str = "",
):
    inbox, user, _, _ = _api_auth(request, client_id, require_csrf=False)
    try:
        return JSONResponse(inbox.list_conversations(
            user, filter_name=filter, search=q, limit=limit, offset=max(0, offset), number_id=number_id or None,
        ))
    except PermissionDeniedError as exc:
        raise HTTPException(403, str(exc)) from exc


@router.get("/api/conversations/{key}/messages")
def api_conversation_messages(
    request: Request,
    client_id: str,
    key: str,
    limit: int = 50,
    before_seq: int | None = None,
    after_seq: int | None = None,
):
    inbox, user, _, _ = _api_auth(request, client_id, require_csrf=False)
    try:
        data = inbox.get_messages(user, key, limit=limit, before_seq=before_seq, after_seq=after_seq)
    except PermissionDeniedError as exc:
        raise HTTPException(403, str(exc)) from exc
    except DashboardError as exc:
        raise HTTPException(404, str(exc)) from exc
    return JSONResponse(data)


async def _json_body(request: Request) -> dict:
    try:
        data = await request.json()
        return data if isinstance(data, dict) else {}
    except ValueError as exc:
        raise HTTPException(400, "Invalid JSON body.") from exc


@router.post("/api/conversations/{key}/messages")
async def api_send_message(request: Request, client_id: str, key: str):
    inbox, user, _, _ = _api_auth(
        request, client_id, require_csrf=True, sections=("inbox", "whatsapp"), capability="whatsapp_reply",
    )
    payload = await _json_body(request)
    try:
        sent = inbox.send_message(
            user, key,
            str(payload.get("text") or ""),
            client_msg_id=str(payload.get("client_msg_id") or ""),
        )
    except PermissionDeniedError as exc:
        return JSONResponse({"error": str(exc)}, status_code=403)
    except WindowClosedError as exc:
        return JSONResponse({"error": str(exc), "code": "window_closed"}, status_code=409)
    except DashboardError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return JSONResponse({"message": sent})


@router.get("/api/templates")
def api_list_templates(request: Request, client_id: str, refresh: int = 0):
    inbox, _, _, _ = _api_auth(request, client_id, require_csrf=False)
    return JSONResponse(inbox.list_approved_templates(force_refresh=bool(refresh)))


@router.post("/api/conversations/{key}/templates")
async def api_send_template(request: Request, client_id: str, key: str):
    inbox, user, _, _ = _api_auth(
        request, client_id, require_csrf=True, sections=("inbox", "whatsapp"), capability="whatsapp_reply",
    )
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
        return JSONResponse({"error": str(exc)}, status_code=400)
    return JSONResponse({"message": sent})


@router.post("/api/conversations/{key}/attachments")
async def api_upload_attachment(
    request: Request,
    client_id: str,
    key: str,
    file: UploadFile = File(...),
    caption: str = Form(""),
    voice: str = Form("0"),
):
    inbox, user, _, _ = _api_auth(
        request, client_id, require_csrf=True, sections=("inbox", "whatsapp"), capability="whatsapp_reply",
    )
    data = await file.read()
    try:
        sent = inbox.send_attachment(
            user, key,
            filename=file.filename or "attachment",
            content_type=file.content_type or "application/octet-stream",
            data=data,
            caption=caption,
            is_voice=(voice == "1"),
        )
    except WindowClosedError as exc:
        return JSONResponse({"error": str(exc), "code": "window_closed"}, status_code=409)
    except DashboardError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return JSONResponse({"message": sent})


@router.post("/api/conversations/{key}/retry/{message_id}")
def api_retry_message(request: Request, client_id: str, key: str, message_id: str):
    inbox, user, _, _ = _api_auth(
        request, client_id, require_csrf=True, sections=("inbox", "whatsapp"), capability="whatsapp_reply",
    )
    try:
        sent = inbox.retry_message(user, key, message_id)
    except WindowClosedError as exc:
        return JSONResponse({"error": str(exc), "code": "window_closed"}, status_code=409)
    except DashboardError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return JSONResponse({"message": sent})


@router.post("/api/conversations/{key}/pause-ai")
def api_pause_ai(request: Request, client_id: str, key: str):
    inbox, user, _, _ = _api_auth(request, client_id, require_csrf=True)
    try:
        header = inbox.set_ai_paused(user, key, True)
    except DashboardError as exc:
        return JSONResponse({"error": str(exc)}, status_code=404)
    return JSONResponse({"conversation": header})


@router.post("/api/conversations/{key}/resume-ai")
def api_resume_ai(request: Request, client_id: str, key: str):
    inbox, user, _, _ = _api_auth(request, client_id, require_csrf=True)
    try:
        header = inbox.set_ai_paused(user, key, False)
    except DashboardError as exc:
        return JSONResponse({"error": str(exc)}, status_code=404)
    return JSONResponse({"conversation": header})


@router.post("/api/conversations/{key}/read")
def api_mark_read(request: Request, client_id: str, key: str):
    inbox, user, _, _ = _api_auth(request, client_id, require_csrf=True)
    try:
        result = inbox.mark_read(user, key)
    except DashboardError as exc:
        return JSONResponse({"error": str(exc)}, status_code=404)
    return JSONResponse(result)


@router.get("/api/conversations/{key}/profile")
def api_customer_profile(request: Request, client_id: str, key: str):
    inbox, user, _, _ = _api_auth(request, client_id, require_csrf=False)
    try:
        data = inbox.get_profile(user, key)
    except DashboardError as exc:
        raise HTTPException(404, str(exc)) from exc
    return JSONResponse(data)


@router.post("/api/conversations/{key}/notes")
async def api_add_note(request: Request, client_id: str, key: str):
    inbox, user, _, _ = _api_auth(request, client_id, require_csrf=True)
    payload = await _json_body(request)
    try:
        note = inbox.add_note(user, key, str(payload.get("text") or ""))
    except DashboardError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return JSONResponse({"note": note})


@router.patch("/api/conversations/{key}/notes/{note_id}")
@router.post("/api/conversations/{key}/notes/{note_id}/edit")
async def api_edit_note(request: Request, client_id: str, key: str, note_id: str):
    inbox, user, _, _ = _api_auth(request, client_id, require_csrf=True)
    payload = await _json_body(request)
    try:
        note = inbox.edit_note(user, key, note_id, str(payload.get("text") or ""))
    except PermissionDeniedError as exc:
        return JSONResponse({"error": str(exc)}, status_code=403)
    except DashboardError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return JSONResponse({"note": note})


@router.delete("/api/conversations/{key}/notes/{note_id}")
def api_delete_note(request: Request, client_id: str, key: str, note_id: str):
    inbox, user, _, _ = _api_auth(request, client_id, require_csrf=True)
    try:
        inbox.delete_note(user, key, note_id)
    except PermissionDeniedError as exc:
        return JSONResponse({"error": str(exc)}, status_code=403)
    except DashboardError as exc:
        return JSONResponse({"error": str(exc)}, status_code=404)
    return JSONResponse({"deleted": True})


@router.get("/api/conversations/{key}/activity")
def api_conversation_activity(request: Request, client_id: str, key: str, limit: int = 80):
    inbox, user, _, _ = _api_auth(request, client_id, require_csrf=False)
    try:
        feed = inbox.get_activity_feed(user, key, limit=limit)
    except DashboardError as exc:
        raise HTTPException(404, str(exc)) from exc
    return JSONResponse(feed)


@router.get("/api/media/msg/{message_id}")
def api_media_by_message(request: Request, client_id: str, message_id: str):
    if ".." in message_id or "/" in message_id or "\\" in message_id:
        raise HTTPException(400, "Invalid media reference")
    inbox, user, _, _ = _api_auth(request, client_id, require_csrf=False)
    try:
        data, mime, filename = inbox.fetch_media(message_id, by_message_id=True, user=user)
    except PermissionDeniedError as exc:
        raise HTTPException(403, str(exc)) from exc
    except DashboardError as exc:
        raise HTTPException(404, str(exc)) from exc
    is_active_content = any(x in (mime or "").lower() for x in ("html", "svg", "xml", "javascript"))
    headers = {"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"}
    if filename or is_active_content:
        disp = "attachment" if is_active_content else "inline"
        safe = quote(filename or "attachment")
        headers["Content-Disposition"] = f"{disp}; filename*=UTF-8''{safe}"
    return Response(content=data, media_type=mime, headers=headers)


@router.get("/api/media/{media_id}")
def api_media_by_id(request: Request, client_id: str, media_id: str, download: int = 0):
    if ".." in media_id or "/" in media_id or "\\" in media_id:
        raise HTTPException(400, "Invalid media reference")
    inbox, user, _, _ = _api_auth(request, client_id, require_csrf=False)
    try:
        data, mime, filename = inbox.fetch_media(media_id, by_message_id=False, user=user)
    except PermissionDeniedError as exc:
        raise HTTPException(403, str(exc)) from exc
    except DashboardError as exc:
        raise HTTPException(404, str(exc)) from exc
    is_active_content = any(x in (mime or "").lower() for x in ("html", "svg", "xml", "javascript"))
    headers = {"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"}
    if filename or is_active_content:
        disp = "attachment" if (download or is_active_content) else "inline"
        safe = quote(filename or "attachment")
        headers["Content-Disposition"] = f"{disp}; filename*=UTF-8''{safe}"
    return Response(content=data, media_type=mime, headers=headers)


@router.get("/api/coexistence-status")
def api_coexistence_status(request: Request, client_id: str):
    _, user, _, _ = _api_auth(request, client_id, require_csrf=False)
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
