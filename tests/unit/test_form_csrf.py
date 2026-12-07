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


def test_all_dashboard_form_post_routes_reject_missing_or_invalid_csrf(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "csrf-walk-secret")
    get_settings.cache_clear()

    repo = SQLiteRepository(tmp_path / "csrf.sqlite3")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))
        app = create_app(rt)

        allowlist = {"/d/{client_id}/login"}
        protected_paths: list[str] = []
        for route, full_path in _iter_routes(app.routes):
            methods = getattr(route, "methods", None) or ()
            if "POST" not in methods:
                continue
            if full_path.startswith("/webhook") or "/api/" in full_path or full_path in allowlist:
                continue
            assert full_path.startswith("/d/"), f"Unexpected unprotected POST route outside /d/: {full_path}"
            protected_paths.append(full_path)

        assert len(protected_paths) >= 16

        with TestClient(app, follow_redirects=False) as client:
            assert client.post(f"/d/{CID}/login", data={"username": "admin", "pin": "boss-pass"}).status_code == 303
            home_html = client.get(f"/d/{CID}/").text
            m = re.search(r'name="csrf_token" value="([^"]+)"', home_html)
            assert m and m.group(1)

            for raw_path in protected_paths:
                url = (
                    raw_path.replace("{client_id}", CID)
                    .replace("{username}", "anil")
                    .replace("{key}", "0000000000000000")
                    .replace("{car_id}", "YD-123456")
                )
                missing = client.post(url, data={})
                assert missing.status_code == 403, f"Expected 403 without CSRF for {url}, got {missing.status_code}"
                assert "Session expired, please reload the page" in missing.text

                bad = client.post(url, data={"csrf_token": "tampered-token"})
                assert bad.status_code == 403, f"Expected 403 with bad CSRF for {url}, got {bad.status_code}"
                assert "Session expired, please reload the page" in bad.text
    finally:
        repo.close()
