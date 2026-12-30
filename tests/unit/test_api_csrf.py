from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path

from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.core.client_config import load_client_config
from app.core.clock import FixedClock
from app.main import create_app
from app.runtime import Runtime
from app.settings import SecretNotFound, get_settings
from app.storage.sqlite_repo import SQLiteRepository

NOW = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)
CID = "truechoice"
CLIENTS_DIR = Path(__file__).resolve().parents[2] / "clients"


class _Secrets:
    def get(self, name: str) -> str:
        if name == "truechoice/dashboard_password":
            return "boss-pass"
        raise SecretNotFound(name)


def _iter_routes(routes, prefix: str = ""):
    for r in routes:
        if hasattr(r, "original_router"):
            sub_prefix = prefix + (getattr(getattr(r, "include_context", None), "prefix", "") or "")
            yield from _iter_routes(r.original_router.routes, sub_prefix)
        elif hasattr(r, "routes"):
            sub_prefix = prefix + (getattr(r, "path", "") or "")
            yield from _iter_routes(r.routes, sub_prefix)
        else:
            yield r, prefix + (getattr(r, "path", "") or "")


def test_every_state_changing_api_route_refuses_the_cookie_alone(tmp_path: Path, monkeypatch):
    """CSRF: the login cookie only works for reads. Every POST/PUT/PATCH/DELETE under /api/v1 needs the
    Authorization header, which a forged cross-site request cannot carry."""
    monkeypatch.setenv("SESSION_SECRET", "csrf-walk-secret")
    get_settings.cache_clear()

    repo = SQLiteRepository(tmp_path / "csrf.sqlite3")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))
        app = create_app(rt)

        allowlist = {"/api/v1/{client_id}/auth/login", "/api/v1/{client_id}/auth/logout"}  # logout only clears the cookie
        changing: list[tuple[str, str]] = []
        for route, full_path in _iter_routes(app.routes):
            if not isinstance(route, APIRoute) or not full_path.startswith("/api/v1/") or full_path in allowlist:
                continue
            for method in sorted((route.methods or set()) - {"GET", "HEAD"}):
                changing.append((method, full_path))
        assert len(changing) >= 60

        with TestClient(app, follow_redirects=False) as client:
            login = client.post(f"/api/v1/{CID}/auth/login", json={"username": "admin", "pin": "boss-pass"})
            assert login.status_code == 200
            token = login.json()["token"]
            assert client.cookies.get("tc_session")  # the cookie is set, and works for reads
            assert client.get(f"/api/v1/{CID}/auth/me").status_code == 200

            for method, raw in changing:
                url = re.sub(r"\{[a-z_]+\}", "x", raw.replace("{client_id}", CID))
                res = client.request(method, url, json={})
                # 422 = the empty body was rejected before the handler ran (nothing executed)
                assert res.status_code in (401, 403, 422), f"{method} {url} accepted the cookie alone: {res.status_code}"

            # the same request with the header is authenticated (it may still fail validation, never 401)
            res = client.post(f"/api/v1/{CID}/leads/bulk", json={"keys": [], "temp": "hot"},
                              headers={"Authorization": f"Bearer {token}"})
            assert res.status_code == 200
    finally:
        repo.close()
