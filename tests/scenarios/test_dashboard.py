"""The staff website end to end through its API: login, who sees what, calling, saving the outcome (PLAN Step 12b).

Website B (web/) is a static app; everything it shows comes from /api/v1/<client>/..., so the rules are tested there.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.client_config import load_client_config
from app.dashboard.auth import hash_pin, verify_pin
from app.dashboard.service import DashboardService
from app.leads.rating import update_rating
from app.main import create_app
from app.runtime import Runtime
from app.settings import SecretNotFound, get_settings
from app.storage.models import StaffUser
from app.storage.sqlite_repo import SQLiteRepository

CID = "truechoice"
API = f"/api/v1/{CID}"
HOT_PHONE = "+919847012345"
FREE_PHONE = "+919847000001"
WEB_PUBLIC = Path(__file__).resolve().parents[2] / "web" / "public"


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
    client = TestClient(create_app(Runtime({CID: config}, repo, Secrets(), clock)), follow_redirects=False)
    service = DashboardService(config, repo, clock, get_settings().session_secret)
    yield client, repo, service
    repo.close()


def sign_in(client: TestClient, username: str = "anil", pin: str = "4821"):
    """A new person on the same test browser. On success the Bearer header is set, as website B does."""
    client.cookies.clear()
    client.headers.pop("Authorization", None)
    res = client.post(f"{API}/auth/login", json={"username": username, "pin": pin})
    if res.status_code == 200:
        client.headers["Authorization"] = f"Bearer {res.json()['token']}"
    return res


def _assign_hot_to_anil(repo) -> None:
    r_hot = repo.get_rating(CID, HOT_PHONE)
    r_hot.assigned_to = "anil"
    r_hot.showroom = "Pattambi"
    repo.save_rating(r_hot)


def test_pin_hash_roundtrip() -> None:
    stored = hash_pin("4821")
    other = hash_pin("4821")
    assert stored.startswith("scrypt$") and stored != other
    assert verify_pin("4821", stored) and verify_pin("4821", other) and not verify_pin("0000", stored)


def test_leads_are_not_assigned(env) -> None:
    _, repo, _ = env
    assert repo.get_rating(CID, HOT_PHONE).assigned_to is None  # nobody owns a new lead
    assert repo.get_rating(CID, HOT_PHONE).showroom == "Pattambi"


def test_login_required_and_wrong_pin(env) -> None:
    client, _, _ = env
    assert client.get(f"{API}/leads?tab=hot").status_code == 401
    bad = sign_in(client, pin="0000")
    assert bad.status_code == 401 and "Wrong username or PIN" in bad.text
    assert sign_in(client).status_code == 200
    assert client.get(f"{API}/leads?tab=hot").status_code == 200


def test_lockout_after_five_wrong_pins(env) -> None:
    client, _, _ = env
    for _ in range(5):
        sign_in(client, "ben", "bad")
    locked = sign_in(client, "ben", "4821")  # even the right PIN is refused while locked
    assert locked.status_code == 429 and "Too many" in locked.text


def test_executives_see_only_their_leads(env) -> None:
    client, repo, service = env
    _assign_hot_to_anil(repo)

    sign_in(client)  # anil (sales executive)
    hot = client.get(f"{API}/leads?tab=hot").text
    assert "Wants to talk to a salesman" in hot and HOT_PHONE in hot  # full phone on an assigned lead
    assert FREE_PHONE[-4:] not in client.get(f"{API}/leads?tab=cold").text  # unassigned lead hidden
    assert client.get(f"{API}/lead/{service.key(FREE_PHONE)}").status_code == 404

    sign_in(client, "ben")  # a different executive cannot see or open anil's lead
    assert "Wants to talk to a salesman" not in client.get(f"{API}/leads?tab=hot").text
    assert client.get(f"{API}/lead/{service.key(HOT_PHONE)}").status_code == 404


def test_only_the_assigned_executive_calls_and_the_call_is_logged(env) -> None:
    client, repo, service = env
    _assign_hot_to_anil(repo)
    key = service.key(HOT_PHONE)

    sign_in(client, "ben")
    assert client.get(f"{API}/lead/{key}").status_code == 404
    assert client.post(f"{API}/lead/{key}/call").status_code in (400, 403, 404)
    assert repo.get_rating(CID, HOT_PHONE).stage == "new" and repo.get_rating(CID, HOT_PHONE).last_call_at is None

    sign_in(client, "anil")
    detail = client.get(f"{API}/lead/{key}").json()
    assert detail["can_call"] is True
    called = client.post(f"{API}/lead/{key}/call").json()
    assert called["tel"] == f"tel:{HOT_PHONE}"
    assert repo.get_rating(CID, HOT_PHONE).stage == "contacted" and repo.get_rating(CID, HOT_PHONE).last_call_at
    last = repo.list_activity(CID, HOT_PHONE)[0]
    assert (last.kind, last.by) == ("call", "anil")
    sign_in(client, "admin", "boss-pass")
    assert "Anil" in client.get(f"{API}/lead/{key}").text


def test_salesman_changes_rating_stage_followup_and_comment(env) -> None:
    client, repo, service = env
    _assign_hot_to_anil(repo)
    key = service.key(HOT_PHONE)

    sign_in(client, "ben")  # another executive cannot modify anil's lead
    assert client.post(f"{API}/lead/{key}/update", json={"stage": "lost", "comment": "hijack"}).status_code in (400, 403, 404)
    assert repo.get_rating(CID, HOT_PHONE).stage == "new"

    sign_in(client)
    done = client.post(f"{API}/lead/{key}/update", json={
        "temp": "warm", "stage": "follow_up", "follow_up": "2026-10-20", "comment": "Will decide after Onam bonus"})
    assert done.status_code == 200, done.text
    rating = repo.get_rating(CID, HOT_PHONE)
    assert (rating.temp, rating.source, rating.updated_by, rating.stage) == ("warm", "salesman", "anil", "follow_up")
    assert rating.follow_up_at is not None
    kinds = {a.kind: a.text for a in repo.list_activity(CID, HOT_PHONE)}
    assert kinds["rating"] == "Hot → Warm" and "Onam" in kinds["note"] and kinds["stage"].endswith("Follow-up")
    # the bot never undoes the salesman's choice
    update_rating(repo, CID, HOT_PHONE, service.clock.now(), "innu venam", ["handoff_to_human"], "customer request")
    assert repo.get_rating(CID, HOT_PHONE).temp == "warm"
    # shows up in Follow-ups once due (16 Oct clock, due 20 Oct = not yet); back it up to today
    client.post(f"{API}/lead/{key}/update", json={"follow_up": "2026-10-16"})
    assert "Wants to talk to a salesman" in client.get(f"{API}/leads?tab=followups").text
    client.post(f"{API}/lead/{key}/update", json={"stage": "sold"})
    assert "Wants to talk to a salesman" in client.get(f"{API}/leads?tab=closed").text
    assert repo.get_rating(CID, HOT_PHONE).follow_up_at is None


def test_admin_sees_full_numbers(env) -> None:
    client, _, _ = env
    assert sign_in(client, "admin", "nope").status_code == 401
    sign_in(client, "admin", "boss-pass")
    assert FREE_PHONE in client.get(f"{API}/leads?tab=cold").text


def test_deactivated_salesman_is_signed_out(env) -> None:
    client, repo, _ = env
    sign_in(client)
    user = repo.get_staff(CID, "anil")
    user.active = False
    repo.save_staff(user)
    assert client.get(f"{API}/auth/me").status_code == 401


def test_pwa_files() -> None:
    """Website B is an installable app: manifest, service worker and icons ship in web/public."""
    manifest = json.loads((WEB_PUBLIC / "manifest.json").read_text())
    assert manifest["display"] == "standalone" and manifest["start_url"] == "/"
    assert {i["src"] for i in manifest["icons"]} >= {"/icon-192.png", "/icon-512.png"}
    assert (WEB_PUBLIC / "icon-192.png").read_bytes()[:4] == b"\x89PNG"
    sw = (WEB_PUBLIC / "sw.js").read_text()
    assert "/api/" in sw  # the worker must never cache API answers


def test_home_overview_for_salesman_and_manager(env) -> None:
    client, _, _ = env
    sign_in(client)
    assert client.get(f"{API}/overview").status_code == 200
    assert client.get(f"{API}/team").status_code == 403  # manager only
    sign_in(client, "admin", "boss-pass")
    assert client.get(f"{API}/overview").status_code == 200
    team = client.get(f"{API}/team").json()
    assert "Anil" in {r["user"]["name"] for r in team["rows"]}


def test_manager_manages_the_team(env) -> None:
    client, repo, _ = env
    sign_in(client, "admin", "boss-pass")
    assert client.post(f"{API}/team/add", json={"name": "Cara", "username": "cara", "pin": "9911", "showroom": "Cochin"}).status_code == 200
    assert repo.get_staff(CID, "cara").showroom == "Cochin"
    short = client.post(f"{API}/team/add", json={"name": "Dev", "username": "dev", "pin": "1", "showroom": "Cochin"})
    assert short.status_code == 400 and "at least 4" in short.text
    client.post(f"{API}/team/cara/active", json={"active": False})
    assert not repo.get_staff(CID, "cara").active
    client.post(f"{API}/team/ben/pin", json={"pin": "7777"})
    assert sign_in(client, "ben", "7777").status_code == 200
    # a salesman cannot use the manager actions
    assert client.post(f"{API}/team/add", json={"name": "X", "username": "xx", "pin": "1234", "showroom": "Cochin"}).status_code == 403
    assert repo.get_staff(CID, "xx") is None


def test_branch_manager_adds_a_lead_with_consent(env) -> None:
    client, repo, service = env
    # Branch Manager adds a walk-in lead in Pattambi -> visible to them, hidden from a Cochin executive
    repo.save_staff(StaffUser(CID, "bm_p", "BM Pattambi", service.clock.now(), role="branch_manager", pin_hash=hash_pin("4821"), showroom="Pattambi"))
    sign_in(client, "bm_p")
    done = client.post(f"{API}/leads", json={
        "name": "Rashid", "phone": "98470 55512", "models": "swift", "budget_lakhs": "6.5", "fuel": "petrol", "consent": True})
    assert done.status_code == 200, done.text
    key = done.json()["lead_key"]
    lead = repo.find_open_lead(CID, "+919847055512")
    assert lead.status == "active" and lead.requirement.budget_max == 650_000 and lead.requirement.fuel == "petrol"
    assert lead.requirement.models and repo.get_customer(CID, "+919847055512").consent
    rating = repo.get_rating(CID, "+919847055512")
    assert rating.assigned_to is None and rating.temp == "warm" and rating.showroom == "Pattambi"
    assert client.get(f"{API}/lead/{key}").status_code == 200
    # An unassigned branch lead is not open to another executive
    sign_in(client, "ben")
    assert client.get(f"{API}/lead/{key}").status_code == 404


def test_only_the_admin_picks_the_branch_of_a_new_lead(env) -> None:
    client, repo, _ = env
    sign_in(client, "ben")  # Cochin executive tries to file a lead under Pattambi
    assert client.post(f"{API}/leads", json={"phone": "9847055520", "models": "swift", "showroom": "Pattambi"}).status_code == 200
    assert repo.get_rating(CID, "+919847055520").showroom == "Cochin"
    sign_in(client, "admin", "boss-pass")
    assert client.post(f"{API}/leads", json={"phone": "9847055521", "models": "swift", "showroom": "Pattambi"}).status_code == 200
    assert repo.get_rating(CID, "+919847055521").showroom == "Pattambi"


def test_new_lead_needs_phone_and_a_need(env) -> None:
    client, repo, _ = env
    sign_in(client)
    bad = client.post(f"{API}/leads", json={"name": "X", "phone": "123", "models": "swift"})
    assert bad.status_code == 400 and "phone number" in bad.text
    empty = client.post(f"{API}/leads", json={"name": "X", "phone": "9847055513"})
    assert empty.status_code == 400 and "what they need" in empty.text
    assert repo.find_open_lead(CID, "+919847055513") is None


def test_every_listed_lead_opens_including_bot_made_ones(env) -> None:
    from app.storage.models import Message

    client, repo, service = env
    phone, now = "+918136931505", service.clock.now()
    repo.get_or_create_customer(CID, phone, now)
    repo.add_message(Message(CID, phone, "in", "Ertiga undo", now))
    repo.add_message(Message(CID, phone, "out", "Ithu 2020 Ertiga ZXI AT: 70,261 km, ₹9.15 lakh, Pattambi", now))
    update_rating(repo, CID, phone, now, "Ertiga", ["search_cars"], None, "Pattambi")
    sign_in(client, "admin", "boss-pass")
    for tab in ("hot", "cold"):
        keys = [c["key"] for c in client.get(f"{API}/leads?tab={tab}").json()["cards"]]
        assert keys
        for key in keys:
            assert client.get(f"{API}/lead/{key}").status_code == 200


def test_pause_and_resume_the_ai_from_the_lead_page(env) -> None:
    client, repo, service = env
    _assign_hot_to_anil(repo)
    key = service.key(HOT_PHONE)
    sign_in(client)
    repo.get_or_create_customer(CID, HOT_PHONE, service.clock.now())
    assert client.get(f"{API}/lead/{key}").json()["card"]["paused"] is False
    assert client.post(f"{API}/lead/{key}/ai", json={"paused": True}).status_code == 200
    customer = repo.get_customer(CID, HOT_PHONE)
    assert customer.bot_paused and customer.paused_reason == "dashboard"
    assert client.get(f"{API}/lead/{key}").json()["card"]["paused"] is True
    hot = client.get(f"{API}/leads?tab=hot").json()["cards"]
    assert next(c for c in hot if c["key"] == key)["paused"] is True
    assert "AI paused by Anil" in repo.list_activity(CID, HOT_PHONE)[0].text
    client.post(f"{API}/lead/{key}/ai", json={"paused": False})
    assert not repo.get_customer(CID, HOT_PHONE).bot_paused
    assert "AI resumed by Anil" in repo.list_activity(CID, HOT_PHONE)[0].text


def test_stock_and_paging(env) -> None:
    client, _, _ = env
    sign_in(client)
    page = client.get(f"{API}/stock")
    assert page.status_code == 200
    assert client.get(f"{API}/stock?q=zzzznomatch").json()["total"] == 0
    leads = client.get(f"{API}/leads?tab=hot&page=99")  # out-of-range page is clamped
    assert leads.status_code == 200 and leads.json()["page"] == leads.json()["pages"]


def test_bulk_update_from_the_leads_table(env) -> None:
    client, repo, service = env
    for p in (HOT_PHONE, FREE_PHONE):
        r = repo.get_rating(CID, p)
        r.assigned_to = "anil"
        r.showroom = "Pattambi"
        repo.save_rating(r)
    keys = [service.key(HOT_PHONE), service.key(FREE_PHONE)]

    sign_in(client, "ben")  # another executive cannot bulk-update anil's leads
    unauth = client.post(f"{API}/leads/bulk", json={"keys": keys, "temp": "cold"}).json()
    assert unauth["updated"] == 0 and unauth["failed"] == 2
    assert repo.get_rating(CID, HOT_PHONE).temp == "hot"

    sign_in(client)
    done = client.post(f"{API}/leads/bulk", json={"keys": keys, "temp": "cold"}).json()
    assert done["updated"] == 2
    assert repo.get_rating(CID, HOT_PHONE).temp == "cold" and repo.get_rating(CID, FREE_PHONE).temp == "cold"
    assert client.post(f"{API}/leads/bulk", json={"keys": keys}).status_code == 400  # nothing picked to apply
