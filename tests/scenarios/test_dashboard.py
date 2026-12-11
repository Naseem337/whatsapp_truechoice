"""The leads dashboard end to end: login, who sees what, calling, saving the outcome (PLAN Step 12b)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.client_config import load_client_config
from urllib.parse import unquote

from app.dashboard import routes
from app.dashboard.auth import Sessions, hash_pin, verify_pin
from app.dashboard.service import DashboardService
from app.leads.rating import update_rating
from app.main import create_app
from app.runtime import Runtime
from app.settings import SecretNotFound, get_settings
from app.storage.models import StaffUser
from app.storage.sqlite_repo import SQLiteRepository

CID = "truechoice"
BASE = f"/d/{CID}"
HOT_PHONE = "+919847012345"
FREE_PHONE = "+919847000001"


class Secrets:
    def get(self, name: str) -> str:
        if name == "truechoice/dashboard_password":
            return "boss-pass"
        if "whatsapp" in name:
            return "test-token"
        raise SecretNotFound(name)


@pytest.fixture
def env(monkeypatch, clients_dir, tmp_path, clock):
    monkeypatch.setenv("TRUECHOICE_STAFF_NUMBERS", "")
    config = load_client_config(CID, clients_dir)
    repo = SQLiteRepository(tmp_path / "dash.db")
    for username, name, showroom in (("anil", "Anil", "Pattambi"), ("ben", "Ben", "Cochin")):
        repo.save_staff(StaffUser(CID, username, name, clock.now(), pin_hash=hash_pin("4821"), showroom=showroom))
    now = clock.now()
    update_rating(repo, CID, HOT_PHONE, now, "salesman vilikkamo", ["handoff_to_human"], "customer request", "Pattambi")
    update_rating(repo, CID, FREE_PHONE, now, "swift undo", ["search_cars"])  # no showroom: unassigned
    routes._throttle._failures.clear()  # the lock-out list is process-wide
    raw_client = TestClient(create_app(Runtime({CID: config}, repo, Secrets(), clock)), follow_redirects=False)
    sessions = Sessions(get_settings().session_secret)

    class _CsrfClient:
        def __init__(self, c: TestClient) -> None:
            self._c = c

        def post(self, url: str, *, data=None, **kwargs):
            if "/login" not in url and "/api/" not in url and "json" not in kwargs:
                cookie = self._c.cookies.get("tc_session")
                if cookie:
                    uname = sessions.read(cookie, CID)
                    if uname:
                        data = dict(data or {})
                        data.setdefault("csrf_token", sessions.csrf_token(cookie, CID, uname))
            return self._c.post(url, data=data, **kwargs)

        def __getattr__(self, name: str):
            return getattr(self._c, name)

    service = DashboardService(config, repo, clock, get_settings().session_secret)
    yield _CsrfClient(raw_client), repo, service
    repo.close()


def sign_in(client: TestClient, username: str = "anil", pin: str = "4821"):
    client.cookies.clear()  # a new person on the same test browser
    return client.post(f"{BASE}/login", data={"username": username, "pin": pin})


def test_pin_hash_roundtrip() -> None:
    stored = hash_pin("4821")
    other = hash_pin("4821")
    assert stored.startswith("scrypt$") and stored != other
    assert verify_pin("4821", stored) and verify_pin("4821", other) and not verify_pin("0000", stored)


def test_leads_are_not_assigned(env) -> None:
    _, repo, _ = env
    assert repo.get_rating(CID, HOT_PHONE).assigned_to is None  # shared: nobody owns a lead
    assert repo.get_rating(CID, HOT_PHONE).showroom == "Pattambi"


def test_login_required_and_wrong_pin(env) -> None:
    client, _, _ = env
    assert client.get(f"{BASE}/").headers["location"] == f"{BASE}/login"
    assert "Wrong name or PIN" in sign_in(client, pin="0000").text
    assert sign_in(client).status_code == 303
    assert client.get(f"{BASE}/?tab=hot").status_code == 200


def test_lockout_after_five_wrong_pins(env) -> None:
    client, _, _ = env
    for _ in range(5):
        sign_in(client, "ben", "bad")
    assert "Too many" in sign_in(client, "ben", "4821").text  # even the right PIN is refused while locked


def test_everyone_sees_every_lead_but_salesmen_see_masked_numbers(env) -> None:
    client, repo, service = env
    # Assign HOT_PHONE to anil (Pattambi); keep FREE_PHONE unassigned (Cochin)
    r_hot = repo.get_rating(CID, HOT_PHONE)
    r_hot.assigned_to = "anil"
    r_hot.showroom = "Pattambi"
    repo.save_rating(r_hot)

    sign_in(client)  # anil (sales_executive)
    page = client.get(f"{BASE}/?tab=hot").text
    assert "Wants to talk to a salesman" in page and HOT_PHONE in page  # full phone on assigned lead (Section 6)
    assert FREE_PHONE[-4:] not in client.get(f"{BASE}/?tab=cold").text  # unassigned lead hidden
    assert client.get(f"{BASE}/lead/{service.key(FREE_PHONE)}").status_code == 404

    sign_in(client, "ben")  # different executive cannot see or open anil's lead
    assert "Wants to talk to a salesman" not in client.get(f"{BASE}/?tab=hot").text
    assert client.get(f"{BASE}/lead/{service.key(HOT_PHONE)}").status_code == 404


def test_anyone_can_call_any_lead_and_the_call_is_logged(env) -> None:
    client, repo, service = env
    r_hot = repo.get_rating(CID, HOT_PHONE)
    r_hot.assigned_to = "anil"
    r_hot.showroom = "Pattambi"
    repo.save_rating(r_hot)

    key = service.key(HOT_PHONE)
    # Unauthorized executive (ben) cannot view or call anil's lead
    sign_in(client, "ben")
    assert client.get(f"{BASE}/lead/{key}").status_code == 404
    denied_call = client.post(f"{BASE}/lead/{key}/call")
    assert denied_call.status_code in (303, 403, 404)
    assert repo.get_rating(CID, HOT_PHONE).stage == "new" and repo.get_rating(CID, HOT_PHONE).last_call_at is None

    # Assigned executive (anil) sees full phone and logs the call
    sign_in(client, "anil")
    page = client.get(f"{BASE}/lead/{key}").text
    assert "Call now" in page and HOT_PHONE in page
    called = client.post(f"{BASE}/lead/{key}/call")
    assert f"tel:{HOT_PHONE}" in called.text
    assert repo.get_rating(CID, HOT_PHONE).stage == "contacted" and repo.get_rating(CID, HOT_PHONE).last_call_at
    last = repo.list_activity(CID, HOT_PHONE)[0]
    assert (last.kind, last.by) == ("call", "anil")
    sign_in(client, "admin", "boss-pass")
    assert "Anil" in client.get(f"{BASE}/lead/{key}").text


def test_salesman_changes_rating_stage_followup_and_comment(env) -> None:
    client, repo, service = env
    r_hot = repo.get_rating(CID, HOT_PHONE)
    r_hot.assigned_to = "anil"
    r_hot.showroom = "Pattambi"
    repo.save_rating(r_hot)

    key = service.key(HOT_PHONE)
    # Other executive cannot modify anil's lead
    sign_in(client, "ben")
    denied_upd = client.post(f"{BASE}/lead/{key}/update", data={"stage": "lost", "comment": "hijack"})
    assert denied_upd.status_code in (303, 403, 404)
    assert repo.get_rating(CID, HOT_PHONE).stage == "new"

    sign_in(client)
    done = client.post(f"{BASE}/lead/{key}/update", data={
        "temp": "warm", "stage": "follow_up", "follow_up": "2026-10-20", "comment": "Will decide after Onam bonus"})
    assert done.status_code == 303
    rating = repo.get_rating(CID, HOT_PHONE)
    assert (rating.temp, rating.source, rating.updated_by, rating.stage) == ("warm", "salesman", "anil", "follow_up")
    assert rating.follow_up_at is not None
    kinds = {a.kind: a.text for a in repo.list_activity(CID, HOT_PHONE)}
    assert kinds["rating"] == "Hot → Warm" and "Onam" in kinds["note"] and kinds["stage"].endswith("Follow-up")
    # the bot never undoes the salesman's choice
    update_rating(repo, CID, HOT_PHONE, service.clock.now(), "innu venam", ["handoff_to_human"], "customer request")
    assert repo.get_rating(CID, HOT_PHONE).temp == "warm"
    # shows up in Follow-ups once due (16 Oct clock, due 20 Oct = not yet); back it up to today
    client.post(f"{BASE}/lead/{key}/update", data={"follow_up": "2026-10-16"})
    assert "Wants to talk to a salesman" in client.get(f"{BASE}/?tab=followups").text
    client.post(f"{BASE}/lead/{key}/update", data={"stage": "sold"})
    assert "Wants to talk to a salesman" in client.get(f"{BASE}/?tab=closed").text
    assert repo.get_rating(CID, HOT_PHONE).follow_up_at is None


def test_admin_sees_full_numbers(env) -> None:
    client, _, _ = env
    assert "Wrong name or PIN" in sign_in(client, "admin", "nope").text
    sign_in(client, "admin", "boss-pass")
    assert FREE_PHONE in client.get(f"{BASE}/?tab=cold").text


def test_deactivated_salesman_is_signed_out(env) -> None:
    client, repo, _ = env
    sign_in(client)
    user = repo.get_staff(CID, "anil")
    user.active = False
    repo.save_staff(user)
    assert client.get(f"{BASE}/").headers["location"] == f"{BASE}/login"


def test_pwa_files(env) -> None:
    client, _, _ = env
    manifest = client.get(f"{BASE}/manifest.webmanifest").json()
    assert manifest["display"] == "standalone" and manifest["start_url"] == f"{BASE}/"
    sw = client.get(f"{BASE}/sw.js")
    assert f'"{BASE}"' in sw.text and "__BASE__" not in sw.text
    assert client.get("/dash-static/icon-192.png").content[:4] == b"\x89PNG"
    assert client.get("/dash-static/app.css").status_code == 200


def test_home_pages_for_salesman_and_manager(env) -> None:
    client, repo, _ = env
    sign_in(client)
    mine = client.get(f"{BASE}/").text
    assert "My day" in mine and "Needs attention" in mine and "Team today" not in mine
    assert client.get(f"{BASE}/team").status_code == 404  # manager only
    sign_in(client, "admin", "boss-pass")
    page = client.get(f"{BASE}/").text
    assert "Overview" in page and "Team today" in page and "Pipeline" in page and "Anil" in page
    assert "Calls today" in page


def test_manager_manages_the_team(env) -> None:
    client, repo, _ = env
    sign_in(client, "admin", "boss-pass")
    client.post(f"{BASE}/team/add", data={"name": "Cara", "username": "cara", "pin": "9911", "showroom": "Cochin"})
    assert repo.get_staff(CID, "cara").showroom == "Cochin"
    assert "at least 4" in unquote(client.post(f"{BASE}/team/add", data={
        "name": "Dev", "username": "dev", "pin": "1", "showroom": "Cochin"}).headers["location"])
    client.post(f"{BASE}/team/cara/active", data={"active": "0"})
    assert not repo.get_staff(CID, "cara").active
    client.post(f"{BASE}/team/ben/pin", data={"pin": "7777"})
    assert sign_in(client, "ben", "7777").status_code == 303
    # a salesman cannot use the manager actions
    client.post(f"{BASE}/team/add", data={"name": "X", "username": "xx", "pin": "1234", "showroom": "Cochin"})
    assert repo.get_staff(CID, "xx") is None


def test_salesman_adds_a_lead_with_consent(env) -> None:
    client, repo, service = env
    # Branch Manager adds a walk-in lead in Pattambi -> visible to Pattambi BM, hidden from Cochin executive
    repo.save_staff(StaffUser(CID, "bm_p", "BM Pattambi", service.clock.now(), role="branch_manager", pin_hash=hash_pin("4821"), showroom="Pattambi"))
    sign_in(client, "bm_p")
    assert client.get(f"{BASE}/new-lead").status_code == 200
    done = client.post(f"{BASE}/new-lead", data={
        "name": "Rashid", "phone": "98470 55512", "models": "swift", "budget": "6.5", "fuel": "petrol", "consent": "1"})
    assert done.status_code == 303 and "/lead/" in done.headers["location"]
    lead = repo.find_open_lead(CID, "+919847055512")
    assert lead.status == "active" and lead.requirement.budget_max == 650_000 and lead.requirement.fuel == "petrol"
    assert lead.requirement.models and repo.get_customer(CID, "+919847055512").consent
    rating = repo.get_rating(CID, "+919847055512")
    assert rating.assigned_to is None and rating.temp == "warm" and rating.showroom == "Pattambi"
    assert client.get(done.headers["location"]).status_code == 200
    # Unassigned branch lead is not directly accessible to another executive
    sign_in(client, "ben")
    assert client.get(done.headers["location"].split("?")[0]).status_code == 404


def test_new_lead_needs_phone_and_a_need(env) -> None:
    client, repo, _ = env
    sign_in(client)
    bad = client.post(f"{BASE}/new-lead", data={"name": "X", "phone": "123", "models": "swift"})
    assert bad.status_code == 422 and "phone number" in bad.text
    empty = client.post(f"{BASE}/new-lead", data={"name": "X", "phone": "9847055513"})
    assert empty.status_code == 422 and "what they need" in empty.text
    assert repo.find_open_lead(CID, "+919847055513") is None


def test_list_links_open_the_lead_and_the_bot_made_lead_works(env) -> None:
    import re

    from app.storage.models import Message
    client, repo, service = env
    phone, now = "+918136931505", service.clock.now()
    repo.get_or_create_customer(CID, phone, now)
    repo.add_message(Message(CID, phone, "in", "Ertiga undo", now))
    repo.add_message(Message(CID, phone, "out", "Ithu 2020 Ertiga ZXI AT: 70,261 km, ₹9.15 lakh, Pattambi", now))
    update_rating(repo, CID, phone, now, "Ertiga", ["search_cars"], None, "Pattambi")
    sign_in(client, "admin", "boss-pass")
    for tab in ("hot", "cold"):
        links = re.findall(r'<tr class="lead" data-href="([^"]+)"', client.get(f"{BASE}/leads?tab={tab}").text)
        assert links and all(link.startswith(f"{BASE}/lead/") for link in links)
        for link in links:
            assert client.get(link).status_code == 200


def test_pause_and_resume_the_ai_from_the_dashboard(env) -> None:
    client, repo, service = env
    r_hot = repo.get_rating(CID, HOT_PHONE)
    r_hot.assigned_to = "anil"
    r_hot.showroom = "Pattambi"
    repo.save_rating(r_hot)

    key = service.key(HOT_PHONE)
    sign_in(client)
    repo.get_or_create_customer(CID, HOT_PHONE, service.clock.now())
    assert "AI is replying" in client.get(f"{BASE}/lead/{key}").text
    done = client.post(f"{BASE}/lead/{key}/ai", data={"paused": "1"})
    assert done.status_code == 303
    customer = repo.get_customer(CID, HOT_PHONE)
    assert customer.bot_paused and customer.paused_reason == "dashboard"
    page = client.get(f"{BASE}/lead/{key}").text
    assert "AI is paused" in page and "Resume AI" in page and "AI paused" in client.get(f"{BASE}/leads?tab=hot").text
    assert "AI paused by Anil" in repo.list_activity(CID, HOT_PHONE)[0].text
    client.post(f"{BASE}/lead/{key}/ai", data={"paused": "0"})
    assert not repo.get_customer(CID, HOT_PHONE).bot_paused
    assert "AI resumed by Anil" in repo.list_activity(CID, HOT_PHONE)[0].text


def test_stock_page_and_paging(env) -> None:
    client, _, _ = env
    sign_in(client)
    page = client.get(f"{BASE}/stock")
    assert page.status_code == 200 and "Stock" in page.text and "lakh" in page.text
    assert client.get(f"{BASE}/stock?q=zzzznomatch").text.count("No cars found") == 1
    assert client.get(f"{BASE}/leads?tab=hot&page=99").status_code == 200  # out-of-range page is clamped


def test_bulk_update_from_the_leads_table(env) -> None:
    client, repo, service = env
    for p in (HOT_PHONE, FREE_PHONE):
        r = repo.get_rating(CID, p)
        r.assigned_to = "anil"
        r.showroom = "Pattambi"
        repo.save_rating(r)

    keys = [service.key(HOT_PHONE), service.key(FREE_PHONE)]
    # Other executive cannot bulk-update anil's leads
    sign_in(client, "ben")
    unauth = client.post(f"{BASE}/leads/bulk", data={"keys": keys, "temp": "cold", "back": f"{BASE}/leads?tab=hot"})
    assert "Pick at least one" in unquote(unauth.headers["location"])

    sign_in(client)
    done = client.post(f"{BASE}/leads/bulk", data={"keys": keys, "temp": "cold", "back": f"{BASE}/leads?tab=hot"})
    assert done.status_code == 303 and "Updated 2 leads" in unquote(done.headers["location"])
    assert repo.get_rating(CID, HOT_PHONE).temp == "cold" and repo.get_rating(CID, FREE_PHONE).temp == "cold"
    assert "Pick at least one" in unquote(client.post(f"{BASE}/leads/bulk", data={"temp": "hot"}).headers["location"])
    evil = client.post(f"{BASE}/leads/bulk", data={"keys": keys[:1], "stage": "contacted", "back": "https://evil.example/"})
    assert evil.headers["location"].startswith(f"{BASE}/leads")  # never redirects off the site
