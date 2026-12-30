"""Role-based access to the inbox and reports through the staff API (the website hides what the API refuses)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.client_config import load_client_config
from app.core.clock import FixedClock
from app.dashboard.auth import hash_pin
from app.main import create_app
from app.runtime import Runtime
from app.settings import SecretResolver, get_settings
from app.storage.migrations_v2 import run_v2_migrations
from app.storage.models import StaffUser
from app.storage.sqlite_repo import SQLiteRepository

REPO_ROOT = Path(__file__).resolve().parents[2]


class _Secrets(SecretResolver):
    def get(self, name: str) -> str:
        return {"truechoice/dashboard_password": "boss-pass"}.get(name, "dummy")


def test_role_access_to_inbox_and_reports(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "nav_test.sqlite3"
    t0 = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    r = SQLiteRepository(db_path, lead_key_secret="nav-test-sec")
    r.save_staff(StaffUser("truechoice", "adm", "Admin", t0, role="admin", pin_hash=hash_pin("1111"), showroom="Makkaraparamba"))
    r.save_staff(StaffUser("truechoice", "mm1", "MM", t0, role="marketing_manager", pin_hash=hash_pin("2222"), showroom="Makkaraparamba", allowed_sections=("overview", "inbox", "leads", "stock", "new_lead", "calls", "whatsapp")))
    r.save_staff(StaffUser("truechoice", "bm1", "BM", t0, role="branch_manager", pin_hash=hash_pin("3333"), showroom="Cochin", allowed_sections=("overview", "leads", "stock", "new_lead", "calls")))
    r.save_staff(StaffUser("truechoice", "ex1", "Exec", t0, role="sales_executive", pin_hash=hash_pin("4444"), showroom="Cochin", allowed_sections=("overview", "leads", "stock", "new_lead", "calls")))
    r.close()
    run_v2_migrations(db_path)

    repo = SQLiteRepository(db_path, lead_key_secret="nav-test-sec")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SESSION_SECRET", "nav-test-session-secret-xyz")
    get_settings.cache_clear()
    cfg = load_client_config("truechoice", REPO_ROOT / "clients")
    app = create_app(Runtime({"truechoice": cfg}, repo, _Secrets(), FixedClock(t0)))

    try:
        with TestClient(app) as c:
            def _login(u: str, p: str) -> dict:
                c.cookies.clear()
                resp = c.post("/api/v1/truechoice/auth/login", json={"username": u, "pin": p})
                assert resp.status_code == 200
                return {"Authorization": f"Bearer {resp.json()['token']}"}

            inbox, reports = "/api/v1/truechoice/inbox/conversations", "/api/v1/truechoice/reports"
            # Admin: inbox and reports
            h = _login("adm", "1111")
            assert c.get(inbox, headers=h).status_code == 200
            assert c.get(reports, headers=h).status_code == 200

            # Marketing Manager: inbox and reports (DashboardService.can_view_reports: admin + marketing manager)
            h = _login("mm1", "2222")
            assert c.get(inbox, headers=h).status_code == 200
            assert c.get(reports, headers=h).status_code == 200

            # Branch Manager: no inbox
            h = _login("bm1", "3333")
            assert c.get(inbox, headers=h).status_code == 403
            assert "inbox" not in c.get("/api/v1/truechoice/auth/me", headers=h).json()["user"]["sections"]

            # Sales Executive: no inbox, no reports
            h = _login("ex1", "4444")
            assert c.get(inbox, headers=h).status_code == 403
            assert c.get(reports, headers=h).status_code == 403
    finally:
        repo.close()
