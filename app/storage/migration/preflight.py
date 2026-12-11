"""Preflight validation engine for upgraded SQLite V12 source databases."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from app.dashboard.authz import CANONICAL_ROLES, normalize_role

VALID_SALE_STATUSES = {"pending_verification", "verified", "rejected"}


def _is_valid_iso_ts(val: str | None) -> bool:
    if val is None or val == "":
        return True
    try:
        datetime.fromisoformat(str(val).replace("Z", "+00:00"))
        return True
    except ValueError:
        return False


def run_preflight_validation(sqlite_v12_path: Path) -> dict[str, Any]:
    """Validate source integrity, FKs, uniqueness, JSON, timestamps, and monetary invariants."""
    src = Path(sqlite_v12_path).resolve()
    conn = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    blocking: list[dict[str, Any]] = []
    observations: list[dict[str, Any]] = []

    def _block(code: str, table: str, detail: str, ref: str = "") -> None:
        blocking.append({"code": code, "table": table, "detail": detail, "ref": ref})

    try:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            _block("INTEGRITY_FAILED", "sqlite_master", f"PRAGMA integrity_check={integrity}")

        # Foreign key check
        for fk in conn.execute("PRAGMA foreign_key_check").fetchall():
            _block("FOREIGN_KEY_VIOLATION", fk[0], f"Orphaned FK rowid={fk[1]} -> {fk[2]}", str(fk[1]))

        # Schema version must be 12
        has_mig = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'").fetchone()
        ver = conn.execute("SELECT COALESCE(MAX(version), 1) FROM schema_migrations").fetchone()[0] if has_mig else 1
        if int(ver) < 12:
            _block("UNSUPPORTED_SOURCE_VERSION", "schema_migrations", f"Expected V12, found V{ver}")
            return {"ok": False, "blocking_errors": blocking, "observations": observations}

        # Staff role & identifier checks
        for r in conn.execute("SELECT client_id, username, role, employee_id FROM staff_users").fetchall():
            if not (r["client_id"] or "").strip() or not (r["username"] or "").strip():
                _block("MISSING_REQUIRED_ID", "staff_users", "Missing client_id or username")
            if not (r["employee_id"] or "").strip():
                _block("MISSING_EMPLOYEE_ID", "staff_users", "Missing stable employee_id", r["username"])
            if normalize_role(r["role"]) not in CANONICAL_ROLES and r["active"]:
                _block("INVALID_ROLE", "staff_users", f"Unsupported active role {r['role']!r}", r["username"])

        # Cross-tenant / orphaned conversations
        for r in conn.execute(
            """SELECT c.client_id, c.conversation_id, c.number_id, c.created_at
               FROM whatsapp_conversations c
               LEFT JOIN whatsapp_accounts a ON a.client_id=c.client_id AND a.number_id=c.number_id
               WHERE a.number_id IS NULL"""
        ).fetchall():
            _block("ORPHANED_CONVERSATION", "whatsapp_conversations", f"Missing WA account {r['number_id']}", r["conversation_id"])

        # Duplicate active opportunities for same (client_id, customer_id, vehicle_id)
        for r in conn.execute(
            """SELECT client_id, customer_id, vehicle_id, COUNT(1) AS cnt
               FROM sales_opportunities
               WHERE vehicle_id <> '' AND status NOT IN ('closed_lost', 'closed_won', 'cancelled')
               GROUP BY client_id, customer_id, vehicle_id HAVING COUNT(1) > 1"""
        ).fetchall():
            _block("DUPLICATE_ACTIVE_OPPORTUNITY", "sales_opportunities", f"cnt={r['cnt']}", f"{r['client_id']}:{r['vehicle_id']}")

        # Duplicate active inventory claims
        for r in conn.execute(
            """SELECT client_id, vehicle_id, COUNT(1) AS cnt
               FROM inventory_sale_claims
               WHERE claim_status='active'
               GROUP BY client_id, vehicle_id HAVING COUNT(1) > 1"""
        ).fetchall():
            _block("DUPLICATE_VEHICLE_CLAIM", "inventory_sale_claims", f"cnt={r['cnt']}", f"{r['client_id']}:{r['vehicle_id']}")

        # Sales statuses & monetary checks
        for r in conn.execute("SELECT client_id, sale_id, status, final_sale_value_paise, actual_sale_amount_paise FROM sales_conversions").fetchall():
            if r["status"] not in VALID_SALE_STATUSES:
                _block("INVALID_SALE_STATUS", "sales_conversions", f"Invalid status {r['status']!r}", r["sale_id"])
            if (r["final_sale_value_paise"] is not None and int(r["final_sale_value_paise"]) < 0) or (
                r["actual_sale_amount_paise"] is not None and int(r["actual_sale_amount_paise"]) < 0
            ):
                _block("INVALID_MONETARY_VALUE", "sales_conversions", "Negative sale amount", r["sale_id"])

        # Malformed JSON & timestamp checks on messages
        for r in conn.execute("SELECT id, ts, meta, number_attribution_status FROM messages").fetchall():
            if not _is_valid_iso_ts(r["ts"]):
                _block("INVALID_TIMESTAMP", "messages", f"Invalid ts {r['ts']!r}", r["id"])
            if r["meta"]:
                try:
                    json.loads(r["meta"])
                except Exception:
                    _block("MALFORMED_JSON", "messages", "Malformed meta JSON", r["id"])
            if r["number_attribution_status"] in ("unresolved", "conflicting"):
                observations.append({"code": "UNRESOLVED_MESSAGE", "table": "messages", "ref": r["id"]})

        # Timestamp checks on revoked_sessions & sales_opportunities
        for r in conn.execute("SELECT lead_id, created_at FROM sales_opportunities").fetchall():
            if not _is_valid_iso_ts(r["created_at"]):
                _block("INVALID_TIMESTAMP", "sales_opportunities", f"Invalid created_at {r['created_at']!r}", r["lead_id"])
        for r in conn.execute("SELECT token_hash, revoked_at, expires_at FROM revoked_sessions").fetchall():
            if not _is_valid_iso_ts(r["revoked_at"]) or not _is_valid_iso_ts(r["expires_at"]):
                _block("INVALID_TIMESTAMP", "revoked_sessions", "Invalid revocation timestamp", r["token_hash"][:12])
    finally:
        conn.close()

    return {
        "ok": len(blocking) == 0,
        "blocking_count": len(blocking),
        "observation_count": len(observations),
        "blocking_errors": blocking,
        "observations": observations,
    }
