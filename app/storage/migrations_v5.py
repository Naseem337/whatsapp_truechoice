"""Phase 5 additive versioned migration (v5).

Builds on v4 without altering v2-v4 migration semantics:
  - Adds immutable attribution & vehicle snapshot columns on sales_opportunities
  - Enforces unique active opportunity per (client_id, phone, vehicle_id)
  - Enforces unique idempotency_key per tenant
"""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from app.storage.migrations_v4 import MIGRATION_V4_VERSION

MIGRATION_V5_VERSION = 5
MIGRATION_V5_NAME = "phase5_hot_lead_attribution_and_duplicate_prevention"


def _ensure_col(conn: sqlite3.Connection, table: str, col: str, ddl: str) -> None:
    cols = {r[1] for r in conn.execute(f'PRAGMA table_info("{table}")').fetchall()}
    if col not in cols:
        conn.execute(f'ALTER TABLE "{table}" ADD COLUMN {col} {ddl}')


def run_v5_migrations(db_path: Path) -> bool:
    """Apply v5 migration transactionally and idempotently. Requires v4."""
    db_path = Path(db_path)
    conn = sqlite3.connect(str(db_path), timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 30000")
        has_mig = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
        ).fetchone()
        has_v4 = (
            bool(conn.execute("SELECT 1 FROM schema_migrations WHERE version=?", (MIGRATION_V4_VERSION,)).fetchone())
            if has_mig
            else False
        )
        if not has_v4:
            raise RuntimeError("Migration v4 must be applied before v5.")

        conn.execute("BEGIN IMMEDIATE")
        already = conn.execute(
            "SELECT 1 FROM schema_migrations WHERE version=?", (MIGRATION_V5_VERSION,)
        ).fetchone()
        if already:
            conn.execute("COMMIT")
            return False

        _ensure_col(conn, "sales_opportunities", "original_mm_username", "TEXT NOT NULL DEFAULT ''")
        _ensure_col(conn, "sales_opportunities", "source_whatsapp_number", "TEXT NOT NULL DEFAULT ''")
        _ensure_col(conn, "sales_opportunities", "vehicle_title", "TEXT NOT NULL DEFAULT ''")
        _ensure_col(conn, "sales_opportunities", "vehicle_price", "INTEGER")
        _ensure_col(conn, "sales_opportunities", "customer_name", "TEXT NOT NULL DEFAULT ''")
        _ensure_col(conn, "sales_opportunities", "idempotency_key", "TEXT NOT NULL DEFAULT ''")

        conn.execute(
            """CREATE UNIQUE INDEX IF NOT EXISTS opp_unique_active_customer_vehicle
               ON sales_opportunities (client_id, phone, vehicle_id)
               WHERE vehicle_id != '' AND status NOT IN ('sold', 'converted_sold', 'lost', 'cancelled')"""
        )
        conn.execute(
            """CREATE UNIQUE INDEX IF NOT EXISTS opp_unique_idempotency
               ON sales_opportunities (client_id, idempotency_key)
               WHERE idempotency_key != ''"""
        )

        checksum = hashlib.sha256(MIGRATION_V5_NAME.encode()).hexdigest()[:16]
        now_str = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "INSERT INTO schema_migrations VALUES (?, ?, ?, ?)",
            (MIGRATION_V5_VERSION, MIGRATION_V5_NAME, now_str, checksum),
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
