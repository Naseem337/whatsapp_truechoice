from __future__ import annotations

import hashlib
import hmac
from datetime import datetime, timezone
from pathlib import Path
import sqlite3

import httpx
import respx
from fastapi.testclient import TestClient

from app.core.client_config import load_client_config
from app.core.clock import FixedClock
from app.dashboard.inbox import InboxService
from app.dashboard.service import DashboardService
from app.main import create_app
from app.runtime import Runtime
from app.settings import SecretNotFound, get_settings
from app.storage.models import Message, Rating, StaffUser
from app.storage.sqlite_repo import SQLiteRepository


NOW = datetime(2026, 12, 6, 0, 0, tzinfo=timezone.utc)
CID = "truechoice"
CLIENTS_DIR = Path(__file__).resolve().parents[2] / "clients"
PHONE_ID = "1414805245056988"


class _Secrets:
    def get(self, name: str) -> str:
        if name == "truechoice/dashboard_password":
            return "boss-pass"
        if "whatsapp" in name:
            return "wa-token"
        raise SecretNotFound(name)


def test_truechoice_org_config_has_5_branches_and_5_roles():
    cfg = load_client_config(CID, CLIENTS_DIR)
    org = cfg.organization
    assert len(org.branches) == 5
    assert set(org.branch_names()) == {"Makkaraparamba", "Panangangara", "Pattambi", "Cochin", "Branch 5"}
    assert [r.key for r in org.roles] == [
        "boss",
        "marketing_manager",
        "branch_manager",
        "sales_executive",
    ]
    assert [m.role for m in org.leadership] == ["boss", "marketing_manager"]
    assert org.purchase_team == []
    assert org.crms == []


def test_dynamic_section_logins_and_permission_enforcement(tmp_path: Path, monkeypatch, api_login):
    monkeypatch.setenv("TRUECHOICE_WHATSAPP_PHONE_NUMBER_ID", PHONE_ID)
    monkeypatch.setenv("SESSION_SECRET", "org-test-secret")
    get_settings.cache_clear()

    db_path = tmp_path / "org.sqlite3"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE staff_users (
            client_id TEXT NOT NULL, username TEXT NOT NULL, name TEXT NOT NULL,
            role TEXT NOT NULL, pin_hash TEXT NOT NULL, showroom TEXT,
            active INTEGER NOT NULL, created_at TEXT NOT NULL,
            PRIMARY KEY (client_id, username)
        );
        """
    )
    conn.execute(
        "INSERT INTO staff_users VALUES (?, 'legacy_s', 'Legacy Sales', 'salesman', 'hash', 'Cochin', 1, ?)",
        (CID, NOW.isoformat()),
    )
    conn.commit()
    conn.close()

    repo = SQLiteRepository(db_path)
    try:
        legacy = repo.get_staff(CID, "legacy_s")
        assert legacy is not None and legacy.has_section("leads") and legacy.has_capability("whatsapp_reply")
        assert not legacy.has_section("team") and not legacy.has_capability("manage_team")

        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "org-test-secret")
        boss = StaffUser(CID, "admin", "Boss", NOW, role="admin")

        # Create Marketing Manager (read-only inbox, calls/leads) and Sales Executive (WhatsApp reply)
        svc.add_salesman(boss, "mkt1", "Vijisha", "4821", "Makkaraparamba", role="marketing_manager", phone="96458 46463")
        svc.add_salesman(boss, "se1", "Anil", "4822", "Cochin", role="sales_executive")

        cust_phone = "+919800012345"
        repo.save_rating(Rating(CID, cust_phone, NOW, temp="hot", reason="Swift", showroom="Makkaraparamba"))
        repo.add_message(Message(CID, cust_phone, "in", "Selling my car", NOW, id="in-1"))

        mkt = repo.get_staff(CID, "mkt1")
        assert mkt is not None and mkt.phone == "+919645846463"
        svc.start_call(mkt, svc.key(cust_phone))
        acts = repo.list_activity(CID, cust_phone, limit=5)
        assert any("Vijisha (Marketing Manager · marketing)" in a.text for a in acts)

        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))
        with respx.mock(assert_all_called=False) as graph:
            graph.post(f"https://graph.facebook.com/v25.0/{PHONE_ID}/messages").mock(
                return_value=httpx.Response(200, json={"messages": [{"id": "wamid.out.99"}]})
            )
            with TestClient(create_app(rt), follow_redirects=False) as client:
                api = f"/api/v1/{CID}"
                key = hmac.new(b"org-test-secret", cust_phone.encode(), hashlib.sha256).hexdigest()[:16]
                # Boss sees only the 5 trimmed roles and the 5 branches on the team screen
                api_login(client, CID, "admin", "boss-pass")
                options = client.get(f"{api}/team/options")
                assert options.status_code == 200
                for expected in ("Admin", "Marketing Manager", "Branch Manager", "Sales Executive", "Branch 5"):
                    assert expected in options.text
                for removed in ("Sales Manager", "Technical Staff", "Purchase Manager", "Purchase Handler"):
                    assert removed not in options.text
                # The retired auto-assign switch does not exist
                assert client.post(f"{api}/leads/auto-assign", json={"enabled": True}).status_code in (404, 405)

                # Sales Executive cannot open or reply in the private WhatsApp inbox (403)
                api_login(client, CID, "se1", "4822")
                assert client.get(f"{api}/inbox/conversations").status_code == 403
                assert client.post(f"{api}/inbox/{key}/reply", json={"text": "Blocked"}).status_code == 403

                # Admin sends a WhatsApp reply -> allowed; a staff reply pauses the AI on that conversation
                api_login(client, CID, "admin", "boss-pass")
                assert client.get(f"{api}/inbox/conversations").status_code == 200
                send_res = client.post(f"{api}/inbox/{key}/reply", json={"text": "We have a Swift ready at Cochin."})
                assert send_res.status_code == 200, send_res.text
                assert repo.get_message(CID, "wamid.out.99") is not None
                cust_after = repo.get_customer(CID, cust_phone)
                assert cust_after is not None and cust_after.bot_paused is True

                # Marketing Manager: leads and new-lead allowed, inbox read-only (reply 403)
                me = api_login(client, CID, "mkt1", "4821").json()["user"]
                assert "new_lead" in me["sections"]
                assert client.get(f"{api}/leads?tab=hot").status_code == 200
                assert client.get(f"{api}/inbox/conversations").status_code == 200
                assert client.post(f"{api}/inbox/{key}/reply", json={"text": "Blocked"}).status_code == 403
    finally:
        repo.close()


def test_removed_roles_migration_deactivates_without_deleting_and_reassigns_crm_leads(tmp_path: Path, api_login):
    from app.dashboard.service import REMOVED_ROLES

    repo = SQLiteRepository(tmp_path / "mig_roles.sqlite3", lead_key_secret="mig-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        # Seed legacy removed-role users, an active marketing_manager, and a CRM-assigned lead BEFORE migration
        repo.save_staff(StaffUser(CID, "mkt_lead", "Meera", NOW, role="marketing_manager", showroom="Makkaraparamba", active=True))
        repo.save_staff(StaffUser(CID, "crm1", "Vijisha", NOW, role="crm", showroom="Makkaraparamba", active=True))
        repo.save_staff(StaffUser(CID, "pm1", "Prakash", NOW, role="purchase_manager", showroom="Cochin", active=True))
        repo.save_staff(StaffUser(CID, "tech1", "Tarun", NOW, role="technical_staff", showroom="Pattambi", active=True))
        repo.save_rating(Rating(CID, "+919855500001", NOW, temp="hot", reason="Brezza", assigned_to="crm1"))

        report = repo.migrate_removed_roles(CID, REMOVED_ROLES, target_role="marketing_manager")
        assert report["reassigned_leads"] == 1
        assert report["reassigned_to"] == "mkt_lead"
        assert {u["username"] for u in report["deactivated_users"]} == {"crm1", "pm1", "tech1"}

        # Users are NOT deleted — they are deactivated (active=False)
        for uname in ("crm1", "pm1", "tech1"):
            u = repo.get_staff(CID, uname)
            assert u is not None and u.active is False

        # CRM-held lead was reassigned to marketing_manager
        lead = repo.get_rating(CID, "+919855500001")
        assert lead is not None and lead.assigned_to == "mkt_lead"

        # DashboardService constructor runs one-time migration safely (idempotent)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "mig-secret")
        assert repo.get_setting(CID, "role_cleanup_v1") == "1"
        assert svc.user("crm1") is None  # deactivated users cannot sign in
        assert svc.user("mkt_lead") is not None

        # Deactivated removed-role users appear on /team with 'Deactivated – role removed'
        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))
        with TestClient(create_app(rt), follow_redirects=False) as client:
            api_login(client, CID, "admin", "boss-pass")
            team = client.get(f"/api/v1/{CID}/team").json()
            removed = set(team["removed_roles"])
            shown = {r["user"]["username"] for r in team["rows"] if not r["user"]["active"] and r["user"]["role"] in removed}
            assert shown == {"crm1", "pm1", "tech1"}  # B labels these "Deactivated – role removed"
    finally:
        repo.close()


def test_role_defaults_and_marketing_to_sales_workflow(tmp_path: Path, monkeypatch, api_login):
    monkeypatch.setenv("TRUECHOICE_WHATSAPP_PHONE_NUMBER_ID", PHONE_ID)
    monkeypatch.setenv("SESSION_SECRET", "wf-test-secret")
    get_settings.cache_clear()

    repo = SQLiteRepository(tmp_path / "wf.sqlite3")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "wf-test-secret")
        cust_phone = "+919811122233"
        repo.save_rating(Rating(CID, cust_phone, NOW, temp="hot", reason="Baleno 2022", showroom="Cochin"))
        key = svc.key(cust_phone)

        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))
        with TestClient(create_app(rt), follow_redirects=False) as client:
            api = f"/api/v1/{CID}"
            # Admin creates logins using only the simple Team form (role dropdown only)
            api_login(client, CID, "admin", "boss-pass")
            for uname, full_name, role, branch, pin in (
                ("mkt1", "Vijisha", "marketing_manager", "Makkaraparamba", "1111"),
                ("sm1", "Suresh", "branch_manager", "Cochin", "2222"),
                ("se1", "Anil", "sales_executive", "Cochin", "3333"),
            ):
                res = client.post(f"{api}/team/add", json={"name": full_name, "username": uname, "role": role, "showroom": branch, "pin": pin})
                assert res.status_code == 200, res.text

            mkt = repo.get_staff(CID, "mkt1")
            sm = repo.get_staff(CID, "sm1")
            se = repo.get_staff(CID, "se1")
            assert mkt is not None and mkt.department == "marketing" and mkt.has_section("leads") and mkt.has_capability("call")
            assert sm is not None and sm.role == "branch_manager" and sm.has_capability("assign")
            assert se is not None and se.reports_to == "branch_manager" and se.has_section("leads")
            assert mkt.has_capability("assign")
            assert [u.username for u in svc.assignable_staff()] == ["se1", "sm1"]

            # Legacy forward-to-sales-manager is retired: refused, nothing recorded
            api_login(client, CID, "mkt1", "1111")
            fwd = client.post(f"{api}/lead/{key}/forward", json={"forward_type": "converted", "note": "Legacy forward"})
            assert fwd.status_code == 400
            assert repo.get_rating(CID, cust_phone).forwarded_by is None

            # Branch Manager assigns directly to Sales Executive in their branch
            api_login(client, CID, "sm1", "2222")
            assign = client.post(f"{api}/lead/{key}/assign", json={"assigned_to": "se1"})
            assert assign.status_code == 200 and assign.json()["assigned_to"] == "se1"
            assert repo.get_rating(CID, cust_phone).assigned_to == "se1"

            api_login(client, CID, "se1", "3333")
            se_leads = client.get(f"{api}/leads?tab=hot&assigned=me")
            assert se_leads.status_code == 200
            assert cust_phone[-4:] in se_leads.text

            # Admin updates an existing member's role
            api_login(client, CID, "admin", "boss-pass")
            assert client.post(f"{api}/team/se1/role", json={"role": "branch_manager", "showroom": "Pattambi"}).status_code == 200
            updated_se = repo.get_staff(CID, "se1")
            assert updated_se is not None and updated_se.role == "branch_manager" and updated_se.has_capability("assign")
            row = next(r for r in client.get(f"{api}/team").json()["rows"] if r["user"]["username"] == "se1")
            assert row["user"]["role"] == "branch_manager" and row["user"]["showroom"] == "Pattambi"
    finally:
        repo.close()


def test_executive_isolation_ownership_sla_and_yard_stock(tmp_path: Path, monkeypatch, api_login):
    from datetime import timedelta
    from app.storage.models import Customer, Requirement

    monkeypatch.setenv("TRUECHOICE_WHATSAPP_PHONE_NUMBER_ID", PHONE_ID)
    monkeypatch.setenv("SESSION_SECRET", "crm-spec-secret")
    get_settings.cache_clear()

    repo = SQLiteRepository(tmp_path / "spec.sqlite3")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "crm-spec-secret")
        boss = StaffUser(CID, "admin", "Boss", NOW, role="admin")

        # Create Sales Manager and two Sales Executives
        svc.add_salesman(boss, "sm1", "Fariz", "1111", "Cochin", role="branch_manager")
        svc.add_salesman(boss, "se1", "Anil", "2222", "Cochin", role="sales_executive")
        svc.add_salesman(boss, "se2", "Binu", "3333", "Pattambi", role="sales_executive")

        # Two leads: p1 assigned to se1, p2 unassigned & uncalled for >2h (SLA breach)
        p1, p2 = "+919800011111", "+919800022222"
        repo.save_rating(Rating(CID, p1, NOW - timedelta(minutes=30), temp="hot", reason="Creta SX", showroom="Cochin", assigned_to="se1"))
        repo.save_rating(Rating(CID, p2, NOW - timedelta(hours=2), temp="hot", reason="Seltos HTX", showroom="Cochin"))
        p3_pattambi = "+919800033333"
        repo.save_rating(Rating(CID, p3_pattambi, NOW - timedelta(hours=2), temp="hot", reason="PattambiOnly", showroom="Pattambi"))
        repo.save_customer(Customer(CID, p2, NOW, consent=True))
        repo.create_requirement(Requirement(
            CID, p2, NOW, NOW + timedelta(days=90),
            budget_max=1200000, min_year=2020, make="Hyundai", model="Creta", fuel="diesel",
        ))

        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))
        with TestClient(create_app(rt), follow_redirects=False) as client:
            api = f"/api/v1/{CID}"
            # 1. Sales Executive se1 sees ONLY p1 (not p2) and cannot change temperature
            api_login(client, CID, "se1", "2222")
            se_hot = client.get(f"{api}/leads?tab=hot").text
            assert "Creta SX" in se_hot
            assert "Seltos HTX" not in se_hot

            k1 = svc.key(p1)
            assert client.get(f"{api}/lead/{k1}").status_code == 200
            client.post(f"{api}/lead/{k1}/update", json={"temp": "cold", "stage": "test_drive", "comment": "Test drive booked"})
            assert repo.get_rating(CID, p1).temp == "hot"  # unchanged

            # 2. Branch Manager sees SLA alerts on the overview and accepts ownership of Cochin lead p2
            api_login(client, CID, "sm1", "1111")
            ov = client.get(f"{api}/overview").json()["overview"]
            assert ov["sla_count"] >= 1 and any(c["reason"] == "Seltos HTX" for c in ov["sla_alerts"])

            k2 = svc.key(p2)
            assert client.post(f"{api}/lead/{k2}/accept").status_code == 200
            r2 = repo.get_rating(CID, p2)
            assert r2.accepted_by == "sm1" and r2.accepted_at is not None
    finally:
        repo.close()


def test_unlock_account_and_branch_executive_data_scoping(tmp_path: Path, monkeypatch, api_login):
    monkeypatch.setenv("TRUECHOICE_WHATSAPP_PHONE_NUMBER_ID", PHONE_ID)
    monkeypatch.setenv("SESSION_SECRET", "scope-secret")
    get_settings.cache_clear()

    repo = SQLiteRepository(tmp_path / "scope.sqlite3", lead_key_secret="scope-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "scope-secret")
        boss = StaffUser(CID, "admin", "Boss", NOW, role="admin")

        svc.add_salesman(boss, "bm_cochin", "Rajan", "1111", "Cochin", role="branch_manager")
        svc.add_salesman(boss, "se_cochin", "Anil", "2222", "Cochin", role="sales_executive")
        svc.add_salesman(boss, "se_pattambi", "Binu", "3333", "Pattambi", role="sales_executive")

        p_cochin = "+919844400001"
        p_pattambi = "+919844400002"
        repo.save_rating(Rating(CID, p_cochin, NOW, temp="hot", reason="Cochin Creta", showroom="Cochin", assigned_to="se_cochin"))
        repo.save_rating(Rating(CID, p_pattambi, NOW, temp="hot", reason="Pattambi Swift", showroom="Pattambi", assigned_to="se_pattambi"))
        repo.add_message(Message(CID, p_cochin, "in", "Cochin msg", NOW, id="m-c1"))
        repo.add_message(Message(CID, p_pattambi, "in", "Pattambi msg", NOW, id="m-p1"))

        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))
        with TestClient(create_app(rt), follow_redirects=False) as client:
            api = f"/api/v1/{CID}"
            k_c = svc.key(p_cochin)
            k_p = svc.key(p_pattambi)

            # 1. Lock out se_cochin, then Boss unlocks via POST /team/se_cochin/unlock
            for _ in range(5):
                api_login(client, CID, "se_cochin", "0000", expect_ok=False)
            locked = api_login(client, CID, "se_cochin", "2222", expect_ok=False)
            assert locked.status_code == 429 and "Too many attempts" in locked.text

            api_login(client, CID, "admin", "boss-pass")
            assert client.post(f"{api}/team/se_cochin/unlock").status_code == 200
            api_login(client, CID, "se_cochin", "2222")

            # 2. Sales Executive sees ONLY own lead in leads, overview counts, and no inbox
            assert svc.sidebar_counts(repo.get_staff(CID, "se_cochin"))["hot"] == 1
            se_leads = client.get(f"{api}/leads?tab=hot").text
            assert "Cochin Creta" in se_leads and "Pattambi Swift" not in se_leads
            assert client.get(f"{api}/lead/{k_p}").status_code == 404  # blocked by URL
            assert client.get(f"{api}/inbox/conversations").status_code == 403
            assert client.get(f"{api}/inbox/{k_p}/messages").status_code == 403

            # 3. Branch Manager sees and assigns ONLY within Cochin; blocked on the Pattambi lead and the private inbox
            api_login(client, CID, "bm_cochin", "1111")
            bm_leads = client.get(f"{api}/leads?tab=hot").text
            assert "Cochin Creta" in bm_leads and "Pattambi Swift" not in bm_leads
            assert client.get(f"{api}/lead/{k_p}").status_code == 404
            assert client.get(f"{api}/inbox/conversations").status_code == 403
            bm_assignable = [u.username for u in svc.assignable_staff(repo.get_staff(CID, "bm_cochin"))]
            assert "se_cochin" in bm_assignable and "se_pattambi" not in bm_assignable
    finally:
        repo.close()


def test_executive_and_branch_manager_scoping_across_overview_sidebar_search_and_stock(tmp_path: Path, monkeypatch, api_login):
    from app.storage.models import YardCar

    monkeypatch.setenv("TRUECHOICE_WHATSAPP_PHONE_NUMBER_ID", PHONE_ID)
    monkeypatch.setenv("SESSION_SECRET", "full-scope-secret")
    get_settings.cache_clear()

    repo = SQLiteRepository(tmp_path / "full_scope.sqlite3", lead_key_secret="full-scope-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "full-scope-secret")
        boss = StaffUser(CID, "admin", "Boss", NOW, role="admin")

        svc.add_salesman(boss, "bm_cochin", "Rajan", "1111", "Cochin", role="branch_manager")
        svc.add_salesman(boss, "se_cochin", "Anil", "2222", "Cochin", role="sales_executive")
        svc.add_salesman(boss, "se_pattambi", "Binu", "3333", "Pattambi", role="sales_executive")

        p_c = "+919855500001"
        p_p = "+919855500002"
        repo.save_rating(Rating(CID, p_c, NOW, temp="hot", reason="CochinBaleno", showroom="Cochin", assigned_to="se_cochin"))
        repo.save_rating(Rating(CID, p_p, NOW, temp="hot", reason="PattambiSwift", showroom="Pattambi", assigned_to="se_pattambi"))
        repo.save_yard_car(YardCar(CID, "Y_COCHIN", "Cochin", "Maruti", "Baleno", 2022, "petrol", 750000, "se_cochin", NOW))
        repo.save_yard_car(YardCar(CID, "Y_PATTAMBI", "Pattambi", "Maruti", "Swift", 2021, "petrol", 650000, "se_pattambi", NOW))

        # Overview KPI counts & sidebar badge counts are scoped per role
        se_c = repo.get_staff(CID, "se_cochin")
        se_p = repo.get_staff(CID, "se_pattambi")
        bm_c = repo.get_staff(CID, "bm_cochin")
        assert svc.overview(se_c)["counts"]["hot"] == 1
        assert svc.overview(se_c)["counts"]["open"] == 1
        assert svc.sidebar_counts(se_c)["hot"] == 1
        assert svc.overview(bm_c)["counts"]["hot"] == 1
        assert svc.sidebar_counts(bm_c)["hot"] == 1

        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))
        with TestClient(create_app(rt), follow_redirects=False) as client:
            api = f"/api/v1/{CID}"

            def hot_search(q: str) -> list[str]:
                return [c["reason"] for c in client.get(f"{api}/leads?tab=hot&q={q}").json()["cards"]]

            # se_cochin searching q=PattambiSwift finds nothing; stock shows only Cochin yard cars
            api_login(client, CID, "se_cochin", "2222")
            assert hot_search("PattambiSwift") == []
            assert hot_search("CochinBaleno") == ["CochinBaleno"]
            st_c = client.get(f"{api}/stock").text
            assert "Baleno" in st_c and "Y_PATTAMBI" not in st_c and "PattambiSwift" not in st_c

            # se_pattambi sees ONLY Pattambi leads & Pattambi stock, NOT Cochin
            api_login(client, CID, "se_pattambi", "3333")
            assert hot_search("CochinBaleno") == []
            assert hot_search("PattambiSwift") == ["PattambiSwift"]
            st_p = client.get(f"{api}/stock").text
            assert "Swift" in st_p and "CochinBaleno" not in st_p and "Y_COCHIN" not in st_p

            # bm_cochin searching q=PattambiSwift finds nothing
            api_login(client, CID, "bm_cochin", "1111")
            assert hot_search("PattambiSwift") == []
    finally:
        repo.close()


def test_staff_reply_pause_auto_resumes_manual_resumes_and_allows_auto_match(tmp_path: Path, monkeypatch, api_login):
    from datetime import timedelta
    from app.inventory import Car
    from app.storage.models import Customer, Requirement

    class _Clock:
        def __init__(self, t: datetime) -> None:
            self._t = t
        def now(self) -> datetime:
            return self._t
        def advance(self, **kw) -> None:
            self._t = self._t + timedelta(**kw)

    monkeypatch.setenv("TRUECHOICE_WHATSAPP_PHONE_NUMBER_ID", PHONE_ID)
    monkeypatch.setenv("SESSION_SECRET", "pause-secret")
    get_settings.cache_clear()

    mclock = _Clock(datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc))  # inside send window
    repo = SQLiteRepository(tmp_path / "pause.sqlite3", lead_key_secret="pause-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, mclock, "pause-secret")
        boss = StaffUser(CID, "admin", "Boss", mclock.now(), role="admin")
        svc.add_salesman(boss, "se1", "Anil", "2222", "Cochin", role="sales_executive")

        phone = "+919866600001"
        repo.save_customer(Customer(CID, phone, mclock.now() - timedelta(hours=1), last_inbound_at=mclock.now() - timedelta(minutes=10), consent=True))
        repo.save_rating(Rating(CID, phone, mclock.now(), temp="hot", reason="Creta", showroom="Cochin", assigned_to="se1"))
        repo.create_requirement(Requirement(
            CID, phone, mclock.now() - timedelta(days=1), mclock.now() + timedelta(days=89),
            budget_max=1200000, min_year=2020, make="Hyundai", model="Creta", fuel="diesel",
        ))

        rt = Runtime({CID: cfg}, repo, _Secrets(), mclock)
        with respx.mock(assert_all_called=False) as graph:
            graph.post(f"https://graph.facebook.com/v25.0/{PHONE_ID}/messages").mock(
                return_value=httpx.Response(200, json={"messages": [{"id": "wamid.out.pause"}]})
            )
            with TestClient(create_app(rt), follow_redirects=False) as client:
                api = f"/api/v1/{CID}"
                key = svc.key(phone)
                # Sales Executive cannot open or send via the private WhatsApp inbox (403)
                api_login(client, CID, "se1", "2222")
                assert client.get(f"{api}/inbox/conversations").status_code == 403
                assert client.post(f"{api}/inbox/{key}/reply", json={"text": "Hi"}).status_code == 403

                # Admin replies from the inbox -> pauses AI (paused_reason="dashboard_reply")
                api_login(client, CID, "admin", "boss-pass")
                assert client.post(f"{api}/inbox/{key}/reply", json={"text": "Hi, I can show you the Creta today."}).status_code == 200
                cust = repo.get_customer(CID, phone)
                assert cust is not None and cust.bot_paused is True and cust.paused_reason == "dashboard_reply"

                # Auto-match alert is NOT blocked by staff-reply pause
                from app.inventory import yard_car_to_car
                from app.storage.models import YardCar
                yc = YardCar(
                    CID, "YD1", "Cochin", "Hyundai", "Creta", 2021, "diesel", 1150000, "se1",
                    mclock.now(), variant="SX", km_driven=25000, status="available",
                )
                repo.save_yard_car(yc)
                report = rt.clients[CID].alerts.run_for_car(yard_car_to_car(yc), dry_run=True)
                assert report.skipped.get("chat is with a salesperson", 0) == 0
                assert len(repo.list_alerts(CID, phone=phone)) == 1

                # Manual "Resume AI" button unpauses immediately
                assert client.post(f"{api}/inbox/{key}/ai", json={"paused": False}).status_code == 200
                assert repo.get_customer(CID, phone).bot_paused is False

                # Reply again -> paused; after auto_resume_hours (24h) of no staff message -> auto_resume_all() resumes AI
                assert client.post(f"{api}/inbox/{key}/reply", json={"text": "Following up again."}).status_code == 200
                assert repo.get_customer(CID, phone).bot_paused is True

                mclock.advance(hours=cfg.business_rules.bot.auto_resume_hours + 1)
                resumed = rt.clients[CID].handoff.auto_resume_all()
                assert resumed == 1
                assert repo.get_customer(CID, phone).bot_paused is False
    finally:
        repo.close()
