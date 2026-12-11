"""Role-based navigation visibility and HTML 403 Access Denied verification."""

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


def test_legacy_navigation_and_html_access_denied(tmp_path: Path, monkeypatch) -> None:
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
            def _login(u: str, p: str) -> None:
                c.cookies.clear()
                resp = c.post("/d/truechoice/login", data={"username": u, "pin": p}, follow_redirects=False)
                assert resp.status_code in (302, 303)

            # Admin: Inbox and Reports visible
            _login("adm", "1111")
            home_adm = c.get("/d/truechoice/")
            assert home_adm.status_code == 200
            assert "/d/truechoice/inbox" in home_adm.text
            assert "/d/truechoice/reports" in home_adm.text

            # Marketing Manager: Inbox visible, general Reports hidden
            _login("mm1", "2222")
            home_mm = c.get("/d/truechoice/")
            assert home_mm.status_code == 200
            assert "/d/truechoice/inbox" in home_mm.text
            assert "/d/truechoice/reports" not in home_mm.text

            # Branch Manager: Inbox hidden, direct /inbox returns HTML 403 Access Denied
            _login("bm1", "3333")
            home_bm = c.get("/d/truechoice/")
            assert home_bm.status_code == 200
            assert "/d/truechoice/inbox" not in home_bm.text
            bm_inbox = c.get("/d/truechoice/inbox")
            assert bm_inbox.status_code == 403
            assert "text/html" in bm_inbox.headers.get("content-type", "")
            assert "Access Denied" in bm_inbox.text

            # Sales Executive: Inbox and Reports hidden, direct /inbox & /reports return HTML 403 Access Denied
            _login("ex1", "4444")
            home_ex = c.get("/d/truechoice/")
            assert home_ex.status_code == 200
            assert "/d/truechoice/inbox" not in home_ex.text
            assert "/d/truechoice/reports" not in home_ex.text
            ex_inbox = c.get("/d/truechoice/inbox")
            assert ex_inbox.status_code == 403
            assert "Access Denied" in ex_inbox.text
            ex_rep = c.get("/d/truechoice/reports")
            assert ex_rep.status_code == 403
            assert "Access Denied" in ex_rep.text
    finally:
        repo.close()
