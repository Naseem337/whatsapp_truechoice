"""Phase 10 additive versioned migration (v11).

Builds on v10 without altering v2-v10 migration semantics:
  - Adds ai_usage_events (recorded provider requests, actual tokens, latency, safe error categories)
  - Adds ai_pricing_rates (versioned, effective-dated provider/model pricing registry)
  - Adds operational_alerts (durable deduplicated internal alerts for 4 approved categories)
  - Adds composite analytics indexes on canonical CRM tables
"""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from app.storage.migrations_v10 import MIGRATION_V10_VERSION

MIGRATION_V11_VERSION = 11
MIGRATION_V11_NAME = "phase10_analytics_ai_telemetry_operational_alerts"


def run_v11_migrations(db_path: Path) -> bool:
    """Apply v11 migration transactionally and idempotently. Requires v10."""
    db_path = Path(db_path)
    conn = sqlite3.connect(str(db_path), timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 30000")
        has_mig = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
        ).fetchone()
        has_v10 = (
            bool(conn.execute("SELECT 1 FROM schema_migrations WHERE version=?", (MIGRATION_V10_VERSION,)).fetchone())
            if has_mig
            else False
        )
        if not has_v10:
            raise RuntimeError("Migration v10 must be applied before v11.")

        conn.execute("BEGIN IMMEDIATE")
        already = conn.execute(
            "SELECT 1 FROM schema_migrations WHERE version=?", (MIGRATION_V11_VERSION,)
        ).fetchone()
        if already:
            conn.execute("COMMIT")
            return False

        conn.execute(
            """CREATE TABLE IF NOT EXISTS ai_usage_events (
                client_id TEXT NOT NULL,
                event_id TEXT NOT NULL,
                number_id TEXT NOT NULL DEFAULT '',
                conversation_id TEXT NOT NULL DEFAULT '',
                provider TEXT NOT NULL,
                model TEXT NOT NULL DEFAULT '',
                request_type TEXT NOT NULL DEFAULT 'llm',
                request_id TEXT NOT NULL DEFAULT '',
                attempt_number INTEGER NOT NULL DEFAULT 1,
                is_fallback INTEGER NOT NULL DEFAULT 0,
                recovered_by_fallback INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL,
                error_category TEXT NOT NULL DEFAULT '',
                safe_error_summary TEXT NOT NULL DEFAULT '',
                input_tokens INTEGER,
                output_tokens INTEGER,
                cached_input_tokens INTEGER,
                cache_write_tokens INTEGER,
                reasoning_tokens INTEGER,
                billable_units INTEGER,
                billable_unit_type TEXT NOT NULL DEFAULT 'tokens',
                usage_status TEXT NOT NULL DEFAULT 'recorded',
                latency_ms INTEGER,
                pricing_version TEXT NOT NULL DEFAULT '',
                estimated_cost_usd_micros INTEGER,
                cost_status TEXT NOT NULL DEFAULT 'unknown_pricing',
                created_at TEXT NOT NULL,
                PRIMARY KEY (client_id, event_id)
            )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS ai_usage_client_dt_idx ON ai_usage_events (client_id, created_at)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS ai_usage_prov_model_idx ON ai_usage_events (client_id, provider, model, created_at)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS ai_usage_num_idx ON ai_usage_events (client_id, number_id, created_at)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS ai_usage_status_idx ON ai_usage_events (client_id, status, created_at)"
        )

        conn.execute(
            """CREATE TABLE IF NOT EXISTS ai_pricing_rates (
                rate_id TEXT NOT NULL PRIMARY KEY,
                provider TEXT NOT NULL,
                model TEXT NOT NULL,
                billing_unit TEXT NOT NULL DEFAULT 'per_1m_tokens',
                currency TEXT NOT NULL DEFAULT 'USD',
                input_rate_micros INTEGER NOT NULL,
                output_rate_micros INTEGER NOT NULL DEFAULT 0,
                cached_input_rate_micros INTEGER NOT NULL DEFAULT 0,
                effective_from TEXT NOT NULL,
                pricing_version TEXT NOT NULL,
                source_ref TEXT NOT NULL DEFAULT '',
                active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                UNIQUE (provider, model, pricing_version, effective_from)
            )"""
        )

        conn.execute(
            """CREATE TABLE IF NOT EXISTS operational_alerts (
                client_id TEXT NOT NULL,
                alert_id TEXT NOT NULL,
                category TEXT NOT NULL,
                severity TEXT NOT NULL DEFAULT 'warning',
                dedupe_key TEXT NOT NULL,
                entity_type TEXT NOT NULL DEFAULT '',
                entity_id TEXT NOT NULL DEFAULT '',
                branch_id TEXT NOT NULL DEFAULT '',
                number_id TEXT NOT NULL DEFAULT '',
                recipient_employee_id TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL,
                summary TEXT NOT NULL,
                deep_link TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'active',
                first_detected_at TEXT NOT NULL,
                last_detected_at TEXT NOT NULL,
                acknowledged_by_employee_id TEXT NOT NULL DEFAULT '',
                acknowledged_at TEXT,
                resolved_at TEXT,
                occurrence_count INTEGER NOT NULL DEFAULT 1,
                PRIMARY KEY (client_id, alert_id)
            )"""
        )
        conn.execute(
            """CREATE UNIQUE INDEX IF NOT EXISTS op_alerts_active_dedupe_idx
               ON operational_alerts (client_id, dedupe_key)
               WHERE status IN ('active', 'acknowledged')"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS op_alerts_client_status_idx ON operational_alerts (client_id, status, category)"
        )

        # Analytics composite indexes on canonical CRM tables
        conn.execute(
            "CREATE INDEX IF NOT EXISTS opp_branch_status_idx ON sales_opportunities (client_id, branch_id, status, created_at)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS conv_branch_status_idx ON sales_conversions (client_id, branch_id, status, sale_date)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS act_actor_dt_idx ON opportunity_activities (client_id, actor_employee_id, activity_type, created_at)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS audit_client_dt_idx ON audit_logs (client_id, created_at, action)"
        )

        checksum = hashlib.sha256(MIGRATION_V11_NAME.encode()).hexdigest()[:16]
        now_str = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "INSERT INTO schema_migrations (version, name, applied_at, checksum) VALUES (?, ?, ?, ?)",
            (MIGRATION_V11_VERSION, MIGRATION_V11_NAME, now_str, checksum),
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
