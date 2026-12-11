"""Phase 3 additive versioned migration (v3).

Builds on v2 without altering v2 migration semantics:
  - staff_users.auth_version for immediate session/token invalidation
  - sales_conversions.inventory_sale_ref + partial unique index to prevent two leads
    verifying the same actual inventory sale transaction (while allowing future resale)
  - conversation_pending_actions keyed by (client_id, number_id, phone)
"""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from app.storage.migrations_v2 import MIGRATION_VERSION as V2_VERSION, run_v2_migrations

MIGRATION_V3_VERSION = 3
MIGRATION_V3_NAME = "phase3_auth_version_inventory_tx_and_conv_pending_actions"

_V3_SQL = """
CREATE TABLE IF NOT EXISTS conversation_pending_actions (
    client_id TEXT NOT NULL,
    number_id TEXT NOT NULL,
    phone TEXT NOT NULL,
    tool TEXT NOT NULL,
    args TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (client_id, number_id, phone)
);
"""


def _ensure_col(conn: sqlite3.Connection, table: str, col: str, ddl: str) -> None:
    cols = {r[1] for r in conn.execute(f'PRAGMA table_info("{table}")').fetchall()}
    if col not in cols:
        conn.execute(f'ALTER TABLE "{table}" ADD COLUMN {col} {ddl}')


def run_v3_migrations(db_path: Path) -> bool:
    """Apply v3 migration transactionally and idempotently. Returns True if newly applied."""
    db_path = Path(db_path)
    # Ensure v2 is present first if migrating an isolated DB explicitly.
    conn = sqlite3.connect(str(db_path), timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 30000")
        has_mig = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
        ).fetchone()
        has_v2 = (
            bool(conn.execute("SELECT 1 FROM schema_migrations WHERE version=?", (V2_VERSION,)).fetchone())
            if has_mig
            else False
        )
    finally:
        conn.close()

    if not has_v2:
        raise RuntimeError("Migration v2 must be applied before v3.")

    conn = sqlite3.connect(str(db_path), timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 30000")
        conn.execute("BEGIN IMMEDIATE")

        already = conn.execute(
            "SELECT 1 FROM schema_migrations WHERE version=?", (MIGRATION_V3_VERSION,)
        ).fetchone()
        if already:
            conn.execute("COMMIT")
            return False

        for stmt in _V3_SQL.split(";"):
            stmt = stmt.strip()
            if stmt:
                conn.execute(stmt)

        _ensure_col(conn, "staff_users", "auth_version", "INTEGER NOT NULL DEFAULT 1")
        _ensure_col(conn, "sales_conversions", "inventory_sale_ref", "TEXT NOT NULL DEFAULT ''")
        conn.execute(
            """CREATE UNIQUE INDEX IF NOT EXISTS sales_conv_unique_inventory_tx
               ON sales_conversions (client_id, inventory_sale_ref)
               WHERE inventory_sale_ref != '' AND status IN ('pending_verification', 'verified')"""
        )

        checksum = hashlib.sha256(_V3_SQL.encode()).hexdigest()[:16]
        now_str = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "INSERT INTO schema_migrations VALUES (?, ?, ?, ?)",
            (MIGRATION_V3_VERSION, MIGRATION_V3_NAME, now_str, checksum),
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
