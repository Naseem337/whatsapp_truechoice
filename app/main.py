"""FastAPI app factory: the WhatsApp webhook, the staff JSON API (/api/v1) and the staff website at "/".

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
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.api import staff as api_staff
from app.api import v1 as api_v1
from app.runtime import Runtime
from app.scheduler import start_background_jobs
from app.settings import get_settings
from app.whatsapp import webhook
from app.whatsapp.accounts import ensure_configured_accounts


# For the staff website served at "/" (Next.js inlines small boot scripts, hence 'unsafe-inline').
WEB_CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
           "img-src 'self' data: blob: https:; media-src 'self' data: blob:; connect-src 'self'; "
           "font-src 'self' data:; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")


def create_app(runtime: Runtime | None = None) -> FastAPI:
    settings = get_settings()
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # its INFO lines print full URLs (sheet id)
    owns_runtime = runtime is None
    runtime = runtime or Runtime.from_settings(settings)  # fails fast on bad client config

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if owns_runtime:  # the configured WhatsApp numbers are always dashboard accounts (live 2027-01-01)
            for client_rt in runtime.clients.values():
                try:
                    ensure_configured_accounts(client_rt.repo, client_rt.config)
                except Exception:
                    logging.getLogger(__name__).exception("Could not register WhatsApp accounts")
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
        path = request.url.path
        if path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        elif path.startswith("/_next/static/"):  # file names carry a content hash
            response.headers.setdefault("Cache-Control", "public, max-age=31536000, immutable")
        elif not path.startswith(("/webhook", "/health")):
            response.headers.setdefault("Cache-Control", "no-cache")  # pages: always check for a new deploy
            response.headers.setdefault("Content-Security-Policy", WEB_CSP)
        return response

    app.include_router(webhook.router)
    app.include_router(api_v1.router)
    app.include_router(api_staff.router)

    @app.get("/d/{rest:path}")
    def old_dashboard(rest: str) -> RedirectResponse:
        """The old server-rendered dashboard is gone; saved links and installed phone apps land on the new site."""
        return RedirectResponse(url="/", status_code=301)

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
        from app.api.common import COOKIE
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

    # The staff website (Next.js in web/, built to plain files) at "/". Mounted last, so every route above
    # (webhook, /api/v1, /health, ...) wins. Without a build (tests, bare checkout) "/" points to /health.
    web_dist = settings.web_dist
    if (web_dist / "index.html").is_file():
        app.mount("/", StaticFiles(directory=web_dist, html=True), name="web")
    else:
        @app.get("/")
        def root() -> RedirectResponse:
            return RedirectResponse(url="/health", status_code=302)

    return app


if "pytest" not in sys.modules:
    app = create_app()
