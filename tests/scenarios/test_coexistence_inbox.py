"""End-to-end tests for the WhatsApp Coexistence Unified Inbox (flows A–F, permissions, 24h window, SSE, dedupe)."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from pathlib import Path

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from app.core.client_config import load_client_config
from app.core.clock import FixedClock
from app.dashboard import routes
from app.dashboard.auth import hash_pin
from app.main import create_app
from app.providers.llm import MockLLM
from app.providers.stt import MockSTT, Transcript
from app.runtime import Runtime
from app.settings import SecretNotFound
from datetime import timedelta

from app.storage.migrations_v2 import run_v2_migrations
from app.storage.migrations_v3 import run_v3_migrations
from app.storage.models import StaffUser
from app.storage.sqlite_repo import SQLiteRepository

CID = "truechoice"
BASE = f"/d/{CID}"
PHONE_ID = "1414805245056988"
WABA_ID = "998877665544"
BIZ_DISPLAY = "919400000001"
APP_SECRET = "coex-app-secret"
CUSTOMER = "+919847012345"
CUSTOMER_WA = "919847012345"
CUSTOMER_2 = "+919847099999"
CUSTOMER_2_WA = "919847099999"
STAFF_PHONE = "+919447000000"

GRAPH_MSG = f"https://graph.facebook.com/v25.0/{PHONE_ID}/messages"
GRAPH_MEDIA = f"https://graph.facebook.com/v25.0/{PHONE_ID}/media"
GRAPH_TEMPLATES = f"https://graph.facebook.com/v25.0/{WABA_ID}/message_templates"

APPROVED_TEMPLATES = {
    "data": [
        {
            "name": "tc_car_alert_2",
            "language": "en",
            "status": "APPROVED",
            "category": "UTILITY",
            "components": [
                {
                    "type": "BODY",
                    "text": "Hello from True Choice. Matching cars:\n1. {{1}}\n2. {{2}}\nReply for details.",
                }
            ],
        },
        {
            "name": "tc_unapproved_draft",
            "language": "en",
            "status": "PENDING",
            "category": "UTILITY",
            "components": [{"type": "BODY", "text": "Pending {{1}}"}],
        },
    ]
}


class InboxSecrets:
    def get(self, name: str) -> str:
        mapping = {
            "truechoice/dashboard_password": "boss-pass",
            "truechoice/whatsapp_token": "wa-live-token",
            "truechoice/whatsapp_app_secret": APP_SECRET,
            "truechoice/whatsapp_verify_token": "verify-token",
        }
        if name not in mapping:
            raise SecretNotFound(name)
        return mapping[name]


def _sign(body: bytes) -> dict[str, str]:
    sig = hmac.new(APP_SECRET.encode(), body, hashlib.sha256).hexdigest()
    return {"X-Hub-Signature-256": f"sha256={sig}", "Content-Type": "application/json"}


def _webhook_post(client: TestClient, payload: dict):
    raw = json.dumps(payload).encode()
    return client.post(f"/webhook/{CID}", content=raw, headers=_sign(raw))


def _msg_envelope(messages: list[dict] | None = None, statuses: list[dict] | None = None) -> dict:
    val: dict = {
        "messaging_product": "whatsapp",
        "metadata": {"display_phone_number": BIZ_DISPLAY, "phone_number_id": PHONE_ID},
    }
    if messages is not None:
        val["contacts"] = [{"wa_id": CUSTOMER_WA, "profile": {"name": "Nikhil Menon"}}]
        val["messages"] = messages
    if statuses is not None:
        val["statuses"] = statuses
    return {"object": "whatsapp_business_account", "entry": [{"id": WABA_ID, "changes": [{"field": "messages", "value": val}]}]}


def _echo_envelope(echoes: list[dict]) -> dict:
    return {
        "object": "whatsapp_business_account",
        "entry": [{
            "id": WABA_ID,
            "changes": [{
                "field": "smb_message_echoes",
                "value": {
                    "messaging_product": "whatsapp",
                    "metadata": {"display_phone_number": BIZ_DISPLAY, "phone_number_id": PHONE_ID},
                    "message_echoes": echoes,
                },
            }],
        }],
    }


@pytest.fixture
def inbox_env(monkeypatch: pytest.MonkeyPatch, clients_dir: Path, tmp_path: Path, clock: FixedClock):
    monkeypatch.setenv("TRUECHOICE_WHATSAPP_PHONE_NUMBER_ID", PHONE_ID)
    monkeypatch.setenv("TRUECHOICE_WHATSAPP_WABA_ID", WABA_ID)
    monkeypatch.setenv("TRUECHOICE_STAFF_NUMBERS", STAFF_PHONE)
    monkeypatch.setattr("app.settings.Settings.sqlite_path", tmp_path / "app.sqlite3", raising=False)

    config = load_client_config(CID, clients_dir)
    db_path = tmp_path / "inbox.db"
    repo = SQLiteRepository(db_path)
    repo.save_staff(StaffUser(CID, "anil", "Anil Kumar", clock.now(), role="marketing_manager", pin_hash=hash_pin("4821"), showroom="Pattambi", capabilities=("whatsapp_reply", "view_leads")))
    repo.save_staff(StaffUser(CID, "ben", "Ben Varghese", clock.now(), role="sales_executive", pin_hash=hash_pin("4821"), showroom="Cochin"))
    repo.save_staff(StaffUser(CID, "bm_cochin", "Rajan BM", clock.now(), role="branch_manager", pin_hash=hash_pin("4821"), showroom="Cochin"))
    repo.close()
    run_v2_migrations(
        db_path,
        configured_numbers={CID: [{"number_id": PHONE_ID, "phone_number_id": PHONE_ID, "display_phone": "+919645846463", "showroom": "Pattambi"}]},
        configured_branches={CID: [{"name": "Pattambi", "is_main": False}, {"name": "Cochin", "is_main": True}]},
    )
    run_v3_migrations(db_path)
    repo = SQLiteRepository(db_path)
    anil_u = repo.get_staff(CID, "anil")
    repo.assign_whatsapp_number(
        CID, PHONE_ID, employee_id=anil_u.employee_id, username="anil",
        authorized_by_employee_id="emp_admin", at=clock.now() - timedelta(days=1),
    )

    llm = MockLLM()
    stt = MockSTT()
    routes._throttle._failures.clear()
    runtime = Runtime({CID: config}, repo, InboxSecrets(), clock, llm=llm, stt=stt)

    counter = iter(range(1, 9999))
    with respx.mock(assert_all_called=False) as graph:
        sent_route = graph.post(GRAPH_MSG).mock(
            side_effect=lambda req: httpx.Response(200, json={"messages": [{"id": f"wamid.out.{next(counter)}"}]})
        )
        upload_route = graph.post(GRAPH_MEDIA).mock(
            side_effect=lambda req: httpx.Response(200, json={"id": f"media.up.{next(counter)}"})
        )
        graph.get(GRAPH_TEMPLATES).mock(return_value=httpx.Response(200, json=APPROVED_TEMPLATES))
        graph.get("https://graph.facebook.com/v25.0/media-img-in").mock(
            return_value=httpx.Response(200, json={
                "url": "https://cdn.fbsbx.example/img1.jpg",
                "mime_type": "image/jpeg",
                "file_size": 12,
            })
        )
        graph.get("https://cdn.fbsbx.example/img1.jpg").mock(
            return_value=httpx.Response(200, content=b"\xff\xd8\xff\xe0fakejpeg", headers={"content-type": "image/jpeg"})
        )
        client = TestClient(create_app(runtime), follow_redirects=False)
        yield client, repo, llm, stt, sent_route, upload_route, clock
    repo.close()


def _login_and_csrf(client: TestClient, username: str = "admin", pin: str = "boss-pass") -> str:
    client.cookies.clear()
    res = client.post(f"{BASE}/login", data={"username": username, "pin": pin})
    assert res.status_code == 303
    page = client.get(f"{BASE}/inbox")
    assert page.status_code == 200
    m = re.search(r'<meta name="csrf-token" content="([^"]+)">', page.text)
    assert m, "CSRF meta tag missing on inbox page"
    return m.group(1)


def test_inbox_auth_and_csrf_protection(inbox_env) -> None:
    client, *_ = inbox_env
    assert client.get(f"{BASE}/inbox").status_code == 303
    assert client.get(f"{BASE}/api/conversations").status_code == 401
    assert client.post(f"{BASE}/api/conversations/abc/messages", json={"text": "hi"}).status_code == 401

    csrf = _login_and_csrf(client, "anil", "4821")
    assert client.get(f"{BASE}/api/conversations").status_code == 200
    # Missing or forged CSRF token is rejected with 403
    assert client.post(f"{BASE}/api/conversations/abc/messages", json={"text": "hi"}).status_code == 403
    assert client.post(
        f"{BASE}/api/conversations/abc/messages",
        json={"text": "hi"},
        headers={"X-CSRF-Token": "forged-token"},
    ).status_code == 403
    assert csrf

    # Sales Executive and Branch Manager are denied private Marketing Manager WhatsApp inboxes (403)
    for denied_user in ("ben", "bm_cochin"):
        assert client.post(f"{BASE}/login", data={"username": denied_user, "pin": "4821"}).status_code == 303
        assert client.get(f"{BASE}/inbox").status_code == 403
        assert client.get(f"{BASE}/api/conversations").status_code == 403


def test_flows_customer_ai_admin_salesman_and_mobile_coexistence(inbox_env) -> None:
    """Tests Flows A/B (Customer -> Dashboard), E (AI -> Customer), C (Admin & Salesman -> Customer),
    and D (WhatsApp Business App -> Dashboard via smb_message_echoes without triggering AI)."""
    client, repo, llm, _, sent_route, _, clock = inbox_env
    ts_base = int(clock.now().timestamp())

    # 1 & 2. Customer sends a message -> AI replies -> both appear in dashboard with distinct origins
    llm.script.append(MockLLM.text("Undu sir! 2021 Maruti Swift ZXi ₹6.95 lakh-il undu."))
    r = _webhook_post(client, _msg_envelope([{
        "from": CUSTOMER_WA, "id": "wamid.in.1", "timestamp": str(ts_base),
        "type": "text", "text": {"body": "Swift petrol undo?"},
    }]))
    assert r.status_code == 200 and r.json() == {"received": 1}

    admin_csrf = _login_and_csrf(client, "admin", "boss-pass")
    convs = client.get(f"{BASE}/api/conversations").json()
    assert convs["total"] == 1 and convs["counts"]["unread"] == 1
    conv = convs["conversations"][0]
    key = conv["key"]
    assert conv["phone"] == CUSTOMER and conv["unread_count"] == 1 and conv["window_open"] is True

    # Mark read clears unread count
    assert client.post(f"{BASE}/api/conversations/{key}/read", headers={"X-CSRF-Token": admin_csrf}).json()["unread_count"] == 0
    assert client.get(f"{BASE}/api/conversations?filter=read").json()["total"] == 1
    assert client.get(f"{BASE}/api/conversations?filter=unread").json()["total"] == 0

    # 3 & 4. Admin replies from dashboard -> sent via WhatsApp Cloud API -> recorded as dashboard_admin
    res_admin = client.post(
        f"{BASE}/api/conversations/{key}/messages",
        json={"text": "Showroom Makkaraparamba-il vandi kaanam sir.", "client_msg_id": "c1"},
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert res_admin.status_code == 200
    msg_admin = res_admin.json()["message"]
    assert msg_admin["origin"] == "dashboard_admin"
    assert msg_admin["origin_label"] == "Dashboard Admin"
    assert msg_admin["status"] == "sent"
    # Duplicate client_msg_id submission is blocked
    dup = client.post(
        f"{BASE}/api/conversations/{key}/messages",
        json={"text": "Showroom Makkaraparamba-il vandi kaanam sir.", "client_msg_id": "c1"},
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert dup.status_code == 400

    # 5 & 6. Salesman replies from dashboard -> recorded as dashboard_salesman with salesman's name
    sales_csrf = _login_and_csrf(client, "anil", "4821")
    res_sales = client.post(
        f"{BASE}/api/conversations/{key}/messages",
        json={"text": "Njan Anil aanu, test drive ready aakkam.", "client_msg_id": "c2"},
        headers={"X-CSRF-Token": sales_csrf},
    )
    assert res_sales.status_code == 200
    msg_sales = res_sales.json()["message"]
    assert msg_sales["origin"] == "dashboard_salesman"
    assert "Anil Kumar" in msg_sales["origin_label"]

    # 7, 8, 9, 10. Staff replies from WhatsApp Business mobile app -> smb_message_echoes -> appears in dashboard, ZERO AI reply!
    llm_calls_before = len(llm.calls)
    sent_calls_before = sent_route.call_count
    echo_resp = _webhook_post(client, _echo_envelope([{
        "from": BIZ_DISPLAY,
        "to": CUSTOMER_WA,
        "id": "wamid.echo.mobile.1",
        "timestamp": str(ts_base + 30),
        "type": "text",
        "text": {"body": "Location Google Maps link ayakkunnu."},
    }]))
    assert echo_resp.status_code == 200
    assert len(llm.calls) == llm_calls_before  # AI did NOT trigger on staff mobile echo
    assert sent_route.call_count == sent_calls_before  # Cloud API did NOT re-send mobile echo

    # Duplicate delivery of the same echo is ignored
    _webhook_post(client, _echo_envelope([{
        "from": BIZ_DISPLAY,
        "to": CUSTOMER_WA,
        "id": "wamid.echo.mobile.1",
        "timestamp": str(ts_base + 30),
        "type": "text",
        "text": {"body": "Location Google Maps link ayakkunnu."},
    }]))

    thread = client.get(f"{BASE}/api/conversations/{key}/messages").json()["messages"]
    origins = [(m["origin"], m["text"]) for m in thread]
    assert origins == [
        ("customer", "Swift petrol undo?"),
        ("ai_agent", "Undu sir! 2021 Maruti Swift ZXi ₹6.95 lakh-il undu."),
        ("dashboard_admin", "Showroom Makkaraparamba-il vandi kaanam sir."),
        ("dashboard_salesman", "Njan Anil aanu, test drive ready aakkam."),
        ("whatsapp_business_app", "Location Google Maps link ayakkunnu."),
    ]
    # Also test Coexistence mobile edit & revoke echoes
    _webhook_post(client, _echo_envelope([{
        "from": BIZ_DISPLAY, "to": CUSTOMER_WA, "id": "wamid.echo.edit.1",
        "timestamp": str(ts_base + 40), "type": "edit",
        "edit": {"original_message_id": "wamid.echo.mobile.1", "message": {"type": "text", "text": {"body": "Updated showroom map link"}}},
    }]))
    edited_thread = client.get(f"{BASE}/api/conversations/{key}/messages").json()["messages"]
    assert edited_thread[-1]["text"] == "Updated showroom map link" and edited_thread[-1]["edited"] is True


def test_out_of_order_staff_echo_suppresses_duplicate_ai_reply(inbox_env) -> None:
    """When staff already replied via WhatsApp Business App at/after the customer's timestamp, AI must not double-reply."""
    client, _, llm, _, sent_route, _, clock = inbox_env
    ts = int(clock.now().timestamp())

    # Staff echo arrives first (webhook ordering race) with timestamp ts + 2
    _webhook_post(client, _echo_envelope([{
        "from": BIZ_DISPLAY, "to": CUSTOMER_WA, "id": "wamid.race.echo",
        "timestamp": str(ts + 2), "type": "text", "text": {"body": "I am checking stock for you right now."},
    }]))
    # Customer's message from ts arrives right after
    llm.script.append(MockLLM.text("Should never be sent!"))
    _webhook_post(client, _msg_envelope([{
        "from": CUSTOMER_WA, "id": "wamid.race.cust", "timestamp": str(ts),
        "type": "text", "text": {"body": "Innova Crysta undo?"},
    }]))
    assert llm.calls == []  # AI skipped replying because staff already answered
    assert sent_route.call_count == 0


def test_coexistence_history_and_contact_sync_do_not_trigger_ai_or_fake_chats(inbox_env) -> None:
    client, repo, llm, _, sent_route, _, clock = inbox_env
    ts = int(clock.now().timestamp()) - 86400 * 5  # 5 days ago

    history_payload = {
        "object": "whatsapp_business_account",
        "entry": [{
            "id": WABA_ID,
            "changes": [{
                "field": "history",
                "value": {
                    "messaging_product": "whatsapp",
                    "metadata": {"display_phone_number": BIZ_DISPLAY, "phone_number_id": PHONE_ID},
                    "history": [{
                        "metadata": {"phase": 0, "chunk_order": 1, "progress": 100},
                        "threads": [{
                            "id": CUSTOMER_2_WA,
                            "messages": [{
                                "from": CUSTOMER_2_WA, "id": "wamid.hist.1", "timestamp": str(ts),
                                "type": "text", "text": {"body": "Old enquiry about Brezza"},
                                "history_context": {"status": "READ"},
                            }],
                            "message_echoes": [{
                                "to": CUSTOMER_2_WA, "id": "wamid.hist.2", "timestamp": str(ts + 60),
                                "type": "text", "text": {"body": "We showed the 2020 Brezza"},
                                "history_context": {"status": "READ"},
                            }],
                        }],
                    }],
                },
            }],
        }],
    }
    assert _webhook_post(client, history_payload).status_code == 200
    assert llm.calls == [] and sent_route.call_count == 0

    # Contact sync updates name of existing customer, ignores random non-customer phonebook contacts
    contact_payload = {
        "object": "whatsapp_business_account",
        "entry": [{
            "id": WABA_ID,
            "changes": [{
                "field": "smb_app_state_sync",
                "value": {
                    "messaging_product": "whatsapp",
                    "metadata": {"display_phone_number": BIZ_DISPLAY, "phone_number_id": PHONE_ID},
                    "state_sync": [
                        {"type": "contact", "action": "add", "contact": {"phone_number": CUSTOMER_2_WA, "full_name": "Faisal Malappuram"}},
                        {"type": "contact", "action": "add", "contact": {"phone_number": "919800000888", "full_name": "Random Contact"}},
                    ],
                },
            }],
        }],
    }
    assert _webhook_post(client, contact_payload).status_code == 200

    _login_and_csrf(client)
    convs = client.get(f"{BASE}/api/conversations").json()
    assert convs["total"] == 1  # Random non-customer contact was NOT turned into a fake conversation
    c = convs["conversations"][0]
    assert c["name"] == "Faisal Malappuram" and c["unread_count"] == 0  # History sync did not inflate unread count
    msgs = client.get(f"{BASE}/api/conversations/{c['key']}/messages").json()["messages"]
    assert [(m["origin"], m["status"]) for m in msgs] == [("customer", None), ("whatsapp_business_app", "read")]


def test_message_statuses_out_of_order_and_retry_failed_send(inbox_env) -> None:
    client, _, llm, _, sent_route, _, clock = inbox_env
    ts = int(clock.now().timestamp())
    llm.script.append(MockLLM.text("Hello sir!"))
    _webhook_post(client, _msg_envelope([{
        "from": CUSTOMER_WA, "id": "wamid.s.in", "timestamp": str(ts), "type": "text", "text": {"body": "Hi"},
    }]))

    csrf = _login_and_csrf(client)
    key = client.get(f"{BASE}/api/conversations").json()["conversations"][0]["key"]

    sent_msg = client.post(
        f"{BASE}/api/conversations/{key}/messages",
        json={"text": "Checking status progression"},
        headers={"X-CSRF-Token": csrf},
    ).json()["message"]
    wa_id = sent_msg["wa_id"]
    assert sent_msg["status"] == "sent"

    # Out-of-order: 'read' arrives BEFORE 'delivered' -> must stay 'read', never downgrade to 'delivered'
    _webhook_post(client, _msg_envelope(statuses=[{"id": wa_id, "status": "read", "timestamp": str(ts + 10)}]))
    _webhook_post(client, _msg_envelope(statuses=[{"id": wa_id, "status": "delivered", "timestamp": str(ts + 5)}]))
    msgs = client.get(f"{BASE}/api/conversations/{key}/messages").json()["messages"]
    target = next(m for m in msgs if m["id"] == sent_msg["id"])
    assert target["status"] == "read"

    # Simulate temporary Graph API failure -> failed bubble stored -> Retry succeeds!
    sent_route.mock(return_value=httpx.Response(500, json={"error": {"message": "Temporary Meta outage", "code": 2}}))
    fail_res = client.post(
        f"{BASE}/api/conversations/{key}/messages",
        json={"text": "Will retry this message"},
        headers={"X-CSRF-Token": csrf},
    )
    assert fail_res.status_code == 400
    msgs_after_fail = client.get(f"{BASE}/api/conversations/{key}/messages").json()["messages"]
    failed_bubble = msgs_after_fail[-1]
    assert failed_bubble["status"] == "failed" and failed_bubble["can_retry"] is True
    assert "Temporary Meta outage" in failed_bubble["error"]

    # Restore Graph API and retry
    sent_route.mock(return_value=httpx.Response(200, json={"messages": [{"id": "wamid.retried.ok"}]}))
    retried = client.post(
        f"{BASE}/api/conversations/{key}/retry/{failed_bubble['id']}",
        headers={"X-CSRF-Token": csrf},
    )
    assert retried.status_code == 200
    assert retried.json()["message"]["status"] == "sent" and retried.json()["message"]["wa_id"] == "wamid.retried.ok"


def test_24h_window_closed_enforces_approved_templates_only(inbox_env) -> None:
    client, _, llm, _, sent_route, _, clock = inbox_env
    ts = int(clock.now().timestamp())
    llm.script.append(MockLLM.text("Welcome!"))
    _webhook_post(client, _msg_envelope([{
        "from": CUSTOMER_WA, "id": "wamid.w.1", "timestamp": str(ts), "type": "text", "text": {"body": "Creta undo?"},
    }]))

    # Advance clock past 24 hours
    clock.advance(hours=25)
    csrf = _login_and_csrf(client)
    key = client.get(f"{BASE}/api/conversations").json()["conversations"][0]["key"]

    # Free-form text and attachments MUST be rejected with 409 window_closed
    blocked_text = client.post(
        f"{BASE}/api/conversations/{key}/messages",
        json={"text": "Still looking for a Creta?"},
        headers={"X-CSRF-Token": csrf},
    )
    assert blocked_text.status_code == 409 and blocked_text.json()["code"] == "window_closed"

    blocked_file = client.post(
        f"{BASE}/api/conversations/{key}/attachments",
        files={"file": ("brochure.pdf", b"%PDF-1.4 test", "application/pdf")},
        headers={"X-CSRF-Token": csrf},
    )
    assert blocked_file.status_code == 409 and blocked_file.json()["code"] == "window_closed"

    # Templates endpoint lists ONLY APPROVED templates (filters out PENDING 'tc_unapproved_draft')
    tpl_list = client.get(f"{BASE}/api/templates").json()
    assert tpl_list["available"] is True
    assert [t["name"] for t in tpl_list["templates"]] == ["tc_car_alert_2"]

    # Attempting to send an unapproved template is rejected
    bad_tpl = client.post(
        f"{BASE}/api/conversations/{key}/templates",
        json={"template_name": "tc_unapproved_draft", "language": "en", "body_params": ["Car 1"]},
        headers={"X-CSRF-Token": csrf},
    )
    assert bad_tpl.status_code == 400 and "not approved" in bad_tpl.json()["error"]

    # Sending the approved template succeeds outside the 24h window
    ok_tpl = client.post(
        f"{BASE}/api/conversations/{key}/templates",
        json={
            "template_name": "tc_car_alert_2",
            "language": "en",
            "body_params": ["Hyundai Creta SX 2020, Rs 9.8 lakh", "Kia Seltos HTX 2021, Rs 10.5 lakh"],
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert ok_tpl.status_code == 200
    msg = ok_tpl.json()["message"]
    assert msg["origin"] == "template" and "Hyundai Creta SX 2020" in msg["text"]


def test_media_attachments_proxy_and_pagination(inbox_env) -> None:
    client, repo, _, _, _, upload_route, clock = inbox_env
    ts = int(clock.now().timestamp())
    # Customer sends an image with caption (paused so no unsupported auto-reply needed)
    repo.set_bot_paused(CID, CUSTOMER, True, at=clock.now(), reason="wants discount")
    _webhook_post(client, _msg_envelope([{
        "from": CUSTOMER_WA, "id": "wamid.img.in", "timestamp": str(ts),
        "type": "image", "image": {"id": "media-img-in", "mime_type": "image/jpeg", "caption": "My exchange car"},
    }]))

    csrf = _login_and_csrf(client)
    key = client.get(f"{BASE}/api/conversations").json()["conversations"][0]["key"]

    # Authenticated media proxy downloads customer's image; unknown media id returns 404
    img_res = client.get(f"{BASE}/api/media/media-img-in")
    assert img_res.status_code == 200 and img_res.content.startswith(b"\xff\xd8\xff")
    assert client.get(f"{BASE}/api/media/unknown-foreign-media-id").status_code == 404

    # Staff uploads a PDF document from the dashboard
    doc_res = client.post(
        f"{BASE}/api/conversations/{key}/attachments",
        files={"file": ("quote-swift.pdf", b"%PDF-1.4 quote bytes", "application/pdf")},
        data={"caption": "Indicative quote", "voice": "0"},
        headers={"X-CSRF-Token": csrf},
    )
    assert doc_res.status_code == 200 and upload_route.called
    doc_msg = doc_res.json()["message"]
    assert doc_msg["media"]["filename"] == "quote-swift.pdf"
    assert doc_msg["media"]["file_size"] == len(b"%PDF-1.4 quote bytes")

    # Pagination: add 6 messages and fetch 3 at a time using before_seq cursor
    for i in range(6):
        client.post(
            f"{BASE}/api/conversations/{key}/messages",
            json={"text": f"Paged line {i}"},
            headers={"X-CSRF-Token": csrf},
        )
    page1 = client.get(f"{BASE}/api/conversations/{key}/messages?limit=3").json()
    assert len(page1["messages"]) == 3 and page1["has_more"] is True
    page2 = client.get(f"{BASE}/api/conversations/{key}/messages?limit=3&before_seq={page1['oldest_seq']}").json()
    assert len(page2["messages"]) == 3
    assert [m["text"] for m in page1["messages"]] == ["Paged line 3", "Paged line 4", "Paged line 5"]
    assert [m["text"] for m in page2["messages"]] == ["Paged line 0", "Paged line 1", "Paged line 2"]


def test_handoff_controls_filters_search_notes_permissions_and_sse(inbox_env) -> None:
    client, repo, llm, _, _, _, clock = inbox_env
    ts = int(clock.now().timestamp())

    # Customer asks for discount -> AI triggers handoff_to_human
    llm.script += [
        MockLLM.tool("handoff_to_human", reason="wants exchange valuation", summary="2017 Alto exchange for Swift"),
        MockLLM.text("Our team will call you shortly regarding the exchange."),
    ]
    _webhook_post(client, _msg_envelope([{
        "from": CUSTOMER_WA, "id": "wamid.ho.1", "timestamp": str(ts),
        "type": "text", "text": {"body": "Ente 2017 Alto exchange cheyyanam"},
    }]))

    admin_csrf = _login_and_csrf(client, "admin", "boss-pass")
    # SSE stream delivers initial frame and replays missed events cleanly
    sse_res = client.get(f"{BASE}/api/events?last_event_id=0&once=1")
    assert sse_res.status_code == 200 and "event: message.created" in sse_res.text

    # Filters & Search
    assert client.get(f"{BASE}/api/conversations?filter=handoff").json()["total"] == 1
    assert client.get(f"{BASE}/api/conversations?filter=ai_paused").json()["total"] == 1
    assert client.get(f"{BASE}/api/conversations?filter=ai_active").json()["total"] == 0
    assert client.get(f"{BASE}/api/conversations?q=Alto exchange").json()["total"] == 1
    assert client.get(f"{BASE}/api/conversations?q=9847012345").json()["total"] == 1

    key = client.get(f"{BASE}/api/conversations").json()["conversations"][0]["key"]
    prof = client.get(f"{BASE}/api/conversations/{key}/profile").json()
    assert prof["header"]["handoff"] is True
    assert prof["header"]["paused_reason"] == "wants exchange valuation"
    assert "2017 Alto exchange for Swift" in (prof["profile"]["ai_summary"] or "")
    assert prof["header"]["staff_notification_status"] is not None

    # Admin adds a note; Salesman adds a note; Salesman can edit own note, CANNOT edit/delete Admin's note
    admin_note = client.post(
        f"{BASE}/api/conversations/{key}/notes",
        json={"text": "Manager note: offer fair exchange inspection at Makkaraparamba"},
        headers={"X-CSRF-Token": admin_csrf},
    ).json()["note"]

    sales_csrf = _login_and_csrf(client, "anil", "4821")
    sales_note = client.post(
        f"{BASE}/api/conversations/{key}/notes",
        json={"text": "Anil note: spoke with customer, coming Saturday"},
        headers={"X-CSRF-Token": sales_csrf},
    ).json()["note"]

    # Salesman edits own note -> 200
    edited = client.patch(
        f"{BASE}/api/conversations/{key}/notes/{sales_note['id']}",
        json={"text": "Anil note: confirmed Saturday 11 AM"},
        headers={"X-CSRF-Token": sales_csrf},
    )
    assert edited.status_code == 200 and edited.json()["note"]["updated_at"] is not None

    # Salesman tries to edit or delete Admin's note -> 403 Forbidden
    assert client.patch(
        f"{BASE}/api/conversations/{key}/notes/{admin_note['id']}",
        json={"text": "tamper"},
        headers={"X-CSRF-Token": sales_csrf},
    ).status_code == 403
    assert client.delete(
        f"{BASE}/api/conversations/{key}/notes/{admin_note['id']}",
        headers={"X-CSRF-Token": sales_csrf},
    ).status_code == 403

    # Internal notes are NEVER mixed into customer chat messages or activity history
    chat_texts = [m["text"] for m in client.get(f"{BASE}/api/conversations/{key}/messages").json()["messages"]]
    assert all("Manager note" not in t and "Anil note" not in t for t in chat_texts)
    act_texts = [a["summary"] for a in client.get(f"{BASE}/api/conversations/{key}/activity").json()["activity"]]
    assert all("Manager note" not in t and "Anil note" not in t for t in act_texts)
    assert any("Handoff" in t for t in act_texts)

    # Resume AI -> returns to AI Active
    resumed = client.post(f"{BASE}/api/conversations/{key}/resume-ai", headers={"X-CSRF-Token": sales_csrf})
    assert resumed.status_code == 200 and resumed.json()["conversation"]["ai_state"] == "ai_active"
    assert client.get(f"{BASE}/api/conversations?filter=ai_active").json()["total"] == 1
