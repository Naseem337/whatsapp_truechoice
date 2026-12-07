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


def test_truechoice_org_config_has_5_branches_4_crms_leadership_and_purchase():
    cfg = load_client_config(CID, CLIENTS_DIR)
    org = cfg.organization
    assert len(org.branches) == 5
    assert set(org.branch_names()) == {"Makkaraparamba", "Panangangara", "Pattambi", "Cochin", "Branch 5"}
    assert [m.role for m in org.leadership] == ["boss", "sales_manager", "marketing_manager", "purchase_manager"]

    crms = {c.name: c for c in org.crms}
    assert set(crms) == {"Vijisha", "Adhilakshmi", "Athira", "Shoukkya"}
    assert crms["Vijisha"].phone == "+919645846463"
    assert crms["Adhilakshmi"].phone == "+919645846491"
    assert crms["Athira"].phone == "+919645846481"
    assert crms["Shoukkya"].phone == "+919645846430"
    for crm in org.crms:
        assert "Makkaraparamba" in crm.assigned_branches
        assert crm.reports_to == "marketing_manager"
        assert crm.handles_calls is True

    assert len(org.purchase_team) == 2
    assert all(p.role == "purchase_executive" and p.handles_calls and p.handles_whatsapp for p in org.purchase_team)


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

        # 1. Admin creates a Calls-only CRM login (reports to marketing_manager, cannot reply on WhatsApp)
        svc.add_salesman(
            boss, "vijisha", "Vijisha", "4821", "Makkaraparamba",
            role="crm", role_label="CRM", department="marketing", reports_to="marketing_manager",
            phone="96458 46463", assigned_branches=("Makkaraparamba", "Panangangara"),
            allowed_sections=("leads", "calls"), capabilities=("view", "call"),
        )
        # 2. Admin creates a WhatsApp-only Purchase login (cannot access Leads/Stock/Team)
        svc.add_salesman(
            boss, "purchase_wa", "Purchase Handler", "4822", "Makkaraparamba",
            role="purchase_executive", role_label="Purchase Handler", department="purchase",
            reports_to="purchase_manager",
            allowed_sections=("inbox", "whatsapp"), capabilities=("view", "whatsapp_reply"),
        )

        cust_phone = "+919800012345"
        repo.save_rating(Rating(CID, cust_phone, NOW, temp="hot", reason="Swift", showroom="Makkaraparamba"))
        repo.add_message(Message(CID, cust_phone, "in", "Selling my car", NOW, id="in-1"))

        # CRM call logging records dynamic actor, role, department
        vij = repo.get_staff(CID, "vijisha")
        assert vij is not None and vij.phone == "+919645846463"
        svc.start_call(vij, svc.key(cust_phone))
        acts = repo.list_activity(CID, cust_phone, limit=5)
        assert any("Vijisha (CRM · marketing)" in a.text for a in acts)

        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))
        with respx.mock(assert_all_called=False) as graph:
            graph.post(f"https://graph.facebook.com/v25.0/{PHONE_ID}/messages").mock(
                return_value=httpx.Response(200, json={"messages": [{"id": "wamid.out.99"}]})
            )
            with TestClient(create_app(rt), follow_redirects=False) as raw_client:
                client = _csrf_client(raw_client, "org-test-secret")
                # Boss can see configured CRMs & branches on /team and update section access
                assert client.post(f"/d/{CID}/login", data={"username": "admin", "pin": "boss-pass"}).status_code == 303
                team_html = client.get(f"/d/{CID}/team").text
                for expected in (
                    "Vijisha", "+919645846463", "Adhilakshmi", "Athira", "Shoukkya", "Branch 5",
                    "Technical Staff", "Sales Manager",
                    "Marketing Manager", "Sales Executive",
                ):
                    assert expected in team_html
                assert "Allowed sections" not in team_html

                # Sign in as Purchase WhatsApp-only login: allowed on /inbox, redirected from /stock
                assert client.post(f"/d/{CID}/login", data={"username": "purchase_wa", "pin": "4822"}).status_code == 303
                inbox_res = client.get(f"/d/{CID}/inbox")
                assert inbox_res.status_code == 200
                assert f"/d/{CID}/stock" not in inbox_res.text  # gated out of sidebar nav
                stock_res = client.get(f"/d/{CID}/stock")
                assert stock_res.status_code == 303 and stock_res.headers["location"].endswith("/inbox")

                # Purchase handler sends WhatsApp reply -> metadata stores actor_id, role, department, section
                import re
                csrf = re.search(r'<meta name="csrf-token" content="([^"]+)">', inbox_res.text).group(1)
                key = hmac.new(b"org-test-secret", cust_phone.encode(), hashlib.sha256).hexdigest()[:16]
                send_res = client.post(
                    f"/d/{CID}/api/conversations/{key}/messages",
                    json={"text": "Purchase team can inspect your car today."},
                    headers={"X-CSRF-Token": csrf},
                )
                assert send_res.status_code == 200
                out_msg = repo.get_message(CID, "wamid.out.99")
                assert out_msg is not None and out_msg.meta["department"] == "purchase" and out_msg.meta["section"] == "whatsapp"

                # Sign in as Calls-only CRM login: allowed on /leads, blocked (403) on WhatsApp API
                assert client.post(f"/d/{CID}/login", data={"username": "vijisha", "pin": "4821"}).status_code == 303
                assert client.get(f"/d/{CID}/leads?tab=hot").status_code == 200
                assert client.get(f"/d/{CID}/api/conversations").status_code == 403

                # Add two sales executives for Makkaraparamba & Cochin to test Auto-assign ON/OFF + Manual assign
                svc.add_salesman(boss, "anil", "Anil", "1111", "Makkaraparamba", role="salesman", department="sales")
                svc.add_salesman(boss, "ben", "Ben", "2222", "Cochin", role="salesman", department="sales")

                # 1. Auto-assign OFF (default): CRM forwards lead -> stays unassigned; manager manually assigns
                assert client.post(f"/d/{CID}/login", data={"username": "admin", "pin": "boss-pass"}).status_code == 303
                assert svc.auto_assign_enabled() is False
                fwd_off = client.post(f"/d/{CID}/lead/{key}/forward", data={"note": "Ready for visit"})
                assert fwd_off.status_code == 303
                assert repo.get_rating(CID, cust_phone).assigned_to is None

                assign_res = client.post(f"/d/{CID}/lead/{key}/assign", data={"assigned_to": "anil"})
                assert assign_res.status_code == 303
                assert repo.get_rating(CID, cust_phone).assigned_to == "anil"

                # 2. Toggle Auto-assign ON -> forwarding an unassigned Cochin lead auto-assigns to Ben
                toggle_on = client.post(f"/d/{CID}/leads/auto-assign", data={"enabled": "1"})
                assert toggle_on.status_code == 303 and svc.auto_assign_enabled() is True
                p2 = "+919800099999"
                repo.save_rating(Rating(CID, p2, NOW, temp="warm", reason="Ertiga", showroom="Cochin"))
                k2 = svc.key(p2)
                fwd_on = client.post(f"/d/{CID}/lead/{k2}/forward", data={"note": "Warm follow-up"})
                assert fwd_on.status_code == 303
                assert repo.get_rating(CID, p2).assigned_to == "ben"

                # 3. Toggle Auto-assign back OFF -> manager can unassign/reassign manually
                assert client.post(f"/d/{CID}/leads/auto-assign", data={"enabled": "0"}).status_code == 303
                assert svc.auto_assign_enabled() is False
                assert client.post(f"/d/{CID}/lead/{k2}/assign", data={"assigned_to": ""}).status_code == 303
                assert repo.get_rating(CID, p2).assigned_to is None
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
            assert se is not None and se.reports_to == "sales_manager" and se.has_section("leads")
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
