"""Phase 7 additive versioned migration (v8).

Builds on v7 without altering v2-v7 migration semantics:
  - Adds opportunity_activities (canonical, opportunity-scoped timeline)
  - Adds opportunity_followups (canonical follow-up scheduling & overdue tracking)
  - Adds opportunity_appointments (canonical showroom visits & test drives)
"""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from app.storage.migrations_v7 import MIGRATION_V7_VERSION

MIGRATION_V8_VERSION = 8
MIGRATION_V8_NAME = "phase7_exec_lifecycle_followups_appointments"


def run_v8_migrations(db_path: Path) -> bool:
    """Apply v8 migration transactionally and idempotently. Requires v7."""
    db_path = Path(db_path)
    conn = sqlite3.connect(str(db_path), timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 30000")
        has_mig = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
        ).fetchone()
        has_v7 = (
            bool(conn.execute("SELECT 1 FROM schema_migrations WHERE version=?", (MIGRATION_V7_VERSION,)).fetchone())
            if has_mig
            else False
        )
        if not has_v7:
            raise RuntimeError("Migration v7 must be applied before v8.")

        conn.execute("BEGIN IMMEDIATE")
        already = conn.execute(
            "SELECT 1 FROM schema_migrations WHERE version=?", (MIGRATION_V8_VERSION,)
        ).fetchone()
        if already:
            conn.execute("COMMIT")
            return False

        conn.execute(
            """CREATE TABLE IF NOT EXISTS opportunity_activities (
                client_id TEXT NOT NULL,
                activity_id TEXT NOT NULL,
                lead_id TEXT NOT NULL,
                branch_id TEXT NOT NULL DEFAULT '',
                actor_employee_id TEXT NOT NULL DEFAULT '',
                actor_username TEXT NOT NULL DEFAULT '',
                actor_name TEXT NOT NULL DEFAULT '',
                actor_role TEXT NOT NULL DEFAULT '',
                actor_source TEXT NOT NULL DEFAULT 'human',
                activity_type TEXT NOT NULL,
                contact_method TEXT NOT NULL DEFAULT '',
                contact_outcome TEXT NOT NULL DEFAULT '',
                summary TEXT NOT NULL DEFAULT '',
                details_json TEXT NOT NULL DEFAULT '{}',
                related_followup_id TEXT NOT NULL DEFAULT '',
                related_appointment_id TEXT NOT NULL DEFAULT '',
                idempotency_key TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                PRIMARY KEY (client_id, activity_id),
                FOREIGN KEY (client_id, lead_id) REFERENCES sales_opportunities (client_id, lead_id) ON DELETE CASCADE
            )"""
        )
        conn.execute(
            """CREATE INDEX IF NOT EXISTS opp_act_lead_idx
               ON opportunity_activities (client_id, lead_id, created_at DESC)"""
        )
        conn.execute(
            """CREATE UNIQUE INDEX IF NOT EXISTS opp_act_idem_idx
               ON opportunity_activities (client_id, lead_id, idempotency_key)
               WHERE idempotency_key != ''"""
        )

        conn.execute(
            """CREATE TABLE IF NOT EXISTS opportunity_followups (
                client_id TEXT NOT NULL,
                followup_id TEXT NOT NULL,
                lead_id TEXT NOT NULL,
                branch_id TEXT NOT NULL DEFAULT '',
                owner_employee_id TEXT NOT NULL DEFAULT '',
                created_by_employee_id TEXT NOT NULL DEFAULT '',
                followup_type TEXT NOT NULL DEFAULT 'call',
                purpose TEXT NOT NULL,
                notes TEXT NOT NULL DEFAULT '',
                due_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                completed_at TEXT,
                completed_by_employee_id TEXT NOT NULL DEFAULT '',
                cancel_reason TEXT NOT NULL DEFAULT '',
                rescheduled_from_id TEXT NOT NULL DEFAULT '',
                needs_bm_review INTEGER NOT NULL DEFAULT 0,
                reminder_sent_at TEXT,
                overdue_reminder_sent_at TEXT,
                idempotency_key TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (client_id, followup_id),
                FOREIGN KEY (client_id, lead_id) REFERENCES sales_opportunities (client_id, lead_id) ON DELETE CASCADE
            )"""
        )
        conn.execute(
            """CREATE INDEX IF NOT EXISTS opp_fu_owner_idx
               ON opportunity_followups (client_id, owner_employee_id, status, due_at)"""
        )
        conn.execute(
            """CREATE INDEX IF NOT EXISTS opp_fu_branch_idx
               ON opportunity_followups (client_id, branch_id, status, due_at)"""
        )
        conn.execute(
            """CREATE INDEX IF NOT EXISTS opp_fu_lead_idx
               ON opportunity_followups (client_id, lead_id, status, due_at)"""
        )
        conn.execute(
            """CREATE UNIQUE INDEX IF NOT EXISTS opp_fu_idem_idx
               ON opportunity_followups (client_id, lead_id, idempotency_key)
               WHERE idempotency_key != ''"""
        )

        conn.execute(
            """CREATE TABLE IF NOT EXISTS opportunity_appointments (
                client_id TEXT NOT NULL,
                appointment_id TEXT NOT NULL,
                lead_id TEXT NOT NULL,
                branch_id TEXT NOT NULL DEFAULT '',
                vehicle_id TEXT NOT NULL DEFAULT '',
                owner_employee_id TEXT NOT NULL DEFAULT '',
                created_by_employee_id TEXT NOT NULL DEFAULT '',
                appointment_type TEXT NOT NULL,
                scheduled_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'scheduled',
                outcome_notes TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                rescheduled_from_id TEXT NOT NULL DEFAULT '',
                needs_bm_review INTEGER NOT NULL DEFAULT 0,
                reminder_sent_at TEXT,
                idempotency_key TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (client_id, appointment_id),
                FOREIGN KEY (client_id, lead_id) REFERENCES sales_opportunities (client_id, lead_id) ON DELETE CASCADE
            )"""
        )
        conn.execute(
            """CREATE INDEX IF NOT EXISTS opp_appt_owner_idx
               ON opportunity_appointments (client_id, owner_employee_id, status, scheduled_at)"""
        )
        conn.execute(
            """CREATE INDEX IF NOT EXISTS opp_appt_branch_idx
               ON opportunity_appointments (client_id, branch_id, status, scheduled_at)"""
        )
        conn.execute(
            """CREATE INDEX IF NOT EXISTS opp_appt_lead_idx
               ON opportunity_appointments (client_id, lead_id, status, scheduled_at)"""
        )
        conn.execute(
            """CREATE UNIQUE INDEX IF NOT EXISTS opp_appt_idem_idx
               ON opportunity_appointments (client_id, lead_id, idempotency_key)
               WHERE idempotency_key != ''"""
        )

        checksum = hashlib.sha256(MIGRATION_V8_NAME.encode()).hexdigest()[:16]
        now_str = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "INSERT INTO schema_migrations VALUES (?, ?, ?, ?)",
            (MIGRATION_V8_VERSION, MIGRATION_V8_NAME, now_str, checksum),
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
