"""Source-to-target schema mapping registry, data classification, and schema drift detection."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row

SQLITE_META_TABLES = {"schema_migrations"}
PG_META_TABLES = {"pg_schema_migrations", "pg_migration_runs"}

TABLE_CLASSIFICATIONS: dict[str, str] = {
    "client_settings": "canonical",
    "branches": "canonical",
    "staff_users": "security",
    "whatsapp_accounts": "canonical",
    "whatsapp_number_assignments": "immutable_history",
    "whatsapp_historical_handovers": "security",
    "customers": "canonical",
    "whatsapp_conversations": "canonical",
    "messages": "immutable_history",
    "conversation_qualifications": "canonical",
    "conversation_pending_actions": "operational",
    "conversation_alerts": "operational",
    "requirements": "canonical",
    "enquiries": "canonical",
    "leads": "legacy_compat",
    "ratings": "legacy_compat",
    "lead_activity": "legacy_compat",
    "pending_actions": "legacy_compat",
    "seen_cars": "legacy_compat",
    "alerts": "legacy_compat",
    "counters": "operational",
    "sales_opportunities": "canonical",
    "lead_assignments": "immutable_history",
    "lead_status_history": "immutable_history",
    "opportunity_activities": "immutable_history",
    "opportunity_followups": "canonical",
    "followup_transfer_history": "immutable_history",
    "opportunity_appointments": "canonical",
    "appointment_responsibility_history": "immutable_history",
    "sales_support_requests": "canonical",
    "sales_support_responses": "immutable_history",
    "opportunity_closure_requests": "canonical",
    "opportunity_reopenings": "immutable_history",
    "whatsapp_assistance_requests": "canonical",
    "yard_cars": "canonical",
    "sold_registrations": "canonical",
    "sales_conversions": "canonical",
    "sale_submission_versions": "immutable_history",
    "inventory_sale_claims": "canonical",
    "opportunity_vehicle_changes": "immutable_history",
    "bookings": "canonical",
    "incentive_rules": "canonical",
    "incentive_transactions": "immutable_history",
    "notifications": "operational",
    "operational_alerts": "operational",
    "audit_logs": "immutable_history",
    "export_audit_logs": "immutable_history",
    "ai_usage_events": "immutable_history",
    "ai_pricing_rates": "canonical",
    "revoked_sessions": "security",
    "login_attempts": "security",
    "processed_events": "operational",
    "inbound_webhook_events": "operational",
    "cached_media": "media_ref",
    "handoff_events": "immutable_history",
}


class SchemaDriftError(RuntimeError):
    """Raised when upgraded SQLite schema and PostgreSQL target schema diverge."""


def map_sqlite_type_to_pg(sqlite_type: str) -> str:
    t = (sqlite_type or "TEXT").strip().upper()
    if "INT" in t:
        return "bigint"
    if "REAL" in t or "FLOA" in t or "DOUB" in t:
        return "double precision"
    if "BLOB" in t:
        return "bytea"
    return "text"


def build_schema_mapping(sqlite_v12_path: Path) -> dict[str, Any]:
    """Generate complete table & column mapping registry from upgraded V12 SQLite metadata."""
    conn = sqlite3.connect(f"file:{Path(sqlite_v12_path).resolve()}?mode=ro", uri=True)
    try:
        tables = [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
            if r[0] not in SQLITE_META_TABLES
        ]
        registry: dict[str, Any] = {}
        for t in tables:
            cols = conn.execute(f'PRAGMA table_info("{t}")').fetchall()
            fks = conn.execute(f'PRAGMA foreign_key_list("{t}")').fetchall()
            registry[t] = {
                "classification": TABLE_CLASSIFICATIONS.get(t, "operational"),
                "policy": "preserve_all",
                "target_table": t,
                "columns": [
                    {
                        "name": c[1],
                        "sqlite_type": c[2] or "TEXT",
                        "pg_type": map_sqlite_type_to_pg(c[2] or "TEXT"),
                        "notnull": bool(c[3]),
                        "default": c[4],
                        "pk_pos": int(c[5]),
                    }
                    for c in cols
                ],
                "foreign_keys": [
                    {"table": fk[2], "from": fk[3], "to": fk[4]}
                    for fk in fks
                ],
            }
        return registry
    finally:
        conn.close()


def detect_schema_drift(sqlite_v12_path: Path, pg_dsn: str) -> dict[str, Any]:
    """Compare upgraded SQLite V12 schema against live PostgreSQL target schema."""
    mapping = build_schema_mapping(sqlite_v12_path)
    with psycopg.connect(pg_dsn, row_factory=dict_row) as conn:
        pg_tables_rows = conn.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema='public'"
        ).fetchall()
        pg_tables = {r["table_name"] for r in pg_tables_rows}
        pg_cols_rows = conn.execute(
            "SELECT table_name, column_name, data_type FROM information_schema.columns WHERE table_schema='public'"
        ).fetchall()

    pg_cols: dict[str, dict[str, str]] = {}
    for r in pg_cols_rows:
        pg_cols.setdefault(r["table_name"], {})[r["column_name"]] = r["data_type"]

    missing_tables = sorted(set(mapping.keys()) - pg_tables)
    unexpected_tables = sorted(pg_tables - set(mapping.keys()) - PG_META_TABLES)
    missing_columns: list[dict[str, str]] = []
    type_mismatches: list[dict[str, str]] = []

    for tbl, info in mapping.items():
        if tbl not in pg_cols:
            continue
        t_cols = pg_cols[tbl]
        for col in info["columns"]:
            cname = col["name"]
            if cname not in t_cols:
                missing_columns.append({"table": tbl, "column": cname})
            elif t_cols[cname] != col["pg_type"]:
                type_mismatches.append({
                    "table": tbl,
                    "column": cname,
                    "expected": col["pg_type"],
                    "actual": t_cols[cname],
                })

    ok = not (missing_tables or missing_columns or type_mismatches)
    return {
        "ok": ok,
        "mapped_table_count": len(mapping),
        "pg_app_table_count": len(pg_tables - PG_META_TABLES),
        "pg_meta_tables": sorted(pg_tables & PG_META_TABLES),
        "missing_tables": missing_tables,
        "unexpected_tables": unexpected_tables,
        "missing_columns": missing_columns,
        "type_mismatches": type_mismatches,
    }
