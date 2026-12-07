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
from app.dashboard.auth import Sessions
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


def test_truechoice_org_config_has_5_branches_and_5_roles():
    cfg = load_client_config(CID, CLIENTS_DIR)
    org = cfg.organization
    assert len(org.branches) == 5
    assert set(org.branch_names()) == {"Makkaraparamba", "Panangangara", "Pattambi", "Cochin", "Branch 5"}
    assert [r.key for r in org.roles] == [
        "boss",
        "marketing_manager",
        "sales_manager",
        "branch_manager",
        "sales_executive",
    ]
    assert [m.role for m in org.leadership] == ["boss", "sales_manager", "marketing_manager"]
    assert org.purchase_team == []
    assert org.crms == []


def test_dynamic_section_logins_and_permission_enforcement(tmp_path: Path, monkeypatch):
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
        repo.save_rating(Rating(CID, cust_phone, NOW, temp="hot", reason="Swift", showroom="Makkaraparamba", assigned_to="se1"))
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
            with TestClient(create_app(rt), follow_redirects=False) as raw_client:
                client = _csrf_client(raw_client, "org-test-secret")
                # Boss sees only the 5 trimmed roles on /team and no Auto-assign toggle on /leads
                assert client.post(f"/d/{CID}/login", data={"username": "admin", "pin": "boss-pass"}).status_code == 303
                team_html = client.get(f"/d/{CID}/team").text
                for expected in ("Boss", "Marketing Manager", "Sales Manager", "Branch Manager", "Sales Executive", "Branch 5"):
                    assert expected in team_html
                for removed in ("Technical Staff", "Purchase Manager", "Purchase Handler"):
                    assert removed not in team_html
                assert "Allowed sections" not in team_html

                leads_html = client.get(f"/d/{CID}/leads?tab=hot").text
                assert "Auto-assign" not in leads_html
                assert client.post(f"/d/{CID}/leads/auto-assign", data={"enabled": "1"}).status_code == 404

                # Sales Executive sends WhatsApp reply -> allowed; metadata stores actor_id, role, department
                assert client.post(f"/d/{CID}/login", data={"username": "se1", "pin": "4822"}).status_code == 303
                inbox_res = client.get(f"/d/{CID}/inbox")
                assert inbox_res.status_code == 200
                import re
                csrf = re.search(r'<meta name="csrf-token" content="([^"]+)">', inbox_res.text).group(1)
                key = hmac.new(b"org-test-secret", cust_phone.encode(), hashlib.sha256).hexdigest()[:16]
                send_res = client.post(
                    f"/d/{CID}/api/conversations/{key}/messages",
                    json={"text": "We have a Swift ready at Cochin."},
                    headers={"X-CSRF-Token": csrf},
                )
                assert send_res.status_code == 200
                out_msg = repo.get_message(CID, "wamid.out.99")
                assert out_msg is not None and out_msg.meta["department"] == "sales"
                # Staff reply automatically pauses AI on that conversation
                cust_after = repo.get_customer(CID, cust_phone)
                assert cust_after is not None and cust_after.bot_paused is True

                # Marketing Manager has read-only inbox (blocked 403 on whatsapp_reply), allowed on /leads & /new-lead
                assert client.post(f"/d/{CID}/login", data={"username": "mkt1", "pin": "4821"}).status_code == 303
                assert client.get(f"/d/{CID}/leads?tab=hot").status_code == 200
                assert client.get(f"/d/{CID}/new-lead").status_code == 200
                mkt_inbox = client.get(f"/d/{CID}/inbox")
                assert mkt_inbox.status_code == 200
                mkt_csrf = re.search(r'<meta name="csrf-token" content="([^"]+)">', mkt_inbox.text).group(1)
                assert client.post(
                    f"/d/{CID}/api/conversations/{key}/messages",
                    json={"text": "Blocked"},
                    headers={"X-CSRF-Token": mkt_csrf},
                ).status_code == 403
    finally:
        repo.close()


def test_removed_roles_migration_deactivates_without_deleting_and_reassigns_crm_leads(tmp_path: Path):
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
            assert client.post(f"/d/{CID}/login", data={"username": "admin", "pin": "boss-pass"}).status_code == 303
            team_html = client.get(f"/d/{CID}/team").text
            assert "Deactivated – role removed" in team_html
    finally:
        repo.close()


def test_role_defaults_and_marketing_to_sales_workflow(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("TRUECHOICE_WHATSAPP_PHONE_NUMBER_ID", PHONE_ID)
    monkeypatch.setenv("SESSION_SECRET", "wf-test-secret")
    get_settings.cache_clear()

    repo = SQLiteRepository(tmp_path / "wf.sqlite3")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "wf-test-secret")
        cust_phone = "+919811122233"
        repo.save_rating(Rating(CID, cust_phone, NOW, temp="hot", reason="Baleno 2022", showroom="Makkaraparamba"))
        key = svc.key(cust_phone)

        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))
        with TestClient(create_app(rt), follow_redirects=False) as raw_client:
            client = _csrf_client(raw_client, "wf-test-secret")
            # Admin creates logins using only the simple Team form (role dropdown only)
            assert client.post(f"/d/{CID}/login", data={"username": "admin", "pin": "boss-pass"}).status_code == 303
            for uname, full_name, role, branch, pin in (
                ("mkt1", "Vijisha", "marketing_manager", "Makkaraparamba", "1111"),
                ("sm1", "Suresh", "sales_manager", "Cochin", "2222"),
                ("se1", "Anil", "sales_executive", "Cochin", "3333"),
            ):
                res = client.post(
                    f"/d/{CID}/team/add",
                    data={"name": full_name, "username": uname, "role": role, "showroom": branch, "pin": pin},
                )
                assert res.status_code == 303

            mkt = repo.get_staff(CID, "mkt1")
            sm = repo.get_staff(CID, "sm1")
            se = repo.get_staff(CID, "se1")
            assert mkt is not None and mkt.department == "marketing" and mkt.has_section("leads") and mkt.has_capability("call")
            assert sm is not None and sm.department == "sales" and sm.has_capability("assign")
            assert se is not None and se.reports_to == "branch_manager" and se.has_section("leads")
            assert not mkt.has_capability("assign")
            assert [u.username for u in svc.assignable_staff()] == ["se1", "sm1"]

            # Marketing Manager logs in, cannot see or use Assign to sales executive
            assert client.post(f"/d/{CID}/login", data={"username": "mkt1", "pin": "1111"}).status_code == 303
            mkt_lead_html = client.get(f"/d/{CID}/lead/{key}").text
            assert "Assign to sales executive" not in mkt_lead_html
            assert "Report to Sales Manager" in mkt_lead_html
            blocked_assign = client.post(f"/d/{CID}/lead/{key}/assign", data={"assigned_to": "se1"})
            assert blocked_assign.status_code == 303
            assert repo.get_rating(CID, cust_phone).assigned_to is None

            # Marketing Manager forwards as Converted / Office visit to Sales Manager
            fwd = client.post(
                f"/d/{CID}/lead/{key}/forward",
                data={
                    "forward_type": "converted",
                    "note": "Wants Baleno automatic, visiting Cochin yard",
                    "showroom": "Cochin",
                    "follow_up": "2026-12-08",
                },
            )
            assert fwd.status_code == 303
            saved = repo.get_rating(CID, cust_phone)
            assert saved is not None
            assert saved.forwarded_by == "mkt1"
            assert saved.forwarded_at is not None
            assert saved.forward_type == "converted"
            assert saved.stage == "visit_booked"
            assert saved.forward_note == "Wants Baleno automatic, visiting Cochin yard"
            assert saved.showroom == "Cochin"

            # Second lead forwarded as Office visit
            p_visit = "+919811122244"
            repo.save_rating(Rating(CID, p_visit, NOW, temp="warm", reason="Swift", showroom="Cochin"))
            k_visit = svc.key(p_visit)
            assert client.post(
                f"/d/{CID}/lead/{k_visit}/forward",
                data={"forward_type": "office_visit", "note": "Coming to office at 4 PM"},
            ).status_code == 303

            # Sales Manager sees forwarded leads right on My Day (overview) with customer name, forwarder, remark, and inline assign
            assert client.post(f"/d/{CID}/login", data={"username": "sm1", "pin": "2222"}).status_code == 303
            sm_home = client.get(f"/d/{CID}/").text
            assert "Forwarded to Sales Manager" in sm_home
            assert "Forwarded by Vijisha" in sm_home
            assert "Wants Baleno automatic, visiting Cochin yard" in sm_home
            assert "Coming to office at 4 PM" in sm_home

            # Even if a lead is assigned directly to the Sales Manager, it stays visible in Forwarded until assigned to an executive
            p_mgr = "+919811122255"
            repo.save_rating(Rating(CID, p_mgr, NOW, temp="hot", reason="Creta SX", showroom="Cochin", assigned_to="sm1"))
            sm_fwd_mgr = client.get(f"/d/{CID}/leads?tab=forwarded").text
            assert "Creta SX" in sm_fwd_mgr

            # Sales Manager segregates Converted vs Office visit in Forwarded tab and assigns to Sales Executive
            conv_page = client.get(f"/d/{CID}/leads?tab=forwarded&ftype=converted")
            assert conv_page.status_code == 200
            assert "Wants Baleno automatic, visiting Cochin yard" in conv_page.text
            assert "Coming to office at 4 PM" not in conv_page.text

            visit_page = client.get(f"/d/{CID}/leads?tab=forwarded&ftype=office_visit")
            assert visit_page.status_code == 200
            assert "Coming to office at 4 PM" in visit_page.text

            assign = client.post(f"/d/{CID}/lead/{key}/assign", data={"assigned_to": "se1", "back": f"/d/{CID}/"})
            assert assign.status_code == 303
            assert assign.headers["location"].startswith(f"/d/{CID}/?")

            # Once assigned, it clears from Forwarded pending queue and appears under Sales Executive's "Assigned to me"
            fwd_after = client.get(f"/d/{CID}/leads?tab=forwarded").text
            assert "Wants Baleno automatic, visiting Cochin yard" not in fwd_after

            assert client.post(f"/d/{CID}/login", data={"username": "se1", "pin": "3333"}).status_code == 303
            se_leads = client.get(f"/d/{CID}/leads?tab=hot&assigned=me")
            assert se_leads.status_code == 200
            assert "Wants Baleno automatic, visiting Cochin yard" in se_leads.text

            # Team page reflects added roles and allows updating an existing member's role
            assert client.post(f"/d/{CID}/login", data={"username": "admin", "pin": "boss-pass"}).status_code == 303
            assert client.post(
                f"/d/{CID}/team/se1/role",
                data={"role": "branch_manager", "showroom": "Pattambi"},
            ).status_code == 303
            updated_se = repo.get_staff(CID, "se1")
            assert updated_se is not None and updated_se.role == "branch_manager" and updated_se.has_capability("assign")
            team_page = client.get(f"/d/{CID}/team").text
            assert "Anil (Branch Manager)" in team_page
    finally:
        repo.close()


def test_executive_isolation_ownership_sla_and_yard_stock(tmp_path: Path, monkeypatch):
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
        svc.add_salesman(boss, "sm1", "Fariz", "1111", "Cochin", role="sales_manager")
        svc.add_salesman(boss, "se1", "Anil", "2222", "Cochin", role="sales_executive")
        svc.add_salesman(boss, "se2", "Binu", "3333", "Pattambi", role="sales_executive")

        # Two leads: p1 assigned to se1, p2 unassigned & uncalled for >2h (SLA breach)
        p1, p2 = "+919800011111", "+919800022222"
        repo.save_rating(Rating(CID, p1, NOW - timedelta(minutes=30), temp="hot", reason="Creta SX", showroom="Cochin", assigned_to="se1"))
        repo.save_rating(Rating(CID, p2, NOW - timedelta(hours=2), temp="hot", reason="Seltos HTX", showroom="Pattambi"))
        repo.save_customer(Customer(CID, p2, NOW, consent=True))
        repo.create_requirement(Requirement(
            CID, p2, NOW, NOW + timedelta(days=90),
            budget_max=1200000, min_year=2020, make="Hyundai", model="Creta", fuel="diesel",
        ))

        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))
        with TestClient(create_app(rt), follow_redirects=False) as raw_client:
            client = _csrf_client(raw_client, "crm-spec-secret")
            # 1. Sales Executive se1 sees ONLY p1 (not p2) and cannot change temperature
            assert client.post(f"/d/{CID}/login", data={"username": "se1", "pin": "2222"}).status_code == 303
            se_hot = client.get(f"/d/{CID}/leads?tab=hot").text
            assert "Creta SX" in se_hot
            assert "Seltos HTX" not in se_hot

            k1 = svc.key(p1)
            se_lead_html = client.get(f"/d/{CID}/lead/{k1}").text
            assert 'name="temp"' not in se_lead_html
            client.post(f"/d/{CID}/lead/{k1}/update", data={"temp": "cold", "stage": "test_drive", "comment": "Test drive booked"})
            assert repo.get_rating(CID, p1).temp == "hot"  # unchanged

            # 2. Sales Executive adds yard car & drops price -> matches active requirement for Creta
            add_car = client.post(f"/d/{CID}/stock/add", data={
                "branch": "Cochin", "make": "Hyundai", "model": "Creta", "variant": "SX",
                "year": 2021, "fuel": "diesel", "transmission": "manual", "price": 1150000,
            })
            assert add_car.status_code == 303
            assert "1+waiting+customer" in add_car.headers["location"] or "1%20waiting%20customer" in add_car.headers["location"]

            cars = repo.list_yard_cars(CID, branch="Cochin")
            assert len(cars) == 1
            upd = client.post(f"/d/{CID}/stock/{cars[0].car_id}/update", data={"price": 1100000, "status": "available"})
            assert upd.status_code == 303
            assert repo.get_yard_car(CID, cars[0].car_id).price == 1100000

            # 3. Sales Manager accepts ownership on p2 and sees SLA alerts on My Day
            assert client.post(f"/d/{CID}/login", data={"username": "sm1", "pin": "1111"}).status_code == 303
            sm_home = client.get(f"/d/{CID}/").text
            assert "SLA Alerts" in sm_home
            assert "Boss alert" in sm_home

            k2 = svc.key(p2)
            assert client.post(f"/d/{CID}/lead/{k2}/accept", data={"back": f"/d/{CID}/"}).status_code == 303
            r2 = repo.get_rating(CID, p2)
            assert r2.accepted_by == "sm1" and r2.accepted_at is not None
    finally:
        repo.close()


def test_unlock_account_and_branch_executive_data_scoping(tmp_path: Path, monkeypatch):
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
        with TestClient(create_app(rt), follow_redirects=False) as raw_client:
            client = _csrf_client(raw_client, "scope-secret")
            k_c = svc.key(p_cochin)
            k_p = svc.key(p_pattambi)

            # 1. Lock out se_cochin, then Boss unlocks via POST /team/se_cochin/unlock
            for _ in range(5):
                client.post(f"/d/{CID}/login", data={"username": "se_cochin", "pin": "0000"})
            locked = client.post(f"/d/{CID}/login", data={"username": "se_cochin", "pin": "2222"})
            assert locked.status_code == 200 and "Too many attempts" in locked.text

            assert client.post(f"/d/{CID}/login", data={"username": "admin", "pin": "boss-pass"}).status_code == 303
            assert client.post(f"/d/{CID}/team/se_cochin/unlock").status_code == 303
            assert client.post(f"/d/{CID}/login", data={"username": "se_cochin", "pin": "2222"}).status_code == 303

            # 2. Sales Executive sees ONLY own lead in leads, overview counts, and inbox
            assert svc.sidebar_counts(repo.get_staff(CID, "se_cochin"))["hot"] == 1
            se_leads = client.get(f"/d/{CID}/leads?tab=hot").text
            assert "Cochin msg" in se_leads and "Pattambi msg" not in se_leads
            assert client.get(f"/d/{CID}/lead/{k_p}").status_code == 404  # blocked by URL

            inbox_list = client.get(f"/d/{CID}/api/conversations").json()
            assert inbox_list["total"] == 1
            assert client.get(f"/d/{CID}/api/conversations/{k_p}/messages").status_code == 403

            # 3. Branch Manager sees and assigns ONLY within Cochin branch; blocked on Pattambi lead URL
            assert client.post(f"/d/{CID}/login", data={"username": "bm_cochin", "pin": "1111"}).status_code == 303
            bm_leads = client.get(f"/d/{CID}/leads?tab=hot").text
            assert "Cochin msg" in bm_leads and "Pattambi msg" not in bm_leads
            assert client.get(f"/d/{CID}/lead/{k_p}").status_code == 404
            bm_assignable = [u.username for u in svc.assignable_staff(repo.get_staff(CID, "bm_cochin"))]
            assert "se_cochin" in bm_assignable and "se_pattambi" not in bm_assignable
    finally:
        repo.close()


def test_executive_and_branch_manager_scoping_across_overview_sidebar_search_and_stock(tmp_path: Path, monkeypatch):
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
            # se_cochin searching q=PattambiSwift must find 0 results; stock shows only Cochin yard cars
            assert client.post(f"/d/{CID}/login", data={"username": "se_cochin", "pin": "2222"}).status_code == 303
            assert "No hot leads right now" in client.get(f"/d/{CID}/leads?tab=hot&q=PattambiSwift").text
            assert "CochinBaleno" in client.get(f"/d/{CID}/leads?tab=hot&q=CochinBaleno").text
            st_c = client.get(f"/d/{CID}/stock").text
            assert "Baleno" in st_c and "Y_PATTAMBI" not in st_c and "PattambiSwift" not in st_c

            # se_pattambi sees ONLY Pattambi leads & Pattambi stock, NOT Cochin
            assert client.post(f"/d/{CID}/login", data={"username": "se_pattambi", "pin": "3333"}).status_code == 303
            assert "No hot leads right now" in client.get(f"/d/{CID}/leads?tab=hot&q=CochinBaleno").text
            assert "PattambiSwift" in client.get(f"/d/{CID}/leads?tab=hot&q=PattambiSwift").text
            st_p = client.get(f"/d/{CID}/stock").text
            assert "Swift" in st_p and "CochinBaleno" not in st_p

            # bm_cochin searching q=PattambiSwift must find 0 results
            assert client.post(f"/d/{CID}/login", data={"username": "bm_cochin", "pin": "1111"}).status_code == 303
            assert "No hot leads right now" in client.get(f"/d/{CID}/leads?tab=hot&q=PattambiSwift").text
    finally:
        repo.close()


def test_staff_reply_pause_auto_resumes_manual_resumes_and_allows_auto_match(tmp_path: Path, monkeypatch):
    import re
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
                assert client.post(f"/d/{CID}/login", data={"username": "se1", "pin": "2222"}).status_code == 303
                inbox_res = client.get(f"/d/{CID}/inbox")
                csrf = re.search(r'<meta name="csrf-token" content="([^"]+)">', inbox_res.text).group(1)
                key = svc.key(phone)

                # Staff reply pauses AI (paused_reason="dashboard_reply")
                assert client.post(
                    f"/d/{CID}/api/conversations/{key}/messages",
                    json={"text": "Hi, I can show you the Creta today."},
                    headers={"X-CSRF-Token": csrf},
                ).status_code == 200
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
                assert client.post(
                    f"/d/{CID}/api/conversations/{key}/resume-ai",
                    headers={"X-CSRF-Token": csrf},
                ).status_code == 200
                assert repo.get_customer(CID, phone).bot_paused is False

                # Reply again -> paused; after auto_resume_hours (24h) of no staff message -> auto_resume_all() resumes AI
                assert client.post(
                    f"/d/{CID}/api/conversations/{key}/messages",
                    json={"text": "Following up again."},
                    headers={"X-CSRF-Token": csrf},
                ).status_code == 200
                assert repo.get_customer(CID, phone).bot_paused is True

                mclock.advance(hours=cfg.business_rules.bot.auto_resume_hours + 1)
                resumed = rt.clients[CID].handoff.auto_resume_all()
                assert resumed == 1
                assert repo.get_customer(CID, phone).bot_paused is False
    finally:
        repo.close()
