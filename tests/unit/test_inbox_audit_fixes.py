"""Inbox audit (live 2027-01-01).

- The dashboard's WhatsApp accounts only had the retired old test number; the inbox opened on it, so a customer
  chatting on the new number seemed gone. Configured numbers are now always active accounts.
- One customer on two numbers was listed twice (each opening the same full chat): "All numbers" lists them once.
- The list and the open chat used different name rules (phone in the list, a lead name in the header).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.core.client_config import load_client_config
from app.core.clock import FixedClock
from app.dashboard.inbox import InboxService
from app.runtime import ClientRuntime
from app.settings import SecretNotFound
from app.storage.migrations_v2 import run_v2_migrations
from app.storage.migrations_v3 import run_v3_migrations
from app.storage.migrations_v4 import run_v4_migrations
from app.storage.migrations_v5 import run_v5_migrations
from app.storage.migrations_v6 import run_v6_migrations
from app.storage.migrations_v7 import run_v7_migrations
from app.storage.migrations_v8 import run_v8_migrations
from app.storage.migrations_v9 import run_v9_migrations
from app.storage.migrations_v10 import run_v10_migrations
from app.storage.migrations_v11 import run_v11_migrations
from app.storage.models import Customer, Lead, LeadRequirement, Message, StaffUser
from app.storage.sqlite_repo import SQLiteRepository
from app.whatsapp.accounts import ensure_configured_accounts

CID = "truechoice"
NOW = datetime(2027, 1, 1, 6, 0, tzinfo=timezone.utc)
OLD, NEW = "100000000000001", "100000000000002"
CLIENTS_DIR = Path(__file__).resolve().parents[2] / "clients"


class _Secrets:
    def get(self, name: str) -> str:
        raise SecretNotFound(name)


@pytest.fixture
def repo(tmp_path: Path):
    path = tmp_path / "inbox.sqlite3"
    SQLiteRepository(path).close()
    for fn in (run_v2_migrations, run_v3_migrations, run_v4_migrations, run_v5_migrations, run_v6_migrations,
               run_v7_migrations, run_v8_migrations, run_v9_migrations, run_v10_migrations, run_v11_migrations):
        fn(path)
    r = SQLiteRepository(path)
    yield r
    r.close()


def _config():
    cfg = load_client_config(CID, CLIENTS_DIR)
    return cfg.model_copy(update={"whatsapp": cfg.whatsapp.model_copy(update={"phone_number_id": NEW, "numbers": []})})


def test_the_configured_number_becomes_an_active_account(repo: SQLiteRepository) -> None:
    repo.upsert_whatsapp_account(CID, OLD, label="Retired (old)", status="retired")
    assert ensure_configured_accounts(repo, _config()) == [NEW]
    accounts = {a["number_id"]: a for a in repo.list_whatsapp_accounts(CID)}
    assert accounts[NEW]["status"] == "active" and accounts[OLD]["status"] == "retired"
    assert repo.list_whatsapp_accounts(CID)[0]["number_id"] == NEW  # active first: it is what a picker shows first
    repo.upsert_whatsapp_account(CID, NEW, label="Showroom line", status="active")
    assert ensure_configured_accounts(repo, _config()) == []  # a restart keeps the label staff gave it
    assert {a["number_id"]: a for a in repo.list_whatsapp_accounts(CID)}[NEW]["label"] == "Showroom line"


def _chat(repo: SQLiteRepository, phone: str, number_id: str, at: datetime, profile: str = "") -> None:
    repo.get_or_create_conversation(CID, number_id, phone, at)
    repo.add_message(Message(CID, phone, "in", "hi", at, source="customer", number_id=number_id,
                             meta={"number_id": number_id, **({"profile_name": profile} if profile else {})}))
    repo.add_message(Message(CID, phone, "out", "Hello!", at + timedelta(seconds=5), source="ai_agent",
                             number_id=number_id, meta={"number_id": number_id}))


def _inbox(repo: SQLiteRepository) -> tuple[InboxService, StaffUser]:
    runtime = ClientRuntime(_config(), repo, _Secrets(), FixedClock(NOW))
    return InboxService(runtime, "audit-secret"), StaffUser(CID, "admin", "Admin", NOW, role="admin")


def test_one_row_per_customer_and_one_name_rule(repo: SQLiteRepository) -> None:
    ensure_configured_accounts(repo, _config())
    repo.upsert_whatsapp_account(CID, OLD, label="Retired (old)", status="retired")
    _chat(repo, "+919800000101", NEW, NOW - timedelta(minutes=5), profile="Ravi.K")  # last message is ours
    _chat(repo, "+919800000202", OLD, NOW - timedelta(days=6), profile="~")
    _chat(repo, "+919800000202", NEW, NOW - timedelta(hours=1), profile="~")
    inbox, admin = _inbox(repo)

    rows = inbox.list_conversations(admin)["conversations"]
    assert sorted(r["phone"] for r in rows) == ["+919800000101", "+919800000202"]  # once each on "All numbers"
    names = {r["phone"]: r["name"] for r in rows}
    assert names["+919800000101"] == "Ravi.K"  # the WhatsApp name, even when our reply came last
    assert names["+919800000202"] == "+91 98000 00202"  # "~" is not a name
    on_new = inbox.list_conversations(admin, number_id=NEW)["conversations"]
    assert len(on_new) == 2  # the new number's own view has both chats
    for r in rows:  # the open chat's header uses the same name as the list
        assert inbox.get_messages(admin, r["key"])["conversation"]["name"] == r["name"]


def test_a_name_staff_saved_shows_in_the_list_and_the_chat(repo: SQLiteRepository) -> None:
    ensure_configured_accounts(repo, _config())
    _chat(repo, "+919800000303", NEW, NOW - timedelta(minutes=1), profile="TESTPROFILE")
    repo.create_lead(Lead(CID, "+919800000303", NOW, NOW + timedelta(days=90), "admin", LeadRequirement(models=["Innova"]), name="Anil"))
    inbox, admin = _inbox(repo)
    row = inbox.list_conversations(admin)["conversations"][0]
    assert row["name"] == "Anil" == inbox.get_messages(admin, row["key"])["conversation"]["name"]


def test_list_customers_sorts_without_sqlite_only_max(repo: SQLiteRepository) -> None:
    repo.save_customer(Customer(CID, "+919800000001", NOW - timedelta(days=2), last_inbound_at=NOW))
    repo.save_customer(Customer(CID, "+919800000002", NOW - timedelta(days=1)))
    assert [c.phone for c in repo.list_customers(CID)] == ["+919800000001", "+919800000002"]
