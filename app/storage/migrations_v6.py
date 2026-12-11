"""Phase 4.2 additive versioned migration (v6).

Builds on v5 without altering v2-v5 migration semantics:
  - conversation_qualifications: conversation- & assignment-period-scoped AI qualification
  - conversation_alerts: (client_id, number_id, phone, car_id)-scoped automated alert state
  - handoff_events: auditable pre/post-assignment handoff routing & Admin review queue
  - whatsapp_conversations.last_read_at: per-conversation unread tracking
  - sales_opportunities qualification-time MM attribution columns
"""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from app.storage.migrations_v5 import MIGRATION_V5_VERSION

MIGRATION_V6_VERSION = 6
MIGRATION_V6_NAME = "phase4_2_conversation_isolation_qualifications_and_handoff_routing"

_V6_SQL = """
CREATE TABLE IF NOT EXISTS conversation_qualifications (
    client_id TEXT NOT NULL,
    qualification_id TEXT NOT NULL,
    conversation_id TEXT NOT NULL,
    number_id TEXT NOT NULL,
    phone TEXT NOT NULL,
    assignment_id TEXT NOT NULL DEFAULT '',
    responsible_mm_employee_id TEXT NOT NULL DEFAULT '',
    responsible_mm_username TEXT NOT NULL DEFAULT '',
    temperature TEXT NOT NULL DEFAULT 'cold',
    reason TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'auto',
    supporting_event_id TEXT NOT NULL DEFAULT '',
    interested_vehicle_id TEXT NOT NULL DEFAULT '',
    recommended_vehicle_ids TEXT NOT NULL DEFAULT '[]',
    vehicle_interests TEXT NOT NULL DEFAULT '[]',
    manual_override_by_employee_id TEXT NOT NULL DEFAULT '',
    manual_override_at TEXT,
    qualified_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (client_id, qualification_id),
    FOREIGN KEY (client_id, conversation_id) REFERENCES whatsapp_conversations(client_id, conversation_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS conv_qual_unique_period
    ON conversation_qualifications (client_id, conversation_id, assignment_id);
CREATE INDEX IF NOT EXISTS conv_qual_by_number_temp
    ON conversation_qualifications (client_id, number_id, temperature, updated_at DESC);

CREATE TABLE IF NOT EXISTS conversation_alerts (
    client_id TEXT NOT NULL,
    number_id TEXT NOT NULL,
    phone TEXT NOT NULL,
    car_id TEXT NOT NULL,
    requirement_id TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'match',
    status TEXT NOT NULL DEFAULT 'pending',
    batch_id TEXT NOT NULL DEFAULT '',
    wa_message_id TEXT,
    reason TEXT,
    conversation_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (client_id, number_id, phone, car_id)
);
CREATE INDEX IF NOT EXISTS conv_alerts_lookup
    ON conversation_alerts (client_id, number_id, phone, created_at DESC);

CREATE TABLE IF NOT EXISTS handoff_events (
    client_id TEXT NOT NULL,
    handoff_id TEXT NOT NULL,
    conversation_id TEXT NOT NULL DEFAULT '',
    number_id TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL,
    reason TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    routing_status TEXT NOT NULL,
    recipient_employee_ids TEXT NOT NULL DEFAULT '[]',
    opportunity_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    PRIMARY KEY (client_id, handoff_id)
);
CREATE INDEX IF NOT EXISTS handoff_events_review
    ON handoff_events (client_id, routing_status, created_at DESC);
"""


def _ensure_col(conn: sqlite3.Connection, table: str, col: str, ddl: str) -> None:
    cols = {r[1] for r in conn.execute(f'PRAGMA table_info("{table}")').fetchall()}
    if col not in cols:
        conn.execute(f'ALTER TABLE "{table}" ADD COLUMN {col} {ddl}')


def run_v6_migrations(db_path: Path) -> bool:
    """Apply v6 migration transactionally and idempotently. Requires v5."""
    db_path = Path(db_path)
    conn = sqlite3.connect(str(db_path), timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 30000")
        has_mig = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
        ).fetchone()
        has_v5 = (
            bool(conn.execute("SELECT 1 FROM schema_migrations WHERE version=?", (MIGRATION_V5_VERSION,)).fetchone())
            if has_mig
            else False
        )
        if not has_v5:
            raise RuntimeError("Migration v5 must be applied before v6.")

        conn.execute("BEGIN IMMEDIATE")
        already = conn.execute(
            "SELECT 1 FROM schema_migrations WHERE version=?", (MIGRATION_V6_VERSION,)
        ).fetchone()
        if already:
            conn.execute("COMMIT")
            return False

        for stmt in _V6_SQL.split(";"):
            stmt = stmt.strip()
            if stmt:
                conn.execute(stmt)

        _ensure_col(conn, "whatsapp_conversations", "last_read_at", "TEXT")
        _ensure_col(conn, "sales_opportunities", "qualification_assignment_id", "TEXT NOT NULL DEFAULT ''")
        _ensure_col(conn, "sales_opportunities", "qualified_mm_employee_id", "TEXT NOT NULL DEFAULT ''")
        _ensure_col(conn, "sales_opportunities", "qualified_mm_username", "TEXT NOT NULL DEFAULT ''")

        checksum = hashlib.sha256(_V6_SQL.encode()).hexdigest()[:16]
        now_str = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "INSERT INTO schema_migrations VALUES (?, ?, ?, ?)",
            (MIGRATION_V6_VERSION, MIGRATION_V6_NAME, now_str, checksum),
        )
        conn.execute("COMMIT")
        return True
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    finally:
        conn.close()
