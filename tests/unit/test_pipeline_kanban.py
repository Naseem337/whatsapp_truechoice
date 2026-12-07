from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.client_config import load_client_config
from app.core.clock import FixedClock
from app.dashboard.auth import Sessions
from app.dashboard.service import DashboardService
from app.main import create_app
from app.runtime import Runtime
from app.settings import SecretNotFound, get_settings
from app.storage.models import Rating, StaffUser
from app.storage.sqlite_repo import SQLiteRepository

NOW = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)
CID = "truechoice"
CLIENTS_DIR = Path(__file__).resolve().parents[2] / "clients"


class _Secrets:
    def get(self, name: str) -> str:
        if name == "truechoice/dashboard_password":
            return "boss-pass"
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


def test_pipeline_scoping_stale_highlight_stage_move_and_lost_reason(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "pipe-secret")
    get_settings.cache_clear()

    repo = SQLiteRepository(tmp_path / "pipe.sqlite3", lead_key_secret="pipe-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "pipe-secret")
        boss = StaffUser(CID, "admin", "Boss", NOW, role="admin")

        svc.add_salesman(boss, "sm1", "Fariz", "1111", "Cochin", role="sales_manager")
        svc.add_salesman(boss, "bm_c", "Rajan", "2222", "Cochin", role="branch_manager")
        svc.add_salesman(boss, "se_c", "Anil", "3333", "Cochin", role="sales_executive")
        svc.add_salesman(boss, "se_p", "Binu", "4444", "Pattambi", role="sales_executive")

        p_c = "+919877700001"
        p_p = "+919877700002"
        # Stale lead (4 days without update) in Cochin assigned to se_c
        repo.save_rating(
            Rating(CID, p_c, NOW - timedelta(days=4), updated_at=NOW - timedelta(days=4),
                   temp="hot", reason="CochinCreta", showroom="Cochin", stage="assigned", assigned_to="se_c")
        )
        # Fresh lead in Pattambi assigned to se_p
        repo.save_rating(
            Rating(CID, p_p, NOW, temp="warm", reason="PattambiSwift", showroom="Pattambi", stage="test_drive", assigned_to="se_p")
        )

        k_c = svc.key(p_c)
        k_p = svc.key(p_p)
        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))

        with TestClient(create_app(rt), follow_redirects=False) as raw_client:
            client = _csrf_client(raw_client, "pipe-secret")

            # 1. Sales Manager sees both branches on /pipeline, plus stale indicator and List|Board toggle
            assert client.post(f"/d/{CID}/login", data={"username": "sm1", "pin": "1111"}).status_code == 303
            sm_pipe = client.get(f"/d/{CID}/pipeline").text
            assert "CochinCreta" in sm_pipe and "PattambiSwift" in sm_pipe
            assert "4d (stale)" in sm_pipe
            assert f"/d/{CID}/leads" in sm_pipe

            # Branch filter works for Sales Manager
            sm_cochin = client.get(f"/d/{CID}/pipeline?showroom=Cochin").text
            assert "CochinCreta" in sm_cochin and "PattambiSwift" not in sm_cochin

            # 2. Branch Manager sees ONLY own branch
            assert client.post(f"/d/{CID}/login", data={"username": "bm_c", "pin": "2222"}).status_code == 303
            bm_pipe = client.get(f"/d/{CID}/pipeline").text
            assert "CochinCreta" in bm_pipe and "PattambiSwift" not in bm_pipe

            # 3. Sales Executive sees ONLY own leads, can move own lead, and CANNOT move another executive's lead
            assert client.post(f"/d/{CID}/login", data={"username": "se_c", "pin": "3333"}).status_code == 303
            se_pipe = client.get(f"/d/{CID}/pipeline").text
            assert "CochinCreta" in se_pipe and "PattambiSwift" not in se_pipe

            # Unprotected POST (without CSRF) is rejected with 403
            no_csrf = raw_client.post(f"/d/{CID}/lead/{k_c}/stage", data={"stage": "negotiation"})
            assert no_csrf.status_code == 403

            # Moving another executive's lead returns 404
            other_move = client.post(
                f"/d/{CID}/lead/{k_p}/stage",
                data={"stage": "negotiation"},
                headers={"Accept": "application/json"},
            )
            assert other_move.status_code == 404

            # Valid move writes stage history
            ok_move = client.post(
                f"/d/{CID}/lead/{k_c}/stage",
                data={"stage": "finance"},
                headers={"Accept": "application/json"},
            )
            assert ok_move.status_code == 200
            assert repo.get_rating(CID, p_c).stage == "finance"
            acts = repo.list_activity(CID, p_c, limit=5)
            assert any("Assigned to Executive → Finance/Docs" in a.text for a in acts)

            # Moving to Lost without a reason is rejected (400)
            bad_lost = client.post(
                f"/d/{CID}/lead/{k_c}/stage",
                data={"stage": "lost", "reason": "   "},
                headers={"Accept": "application/json"},
            )
            assert bad_lost.status_code == 400
            assert repo.get_rating(CID, p_c).stage == "finance"

            # Moving to Lost WITH a reason succeeds and records the reason in history
            ok_lost = client.post(
                f"/d/{CID}/lead/{k_c}/stage",
                data={"stage": "lost", "reason": "Bought elsewhere"},
                headers={"Accept": "application/json"},
            )
            assert ok_lost.status_code == 200
            assert repo.get_rating(CID, p_c).stage == "lost"
            acts2 = repo.list_activity(CID, p_c, limit=5)
            assert any("Bought elsewhere" in a.text for a in acts2)
    finally:
        repo.close()
