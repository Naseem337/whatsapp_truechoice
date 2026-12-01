from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3

import pytest

from app.core.client_config import load_client_config
from app.core.clock import FixedClock
from app.dashboard.inbox import InboxService
from app.runtime import Runtime
from app.settings import SecretNotFound
from app.storage.backup import backup_database, restore_database
from app.storage.models import Customer, Message, StaffUser
from app.storage.sqlite_repo import SQLiteRepository


NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
CID = "truechoice"
CLIENTS_DIR = Path(__file__).resolve().parents[2] / "clients"


class _DummySecrets:
    def get(self, name: str) -> str:
        raise SecretNotFound(name)


def test_wal_online_backup_and_restore_preserves_uncheckpointed_commits(tmp_path: Path):
    src_db = tmp_path / "live.sqlite3"
    backup_db = tmp_path / "backups" / "live-bak.sqlite3"
    restore_target = tmp_path / "restored" / "app.sqlite3"

    repo = SQLiteRepository(src_db)
    try:
        repo.save_customer(Customer(CID, "+919800000010", NOW, name="Wal User", last_inbound_at=NOW))
        repo.add_message(Message(CID, "+919800000010", "in", "in-wal-only", NOW, id="wal-1"))
        wal_path = Path(f"{src_db}-wal")
        assert wal_path.exists() and wal_path.stat().st_size > 0

        # Online backup via backup_database (uses sqlite3.Connection.backup) while repo is open
        out_path, bak_counts = backup_database(src_db, backup_db)
        assert out_path == backup_db
        assert bak_counts["messages"] == 1

        # repo.backup_to also works directly on the live connection
        direct_bak = tmp_path / "direct-bak.sqlite3"
        repo.backup_to(direct_bak)
    finally:
        repo.close()

    # Restore to isolated target and verify via SQLiteRepository
    restored_counts = restore_database(backup_db, restore_target)
    assert restored_counts["messages"] == 1
    restored_repo = SQLiteRepository(restore_target)
    try:
        msg = restored_repo.get_message(CID, "wal-1")
        assert msg is not None and msg.text == "in-wal-only"
    finally:
        restored_repo.close()

    # Failure handling: missing source raises without corrupting existing destination
    with pytest.raises(FileNotFoundError):
        backup_database(tmp_path / "missing.sqlite3", backup_db)
    assert backup_db.exists()


def test_phone_cache_eager_init_concurrency_deletion_and_tenant_isolation(tmp_path: Path):
    repo = SQLiteRepository(tmp_path / "cache.sqlite3")
    cfg_a = load_client_config(CID, CLIENTS_DIR)
    cfg_b = cfg_a.model_copy(update={"client_id": "tenant_b"})
    # Build two isolated tenant ClientRuntimes in one Runtime
    rt = Runtime({"truechoice": cfg_a, "tenant_b": cfg_b}, repo, _DummySecrets(), FixedClock(NOW))
    cr_a = rt.get("truechoice")
    cr_b = rt.get("tenant_b")
    assert hasattr(cr_a, "_inbox_key_lock") and isinstance(cr_a._inbox_key_caches, dict)

    inbox_a = InboxService(cr_a, "shared-secret")
    inbox_b = InboxService(cr_b, "shared-secret")
    try:
        p_a = "+919811110001"
        p_b = "+919822220002"
        repo.add_message(Message("truechoice", p_a, "in", "hi a", NOW, id="a1"))
        repo.add_message(Message("tenant_b", p_b, "in", "hi b", NOW, id="b1"))

        # Concurrent cold-start misses on inbox_a
        key_a = inbox_a.key(p_a)
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = [f.result() for f in [pool.submit(inbox_a.resolve_phone, key_a) for _ in range(12)]]
        assert all(r == p_a for r in results)

        # Tenant isolation: inbox_b must not resolve tenant A's phone
        assert inbox_b.resolve_phone(key_a) is None
        assert inbox_b.resolve_phone(inbox_b.key(p_b)) == p_b

        # New conversation after warm-up resolves cleanly
        p_new = "+919811110099"
        repo.add_message(Message("truechoice", p_new, "in", "new chat", NOW + timedelta(seconds=5), id="a2"))
        assert inbox_a.resolve_phone(inbox_a.key(p_new)) == p_new

        # Customer deletion invalidates cached mapping immediately
        repo.delete_customer_data("truechoice", p_new)
        assert inbox_a.resolve_phone(inbox_a.key(p_new)) is None
    finally:
        repo.close()


def test_legacy_json_migration_handles_malformed_null_and_populated_rows(tmp_path: Path):
    db_path = tmp_path / "legacy_json.sqlite3"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE customers (
            client_id TEXT NOT NULL, phone TEXT NOT NULL, created_at TEXT NOT NULL,
            name TEXT, language TEXT NOT NULL, consent INTEGER NOT NULL,
            consent_at TEXT, consent_source TEXT, consent_recorded_by TEXT,
            opted_out_at TEXT, bot_paused INTEGER NOT NULL, paused_at TEXT, paused_reason TEXT,
            last_inbound_at TEXT, last_outbound_at TEXT,
            PRIMARY KEY (client_id, phone)
        );
        CREATE TABLE messages (
            client_id TEXT NOT NULL, id TEXT NOT NULL, phone TEXT NOT NULL,
            direction TEXT NOT NULL, text TEXT NOT NULL, ts TEXT NOT NULL,
            source TEXT NOT NULL, alert_id TEXT, meta TEXT,
            PRIMARY KEY (client_id, id)
        );
        CREATE TABLE lead_activity (
            client_id TEXT NOT NULL, id TEXT NOT NULL, phone TEXT NOT NULL,
            kind TEXT NOT NULL, by TEXT NOT NULL, text TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (client_id, id)
        );
        """
    )
    ts = NOW.isoformat()
    conn.execute("INSERT INTO customers VALUES (?, ?, ?, 'Old', 'en', 0, NULL, NULL, NULL, NULL, 0, NULL, NULL, ?, NULL)", (CID, "+919833330001", ts, ts))
    conn.execute("INSERT INTO messages VALUES (?, 'm-valid', ?, 'in', 'img', ?, 'customer', NULL, ?)", (CID, "+919833330001", ts, json.dumps({"media_id": "mid-ok", "history_read": True})))
    conn.execute("INSERT INTO messages VALUES (?, 'm-bad', ?, 'in', 'bad', ?, 'customer', NULL, ?)", (CID, "+919833330001", ts, "{malformed-json"))
    conn.execute("INSERT INTO messages VALUES (?, 'm-null', ?, 'in', 'nil', ?, 'customer', NULL, NULL)", (CID, "+919833330001", ts))
    conn.commit()
    conn.close()

    # Migration succeeds without raising on malformed or NULL meta
    repo = SQLiteRepository(db_path)
    try:
        rows = {
            r["id"]: dict(r)
            for r in repo._connection.execute("SELECT id, media_id, history_read, meta FROM messages").fetchall()
        }
        assert rows["m-valid"]["media_id"] == "mid-ok"
        assert rows["m-valid"]["history_read"] == 1
        assert rows["m-bad"]["media_id"] is None and rows["m-bad"]["history_read"] == 0
        assert rows["m-bad"]["meta"] == "{malformed-json"
        assert rows["m-null"]["media_id"] is None and rows["m-null"]["history_read"] == 0

        # Pre-populate a dedicated column and re-run migration: must not overwrite
        repo._connection.execute("UPDATE messages SET media_id='keep-me', history_read=1 WHERE id='m-bad'")
        repo._connection.commit()
    finally:
        repo.close()

    repo2 = SQLiteRepository(db_path)
    try:
        row = repo2._connection.execute("SELECT media_id, history_read FROM messages WHERE id='m-bad'").fetchone()
        assert row["media_id"] == "keep-me" and row["history_read"] == 1
    finally:
        repo2.close()


def test_inbox_pagination_page1_stability_and_documented_offset_drift(tmp_path: Path):
    repo = SQLiteRepository(tmp_path / "paging.sqlite3")
    cfg = load_client_config(CID, CLIENTS_DIR)
    rt = Runtime({CID: cfg}, repo, _DummySecrets(), FixedClock(NOW))
    inbox = InboxService(rt.get(CID), "paging-secret")
    admin = StaffUser(CID, "admin", "Admin", NOW, role="admin")
    try:
        for i in range(4):
            p = f"+91984444000{i}"
            ts = NOW - timedelta(minutes=10 - i)
            repo.save_customer(Customer(CID, p, ts, name=f"User {i}", last_inbound_at=ts))
            repo.add_message(Message(CID, p, "in", f"msg-{i}", ts, id=f"p-{i}"))

        # Page 1 ordering is newest-first
        p1 = inbox.list_conversations(admin, limit=2, offset=0)
        assert [c["phone"] for c in p1["conversations"]] == ["+919844440003", "+919844440002"]

        # Documented OFFSET behavior: new message to User 0 shifts User 2 into offset=2
        repo.add_message(Message(CID, "+919844440000", "in", "bump", NOW + timedelta(minutes=1), id="p-bump"))
        p2 = inbox.list_conversations(admin, limit=2, offset=2)
        assert "+919844440002" in [c["phone"] for c in p2["conversations"]]
    finally:
        repo.close()
