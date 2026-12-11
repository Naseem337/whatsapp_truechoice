"""Phase 4 additive versioned migration (v4).

Builds on v3 without altering v2/v3 migration semantics:
  - Enforces one active Marketing Manager assignment per WhatsApp number and per employee
  - Adds whatsapp_historical_handovers for auditable, revocable historical handover scopes
  - Adds conversation-scoping indexes on requirements, enquiries, and alerts
"""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from app.storage.migrations_v3 import MIGRATION_V3_VERSION

MIGRATION_V4_VERSION = 4
MIGRATION_V4_NAME = "phase4_handovers_assignment_uniqueness_and_conv_indexes"

_V4_SQL = """
CREATE TABLE IF NOT EXISTS whatsapp_historical_handovers (
    client_id TEXT NOT NULL,
    handover_id TEXT NOT NULL,
    number_id TEXT NOT NULL,
    from_employee_id TEXT NOT NULL DEFAULT '',
    to_employee_id TEXT NOT NULL DEFAULT '',
    previous_assignment_id TEXT NOT NULL DEFAULT '',
    new_assignment_id TEXT NOT NULL DEFAULT '',
    scope_type TEXT NOT NULL DEFAULT 'period',
    phone TEXT NOT NULL DEFAULT '',
    conversation_id TEXT NOT NULL DEFAULT '',
    date_from TEXT,
    date_to TEXT,
    authorized_by_employee_id TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL,
    revoked_at TEXT,
    revoked_by_employee_id TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (client_id, handover_id),
    FOREIGN KEY (client_id, number_id) REFERENCES whatsapp_accounts(client_id, number_id)
);
CREATE INDEX IF NOT EXISTS wa_handover_lookup
    ON whatsapp_historical_handovers (client_id, number_id, to_employee_id, status);
CREATE UNIQUE INDEX IF NOT EXISTS wa_assign_one_active_per_number
    ON whatsapp_number_assignments (client_id, number_id)
    WHERE ended_at IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS wa_assign_one_active_per_emp
    ON whatsapp_number_assignments (client_id, employee_id)
    WHERE ended_at IS NULL AND employee_id != '';
CREATE INDEX IF NOT EXISTS req_by_num_phone
    ON requirements (client_id, number_id, phone, status);
CREATE INDEX IF NOT EXISTS enq_by_num_phone
    ON enquiries (client_id, number_id, phone, created_at DESC);
CREATE INDEX IF NOT EXISTS alert_by_num_phone
    ON alerts (client_id, number_id, phone, created_at DESC);
"""


def run_v4_migrations(db_path: Path) -> bool:
    """Apply v4 migration transactionally and idempotently. Requires v3."""
    db_path = Path(db_path)
    conn = sqlite3.connect(str(db_path), timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 30000")
        has_mig = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
        ).fetchone()
        has_v3 = (
            bool(conn.execute("SELECT 1 FROM schema_migrations WHERE version=?", (MIGRATION_V3_VERSION,)).fetchone())
            if has_mig
            else False
        )
        if not has_v3:
            raise RuntimeError("Migration v3 must be applied before v4.")

        conn.execute("BEGIN IMMEDIATE")
        already = conn.execute(
            "SELECT 1 FROM schema_migrations WHERE version=?", (MIGRATION_V4_VERSION,)
        ).fetchone()
        if already:
            conn.execute("COMMIT")
            return False

        for stmt in _V4_SQL.split(";"):
            stmt = stmt.strip()
            if stmt:
                conn.execute(stmt)

        checksum = hashlib.sha256(_V4_SQL.encode()).hexdigest()[:16]
        now_str = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "INSERT INTO schema_migrations VALUES (?, ?, ?, ?)",
            (MIGRATION_V4_VERSION, MIGRATION_V4_NAME, now_str, checksum),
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
