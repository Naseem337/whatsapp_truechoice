from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.client_config import load_client_config
from app.core.clock import FixedClock
from app.dashboard.auth import Sessions
from app.dashboard.service import DashboardService
from app.main import create_app
from app.runtime import Runtime
from app.settings import SecretNotFound, get_settings
from app.storage.models import StaffUser
from app.storage.sqlite_repo import SQLiteRepository

NOW = datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc)
CID = "truechoice"
CLIENTS_DIR = Path(__file__).resolve().parents[2] / "clients"


class _Secrets:
    def get(self, name: str) -> str:
        if name == "truechoice/dashboard_password":
            return "boss-pass"
        if name == "truechoice/whatsapp_token":
            return "dummy-wa-token"
        raise SecretNotFound(name)


def _csrf_client(raw_client: TestClient, secret: str):
    sessions = Sessions(secret)

    class _Wrapped:
        def post(self, url: str, *, data=None, **kw):
            if "/login" not in url and "/api/" not in url and "json" not in kw:
                ck = raw_client.cookies.get("tc_session")
                u = sessions.read(ck, CID) if ck else None
                if u:
                    data = {**(data or {}), "csrf_token": sessions.csrf_token(ck, CID, u)}
            return raw_client.post(url, data=data, **kw)

        def __getattr__(self, name: str):
            return getattr(raw_client, name)

    return _Wrapped()


def test_manual_new_lead_appears_in_leads_and_not_in_whatsapp_inbox(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "inbox-sep-secret")
    get_settings.cache_clear()

    repo = SQLiteRepository(tmp_path / "sep.sqlite3", lead_key_secret="inbox-sep-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "inbox-sep-secret")
        boss = StaffUser(CID, "admin", "Boss", NOW, role="admin")
        svc.add_salesman(boss, "mm1", "Maya", "1111", "Makkaraparamba", role="marketing_manager")

        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))
        with TestClient(create_app(rt), follow_redirects=False) as raw_client:
            client = _csrf_client(raw_client, "inbox-sep-secret")
            assert client.post(f"/d/{CID}/login", data={"username": "mm1", "pin": "1111"}).status_code == 303

            resp = client.post(
                f"/d/{CID}/new-lead",
                data={
                    "phone": "+917593040157",
                    "name": "Adityan",
                    "models": "Nexon",
                    "budget_lakhs": "6",
                    "consent": "1",
                    "showroom": "Makkaraparamba",
                },
            )
            assert resp.status_code == 303

            leads_html = client.get(f"/d/{CID}/leads?tab=warm").text
            assert "Adityan" in leads_html

            inbox_html = client.get(f"/d/{CID}/inbox").text
            assert "Adityan" not in inbox_html
    finally:
        repo.close()
