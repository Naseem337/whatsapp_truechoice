"""Dashboard web pages (server-rendered, installable as a PWA): /d/<client>/...

Mobile first. Login: a salesman uses username + PIN; the admin uses username "admin" and the client's
dashboard password. Every state change is a POST behind a SameSite cookie.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from urllib.parse import quote
from pathlib import Path

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from app.core.clock import to_ist
from app.core.money import format_lakh
from app.core.phone import normalize_phone
from app.dashboard.auth import ADMIN_USERNAME, LoginThrottle, Sessions, same_secret, verify_pin
from app.dashboard.service import (STAGE_LABELS, TABS, DashboardError, DashboardService, quick_follow_up)
from app.settings import SecretNotFound, get_settings
from app.storage.models import SALES_STAGES, TEMPERATURES

log = logging.getLogger(__name__)

HERE = Path(__file__).parent
STATIC = HERE / "static"
COOKIE = "tc_session"
THEME = "#4F46E5"  # default brand accent; a client can override it (see _page)
BRAND_CONTRAST = "#FFFFFF"

router = APIRouter(prefix="/d/{client_id}")
templates = Jinja2Templates(directory=str(HERE / "templates"))
_throttle = LoginThrottle()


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


def _page(request: Request, name: str, client_id: str, **context) -> HTMLResponse:
    runtime = _client(request, client_id)
    logo = next((f"/dash-static/{n}" for n in (f"logo-{client_id}.svg", f"logo-{client_id}.png")
                 if (STATIC / n).exists()), None)  # drop logo-<client>.svg into static/ to re-skin a client
    user = context.get("user")
    if user is not None and not context.get("counts"):
        service, _ = _service(request, client_id)
        context["counts"] = service.board(user, "hot")[1]
    context.update(client_id=client_id, base=f"/d/{client_id}", shop=runtime.config.display_name,
                   theme=THEME, brand_contrast=BRAND_CONTRAST, logo_url=logo, now=runtime.clock.now())
    return templates.TemplateResponse(request, name, context)


def _current(request: Request, client_id: str):
    """(service, user) for a logged-in request, or (service, None)."""
    service, sessions = _service(request, client_id)
    username = sessions.read(request.cookies.get(COOKIE), client_id)
    return service, service.user(username)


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


@router.post("/login")
def login(request: Request, client_id: str, username: str = Form(""), pin: str = Form("")):
    runtime = _client(request, client_id)
    service, sessions = _service(request, client_id)
    username = username.strip().lower()
    key = (request.client.host if request.client else "?", username)
    if _throttle.locked(key):
        return _page(request, "login.html", client_id, error="Too many wrong tries. Please wait 10 minutes.")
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
        _throttle.failed(key)
        return _page(request, "login.html", client_id, error="Wrong name or PIN.")
    _throttle.ok(key)
    response = RedirectResponse(f"/d/{client_id}/", status_code=303)
    response.set_cookie(COOKIE, sessions.make(client_id, username), max_age=30 * 86400, httponly=True,
                        samesite="lax", secure=request.url.scheme == "https", path=f"/d/{client_id}")
    return response


@router.post("/logout")
def logout(client_id: str):
    response = _login_redirect(client_id)
    response.delete_cookie(COOKIE, path=f"/d/{client_id}")
    return response


# --------------------------------------------------------------------------- lead board


@router.get("/", response_class=HTMLResponse)
def home(request: Request, client_id: str, tab: str | None = None, showroom: str = "", page: int = 1):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    if tab is not None:  # older links: /?tab=hot is the lead list
        return _leads_page(request, client_id, service, user, tab, showroom, page)
    data = service.overview(user)
    hour = to_ist(service.clock.now()).hour
    greeting = "Good morning" if hour < 12 else "Good afternoon" if hour < 17 else "Good evening"
    return _page(request, "overview.html", client_id, user=user, active="home", counts=data["counts"], data=data,
                 greeting=greeting, today=_ist(service.clock.now(), "%A, %d %B"),
                 ago=lambda v: _ago(v, service.clock.now()))


@router.get("/leads", response_class=HTMLResponse)
def leads(request: Request, client_id: str, tab: str = "hot", showroom: str = "", page: int = 1, msg: str | None = None):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    return _leads_page(request, client_id, service, user, tab, showroom, page, msg)


@router.post("/leads/bulk")
def leads_bulk(request: Request, client_id: str, keys: list[str] = Form([]), temp: str = Form(""),
               stage: str = Form(""), back: str = Form("")):
    """Set the rating or stage of several leads at once (the checkboxes in the leads table)."""
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    done = 0
    for key in keys[:100]:
        try:
            service.update(user, key, temp=temp or None, stage=stage or None, comment="", follow_up=None)
            done += 1
        except DashboardError:
            continue
    target = back if back.startswith(f"/d/{client_id}/") else f"/d/{client_id}/leads?tab=hot"
    note = f"Updated {done} lead{'s' if done != 1 else ''}." if done else "Pick at least one lead first."
    return RedirectResponse(f"{target}{'&' if '?' in target else '?'}msg={quote(note)}", status_code=303)


PAGE_SIZE = 12


def _leads_page(request, client_id, service, user, tab, showroom, page=1, msg=None):
    tab = tab if tab in TABS else "hot"
    cards, counts = service.board(user, tab, showroom)
    pages = max(1, -(-len(cards) // PAGE_SIZE))
    page = min(max(page, 1), pages)
    return _page(request, "leads.html", client_id, user=user, active="leads", tab=tab, msg=msg,
                 cards=cards[(page - 1) * PAGE_SIZE:page * PAGE_SIZE], total=len(cards), page=page, pages=pages,
                 counts=counts, tabs=TABS, rooms=service.filters(user), f_room=showroom,
                 ago=lambda v: _ago(v, service.clock.now()))


# --------------------------------------------------------------------------- team (manager only)


def _team_redirect(client_id: str, msg: str) -> RedirectResponse:
    return RedirectResponse(f"/d/{client_id}/team?msg={msg}", status_code=303)


@router.get("/team", response_class=HTMLResponse)
def team(request: Request, client_id: str, msg: str | None = None):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    if user.role != "admin":
        raise HTTPException(404)
    rooms = service.filters(user)
    return _page(request, "team.html", client_id, user=user, active="team", rows=service.team(user), rooms=rooms,
                 msg=msg, counts={}, ago=lambda v: _ago(v, service.clock.now()))


@router.post("/team/add")
def team_add(request: Request, client_id: str, username: str = Form(""), name: str = Form(""),
             pin: str = Form(""), showroom: str = Form("")):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    try:
        service.add_salesman(user, username, name, pin, showroom)
    except DashboardError as exc:
        return _team_redirect(client_id, str(exc))
    return _team_redirect(client_id, "Salesman saved.")


@router.post("/team/{username}/active")
def team_active(request: Request, client_id: str, username: str, active: str = Form("1")):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    try:
        service.set_active(user, username, active == "1")
    except DashboardError as exc:
        return _team_redirect(client_id, str(exc))
    return _team_redirect(client_id, "Done.")


@router.post("/team/{username}/pin")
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
def lead(request: Request, client_id: str, key: str, msg: str | None = None):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    detail = service.detail(user, key)
    if detail is None:
        raise HTTPException(404)
    tab = "closed" if detail.card.stage in ("sold", "lost") else detail.card.temp
    return _page(request, "lead.html", client_id, user=user, active="leads", tab=tab, d=detail, msg=msg,
                 stages=SALES_STAGES, stage_labels=STAGE_LABELS, temps=TEMPERATURES,
                 tomorrow=quick_follow_up(service.clock, 1), in3=quick_follow_up(service.clock, 3),
                 in7=quick_follow_up(service.clock, 7),
                 follow_value=(to_ist(detail.card.follow_up_at).strftime("%Y-%m-%d")
                               if detail.card.follow_up_at else ""))


def _back(client_id: str, key: str, msg: str) -> RedirectResponse:
    return RedirectResponse(f"/d/{client_id}/lead/{key}?msg={msg}", status_code=303)


@router.post("/lead/{key}/ai")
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


@router.post("/lead/{key}/call", response_class=HTMLResponse)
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


@router.post("/lead/{key}/update")
def update(request: Request, client_id: str, key: str, temp: str = Form(""), stage: str = Form(""),
           comment: str = Form(""), follow_up: str | None = Form(None)):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    try:
        service.update(user, key, temp=temp or None, stage=stage or None, comment=comment, follow_up=follow_up)
    except DashboardError as exc:
        return _back(client_id, key, str(exc))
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
    return _new_lead_page(request, client_id, service, user)


@router.post("/new-lead", response_class=HTMLResponse)
def new_lead(request: Request, client_id: str, name: str = Form(""), phone: str = Form(""),
             models: str = Form(""), budget: str = Form(""), fuel: str = Form(""), gearbox: str = Form(""),
             body_type: str = Form(""), notes: str = Form(""), consent: str = Form(""),
             showroom: str = Form("")):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
    form = dict(name=name, phone=phone, models=models, budget=budget, fuel=fuel, gearbox=gearbox,
                body_type=body_type, notes=notes, consent=bool(consent), showroom=showroom)
    if user.role == "admin":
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


# --------------------------------------------------------------------------- stock (read-only)


@router.get("/stock", response_class=HTMLResponse)
def stock(request: Request, client_id: str, showroom: str = "", q: str = "", page: int = 1):
    service, user = _current(request, client_id)
    if not user:
        return _login_redirect(client_id)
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
        cars = [c for c in cars if needle in f"{c.title} {c.color} {c.fuel} {c.location}".lower()]
    cars.sort(key=lambda c: (c.listed_on is None, c.listed_on), reverse=True)
    pages = max(1, -(-len(cars) // PAGE_SIZE))
    page = min(max(page, 1), pages)
    return _page(request, "stock.html", client_id, user=user, active="stock", cars=cars[(page - 1) * PAGE_SIZE:page * PAGE_SIZE],
                 total=len(cars), page=page, pages=pages, rooms=rooms, f_room=showroom, q=q, error=error)
