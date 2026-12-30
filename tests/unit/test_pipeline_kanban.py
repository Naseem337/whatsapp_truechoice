from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.client_config import load_client_config
from app.core.clock import FixedClock
from app.dashboard.service import DashboardService
from app.main import create_app
from app.runtime import Runtime
from app.settings import SecretNotFound, get_settings
from app.storage.models import Rating, Requirement, StaffUser
from app.storage.sqlite_repo import SQLiteRepository

NOW = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)
CID = "truechoice"
CLIENTS_DIR = Path(__file__).resolve().parents[2] / "clients"


class _Secrets:
    def get(self, name: str) -> str:
        if name == "truechoice/dashboard_password":
            return "boss-pass"
        raise SecretNotFound(name)


def _cookie_only_post(client, url: str, body: dict) -> int:
    """The same call with only the session cookie (no Bearer header), as a forged cross-site form would send it."""
    token = client.headers.pop("Authorization").split(" ", 1)[1]
    client.cookies.set("tc_session", token)
    try:
        return client.post(url, json=body).status_code
    finally:
        client.cookies.clear()


def test_pipeline_scoping_stale_highlight_stage_move_and_lost_reason(tmp_path: Path, monkeypatch, api_login):
    monkeypatch.setenv("SESSION_SECRET", "pipe-secret")
    get_settings.cache_clear()

    repo = SQLiteRepository(tmp_path / "pipe.sqlite3", lead_key_secret="pipe-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "pipe-secret")
        boss = StaffUser(CID, "admin", "Boss", NOW, role="admin")

        svc.add_salesman(boss, "sm1", "Fariz", "1111", "Cochin", role="branch_manager")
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

        with TestClient(create_app(rt), follow_redirects=False) as client:

            # 1. Admin sees both branches on /pipeline, plus stale indicator and List|Board toggle
            api_login(client, CID, "admin", "boss-pass")
            sm_pipe = client.get(f"/api/v1/{CID}/pipeline").text
            assert "CochinCreta" in sm_pipe and "PattambiSwift" in sm_pipe
            stale_card = next(c for col in client.get(f"/api/v1/{CID}/pipeline").json()["cols"].values() for c in col if c["reason"] == "CochinCreta")
            assert stale_card["stale"] is True and stale_card["days_in_stage"] == 4

            # Branch filter works for Sales Manager
            sm_cochin = client.get(f"/api/v1/{CID}/pipeline?showroom=Cochin").text
            assert "CochinCreta" in sm_cochin and "PattambiSwift" not in sm_cochin

            # 2. Branch Manager sees ONLY own branch
            api_login(client, CID, "bm_c", "2222")
            bm_pipe = client.get(f"/api/v1/{CID}/pipeline").text
            assert "CochinCreta" in bm_pipe and "PattambiSwift" not in bm_pipe

            # 3. Sales Executive sees ONLY own leads, can move own lead, and CANNOT move another executive's lead
            api_login(client, CID, "se_c", "3333")
            se_pipe = client.get(f"/api/v1/{CID}/pipeline").text
            assert "CochinCreta" in se_pipe and "PattambiSwift" not in se_pipe

            # Unprotected POST (without CSRF) is rejected with 403
            assert _cookie_only_post(client, f"/api/v1/{CID}/lead/{k_c}/stage", {"stage": "negotiation"}) in (401, 403)
            api_login(client, CID, "se_c", "3333")

            # Moving another executive's lead returns 404
            other_move = client.post(
                f"/api/v1/{CID}/lead/{k_p}/stage",
                json={"stage": "negotiation"},
            )
            assert other_move.status_code == 404

            # Valid move writes stage history
            ok_move = client.post(
                f"/api/v1/{CID}/lead/{k_c}/stage",
                json={"stage": "finance"},
            )
            assert ok_move.status_code == 200
            assert repo.get_rating(CID, p_c).stage == "finance"
            acts = repo.list_activity(CID, p_c, limit=5)
            assert any("Assigned to Executive → Finance/Docs" in a.text for a in acts)

            # Moving to Lost without a reason is rejected (400)
            bad_lost = client.post(
                f"/api/v1/{CID}/lead/{k_c}/stage",
                json={"stage": "lost", "reason": "   "},
            )
            assert bad_lost.status_code == 400
            assert repo.get_rating(CID, p_c).stage == "finance"

            # Moving to Lost WITH a reason succeeds and records the reason in history
            ok_lost = client.post(
                f"/api/v1/{CID}/lead/{k_c}/stage",
                json={"stage": "lost", "reason": "Bought elsewhere"},
            )
            assert ok_lost.status_code == 200
            assert repo.get_rating(CID, p_c).stage == "lost"
            acts2 = repo.list_activity(CID, p_c, limit=5)
            assert any("Bought elsewhere" in a.text for a in acts2)
    finally:
        repo.close()


def test_unconverted_lead_is_not_on_pipeline(tmp_path: Path, monkeypatch, api_login):
    monkeypatch.setenv("SESSION_SECRET", "pipe-secret")
    get_settings.cache_clear()

    repo = SQLiteRepository(tmp_path / "pipe_unconv.sqlite3", lead_key_secret="pipe-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "pipe-secret")
        boss = StaffUser(CID, "admin", "Boss", NOW, role="admin")
        svc.add_salesman(boss, "sm1", "Fariz", "1111", "Cochin", role="branch_manager")

        for idx, st in enumerate(("new", "contacted", "follow_up", "waiting_for_stock", "nurture")):
            repo.save_rating(
                Rating(CID, f"+91980000010{idx}", NOW, temp="warm", reason=f"Mkt_{st}", showroom="Cochin", stage=st)
            )
        repo.save_rating(
            Rating(
                CID, "+919800000199", NOW, temp="hot", reason="SalesConvertedLead",
                showroom="Cochin", stage="converted", accepted_by="sm1", accepted_at=NOW,
            )
        )

        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))
        with TestClient(create_app(rt), follow_redirects=False) as client:
            api_login(client, CID, "sm1", "1111")
            html = client.get(f"/api/v1/{CID}/pipeline").text
            for st in ("new", "contacted", "follow_up", "waiting_for_stock", "nurture"):
                assert f"Mkt_{st}" not in html
            assert "SalesConvertedLead" in html
    finally:
        repo.close()


def test_direct_post_stage_sold_returns_400(tmp_path: Path, monkeypatch, api_login):
    monkeypatch.setenv("SESSION_SECRET", "pipe-secret")
    get_settings.cache_clear()

    repo = SQLiteRepository(tmp_path / "pipe_sold.sqlite3", lead_key_secret="pipe-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "pipe-secret")
        boss = StaffUser(CID, "admin", "Boss", NOW, role="admin")
        svc.add_salesman(boss, "sm1", "Fariz", "1111", "Cochin", role="branch_manager")

        phone = "+919800000201"
        repo.save_rating(
            Rating(
                CID, phone, NOW, temp="hot", reason="DirectSoldGuard",
                showroom="Cochin", stage="negotiation", accepted_by="sm1", accepted_at=NOW,
            )
        )
        key = svc.key(phone)

        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))
        with TestClient(create_app(rt), follow_redirects=False) as client:
            api_login(client, CID, "sm1", "1111")

            resp = client.post(f"/api/v1/{CID}/lead/{key}/stage", json={"stage": "sold"})
            assert resp.status_code == 400
            assert repo.get_rating(CID, phone).stage == "negotiation"

            for mkt_stage in ("new", "follow_up", "waiting_for_stock", "nurture"):
                back_resp = client.post(f"/api/v1/{CID}/lead/{key}/stage", json={"stage": mkt_stage})
                assert back_resp.status_code == 400
                assert repo.get_rating(CID, phone).stage == "negotiation"
    finally:
        repo.close()


def test_waiting_for_stock_lead_keeps_requirement_after_board_view(tmp_path: Path, monkeypatch, api_login):
    monkeypatch.setenv("SESSION_SECRET", "pipe-secret")
    get_settings.cache_clear()

    repo = SQLiteRepository(tmp_path / "pipe_wfs.sqlite3", lead_key_secret="pipe-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "pipe-secret")
        boss = StaffUser(CID, "admin", "Boss", NOW, role="admin")
        svc.add_salesman(boss, "sm1", "Fariz", "1111", "Cochin", role="branch_manager")

        phone = "+919800000301"
        repo.save_rating(
            Rating(
                CID, phone, NOW, temp="hot", reason="WaitingCretaLead",
                showroom="Cochin", stage="waiting_for_stock", accepted_by="sm1", accepted_at=NOW,
            )
        )
        repo.create_requirement(
            Requirement(
                client_id=CID, phone=phone, created_at=NOW,
                expires_at=NOW + timedelta(days=30), model="Creta", status="active",
            )
        )
        key = svc.key(phone)

        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))
        with TestClient(create_app(rt), follow_redirects=False) as client:
            api_login(client, CID, "sm1", "1111")

            html = client.get(f"/api/v1/{CID}/pipeline").text
            card = next(c for col in client.get(f"/api/v1/{CID}/pipeline").json()["cols"].values() for c in col if c["reason"] == "WaitingCretaLead")
            assert card["stage"] == "waiting_for_stock"

            assert repo.get_rating(CID, phone).stage == "waiting_for_stock"
            reqs = repo.list_requirements(CID, status="active")
            assert any(req.phone == phone and req.model == "Creta" for req in reqs)

            move_resp = client.post(f"/api/v1/{CID}/lead/{key}/stage", json={"stage": "negotiation"})
            assert move_resp.status_code == 400
            assert repo.get_rating(CID, phone).stage == "waiting_for_stock"
            reqs_after = repo.list_requirements(CID, status="active")
            assert any(req.phone == phone and req.model == "Creta" for req in reqs_after)
    finally:
        repo.close()


def test_car_found_continue_closes_requirement_and_moves_lead(tmp_path: Path, monkeypatch, api_login):
    monkeypatch.setenv("SESSION_SECRET", "pipe-secret")
    get_settings.cache_clear()

    repo = SQLiteRepository(tmp_path / "pipe_car_found.sqlite3", lead_key_secret="pipe-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "pipe-secret")
        boss = StaffUser(CID, "admin", "Boss", NOW, role="admin")
        svc.add_salesman(boss, "sm1", "Fariz", "1111", "Cochin", role="branch_manager")
        svc.add_salesman(boss, "bm_c", "Rajan", "2222", "Cochin", role="branch_manager")
        svc.add_salesman(boss, "se_c", "Anil", "3333", "Cochin", role="sales_executive")
        svc.add_salesman(boss, "se_p", "Binu", "4444", "Pattambi", role="sales_executive")
        svc.add_salesman(boss, "mm1", "Maya", "5555", "Cochin", role="marketing_manager")

        phone1 = "+919800000401"
        repo.save_rating(
            Rating(
                CID, phone1, NOW, temp="hot", reason="WaitingSeltos",
                showroom="Cochin", stage="waiting_for_stock", accepted_by="sm1", accepted_at=NOW, assigned_to="se_c",
            )
        )
        repo.create_requirement(
            Requirement(
                client_id=CID, phone=phone1, created_at=NOW,
                expires_at=NOW + timedelta(days=30), model="Seltos", status="active",
            )
        )
        key1 = svc.key(phone1)

        phone2 = "+919800000402"
        repo.save_rating(
            Rating(
                CID, phone2, NOW, temp="warm", reason="WaitingSwift",
                showroom="Cochin", stage="waiting_for_stock", accepted_by="sm1", accepted_at=NOW,
            )
        )
        repo.create_requirement(
            Requirement(
                client_id=CID, phone=phone2, created_at=NOW,
                expires_at=NOW + timedelta(days=30), model="Swift", status="active",
            )
        )
        key2 = svc.key(phone2)

        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))
        with TestClient(create_app(rt), follow_redirects=False) as client:

            # Another executive cannot access or trigger Car found -> continue
            api_login(client, CID, "se_p", "4444")
            assert client.post(f"/api/v1/{CID}/lead/{key1}/car-found", json={"stage": "test_drive"}).status_code == 404

            # Marketing manager is not owner or branch manager -> rejected (404 hidden by scoping)
            api_login(client, CID, "mm1", "5555")
            assert client.post(f"/api/v1/{CID}/lead/{key1}/car-found", json={"stage": "test_drive"}).status_code in (400, 403, 404)

            # Owner (se_c) sees the action on /pipeline
            api_login(client, CID, "se_c", "3333")
            html = client.get(f"/api/v1/{CID}/pipeline").text
            card = next(c for col in client.get(f"/api/v1/{CID}/pipeline").json()["cols"].values() for c in col if c["reason"] == "WaitingSeltos")
            assert card["key"] == key1 and card["stage"] == "waiting_for_stock"  # B shows "Car found → continue" for this stage

            # Missing CSRF token is rejected with 403
            assert _cookie_only_post(client, f"/api/v1/{CID}/lead/{key1}/car-found", {"stage": "negotiation"}) in (401, 403)
            api_login(client, CID, "se_c", "3333")

            # Invalid target stage (e.g. sold) is rejected with 400
            assert client.post(f"/api/v1/{CID}/lead/{key1}/car-found", json={"stage": "sold"}).status_code == 400

            # Owner triggers Car found -> continue to negotiation
            ok1 = client.post(
                f"/api/v1/{CID}/lead/{key1}/car-found",
                json={"stage": "negotiation"},
            )
            assert ok1.status_code == 200
            assert repo.get_rating(CID, phone1).stage == "negotiation"
            assert repo.list_requirements(CID, status="active", phone=phone1) == []
            fulfilled1 = repo.list_requirements(CID, status="fulfilled", phone=phone1)
            assert len(fulfilled1) == 1 and fulfilled1[0].model == "Seltos"
            acts1 = repo.list_activity(CID, phone1, limit=5)
            assert any("Car found" in a.text and "Negotiation" in a.text and "requirement closed" in a.text for a in acts1)

            # Branch manager (bm_c) can trigger Car found -> continue to test_drive for a branch lead
            api_login(client, CID, "bm_c", "2222")
            ok2 = client.post(
                f"/api/v1/{CID}/lead/{key2}/car-found",
                json={"stage": "test_drive"},
            )
            assert ok2.status_code == 200
            assert repo.get_rating(CID, phone2).stage == "test_drive"
            assert repo.list_requirements(CID, status="active", phone=phone2) == []
            acts2 = repo.list_activity(CID, phone2, limit=5)
            assert any("Car found" in a.text and "Test Drive" in a.text for a in acts2)
    finally:
        repo.close()
