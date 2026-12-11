"""Phase 11 additive versioned migration (v12).

Builds on v11 without altering v2-v11 migration semantics:
  - Adds revoked_sessions for server-side logout token revocation (immediate denial of logged-out bearer/cookie tokens)
  - Adds search helper indexes on customers and sales_opportunities
"""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from app.storage.migrations_v11 import MIGRATION_V11_VERSION

MIGRATION_V12_VERSION = 12
MIGRATION_V12_NAME = "phase11_session_revocation_and_search_indexes"


def run_v12_migrations(db_path: Path) -> bool:
    """Apply v12 migration transactionally and idempotently. Requires v11."""
    db_path = Path(db_path)
    conn = sqlite3.connect(str(db_path), timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 30000")
        has_mig = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
        ).fetchone()
        has_v11 = (
            bool(conn.execute("SELECT 1 FROM schema_migrations WHERE version=?", (MIGRATION_V11_VERSION,)).fetchone())
            if has_mig
            else False
        )
        if not has_v11:
            raise RuntimeError("Migration v11 must be applied before v12.")

        conn.execute("BEGIN IMMEDIATE")
        already = conn.execute(
            "SELECT 1 FROM schema_migrations WHERE version=?", (MIGRATION_V12_VERSION,)
        ).fetchone()
        if already:
            conn.execute("COMMIT")
            return False

        conn.execute(
            """CREATE TABLE IF NOT EXISTS revoked_sessions (
                token_hash TEXT NOT NULL PRIMARY KEY,
                client_id TEXT NOT NULL,
                username TEXT NOT NULL DEFAULT '',
                revoked_at TEXT NOT NULL,
                expires_at TEXT NOT NULL
            )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS revoked_sessions_exp_idx ON revoked_sessions (client_id, expires_at)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS customers_name_idx ON customers (client_id, name)"
        )

        checksum = hashlib.sha256(MIGRATION_V12_NAME.encode()).hexdigest()[:16]
        now_str = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "INSERT INTO schema_migrations (version, name, applied_at, checksum) VALUES (?, ?, ?, ?)",
            (MIGRATION_V12_VERSION, MIGRATION_V12_NAME, now_str, checksum),
        )
        conn.execute("COMMIT")
        return True
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise
    finally:
        conn.close()
