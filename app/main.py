"""FastAPI app factory: health check and the WhatsApp webhook (dashboard comes in step 12).

Run locally:  uvicorn app.main:app --port 8000
"""

from __future__ import annotations

import hmac
import logging
import os
import re
import sys
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.api import v1 as api_v1
from app.dashboard import routes as dashboard_routes
from app.dashboard.routes import CsrfError
from app.runtime import Runtime
from app.scheduler import start_background_jobs
from app.settings import get_settings
from app.whatsapp import webhook


def create_app(runtime: Runtime | None = None) -> FastAPI:
    settings = get_settings()
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # its INFO lines print full URLs (sheet id)
    owns_runtime = runtime is None
    runtime = runtime or Runtime.from_settings(settings)  # fails fast on bad client config

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        stop = start_background_jobs(runtime, settings.alerts_every_minutes)  # off unless configured
        try:
            yield
        finally:
            stop()
            if owns_runtime and hasattr(runtime.repo, "close"):
                try:
                    runtime.repo.close()
                except Exception:
                    pass

    app = FastAPI(title="Dealer WhatsApp Agent", lifespan=lifespan)
    app.state.runtime = runtime
    origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
    if not settings.is_production:
        for dev_origin in ("http://localhost:3000", "http://127.0.0.1:3000"):
            if dev_origin not in origins:
                origins.append(dev_origin)
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    @app.exception_handler(CsrfError)
    async def _csrf_error_handler(_: Request, exc: CsrfError) -> HTMLResponse:
        html = (
            "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            "<title>Session expired</title></head><body style='font-family:sans-serif;padding:40px;'>"
            "<h1>Session expired, please reload the page</h1>"
            "<p>Your security token expired or was missing. Please go back, reload the page, and try again.</p>"
            f"<p><a href='/d/{exc.client_id}/'>Reload dashboard</a></p>"
            "</body></html>"
        )
        return HTMLResponse(html, status_code=403)

    _REQ_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

    @app.middleware("http")
    async def _security_headers_middleware(request: Request, call_next):
        raw_req_id = (request.headers.get("X-Request-ID") or "").strip()
        req_id = raw_req_id if _REQ_ID_RE.match(raw_req_id) else uuid.uuid4().hex[:16]
        response = await call_next(request)
        response.headers.setdefault("X-Request-ID", req_id)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    app.include_router(webhook.router)
    app.include_router(dashboard_routes.router)
    app.include_router(api_v1.router)
    app.mount("/dash-static", StaticFiles(directory=dashboard_routes.STATIC), name="dash-static")

    @app.get("/")
    def root() -> RedirectResponse:
        clients = sorted(runtime.clients)
        target = f"/d/{clients[0]}/" if clients else "/health"
        return RedirectResponse(url=target, status_code=302)

    @app.get("/health")
    def health() -> dict[str, object]:
        return {"status": "ok"}

    @app.get("/health/ready")
    def health_ready():
        from fastapi.responses import JSONResponse

        ok = True
        if hasattr(runtime.repo, "ping"):
            try:
                ok = bool(runtime.repo.ping())
            except Exception:
                ok = False
        if not ok:
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return {"status": "ok"}

    @app.get("/health/metrics")
    def health_metrics(request: Request):
        from fastapi.responses import JSONResponse
        from app.dashboard.auth import Sessions
        from app.dashboard.authz import normalize_role
        from app.dashboard.routes import COOKIE
        from app.storage.pg_backup import collect_system_health

        metrics_token = (os.environ.get("METRICS_TOKEN") or "").strip()
        supplied_token = (request.headers.get("X-Metrics-Token") or "").strip()
        if metrics_token and supplied_token and hmac.compare_digest(metrics_token, supplied_token):
            return collect_system_health(runtime.repo, settings, include_global=True)

        auth_hdr = request.headers.get("authorization") or ""
        token = auth_hdr[7:].strip() if auth_hdr.lower().startswith("bearer ") else request.cookies.get(COOKIE)
        if not token:
            return JSONResponse({"detail": "Authentication required for system metrics."}, status_code=401)
        sessions = Sessions(settings.session_secret)
        is_revoked = getattr(runtime.repo, "is_session_revoked", None)
        if callable(is_revoked) and is_revoked(token):
            return JSONResponse({"detail": "Session revoked."}, status_code=401)
        for cid in sorted(runtime.clients):
            parsed = sessions.read_session(token, cid)
            if parsed:
                username, _ver = parsed
                user = runtime.repo.get_staff_user(cid, username) if hasattr(runtime.repo, "get_staff_user") else None
                role = normalize_role(user.role) if user else ("admin" if username == "admin" else "")
                if role != "admin":
                    return JSONResponse({"detail": "Admin role required for system metrics."}, status_code=403)
                return collect_system_health(runtime.repo, settings, include_global=True)
        return JSONResponse({"detail": "Authentication required for system metrics."}, status_code=401)

    return app


if "pytest" not in sys.modules:
    app = create_app()
