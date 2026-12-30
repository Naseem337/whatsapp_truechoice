from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import contextlib
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3

from app.agent.agent import Agent
from app.conversation.router import MessageRouter
from app.core.client_config import load_client_config
from app.core.clock import FixedClock
from app.dashboard.inbox import InboxService
from app.dashboard.service import DashboardService
from app.inventory.mock_adapter import MockInventoryAdapter
from app.providers.llm import LLMResponse
from app.runtime import ClientRuntime
from app.settings import SecretNotFound
from app.storage.models import (
    Customer,
    Enquiry,
    Lead,
    LeadRequirement,
    Message,
    PendingAction,
    Rating,
    StaffUser,
)
from app.storage.sqlite_repo import SQLiteRepository
from app.whatsapp.parse import InboundMessage


NOW = datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc)
CID = "truechoice"
CLIENTS_DIR = Path(__file__).resolve().parents[2] / "clients"


class _DummySecrets:
    def get(self, name: str) -> str:
        raise SecretNotFound(name)


class _FakeWA:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    @contextlib.contextmanager
    def use(self, number_id: str | None):
        yield

    def send_text(self, phone: str, text: str) -> str:
        self.sent.append((phone, text))
        return f"wamid.fake.{len(self.sent)}"

    def mark_read(self, message_id: str, *, typing: bool = True) -> bool:
        return True


class _SulaimaniStubLLM:
    def __init__(self) -> None:
        self.calls: list[list] = []

    def complete(self, system: str, messages: list, tools=None, max_tokens: int = 500,
                 allow_tool_calls: bool = True) -> LLMResponse:
        self.calls.append(messages)
        return LLMResponse(text="Our Swift Petrol is ready at Edappally showroom.", tool_calls=[])


def _seed_legacy_schema(path: Path) -> None:
    """Create a pre-optimization SQLite DB (without media_id/history_read columns or new indexes)."""
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE customers (
            client_id TEXT NOT NULL, phone TEXT NOT NULL, created_at TEXT NOT NULL,
            name TEXT, language TEXT NOT NULL, consent INTEGER NOT NULL,
            consent_at TEXT, consent_source TEXT, consent_recorded_by TEXT,
            opted_out_at TEXT, bot_paused INTEGER NOT NULL, paused_at TEXT, paused_reason TEXT,
            last_inbound_at TEXT, last_outbound_at TEXT,
            last_read_at TEXT, number_id TEXT,
            PRIMARY KEY (client_id, phone)
        );
        CREATE TABLE messages (
            client_id TEXT NOT NULL, id TEXT NOT NULL, phone TEXT NOT NULL,
            direction TEXT NOT NULL, text TEXT NOT NULL, ts TEXT NOT NULL,
            source TEXT NOT NULL, alert_id TEXT, meta TEXT NOT NULL,
            status TEXT, wa_id TEXT, sender TEXT, error TEXT,
            PRIMARY KEY (client_id, id)
        );
        CREATE TABLE enquiries (
            client_id TEXT NOT NULL, id TEXT NOT NULL, phone TEXT NOT NULL, created_at TEXT NOT NULL,
            name TEXT, interest TEXT, budget INTEGER, notes TEXT, status TEXT NOT NULL,
            source TEXT NOT NULL, updated_at TEXT,
            PRIMARY KEY (client_id, id)
        );
        CREATE TABLE leads (
            client_id TEXT NOT NULL, id TEXT NOT NULL, phone TEXT NOT NULL, name TEXT,
            source TEXT NOT NULL, created_by TEXT NOT NULL, consent_at TEXT,
            status TEXT NOT NULL, stage TEXT NOT NULL, requirement TEXT NOT NULL,
            expires_at TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT,
            PRIMARY KEY (client_id, id)
        );
        CREATE TABLE requirements (
            client_id TEXT NOT NULL, id TEXT NOT NULL, phone TEXT NOT NULL,
            created_at TEXT NOT NULL, expires_at TEXT NOT NULL,
            budget_max INTEGER, min_year INTEGER, make TEXT, model TEXT, fuel TEXT, max_km INTEGER,
            notes TEXT, status TEXT NOT NULL, source TEXT NOT NULL,
            unanswered_alerts INTEGER NOT NULL, still_looking_sent_at TEXT,
            last_near_match_at TEXT, updated_at TEXT,
            PRIMARY KEY (client_id, id)
        );
        CREATE TABLE ratings (
            client_id TEXT NOT NULL, phone TEXT NOT NULL, temp TEXT NOT NULL,
            reason TEXT NOT NULL, source TEXT NOT NULL, showroom TEXT,
            created_at TEXT NOT NULL, updated_at TEXT, updated_by TEXT,
            assigned_to TEXT, stage TEXT NOT NULL DEFAULT 'new',
            follow_up_at TEXT, last_call_at TEXT,
            PRIMARY KEY (client_id, phone)
        );
        CREATE TABLE lead_activity (
            client_id TEXT NOT NULL, id TEXT NOT NULL, phone TEXT NOT NULL,
            kind TEXT NOT NULL, by TEXT NOT NULL, text TEXT NOT NULL,
            created_at TEXT NOT NULL, updated_at TEXT,
            PRIMARY KEY (client_id, id)
        );
        CREATE TABLE alerts (
            client_id TEXT NOT NULL, phone TEXT NOT NULL, car_id TEXT NOT NULL,
            requirement_id TEXT NOT NULL, kind TEXT NOT NULL,
            created_at TEXT NOT NULL, status TEXT NOT NULL, batch_id TEXT,
            wa_message_id TEXT, reason TEXT, updated_at TEXT,
            PRIMARY KEY (client_id, phone, car_id)
        );
        CREATE TABLE processed_events (
            client_id TEXT NOT NULL, event_id TEXT NOT NULL,
            processed_at TEXT NOT NULL, expires_at TEXT NOT NULL,
            PRIMARY KEY (client_id, event_id)
        );
        """
    )
    ts1 = (NOW - timedelta(minutes=10)).isoformat()
    ts2 = (NOW - timedelta(minutes=5)).isoformat()
    ts3 = NOW.isoformat()
    conn.execute(
        "INSERT INTO customers (client_id, phone, created_at, name, language, consent, bot_paused, last_inbound_at) "
        "VALUES (?, ?, ?, ?, 'en', 0, 0, ?)",
        (CID, "+919800000001", ts1, "Legacy Customer", ts3),
    )
    conn.execute(
        "INSERT INTO messages (client_id, id, phone, direction, text, ts, source, meta) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (CID, "m1", "+919800000001", "in", "[Image]", ts1, "customer", json.dumps({"media_id": "mid-legacy-1", "media_type": "image"})),
    )
    conn.execute(
        "INSERT INTO messages (client_id, id, phone, direction, text, ts, source, meta) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (CID, "m2", "+919800000001", "in", "Backfilled text", ts2, "history_sync", json.dumps({"history_read": True, "history_sync": True})),
    )
    conn.execute(
        "INSERT INTO messages (client_id, id, phone, direction, text, ts, source, meta) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (CID, "m3", "+919800000001", "in", "Unread inbound", ts3, "customer", "{}"),
    )
    conn.commit()
    conn.close()


def test_backward_compatible_migration_and_wal_pragmas(tmp_path: Path):
    db_path = tmp_path / "legacy.sqlite3"
    _seed_legacy_schema(db_path)

    repo = SQLiteRepository(db_path)
    try:
        journal = repo._connection.execute("PRAGMA journal_mode").fetchone()[0]
        busy = repo._connection.execute("PRAGMA busy_timeout").fetchone()[0]
        assert journal.lower() == "wal"
        assert int(busy) >= 5000

        cols = {r["name"] for r in repo._connection.execute("PRAGMA table_info(messages)").fetchall()}
        assert "media_id" in cols
        assert "history_read" in cols

        indexes = {
            r["name"]
            for r in repo._connection.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()
        }
        assert {
            "messages_by_media_id",
            "messages_by_cust_dir_ts",
            "customers_by_paused",
            "leads_by_client_status",
            "enquiries_by_phone",
            "requirements_by_phone_status",
            "alerts_by_phone_date",
            "processed_events_by_expiry",
        }.issubset(indexes)

        found = repo.find_message_by_media(CID, "mid-legacy-1")
        assert found is not None
        assert found.id == "m1"
        assert repo.count_unread(CID, "+919800000001") == 2  # m1 + m3 unread; m2 backfilled history_read=1
        assert repo.count_unread_conversations(CID) == 1
        assert len(repo.list_messages(CID, "+919800000001", limit=10)) == 3
    finally:
        repo.close()


def test_inbox_sql_filters_search_and_pagination(tmp_path: Path):
    repo = SQLiteRepository(tmp_path / "inbox.sqlite3")
    config = load_client_config(CID, CLIENTS_DIR)
    runtime = ClientRuntime(config, repo, _DummySecrets(), FixedClock(NOW))
    inbox = InboxService(runtime, "test-secret")
    admin = StaffUser(CID, "admin", "Admin", NOW, role="admin")
    try:
        # 1. Unread AI-active customer (fallback name from Lead)
        p1 = "+919811111111"
        repo.save_customer(Customer(CID, p1, NOW - timedelta(minutes=2), name=None, last_inbound_at=NOW - timedelta(minutes=2)))
        repo.add_message(Message(CID, p1, "in", "Looking for Creta", NOW - timedelta(minutes=2), id="msg-1"))
        repo.create_lead(Lead(CID, p1, NOW - timedelta(minutes=2), NOW + timedelta(days=30), "staff",
                              LeadRequirement(models=["Creta"]), name="Anjali Lead"))

        # 2. Read + Handed-off customer
        p2 = "+919822222222"
        repo.save_customer(Customer(CID, p2, NOW - timedelta(minutes=5), name="Biju", last_inbound_at=NOW - timedelta(minutes=5)))
        repo.add_message(Message(CID, p2, "in", "Call me", NOW - timedelta(minutes=5), id="msg-2"))
        repo.set_bot_paused(CID, p2, True, at=NOW - timedelta(minutes=4), reason="asked for test drive")
        repo.mark_conversation_read(CID, p2, NOW - timedelta(minutes=3))

        # 3. Read + Manually paused customer (with fallback enquiry name)
        p3 = "+919833333333"
        repo.save_customer(Customer(CID, p3, NOW - timedelta(minutes=8), name=None, last_inbound_at=NOW - timedelta(minutes=8)))
        repo.add_message(Message(CID, p3, "in", "Price details", NOW - timedelta(minutes=8), id="msg-3"))
        repo.set_bot_paused(CID, p3, True, at=NOW - timedelta(minutes=7), reason="dashboard")
        repo.mark_conversation_read(CID, p3, NOW - timedelta(minutes=6))
        repo.create_enquiry(Enquiry(CID, p3, NOW - timedelta(minutes=8), name="Charan Enq", interest="Swift"))

        # 4. Expired pause (auto-resumed past auto_resume_hours)
        p4 = "+919844444444"
        repo.save_customer(Customer(CID, p4, NOW - timedelta(hours=30), name="Deepa", last_inbound_at=NOW - timedelta(hours=30)))
        repo.set_bot_paused(CID, p4, True, at=NOW - timedelta(hours=30), reason="dashboard")
        repo.save_rating(Rating(CID, p4, NOW - timedelta(hours=30), temp="warm", reason="Swift interest"))

        page1 = inbox.list_conversations(admin, filter_name="all", limit=2, offset=0)
        page2 = inbox.list_conversations(admin, filter_name="all", limit=2, offset=2)
        assert page1["total"] == 4
        assert page1["counts"] == {
            "all": 4, "unread": 1, "read": 3, "ai_active": 2, "ai_paused": 2, "handoff": 1,
        }
        all_keys = [c["key"] for c in page1["conversations"]] + [c["key"] for c in page2["conversations"]]
        assert len(all_keys) == 4 and len(set(all_keys)) == 4
        assert page1["conversations"][0]["name"] == "Anjali Lead"
        assert page2["conversations"][0]["name"] == "Charan Enq"

        handoff_only = inbox.list_conversations(admin, filter_name="handoff")
        assert [c["phone"] for c in handoff_only["conversations"]] == [p2]

        search_msg = inbox.list_conversations(admin, search="creta")
        assert [c["phone"] for c in search_msg["conversations"]] == [p1]

        search_enq = inbox.list_conversations(admin, search="charan")
        assert [c["phone"] for c in search_enq["conversations"]] == [p3]

        resolved = inbox.resolve_phone(inbox.key(p1))
        assert resolved == p1
    finally:
        repo.close()


def test_inbox_page_size_is_capped(tmp_path: Path):
    """?limit=-1 (SQLite: no limit) or a huge limit can't pull every row in one request."""
    repo = SQLiteRepository(tmp_path / "caps.sqlite3")
    config = load_client_config(CID, CLIENTS_DIR)
    inbox = InboxService(ClientRuntime(config, repo, _DummySecrets(), FixedClock(NOW)), "test-secret")
    admin = StaffUser(CID, "admin", "Admin", NOW, role="admin")
    try:
        for i in range(3):
            phone = f"+91981111111{i}"
            repo.save_customer(Customer(CID, phone, NOW - timedelta(minutes=i), last_inbound_at=NOW - timedelta(minutes=i)))
            repo.add_message(Message(CID, phone, "in", f"hello {i}", NOW - timedelta(minutes=i), id=f"cap-{i}"))
        assert len(inbox.list_conversations(admin, limit=-1)["conversations"]) == 1
        assert len(inbox.list_conversations(admin, limit=10**9, offset=-5)["conversations"]) == 3
        key = inbox.key("+919811111110")
        assert len(inbox.get_messages(admin, key, limit=-1)["messages"]) == 1
    finally:
        repo.close()


def test_message_cursor_pagination_and_history_backfill(tmp_path: Path):
    repo = SQLiteRepository(tmp_path / "pages.sqlite3")
    phone = "+919855555555"
    try:
        for idx in range(12):
            # Include equal timestamps in middle to verify rowid tie-breaking
            ts = NOW + timedelta(minutes=idx // 3)
            repo.add_message(Message(
                CID, phone, "in", f"msg-{idx}", ts,
                source="history_sync" if idx < 2 else "customer",
                id=f"m-{idx}",
                meta={"history_read": True} if idx < 2 else {},
            ))

        p1, more1 = repo.list_messages_page(CID, phone, limit=5)
        p2, more2 = repo.list_messages_page(CID, phone, limit=5, before_seq=p1[0].seq)
        p3, more3 = repo.list_messages_page(CID, phone, limit=5, before_seq=p2[0].seq)
        assert more1 is True and more2 is True and more3 is False

        collected = [m.text for m in (p3 + p2 + p1)]
        assert collected == [f"msg-{i}" for i in range(12)]
        assert repo.count_unread(CID, phone) == 10  # 2 history_sync rows marked history_read=1

        repo.add_message(Message(CID, phone, "out", "new-reply", NOW + timedelta(minutes=10), id="m-12"))
        delta, _ = repo.list_messages_page(CID, phone, limit=10, after_seq=p1[-1].seq)
        assert [m.text for m in delta] == ["new-reply"]
    finally:
        repo.close()


def test_concurrent_wal_reads_and_writes(tmp_path: Path):
    db_path = tmp_path / "concurrent.sqlite3"
    repo = SQLiteRepository(db_path)
    config = load_client_config(CID, CLIENTS_DIR)
    runtime = ClientRuntime(config, repo, _DummySecrets(), FixedClock(NOW))
    inbox = InboxService(runtime, "secret-concurrent")
    dash = DashboardService(config, repo, FixedClock(NOW), "secret-concurrent")
    admin = StaffUser(CID, "admin", "Admin", NOW, role="admin")
    try:
        for i in range(10):
            phone = f"+9198666600{i:02d}"
            repo.save_customer(Customer(CID, phone, NOW + timedelta(seconds=i), name=f"User {i}", last_inbound_at=NOW + timedelta(seconds=i)))
            repo.save_rating(Rating(CID, phone, NOW + timedelta(seconds=i), temp="hot", reason="Swift"))

        def worker(idx: int) -> None:
            phone = f"+9198666600{idx % 10:02d}"
            if idx % 3 == 0:
                repo.add_message(Message(CID, phone, "in", f"hello-{idx}", NOW + timedelta(seconds=100 + idx), id=f"c-{idx}"))
            elif idx % 3 == 1:
                res = inbox.list_conversations(admin, limit=5)
                assert res["total"] == 10
            else:
                counts = dash.sidebar_counts(admin)
                assert counts["hot"] == 10

        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(worker, i) for i in range(48)]
            for fut in futures:
                fut.result()
    finally:
        repo.close()


def test_router_pending_action_once_and_agent_sulaimani_history(tmp_path: Path):
    repo = SQLiteRepository(tmp_path / "agent.sqlite3")
    config = load_client_config(CID, CLIENTS_DIR)
    wa = _FakeWA()
    llm = _SulaimaniStubLLM()
    clock = FixedClock(NOW)
    inv = MockInventoryAdapter([])
    agent = Agent(config, llm, repo, inv, clock)
    router = MessageRouter(config, repo, lambda: agent, wa, clock)
    phone = "+919877777777"
    try:
        # Pending action + closer should NOT be silently ignored
        repo.get_or_create_customer(CID, phone, NOW)
        repo.set_pending_action(PendingAction(CID, phone, "save_enquiry", {"interest": "Swift"}, NOW))
        outcome = router.handle(InboundMessage(
            id="wamid-pending-closer", phone=phone, timestamp=NOW, type="text", text="ok",
        ))
        assert outcome == "replied"

        # Seed 25 messages with Sulaimani 24 turns ago (outside default history window)
        phone2 = "+919877777778"
        repo.get_or_create_customer(CID, phone2, NOW)
        repo.add_message(Message(
            CID, phone2, "out", "Visit anytime for a cup of sulaimani!", NOW - timedelta(hours=5), id="old-sul",
        ))
        for i in range(25):
            repo.add_message(Message(
                CID, phone2, "in", f"turn {i}", NOW - timedelta(minutes=30 - i), id=f"t-{i}",
            ))
        agent.handle(phone2, "Swift rate?")
        joined = "\n".join(str(getattr(m, "content", m)) for m in llm.calls[-1])
        assert "ALREADY used the Sulaimani invitation" in joined

        # Restart marker in history clears Sulaimani invitation lock
        repo.add_message(Message(
            CID, phone2, "in", "RESTART", NOW + timedelta(minutes=1), id="t-restart", meta={"restart": True},
        ))
        agent.handle(phone2, "Swift rate?")
        joined_after_restart = "\n".join(str(getattr(m, "content", m)) for m in llm.calls[-1])
        assert "ALREADY used the Sulaimani invitation" not in joined_after_restart
    finally:
        repo.close()
