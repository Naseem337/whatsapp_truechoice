"""Phase 8 additive versioned migration (v9).

Builds on v8 without altering v2-v8 migration semantics:
  - Extends sales_support_requests & sales_support_responses
  - Adds followup_transfer_history
  - Adds appointment_responsibility_history
  - Adds opportunity_closure_requests (with partial unique index for pending)
  - Adds opportunity_reopenings
  - Adds whatsapp_assistance_requests
"""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from app.storage.migrations_v8 import MIGRATION_V8_VERSION

MIGRATION_V9_VERSION = 9
MIGRATION_V9_NAME = "phase8_support_transfers_closures_reopenings"


def _ensure_col(conn: sqlite3.Connection, table: str, col: str, ddl: str) -> None:
    cols = {r[1] for r in conn.execute(f'PRAGMA table_info("{table}")').fetchall()}
    if col not in cols:
        conn.execute(f'ALTER TABLE "{table}" ADD COLUMN {col} {ddl}')


def run_v9_migrations(db_path: Path) -> bool:
    """Apply v9 migration transactionally and idempotently. Requires v8."""
    db_path = Path(db_path)
    conn = sqlite3.connect(str(db_path), timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 30000")
        has_mig = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
        ).fetchone()
        has_v8 = (
            bool(conn.execute("SELECT 1 FROM schema_migrations WHERE version=?", (MIGRATION_V8_VERSION,)).fetchone())
            if has_mig
            else False
        )
        if not has_v8:
            raise RuntimeError("Migration v8 must be applied before v9.")

        conn.execute("BEGIN IMMEDIATE")
        already = conn.execute(
            "SELECT 1 FROM schema_migrations WHERE version=?", (MIGRATION_V9_VERSION,)
        ).fetchone()
        if already:
            conn.execute("COMMIT")
            return False

        _ensure_col(conn, "sales_support_requests", "current_exec_employee_id", "TEXT NOT NULL DEFAULT ''")
        _ensure_col(conn, "sales_support_requests", "subject", "TEXT NOT NULL DEFAULT ''")
        _ensure_col(conn, "sales_support_requests", "escalated_by_employee_id", "TEXT NOT NULL DEFAULT ''")
        _ensure_col(conn, "sales_support_requests", "escalation_reason", "TEXT NOT NULL DEFAULT ''")
        _ensure_col(conn, "sales_support_requests", "escalated_at", "TEXT")
        _ensure_col(conn, "sales_support_requests", "resolved_by_employee_id", "TEXT NOT NULL DEFAULT ''")
        _ensure_col(conn, "sales_support_requests", "idempotency_key", "TEXT NOT NULL DEFAULT ''")
        _ensure_col(conn, "sales_support_requests", "updated_at", "TEXT NOT NULL DEFAULT ''")
        conn.execute(
            """CREATE UNIQUE INDEX IF NOT EXISTS support_req_idem_idx
               ON sales_support_requests (client_id, lead_id, idempotency_key)
               WHERE idempotency_key != ''"""
        )

        _ensure_col(conn, "sales_support_responses", "response_type", "TEXT NOT NULL DEFAULT 'response'")
        _ensure_col(conn, "sales_support_responses", "resulting_status", "TEXT NOT NULL DEFAULT ''")

        conn.execute(
            """CREATE TABLE IF NOT EXISTS followup_transfer_history (
                client_id TEXT NOT NULL,
                transfer_id TEXT NOT NULL,
                followup_id TEXT NOT NULL,
                lead_id TEXT NOT NULL,
                assignment_id TEXT NOT NULL DEFAULT '',
                from_exec_employee_id TEXT NOT NULL DEFAULT '',
                to_exec_employee_id TEXT NOT NULL,
                transferred_by_employee_id TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                PRIMARY KEY (client_id, transfer_id),
                FOREIGN KEY (client_id, lead_id) REFERENCES sales_opportunities (client_id, lead_id) ON DELETE CASCADE
            )"""
        )
        conn.execute(
            """CREATE INDEX IF NOT EXISTS fu_transfer_lead_idx
               ON followup_transfer_history (client_id, lead_id, created_at DESC)"""
        )

        conn.execute(
            """CREATE TABLE IF NOT EXISTS appointment_responsibility_history (
                client_id TEXT NOT NULL,
                history_id TEXT NOT NULL,
                appointment_id TEXT NOT NULL,
                lead_id TEXT NOT NULL,
                previous_exec_employee_id TEXT NOT NULL DEFAULT '',
                new_exec_employee_id TEXT NOT NULL,
                confirmed_by_employee_id TEXT NOT NULL,
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                PRIMARY KEY (client_id, history_id),
                FOREIGN KEY (client_id, lead_id) REFERENCES sales_opportunities (client_id, lead_id) ON DELETE CASCADE
            )"""
        )
        conn.execute(
            """CREATE INDEX IF NOT EXISTS appt_resp_hist_idx
               ON appointment_responsibility_history (client_id, appointment_id, created_at DESC)"""
        )

        conn.execute(
            """CREATE TABLE IF NOT EXISTS opportunity_closure_requests (
                client_id TEXT NOT NULL,
                closure_id TEXT NOT NULL,
                lead_id TEXT NOT NULL,
                branch_id TEXT NOT NULL DEFAULT '',
                requested_by_employee_id TEXT NOT NULL,
                requested_outcome TEXT NOT NULL,
                reason TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                decided_by_employee_id TEXT NOT NULL DEFAULT '',
                decision_reason TEXT NOT NULL DEFAULT '',
                decided_at TEXT,
                previous_opp_status TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (client_id, closure_id),
                FOREIGN KEY (client_id, lead_id) REFERENCES sales_opportunities (client_id, lead_id) ON DELETE CASCADE
            )"""
        )
        conn.execute(
            """CREATE UNIQUE INDEX IF NOT EXISTS opp_closure_one_pending_idx
               ON opportunity_closure_requests (client_id, lead_id)
               WHERE status = 'pending'"""
        )
        conn.execute(
            """CREATE INDEX IF NOT EXISTS opp_closure_branch_idx
               ON opportunity_closure_requests (client_id, branch_id, status, created_at DESC)"""
        )

        conn.execute(
            """CREATE TABLE IF NOT EXISTS opportunity_reopenings (
                client_id TEXT NOT NULL,
                reopen_id TEXT NOT NULL,
                lead_id TEXT NOT NULL,
                branch_id TEXT NOT NULL DEFAULT '',
                reopened_by_employee_id TEXT NOT NULL,
                previous_status TEXT NOT NULL,
                new_status TEXT NOT NULL,
                reason TEXT NOT NULL,
                closure_id TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                PRIMARY KEY (client_id, reopen_id),
                FOREIGN KEY (client_id, lead_id) REFERENCES sales_opportunities (client_id, lead_id) ON DELETE CASCADE
            )"""
        )
        conn.execute(
            """CREATE INDEX IF NOT EXISTS opp_reopen_lead_idx
               ON opportunity_reopenings (client_id, lead_id, created_at DESC)"""
        )

        conn.execute(
            """CREATE TABLE IF NOT EXISTS whatsapp_assistance_requests (
                client_id TEXT NOT NULL,
                assistance_id TEXT NOT NULL,
                lead_id TEXT NOT NULL,
                branch_id TEXT NOT NULL DEFAULT '',
                source_number_id TEXT NOT NULL DEFAULT '',
                requested_by_employee_id TEXT NOT NULL,
                assigned_mm_employee_id TEXT NOT NULL DEFAULT '',
                reason TEXT NOT NULL,
                requested_action TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'requested',
                resolution_notes TEXT NOT NULL DEFAULT '',
                resolved_by_employee_id TEXT NOT NULL DEFAULT '',
                idempotency_key TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (client_id, assistance_id),
                FOREIGN KEY (client_id, lead_id) REFERENCES sales_opportunities (client_id, lead_id) ON DELETE CASCADE
            )"""
        )
        conn.execute(
            """CREATE UNIQUE INDEX IF NOT EXISTS wa_assist_idem_idx
               ON whatsapp_assistance_requests (client_id, lead_id, idempotency_key)
               WHERE idempotency_key != ''"""
        )
        conn.execute(
            """CREATE INDEX IF NOT EXISTS wa_assist_mm_idx
               ON whatsapp_assistance_requests (client_id, assigned_mm_employee_id, status, created_at DESC)"""
        )

        checksum = hashlib.sha256(MIGRATION_V9_NAME.encode()).hexdigest()[:16]
        now_str = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "INSERT INTO schema_migrations VALUES (?, ?, ?, ?)",
            (MIGRATION_V9_VERSION, MIGRATION_V9_NAME, now_str, checksum),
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
