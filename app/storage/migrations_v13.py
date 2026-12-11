"""Explicit v13 SQLite schema migration for durable inbound_webhook_events (Stage 12.5)."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

V13_STATEMENTS: tuple[str, ...] = (
    """CREATE TABLE IF NOT EXISTS inbound_webhook_events (
    client_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    event_kind TEXT NOT NULL,
    number_id TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    attempt_count INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 5,
    next_retry_at TEXT NOT NULL,
    lease_owner TEXT NOT NULL DEFAULT '',
    lease_expires_at TEXT NOT NULL DEFAULT '',
    last_error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    processed_at TEXT,
    PRIMARY KEY (client_id, event_id)
);""",
    "CREATE INDEX IF NOT EXISTS inbound_webhook_events_poll_idx ON inbound_webhook_events (client_id, status, next_retry_at, created_at);",
)


def run_v13_migrations(db_path: str | Path) -> bool:
    """Apply explicit v13 migration on an isolated SQLite database."""
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
        )
        row = conn.execute("SELECT 1 FROM schema_migrations WHERE version >= 13 LIMIT 1").fetchone()
        if row:
            return False
        for stmt in V13_STATEMENTS:
            conn.execute(stmt)
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations (version, applied_at) VALUES (13, ?)",
            (datetime.now(timezone.utc).isoformat(),),
        )
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
