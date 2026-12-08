"""FastAPI app factory: health check and the WhatsApp webhook (dashboard comes in step 12).

Run locally:  uvicorn app.main:app --port 8000
"""

from __future__ import annotations

import logging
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
    runtime = runtime or Runtime.from_settings(settings)  # fails fast on bad client config

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        stop = start_background_jobs(runtime, settings.alerts_every_minutes)  # off unless configured
        yield
        stop()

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
        return {"status": "ok", "env": settings.app_env, "clients": sorted(runtime.clients)}

    return app


app = create_app()
