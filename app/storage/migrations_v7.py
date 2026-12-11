"""Phase 5.1 additive versioned migration (v7).

Builds on v6 without altering v2-v6 migration semantics:
  - Persists Marketing Manager workflow review_state ('new' | 'reviewed' | 'forwarded' | 'human_attention'),
    reviewer attribution (reviewed_by_employee_id, reviewed_by_username, reviewed_at), and
    forwarded_opportunity_count on conversation_qualifications.
"""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from app.storage.migrations_v6 import MIGRATION_V6_VERSION

MIGRATION_V7_VERSION = 7
MIGRATION_V7_NAME = "phase5_1_qualification_review_state"


def _ensure_col(conn: sqlite3.Connection, table: str, col: str, ddl: str) -> None:
    cols = {r[1] for r in conn.execute(f'PRAGMA table_info("{table}")').fetchall()}
    if col not in cols:
        conn.execute(f'ALTER TABLE "{table}" ADD COLUMN {col} {ddl}')


def run_v7_migrations(db_path: Path) -> bool:
    """Apply v7 migration transactionally and idempotently. Requires v6."""
    db_path = Path(db_path)
    conn = sqlite3.connect(str(db_path), timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 30000")
        has_mig = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
        ).fetchone()
        has_v6 = (
            bool(conn.execute("SELECT 1 FROM schema_migrations WHERE version=?", (MIGRATION_V6_VERSION,)).fetchone())
            if has_mig
            else False
        )
        if not has_v6:
            raise RuntimeError("Migration v6 must be applied before v7.")

        conn.execute("BEGIN IMMEDIATE")
        already = conn.execute(
            "SELECT 1 FROM schema_migrations WHERE version=?", (MIGRATION_V7_VERSION,)
        ).fetchone()
        if already:
            conn.execute("COMMIT")
            return False

        _ensure_col(conn, "conversation_qualifications", "review_state", "TEXT NOT NULL DEFAULT 'new'")
        _ensure_col(conn, "conversation_qualifications", "reviewed_by_employee_id", "TEXT NOT NULL DEFAULT ''")
        _ensure_col(conn, "conversation_qualifications", "reviewed_by_username", "TEXT NOT NULL DEFAULT ''")
        _ensure_col(conn, "conversation_qualifications", "reviewed_at", "TEXT")
        _ensure_col(conn, "conversation_qualifications", "forwarded_opportunity_count", "INTEGER NOT NULL DEFAULT 0")
        conn.execute(
            """CREATE INDEX IF NOT EXISTS conv_qual_review_state
               ON conversation_qualifications (client_id, number_id, review_state, updated_at DESC)"""
        )

        checksum = hashlib.sha256(MIGRATION_V7_NAME.encode()).hexdigest()[:16]
        now_str = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "INSERT INTO schema_migrations VALUES (?, ?, ?, ?)",
            (MIGRATION_V7_VERSION, MIGRATION_V7_NAME, now_str, checksum),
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
