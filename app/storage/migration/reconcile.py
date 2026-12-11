"""Source-to-target reconciliation engine with canonical row SHA-256 fingerprints."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from app.storage.migration.mapping import build_schema_mapping


def _canonical_val(val: Any) -> str:
    if val is None:
        return "NULL"
    if isinstance(val, (bytes, bytearray, memoryview)):
        return "BYTES:" + hashlib.sha256(bytes(val)).hexdigest()
    if isinstance(val, str):
        s = val.strip()
        if (s.startswith("{") and s.endswith("}")) or (s.startswith("[") and s.endswith("]")):
            try:
                return "JSON:" + json.dumps(json.loads(s), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
            except Exception:
                pass
        return "STR:" + val
    if isinstance(val, float):
        return f"FLT:{val:.12g}"
    return f"VAL:{val}"


def _table_fingerprint(rows: list[tuple[Any, ...]], col_names: list[str]) -> str:
    row_hashes = sorted(
        hashlib.sha256(
            "|".join(f"{c}={_canonical_val(v)}" for c, v in zip(col_names, row)).encode("utf-8")
        ).hexdigest()
        for row in rows
    )
    return hashlib.sha256("\n".join(row_hashes).encode("utf-8")).hexdigest()


def reconcile_sqlite_to_postgres(sqlite_v12_path: Path, pg_dsn: str) -> dict[str, Any]:
    """Compare table row counts, deterministic row fingerprints, and business invariants."""
    src = Path(sqlite_v12_path).resolve()
    mapping = build_schema_mapping(src)
    sq_conn = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    mismatches: list[dict[str, Any]] = []
    table_reports: dict[str, dict[str, Any]] = {}

    try:
        with psycopg.connect(pg_dsn, autocommit=True) as pg_conn:
            for tbl, info in mapping.items():
                cols = [c["name"] for c in info["columns"]]
                col_list_sq = ", ".join(f'"{c}"' for c in cols)
                sq_rows = sq_conn.execute(f'SELECT {col_list_sq} FROM "{tbl}"').fetchall()
                pg_sql = sql.SQL("SELECT {} FROM {}").format(
                    sql.SQL(", ").join(sql.Identifier(c) for c in cols),
                    sql.Identifier(tbl),
                )
                pg_rows = pg_conn.execute(pg_sql).fetchall()

                sq_fp = _table_fingerprint(sq_rows, cols)
                pg_fp = _table_fingerprint(pg_rows, cols)
                match = (len(sq_rows) == len(pg_rows)) and (sq_fp == pg_fp)
                table_reports[tbl] = {
                    "source_count": len(sq_rows),
                    "target_count": len(pg_rows),
                    "fingerprint_match": sq_fp == pg_fp,
                    "source_fp": sq_fp[:16],
                    "target_fp": pg_fp[:16],
                }
                if not match:
                    mismatches.append({"table": tbl, **table_reports[tbl]})

            # Business-level aggregate invariants (tenant + branch + monetary + unread + AI usage)
            sq_inv = _collect_business_invariants_sqlite(sq_conn)
            pg_inv = _collect_business_invariants_pg(pg_conn)
            inv_diffs = [
                {"metric": k, "source": sq_inv.get(k), "target": pg_inv.get(k)}
                for k in sorted(set(sq_inv) | set(pg_inv))
                if sq_inv.get(k) != pg_inv.get(k)
            ]
    finally:
        sq_conn.close()

    ok = not mismatches and not inv_diffs
    return {
        "ok": ok,
        "tables_checked": len(table_reports),
        "table_mismatches": mismatches,
        "invariant_diffs": inv_diffs,
        "invariants": sq_inv,
        "tables": table_reports,
    }


def _collect_business_invariants_sqlite(conn: sqlite3.Connection) -> dict[str, Any]:
    return {
        "tenants": int(conn.execute("SELECT COUNT(DISTINCT client_id) FROM client_settings").fetchone()[0]),
        "active_staff": int(conn.execute("SELECT COUNT(1) FROM staff_users WHERE active=1").fetchone()[0]),
        "inactive_staff": int(conn.execute("SELECT COUNT(1) FROM staff_users WHERE active=0").fetchone()[0]),
        "conversations": int(conn.execute("SELECT COUNT(1) FROM whatsapp_conversations").fetchone()[0]),
        "unresolved_messages": int(conn.execute("SELECT COUNT(1) FROM messages WHERE number_attribution_status IN ('unresolved','conflicting')").fetchone()[0]),
        "opportunities_total": int(conn.execute("SELECT COUNT(1) FROM sales_opportunities").fetchone()[0]),
        "verified_sales": int(conn.execute("SELECT COUNT(1) FROM sales_conversions WHERE status='verified'").fetchone()[0]),
        "rejected_sales": int(conn.execute("SELECT COUNT(1) FROM sales_conversions WHERE status='rejected'").fetchone()[0]),
        "pending_sales": int(conn.execute("SELECT COUNT(1) FROM sales_conversions WHERE status='pending_verification'").fetchone()[0]),
        "active_vehicle_claims": int(conn.execute("SELECT COUNT(1) FROM inventory_sale_claims WHERE claim_status='active'").fetchone()[0]),
        "known_verified_paise": int(conn.execute("SELECT COALESCE(SUM(actual_sale_amount_paise), 0) FROM sales_conversions WHERE status='verified' AND actual_sale_amount_paise IS NOT NULL").fetchone()[0]),
        "unknown_sale_amount_count": int(conn.execute("SELECT COUNT(1) FROM sales_conversions WHERE actual_sale_amount_paise IS NULL").fetchone()[0]),
        "unread_notifications": int(conn.execute("SELECT COUNT(1) FROM notifications WHERE is_read=0").fetchone()[0]),
        "ai_input_tokens": int(conn.execute("SELECT COALESCE(SUM(input_tokens), 0) FROM ai_usage_events").fetchone()[0]),
        "ai_cost_micros": int(conn.execute("SELECT COALESCE(SUM(estimated_cost_usd_micros), 0) FROM ai_usage_events").fetchone()[0]),
    }


def _collect_business_invariants_pg(conn: psycopg.Connection[Any]) -> dict[str, Any]:
    return {
        "tenants": int(conn.execute("SELECT COUNT(DISTINCT client_id) FROM client_settings").fetchone()[0]),
        "active_staff": int(conn.execute("SELECT COUNT(1) FROM staff_users WHERE active=1").fetchone()[0]),
        "inactive_staff": int(conn.execute("SELECT COUNT(1) FROM staff_users WHERE active=0").fetchone()[0]),
        "conversations": int(conn.execute("SELECT COUNT(1) FROM whatsapp_conversations").fetchone()[0]),
        "unresolved_messages": int(conn.execute("SELECT COUNT(1) FROM messages WHERE number_attribution_status IN ('unresolved','conflicting')").fetchone()[0]),
        "opportunities_total": int(conn.execute("SELECT COUNT(1) FROM sales_opportunities").fetchone()[0]),
        "verified_sales": int(conn.execute("SELECT COUNT(1) FROM sales_conversions WHERE status='verified'").fetchone()[0]),
        "rejected_sales": int(conn.execute("SELECT COUNT(1) FROM sales_conversions WHERE status='rejected'").fetchone()[0]),
        "pending_sales": int(conn.execute("SELECT COUNT(1) FROM sales_conversions WHERE status='pending_verification'").fetchone()[0]),
        "active_vehicle_claims": int(conn.execute("SELECT COUNT(1) FROM inventory_sale_claims WHERE claim_status='active'").fetchone()[0]),
        "known_verified_paise": int(conn.execute("SELECT COALESCE(SUM(actual_sale_amount_paise), 0) FROM sales_conversions WHERE status='verified' AND actual_sale_amount_paise IS NOT NULL").fetchone()[0]),
        "unknown_sale_amount_count": int(conn.execute("SELECT COUNT(1) FROM sales_conversions WHERE actual_sale_amount_paise IS NULL").fetchone()[0]),
        "unread_notifications": int(conn.execute("SELECT COUNT(1) FROM notifications WHERE is_read=0").fetchone()[0]),
        "ai_input_tokens": int(conn.execute("SELECT COALESCE(SUM(input_tokens), 0) FROM ai_usage_events").fetchone()[0]),
        "ai_cost_micros": int(conn.execute("SELECT COALESCE(SUM(estimated_cost_usd_micros), 0) FROM ai_usage_events").fetchone()[0]),
    }
