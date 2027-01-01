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
        with TestClient(create_app(rt), follow_redirects=False) as client:
            login = client.post(f"/api/v1/{CID}/auth/login", json={"username": "mm1", "pin": "1111"})
            assert login.status_code == 200
            h = {"Authorization": f"Bearer {login.json()['token']}"}
            resp = client.post(f"/api/v1/{CID}/leads", headers=h, json={
                "phone": "+919800000404", "name": "Anil Test", "models": "Nexon", "budget_lakhs": "6",
                "consent": True, "showroom": "Makkaraparamba",
            })
            assert resp.status_code == 200, resp.text

            leads = client.get(f"/api/v1/{CID}/leads?tab=warm", headers=h).json()["cards"]
            assert any(c["name"] == "Anil Test" for c in leads)

            inbox = client.get(f"/api/v1/{CID}/inbox/conversations", headers=h).json()["conversations"]
            assert not any(c["name"] == "Anil Test" for c in inbox)
    finally:
        repo.close()
