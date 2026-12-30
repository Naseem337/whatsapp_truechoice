"""Shared helpers for the staff JSON API (/api/v1/<client>/...): client lookup, services, login sessions."""

from __future__ import annotations

import logging

from fastapi import HTTPException, Request

from app.dashboard.auth import Sessions
from app.dashboard.authz import CANONICAL_ROLES, normalize_role
from app.dashboard.inbox import InboxService
from app.dashboard.service import DashboardService
from app.settings import get_settings
from app.storage.models import StaffUser

log = logging.getLogger(__name__)

COOKIE = "tc_session"
PAGE_SIZE = 12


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
    return InboxService(_client(request, client_id), get_settings().session_secret)


def _client_ip(request: Request) -> str:
    xff = request.headers.get("x-forwarded-for", "").strip()
    if xff:
        parts = [p.strip() for p in xff.split(",") if p.strip()]
        if parts:
            hops = max(1, get_settings().trusted_proxy_hops)
            return parts[max(0, len(parts) - hops)]
    return request.client.host if request.client else "?"


def _token_from_request(request: Request) -> str | None:
    """The login token: the Authorization header, or the session cookie for read-only requests.

    Anything that changes data needs the header, which another website cannot add, so a forged
    cross-site form or request carrying only the cookie is refused (no CSRF tokens needed).
    """
    auth = request.headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        tok = auth[7:].strip()
        if tok:
            return tok
    if request.method in ("GET", "HEAD"):
        return request.cookies.get(COOKIE)
    return None


def _api_current(request: Request, client_id: str) -> tuple[DashboardService, Sessions, StaffUser]:
    """The logged-in staff member (Bearer token or session cookie), or 401."""
    service, sessions = _service(request, client_id)
    token = _token_from_request(request)
    parsed = sessions.read_session(token, client_id)
    if not parsed:
        raise HTTPException(401, "Authentication required.")
    username, token_ver = parsed
    user = service.user(username)
    if not user or not user.active or normalize_role(user.role) not in CANONICAL_ROLES:
        raise HTTPException(401, "Authentication required.")
    get_ver = getattr(service.repo, "get_auth_version", None)
    if callable(get_ver) and get_ver(client_id, user.username) != token_ver:
        raise HTTPException(401, "Session invalidated.")
    is_revoked = getattr(service.repo, "is_session_revoked", None)
    if callable(is_revoked) and is_revoked(token):
        raise HTTPException(401, "Session revoked.")
    return service, sessions, user


def _require_marketing_or_boss(user: StaffUser) -> None:
    if not DashboardService.is_marketing_or_boss(user):
        raise HTTPException(403, "Forbidden")


def _trigger_call_retries(client_rt) -> None:
    try:
        client_rt.alerts.process_call_retries()
    except Exception:
        log.exception("Background call-retry messaging failed")


def _trigger_car_alerts(client_rt, car) -> None:
    try:
        client_rt.alerts.run_for_car(car)
    except Exception:
        log.exception("Background alert matching failed for %s", car.id)
