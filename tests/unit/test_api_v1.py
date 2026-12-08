from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.client_config import load_client_config
from app.core.clock import FixedClock
from app.dashboard.service import DashboardService
from app.main import create_app
from app.runtime import Runtime
from app.settings import SecretNotFound, get_settings
from app.storage.models import Customer, Rating, StaffUser
from app.storage.sqlite_repo import SQLiteRepository

NOW = datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc)
CID = "truechoice"
CLIENTS_DIR = Path(__file__).resolve().parents[2] / "clients"


class _Secrets:
    def get(self, name: str) -> str:
        if name == "truechoice/dashboard_password":
            return "boss-pass"
        raise SecretNotFound(name)


def test_api_v1_auth_scoping_and_crud(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "api-v1-secret")
    get_settings.cache_clear()

    repo = SQLiteRepository(tmp_path / "api_v1.sqlite3", lead_key_secret="api-v1-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "api-v1-secret")
        boss = StaffUser(CID, "admin", "Boss", NOW, role="admin")
        svc.add_salesman(boss, "se_c", "Anil", "3333", "Cochin", role="sales_executive")
        svc.add_salesman(boss, "se_p", "Binu", "4444", "Pattambi", role="sales_executive")

        p1, p2 = "+919877750001", "+919877750002"
        repo.save_customer(Customer(CID, p1, NOW, name="CochinApi"))
        repo.save_customer(Customer(CID, p2, NOW, name="PattambiApi"))
        repo.save_rating(Rating(CID, p1, NOW, temp="hot", reason="Creta", showroom="Cochin", stage="assigned", assigned_to="se_c"))
        repo.save_rating(Rating(CID, p2, NOW, temp="hot", reason="Swift", showroom="Pattambi", stage="assigned", assigned_to="se_p"))

        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))
        with TestClient(create_app(rt), follow_redirects=False) as client:
            # Unauthenticated -> 401
            assert client.get(f"/api/v1/{CID}/auth/me").status_code == 401

            # Wrong PIN -> 401
            assert client.post(f"/api/v1/{CID}/auth/login", json={"username": "se_c", "pin": "9999"}).status_code == 401

            # Executive login -> Bearer token
            login_se = client.post(f"/api/v1/{CID}/auth/login", json={"username": "se_c", "pin": "3333"})
            assert login_se.status_code == 200
            se_token = login_se.json()["token"]
            se_hdr = {"Authorization": f"Bearer {se_token}"}

            me_se = client.get(f"/api/v1/{CID}/auth/me", headers=se_hdr)
            assert me_se.status_code == 200
            assert me_se.json()["user"]["username"] == "se_c"

            # Executive sees only own lead in /leads and /pipeline, and gets 403 on /reports & /team
            leads_se = client.get(f"/api/v1/{CID}/leads?tab=hot", headers=se_hdr).json()
            assert leads_se["total"] == 1
            assert leads_se["cards"][0]["name"] == "CochinApi"

            pipe_se = client.get(f"/api/v1/{CID}/pipeline", headers=se_hdr).json()
            assert len(pipe_se["cols"]["assigned"]) == 1

            assert client.get(f"/api/v1/{CID}/reports", headers=se_hdr).status_code == 403
            assert client.get(f"/api/v1/{CID}/team", headers=se_hdr).status_code == 403
            assert client.get(f"/api/v1/{CID}/waiting-stock", headers=se_hdr).status_code == 403

            # Executive moves own lead stage via JSON API
            k1 = svc.key(p1)
            mv = client.post(f"/api/v1/{CID}/lead/{k1}/stage", json={"stage": "negotiation"}, headers=se_hdr)
            assert mv.status_code == 200
            assert repo.get_rating(CID, p1).stage == "negotiation"

            # Boss login -> sees all leads, /reports, and /team
            login_boss = client.post(f"/api/v1/{CID}/auth/login", json={"username": "admin", "pin": "boss-pass"})
            assert login_boss.status_code == 200
            boss_hdr = {"Authorization": f"Bearer {login_boss.json()['token']}"}

            assert client.get(f"/api/v1/{CID}/leads?tab=hot", headers=boss_hdr).json()["total"] == 2
            assert client.get(f"/api/v1/{CID}/reports", headers=boss_hdr).status_code == 200
            assert client.get(f"/api/v1/{CID}/team", headers=boss_hdr).status_code == 200
            assert client.get(f"/api/v1/{CID}/waiting-stock", headers=boss_hdr).status_code == 200
            assert client.get(f"/api/v1/{CID}/auto-match-log", headers=boss_hdr).status_code == 200
    finally:
        repo.close()
