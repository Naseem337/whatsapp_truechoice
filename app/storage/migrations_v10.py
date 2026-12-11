"""Phase 9A additive versioned migration (v10).

Builds on v9 without altering v2-v9 migration semantics:
  - Extends sales_conversions with sale_date, nullable actual_sale_amount_paise,
    original_vehicle_id, attribution snapshots, version tracking, rejection fields,
    and external_sync_status
  - Extends sales_opportunities with original_vehicle_id, vehicle_unavailable, vehicle_unavailable_at
  - Adds sale_submission_versions (immutable submission version history)
  - Adds inventory_sale_claims (DB-level active physical vehicle claim uniqueness)
  - Adds opportunity_vehicle_changes (immutable vehicle-replacement history)
"""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from app.storage.migrations_v9 import MIGRATION_V9_VERSION

MIGRATION_V10_VERSION = 10
MIGRATION_V10_NAME = "phase9a_canonical_sales_claims_versions"


def _ensure_col(conn: sqlite3.Connection, table: str, col: str, ddl: str) -> None:
    cols = {r[1] for r in conn.execute(f'PRAGMA table_info("{table}")').fetchall()}
    if col not in cols:
        conn.execute(f'ALTER TABLE "{table}" ADD COLUMN {col} {ddl}')


def run_v10_migrations(db_path: Path) -> bool:
    """Apply v10 migration transactionally and idempotently. Requires v9."""
    db_path = Path(db_path)
    conn = sqlite3.connect(str(db_path), timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 30000")
        has_mig = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
        ).fetchone()
        has_v9 = (
            bool(conn.execute("SELECT 1 FROM schema_migrations WHERE version=?", (MIGRATION_V9_VERSION,)).fetchone())
            if has_mig
            else False
        )
        if not has_v9:
            raise RuntimeError("Migration v9 must be applied before v10.")

        conn.execute("BEGIN IMMEDIATE")
        already = conn.execute(
            "SELECT 1 FROM schema_migrations WHERE version=?", (MIGRATION_V10_VERSION,)
        ).fetchone()
        if already:
            conn.execute("COMMIT")
            return False

        _ensure_col(conn, "sales_conversions", "original_vehicle_id", "TEXT NOT NULL DEFAULT ''")
        _ensure_col(conn, "sales_conversions", "sale_date", "TEXT NOT NULL DEFAULT ''")
        _ensure_col(conn, "sales_conversions", "actual_sale_amount_paise", "INTEGER")
        _ensure_col(conn, "sales_conversions", "external_reference", "TEXT NOT NULL DEFAULT ''")
        _ensure_col(conn, "sales_conversions", "notes", "TEXT NOT NULL DEFAULT ''")
        _ensure_col(conn, "sales_conversions", "original_mm_employee_id", "TEXT NOT NULL DEFAULT ''")
        _ensure_col(conn, "sales_conversions", "original_mm_name", "TEXT NOT NULL DEFAULT ''")
        _ensure_col(conn, "sales_conversions", "original_mm_phone", "TEXT NOT NULL DEFAULT ''")
        _ensure_col(conn, "sales_conversions", "initial_exec_employee_id", "TEXT NOT NULL DEFAULT ''")
        _ensure_col(conn, "sales_conversions", "current_version", "INTEGER NOT NULL DEFAULT 1")
        _ensure_col(conn, "sales_conversions", "verified_version", "INTEGER")
        _ensure_col(conn, "sales_conversions", "verified_by_name", "TEXT NOT NULL DEFAULT ''")
        _ensure_col(conn, "sales_conversions", "rejected_by_employee_id", "TEXT NOT NULL DEFAULT ''")
        _ensure_col(conn, "sales_conversions", "rejection_reason", "TEXT NOT NULL DEFAULT ''")
        _ensure_col(conn, "sales_conversions", "rejected_at", "TEXT")
        _ensure_col(conn, "sales_conversions", "external_sync_status", "TEXT NOT NULL DEFAULT 'local_only'")
        _ensure_col(conn, "sales_conversions", "idempotency_key", "TEXT NOT NULL DEFAULT ''")
        _ensure_col(conn, "sales_conversions", "updated_at", "TEXT NOT NULL DEFAULT ''")

        conn.execute(
            """CREATE UNIQUE INDEX IF NOT EXISTS sales_conv_idem_idx
               ON sales_conversions (client_id, lead_id, idempotency_key)
               WHERE idempotency_key != ''"""
        )

        _ensure_col(conn, "sales_opportunities", "original_vehicle_id", "TEXT NOT NULL DEFAULT ''")
        _ensure_col(conn, "sales_opportunities", "vehicle_unavailable", "INTEGER NOT NULL DEFAULT 0")
        _ensure_col(conn, "sales_opportunities", "vehicle_unavailable_at", "TEXT")

        conn.execute(
            """CREATE TABLE IF NOT EXISTS sale_submission_versions (
                client_id TEXT NOT NULL,
                version_id TEXT NOT NULL,
                sale_id TEXT NOT NULL,
                lead_id TEXT NOT NULL,
                version_number INTEGER NOT NULL,
                vehicle_id TEXT NOT NULL,
                sale_date TEXT NOT NULL,
                actual_sale_amount_paise INTEGER,
                external_reference TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                submitted_by_employee_id TEXT NOT NULL,
                status TEXT NOT NULL,
                rejection_reason TEXT NOT NULL DEFAULT '',
                rejected_by_employee_id TEXT NOT NULL DEFAULT '',
                rejected_at TEXT,
                idempotency_key TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                PRIMARY KEY (client_id, version_id),
                UNIQUE (client_id, sale_id, version_number),
                FOREIGN KEY (client_id, sale_id) REFERENCES sales_conversions (client_id, sale_id) ON DELETE CASCADE,
                FOREIGN KEY (client_id, lead_id) REFERENCES sales_opportunities (client_id, lead_id) ON DELETE CASCADE
            )"""
        )

        conn.execute(
            """CREATE TABLE IF NOT EXISTS inventory_sale_claims (
                client_id TEXT NOT NULL,
                claim_id TEXT NOT NULL,
                vehicle_id TEXT NOT NULL,
                source_type TEXT NOT NULL DEFAULT 'yard',
                sale_id TEXT NOT NULL,
                lead_id TEXT NOT NULL,
                branch_id TEXT NOT NULL DEFAULT '',
                claim_status TEXT NOT NULL DEFAULT 'active',
                claimed_by_employee_id TEXT NOT NULL,
                claimed_at TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (client_id, claim_id),
                FOREIGN KEY (client_id, sale_id) REFERENCES sales_conversions (client_id, sale_id) ON DELETE CASCADE,
                FOREIGN KEY (client_id, lead_id) REFERENCES sales_opportunities (client_id, lead_id) ON DELETE CASCADE
            )"""
        )
        conn.execute(
            """CREATE UNIQUE INDEX IF NOT EXISTS inv_claim_active_vehicle_idx
               ON inventory_sale_claims (client_id, vehicle_id)
               WHERE claim_status = 'active'"""
        )

        conn.execute(
            """CREATE TABLE IF NOT EXISTS opportunity_vehicle_changes (
                client_id TEXT NOT NULL,
                change_id TEXT NOT NULL,
                lead_id TEXT NOT NULL,
                sale_id TEXT NOT NULL DEFAULT '',
                previous_vehicle_id TEXT NOT NULL,
                new_vehicle_id TEXT NOT NULL,
                changed_by_employee_id TEXT NOT NULL,
                reason TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                PRIMARY KEY (client_id, change_id),
                FOREIGN KEY (client_id, lead_id) REFERENCES sales_opportunities (client_id, lead_id) ON DELETE CASCADE
            )"""
        )

        checksum = hashlib.sha256(MIGRATION_V10_NAME.encode()).hexdigest()[:16]
        now_str = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "INSERT INTO schema_migrations VALUES (?, ?, ?, ?)",
            (MIGRATION_V10_VERSION, MIGRATION_V10_NAME, now_str, checksum),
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
