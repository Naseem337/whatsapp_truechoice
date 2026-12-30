"""Phase 2 versioned, idempotent, non-destructive SQLite schema & data migrations.

Run explicitly (never auto-executed on app startup):
    python -m app.storage.migrations_v2 --db path/to/app.sqlite3 --clients-dir clients
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.core.client_config import load_all_clients
from app.storage.models import new_id

MIGRATION_VERSION = 2
MIGRATION_NAME = "phase2_multi_branch_crm_and_whatsapp_isolation"
UNRESOLVED_NUMBER_ID = "__unresolved__"

_STAGE_TO_STATUS: dict[str, str] = {
    "new": "new_enquiry",
    "contacted": "customer_contacted",
    "follow_up": "follow_up_pending",
    "waiting_for_stock": "qualified",
    "converted": "qualified",
    "assigned": "assigned",
    "test_drive": "test_drive_scheduled",
    "negotiation": "negotiation",
    "finance": "booking_confirmed",
    "visit_booked": "showroom_visit_scheduled",
    "sold": "converted_sold",
    "lost": "lost",
    "nurture": "follow_up_pending",
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _dt_to_iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt is not None else None


@dataclass
class MigrationReport:
    version: int = MIGRATION_VERSION
    already_applied: bool = False
    before_message_count: int = 0
    after_message_count: int = 0
    branches_created: int = 0
    staff_backfilled: int = 0
    sales_managers_migrated: list[dict[str, Any]] = field(default_factory=list)
    users_requiring_manual_branch_assignment: list[dict[str, Any]] = field(default_factory=list)
    historical_lead_assignments_backfilled: int = 0
    whatsapp_accounts_seeded: int = 0
    conversations_reconstructed: int = 0
    messages_resolved: int = 0
    messages_unresolved: int = 0
    malformed_json_messages: int = 0
    conflicting_number_phones: int = 0
    retired_number_messages: int = 0
    opportunities_backfilled: int = 0


def backup_and_verify(src_path: Path, backup_dir: Path) -> dict[str, Any]:
    """Create a consistent SQLite backup using sqlite3 backup API and verify it independently."""
    src_path = Path(src_path)
    backup_dir = Path(backup_dir)
    if not src_path.exists():
        raise FileNotFoundError(f"Source database does not exist: {src_path}")
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dst_path = backup_dir / f"{src_path.stem}-pre-v2-{ts}{src_path.suffix}"

    src_conn = sqlite3.connect(f"file:{src_path.resolve()}?mode=ro", uri=True)
    try:
        dst_conn = sqlite3.connect(str(dst_path))
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
        src_tables = _table_counts(src_conn)
    finally:
        src_conn.close()

    ver_conn = sqlite3.connect(f"file:{dst_path.resolve()}?mode=ro", uri=True)
    try:
        integrity = ver_conn.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise RuntimeError(f"Backup integrity check failed: {integrity}")
        dst_tables = _table_counts(ver_conn)
    finally:
        ver_conn.close()

    if src_tables != dst_tables:
        raise RuntimeError(f"Backup table count mismatch: src={src_tables} vs dst={dst_tables}")

    return {
        "source_path": str(src_path),
        "backup_path": str(dst_path),
        "timestamp": ts,
        "integrity": integrity,
        "table_counts": dst_tables,
    }


def _table_counts(conn: sqlite3.Connection) -> dict[str, int]:
    names = [
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
    ]
    return {t: int(conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]) for t in names}


_V2_TABLES_SQL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    applied_at TEXT NOT NULL,
    checksum TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS branches (
    client_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    name TEXT NOT NULL,
    is_main INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT,
    PRIMARY KEY (client_id, branch_id),
    UNIQUE (client_id, name)
);

CREATE TABLE IF NOT EXISTS whatsapp_accounts (
    client_id TEXT NOT NULL,
    number_id TEXT NOT NULL,
    phone_number_id TEXT NOT NULL,
    display_phone TEXT NOT NULL DEFAULT '',
    label TEXT NOT NULL DEFAULT '',
    branch_id TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL,
    updated_at TEXT,
    PRIMARY KEY (client_id, number_id)
);

CREATE TABLE IF NOT EXISTS whatsapp_number_assignments (
    client_id TEXT NOT NULL,
    assignment_id TEXT NOT NULL,
    number_id TEXT NOT NULL,
    employee_id TEXT NOT NULL,
    username TEXT NOT NULL,
    authorized_by_employee_id TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL,
    ended_at TEXT,
    allow_historical_handover INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (client_id, assignment_id),
    FOREIGN KEY (client_id, number_id) REFERENCES whatsapp_accounts(client_id, number_id)
);
CREATE INDEX IF NOT EXISTS wa_assign_by_number
    ON whatsapp_number_assignments (client_id, number_id, started_at DESC);
CREATE INDEX IF NOT EXISTS wa_assign_by_emp
    ON whatsapp_number_assignments (client_id, employee_id, ended_at);

CREATE TABLE IF NOT EXISTS whatsapp_conversations (
    client_id TEXT NOT NULL,
    conversation_id TEXT NOT NULL,
    number_id TEXT NOT NULL,
    customer_id TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL,
    bot_paused INTEGER NOT NULL DEFAULT 0,
    paused_at TEXT,
    paused_reason TEXT,
    last_inbound_at TEXT,
    last_outbound_at TEXT,
    last_read_at TEXT,
    attribution_status TEXT NOT NULL DEFAULT 'unresolved',
    created_at TEXT NOT NULL,
    updated_at TEXT,
    PRIMARY KEY (client_id, conversation_id),
    UNIQUE (client_id, number_id, phone)
);
CREATE INDEX IF NOT EXISTS wa_conv_by_number
    ON whatsapp_conversations (client_id, number_id, last_inbound_at DESC);
CREATE INDEX IF NOT EXISTS wa_conv_by_phone
    ON whatsapp_conversations (client_id, phone);

CREATE TABLE IF NOT EXISTS sales_opportunities (
    client_id TEXT NOT NULL,
    lead_id TEXT NOT NULL,
    customer_id TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL,
    conversation_id TEXT NOT NULL DEFAULT '',
    source_number_id TEXT NOT NULL DEFAULT '',
    vehicle_id TEXT NOT NULL DEFAULT '',
    original_branch_id TEXT NOT NULL DEFAULT '',
    branch_id TEXT NOT NULL DEFAULT '',
    original_mm_employee_id TEXT NOT NULL DEFAULT '',
    original_mm_name TEXT NOT NULL DEFAULT '',
    original_mm_phone TEXT NOT NULL DEFAULT '',
    forwarding_mm_employee_id TEXT NOT NULL DEFAULT '',
    forwarding_mm_name TEXT NOT NULL DEFAULT '',
    forwarding_mm_phone TEXT NOT NULL DEFAULT '',
    initial_exec_employee_id TEXT NOT NULL DEFAULT '',
    current_exec_employee_id TEXT NOT NULL DEFAULT '',
    priority TEXT NOT NULL DEFAULT 'cold',
    status TEXT NOT NULL DEFAULT 'new_enquiry',
    requirements_text TEXT NOT NULL DEFAULT '',
    conversation_summary TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    duplicate_of_lead_id TEXT NOT NULL DEFAULT '',
    sale_id TEXT NOT NULL DEFAULT '',
    sale_submitted_by_employee_id TEXT NOT NULL DEFAULT '',
    sale_submitted_at TEXT,
    sale_verified_by_employee_id TEXT NOT NULL DEFAULT '',
    sale_verified_at TEXT,
    sale_verification_status TEXT NOT NULL DEFAULT '',
    final_sale_value_paise INTEGER,
    discount_paise INTEGER NOT NULL DEFAULT 0,
    discount_approved_by_employee_id TEXT NOT NULL DEFAULT '',
    legacy_rating_phone TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    assigned_at TEXT,
    updated_at TEXT,
    PRIMARY KEY (client_id, lead_id)
);
CREATE INDEX IF NOT EXISTS opp_by_branch
    ON sales_opportunities (client_id, branch_id, status);
CREATE INDEX IF NOT EXISTS opp_by_exec
    ON sales_opportunities (client_id, current_exec_employee_id, status);
CREATE INDEX IF NOT EXISTS opp_by_mm
    ON sales_opportunities (client_id, original_mm_employee_id, created_at DESC);
CREATE INDEX IF NOT EXISTS opp_by_phone
    ON sales_opportunities (client_id, phone, created_at DESC);

CREATE TABLE IF NOT EXISTS lead_assignments (
    client_id TEXT NOT NULL,
    assignment_id TEXT NOT NULL,
    lead_id TEXT NOT NULL,
    vehicle_id TEXT NOT NULL DEFAULT '',
    branch_id TEXT NOT NULL DEFAULT '',
    from_exec_employee_id TEXT NOT NULL DEFAULT '',
    to_exec_employee_id TEXT NOT NULL DEFAULT '',
    assigned_by_employee_id TEXT NOT NULL DEFAULT '',
    original_mm_employee_id TEXT NOT NULL DEFAULT '',
    source_number_id TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    PRIMARY KEY (client_id, assignment_id),
    FOREIGN KEY (client_id, lead_id) REFERENCES sales_opportunities(client_id, lead_id)
);
CREATE INDEX IF NOT EXISTS lead_assign_by_lead
    ON lead_assignments (client_id, lead_id, created_at DESC);

CREATE TABLE IF NOT EXISTS lead_status_history (
    client_id TEXT NOT NULL,
    id TEXT NOT NULL,
    lead_id TEXT NOT NULL,
    previous_status TEXT NOT NULL,
    new_status TEXT NOT NULL,
    actor_employee_id TEXT NOT NULL DEFAULT '',
    actor_name TEXT NOT NULL DEFAULT '',
    actor_role TEXT NOT NULL DEFAULT '',
    branch_id TEXT NOT NULL DEFAULT '',
    remarks TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    PRIMARY KEY (client_id, id),
    FOREIGN KEY (client_id, lead_id) REFERENCES sales_opportunities(client_id, lead_id)
);
CREATE INDEX IF NOT EXISTS lead_hist_by_lead
    ON lead_status_history (client_id, lead_id, created_at DESC);

CREATE TABLE IF NOT EXISTS sales_support_requests (
    client_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    lead_id TEXT NOT NULL,
    vehicle_id TEXT NOT NULL DEFAULT '',
    branch_id TEXT NOT NULL,
    executive_employee_id TEXT NOT NULL,
    branch_manager_employee_id TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'general',
    question TEXT NOT NULL,
    priority TEXT NOT NULL DEFAULT 'normal',
    status TEXT NOT NULL DEFAULT 'open',
    created_at TEXT NOT NULL,
    responded_at TEXT,
    resolved_at TEXT,
    PRIMARY KEY (client_id, request_id),
    FOREIGN KEY (client_id, lead_id) REFERENCES sales_opportunities(client_id, lead_id),
    FOREIGN KEY (client_id, branch_id) REFERENCES branches(client_id, branch_id)
);
CREATE INDEX IF NOT EXISTS support_by_branch
    ON sales_support_requests (client_id, branch_id, status, created_at DESC);

CREATE TABLE IF NOT EXISTS sales_support_responses (
    client_id TEXT NOT NULL,
    response_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    actor_employee_id TEXT NOT NULL,
    actor_role TEXT NOT NULL,
    message TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (client_id, response_id),
    FOREIGN KEY (client_id, request_id) REFERENCES sales_support_requests(client_id, request_id)
);

CREATE TABLE IF NOT EXISTS bookings (
    client_id TEXT NOT NULL,
    booking_id TEXT NOT NULL,
    lead_id TEXT NOT NULL,
    customer_id TEXT NOT NULL DEFAULT '',
    vehicle_id TEXT NOT NULL DEFAULT '',
    branch_id TEXT NOT NULL DEFAULT '',
    executive_employee_id TEXT NOT NULL DEFAULT '',
    booking_amount_paise INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'confirmed',
    notes TEXT NOT NULL DEFAULT '',
    booked_at TEXT NOT NULL,
    cancelled_at TEXT,
    updated_at TEXT,
    PRIMARY KEY (client_id, booking_id),
    FOREIGN KEY (client_id, lead_id) REFERENCES sales_opportunities(client_id, lead_id)
);
CREATE INDEX IF NOT EXISTS bookings_by_lead ON bookings (client_id, lead_id);

CREATE TABLE IF NOT EXISTS sales_conversions (
    client_id TEXT NOT NULL,
    sale_id TEXT NOT NULL,
    lead_id TEXT NOT NULL,
    vehicle_id TEXT NOT NULL DEFAULT '',
    branch_id TEXT NOT NULL DEFAULT '',
    converting_exec_employee_id TEXT NOT NULL DEFAULT '',
    submitted_by_employee_id TEXT NOT NULL DEFAULT '',
    verified_by_employee_id TEXT NOT NULL DEFAULT '',
    verified_at TEXT,
    final_sale_value_paise INTEGER NOT NULL DEFAULT 0,
    discount_paise INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending_verification',
    created_at TEXT NOT NULL,
    PRIMARY KEY (client_id, sale_id),
    FOREIGN KEY (client_id, lead_id) REFERENCES sales_opportunities(client_id, lead_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS sales_conv_unique_active_lead
    ON sales_conversions (client_id, lead_id)
    WHERE status IN ('pending_verification', 'verified');

CREATE TABLE IF NOT EXISTS incentive_rules (
    client_id TEXT NOT NULL,
    rule_id TEXT NOT NULL,
    name TEXT NOT NULL,
    beneficiary_role TEXT NOT NULL,
    rule_type TEXT NOT NULL,
    fixed_amount_paise INTEGER NOT NULL DEFAULT 0,
    percentage_bps INTEGER NOT NULL DEFAULT 0,
    vehicle_id TEXT NOT NULL DEFAULT '',
    employee_id TEXT NOT NULL DEFAULT '',
    branch_manager_incentives_enabled INTEGER NOT NULL DEFAULT 0,
    branch_manager_can_view_amounts INTEGER NOT NULL DEFAULT 0,
    effective_from TEXT NOT NULL,
    effective_to TEXT,
    active INTEGER NOT NULL DEFAULT 1,
    created_by_employee_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    PRIMARY KEY (client_id, rule_id)
);

CREATE TABLE IF NOT EXISTS incentive_transactions (
    client_id TEXT NOT NULL,
    txn_id TEXT NOT NULL,
    sale_id TEXT NOT NULL,
    lead_id TEXT NOT NULL,
    entitlement_type TEXT NOT NULL,
    beneficiary_employee_id TEXT NOT NULL,
    beneficiary_role TEXT NOT NULL,
    rule_id TEXT NOT NULL DEFAULT '',
    rule_snapshot_json TEXT NOT NULL DEFAULT '{}',
    verified_sale_value_paise INTEGER NOT NULL DEFAULT 0,
    amount_paise INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending_approval',
    approved_by_employee_id TEXT NOT NULL DEFAULT '',
    approved_at TEXT,
    paid_by_employee_id TEXT NOT NULL DEFAULT '',
    paid_at TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY (client_id, txn_id),
    UNIQUE (client_id, sale_id, entitlement_type),
    FOREIGN KEY (client_id, sale_id) REFERENCES sales_conversions(client_id, sale_id),
    FOREIGN KEY (client_id, lead_id) REFERENCES sales_opportunities(client_id, lead_id)
);
CREATE INDEX IF NOT EXISTS inc_by_beneficiary
    ON incentive_transactions (client_id, beneficiary_employee_id, status);

CREATE TABLE IF NOT EXISTS notifications (
    client_id TEXT NOT NULL,
    notification_id TEXT NOT NULL,
    recipient_employee_id TEXT NOT NULL,
    recipient_role TEXT NOT NULL DEFAULT '',
    branch_id TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    entity_type TEXT NOT NULL DEFAULT '',
    entity_id TEXT NOT NULL DEFAULT '',
    is_read INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    PRIMARY KEY (client_id, notification_id)
);
CREATE INDEX IF NOT EXISTS notif_by_recipient
    ON notifications (client_id, recipient_employee_id, is_read, created_at DESC);

CREATE TABLE IF NOT EXISTS audit_logs (
    client_id TEXT NOT NULL,
    audit_id TEXT NOT NULL,
    actor_employee_id TEXT NOT NULL DEFAULT '',
    actor_name TEXT NOT NULL DEFAULT '',
    actor_role TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL,
    lead_id TEXT NOT NULL DEFAULT '',
    vehicle_id TEXT NOT NULL DEFAULT '',
    branch_id TEXT NOT NULL DEFAULT '',
    previous_value TEXT NOT NULL DEFAULT '',
    updated_value TEXT NOT NULL DEFAULT '',
    remarks TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    PRIMARY KEY (client_id, audit_id)
);
CREATE INDEX IF NOT EXISTS audit_by_client_ts
    ON audit_logs (client_id, created_at DESC);
CREATE INDEX IF NOT EXISTS audit_by_branch
    ON audit_logs (client_id, branch_id, created_at DESC);
"""


def _ensure_column(conn: sqlite3.Connection, table: str, col: str, ddl: str) -> None:
    cols = {r[1] for r in conn.execute(f'PRAGMA table_info("{table}")').fetchall()}
    if col not in cols:
        conn.execute(f'ALTER TABLE "{table}" ADD COLUMN {col} {ddl}')


def _add_v2_columns_and_indexes(conn: sqlite3.Connection) -> None:
    _ensure_column(conn, "customers", "customer_id", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "staff_users", "employee_id", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "staff_users", "branch_id", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "staff_users", "requires_branch_assignment", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "messages", "number_id", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "messages", "conversation_id", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "messages", "number_attribution_status", "TEXT NOT NULL DEFAULT 'unresolved'")
    _ensure_column(conn, "messages", "assignment_period_id", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "pending_actions", "number_id", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "pending_actions", "conversation_id", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "enquiries", "number_id", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "enquiries", "conversation_id", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "requirements", "number_id", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "requirements", "conversation_id", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "alerts", "number_id", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "alerts", "conversation_id", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "yard_cars", "branch_id", "TEXT NOT NULL DEFAULT ''")

    for idx_sql in (
        """CREATE INDEX IF NOT EXISTS msg_by_num_phone_ts
            ON messages (client_id, number_id, phone, ts DESC)""",
        """CREATE INDEX IF NOT EXISTS msg_by_conv_ts
            ON messages (client_id, conversation_id, ts DESC)""",
        """CREATE UNIQUE INDEX IF NOT EXISTS staff_emp_id_unique
            ON staff_users (client_id, employee_id) WHERE employee_id != ''""",
        """CREATE UNIQUE INDEX IF NOT EXISTS cust_id_unique
            ON customers (client_id, customer_id) WHERE customer_id != ''""",
    ):
        conn.execute(idx_sql)


def _stable_id(prefix: str, *parts: str) -> str:
    digest = hashlib.sha256(":".join(parts).encode()).hexdigest()[:16]
    return f"{prefix}_{digest}"


def run_v2_migrations(
    db_path: Path,
    *,
    clients_dir: Path | None = None,
    configured_numbers: dict[str, list[dict[str, Any]]] | None = None,
    configured_branches: dict[str, list[dict[str, Any]]] | None = None,
) -> MigrationReport:
    """Execute Phase 2 migrations transactionally and idempotently against db_path."""
    db_path = Path(db_path)
    report = MigrationReport()
    configs = load_all_clients(clients_dir) if clients_dir and clients_dir.exists() else {}

    conn = sqlite3.connect(str(db_path), timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 30000")
        conn.execute("BEGIN IMMEDIATE")

        for stmt in _V2_TABLES_SQL.split(";"):
            stmt = stmt.strip()
            if stmt:
                conn.execute(stmt)
        already = conn.execute(
            "SELECT 1 FROM schema_migrations WHERE version=?", (MIGRATION_VERSION,)
        ).fetchone()
        report.before_message_count = int(conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0])
        if already:
            report.already_applied = True
            report.after_message_count = report.before_message_count
            conn.execute("COMMIT")
            return report

        _add_v2_columns_and_indexes(conn)
        now_str = _now_iso()

        # Discover all tenants present in DB or client configs
        tenant_ids = set(configs.keys())
        for tbl in ("customers", "messages", "ratings", "staff_users", "yard_cars"):
            for r in conn.execute(f'SELECT DISTINCT client_id FROM "{tbl}"').fetchall():
                if r[0]:
                    tenant_ids.add(r[0])

        for cid in sorted(tenant_ids):
            cfg = configs.get(cid)
            # 1. Seed branches with stable branch_id
            branch_rows: list[tuple[str, bool, str | None]] = []
            if configured_branches and cid in configured_branches:
                for b in configured_branches[cid]:
                    branch_rows.append((b["name"], bool(b.get("is_main", False)), b.get("branch_id")))
            elif cfg:
                for b in cfg.organization.branches:
                    branch_rows.append((b.name, bool(b.is_main), None))
            seen_b_names = {b[0] for b in branch_rows}
            for tbl, col in (("staff_users", "showroom"), ("ratings", "showroom"), ("yard_cars", "branch")):
                for r in conn.execute(f'SELECT DISTINCT {col} FROM "{tbl}" WHERE client_id=? AND {col} IS NOT NULL AND {col}!=""', (cid,)).fetchall():
                    if r[0] not in seen_b_names:
                        seen_b_names.add(r[0])
                        branch_rows.append((r[0], False, None))

            branch_id_by_name: dict[str, str] = {}
            for b_name, is_main, explicit_bid in branch_rows:
                existing_b = conn.execute(
                    "SELECT branch_id FROM branches WHERE client_id=? AND name=?", (cid, b_name)
                ).fetchone()
                if existing_b:
                    bid = existing_b["branch_id"]
                else:
                    bid = explicit_bid or _stable_id("br", cid, b_name.lower())
                    conn.execute(
                        "INSERT INTO branches VALUES (?, ?, ?, ?, 1, ?, NULL)",
                        (cid, bid, b_name, 1 if is_main else 0, now_str),
                    )
                    report.branches_created += 1
                branch_id_by_name[b_name] = bid

            # Valid configured branch names (for sales_manager validation)
            valid_config_branches = (
                {b["name"] for b in configured_branches[cid]}
                if configured_branches and cid in configured_branches
                else ({b.name for b in cfg.organization.branches} if cfg else set(branch_id_by_name))
            )

            # Backfill yard_cars.branch_id
            for yc in conn.execute("SELECT car_id, branch FROM yard_cars WHERE client_id=?", (cid,)).fetchall():
                bid = branch_id_by_name.get(yc["branch"], "")
                if bid:
                    conn.execute(
                        "UPDATE yard_cars SET branch_id=? WHERE client_id=? AND car_id=?",
                        (bid, cid, yc["car_id"]),
                    )

            # 2. Seed WhatsApp accounts from config (and remember active number_ids)
            active_number_ids: set[str] = set()
            wa_specs: list[dict[str, Any]] = []
            if configured_numbers and cid in configured_numbers:
                wa_specs = list(configured_numbers[cid])
            elif cfg:
                if cfg.whatsapp.phone_number_id and cfg.whatsapp.phone_number_id != "not-set":
                    wa_specs.append({
                        "phone_number_id": cfg.whatsapp.phone_number_id,
                        "label": cfg.display_name,
                        "showroom": "",
                    })
                for n in cfg.whatsapp.numbers:
                    if n.phone_number_id != cfg.whatsapp.phone_number_id:
                        wa_specs.append({
                            "phone_number_id": n.phone_number_id,
                            "label": n.label,
                            "showroom": n.showroom or "",
                        })
            for spec in wa_specs:
                nid = spec.get("phone_number_id") or spec.get("number_id")
                if not nid:
                    continue
                active_number_ids.add(nid)
                bid = branch_id_by_name.get(spec.get("showroom") or spec.get("branch_name") or "", "")
                cur_wa = conn.execute(
                    "SELECT 1 FROM whatsapp_accounts WHERE client_id=? AND number_id=?", (cid, nid)
                ).fetchone()
                if not cur_wa:
                    conn.execute(
                        "INSERT INTO whatsapp_accounts VALUES (?, ?, ?, ?, ?, ?, 'active', ?, NULL)",
                        (cid, nid, nid, spec.get("display_phone", ""), spec.get("label", ""), bid, now_str),
                    )
                    report.whatsapp_accounts_seeded += 1

            # 3. Backfill staff_users.employee_id, branch_id, and safely consolidate sales_manager -> branch_manager
            emp_by_user: dict[str, sqlite3.Row] = {}
            staff_rows = conn.execute("SELECT * FROM staff_users WHERE client_id=?", (cid,)).fetchall()
            for su in staff_rows:
                emp_id = su["employee_id"] or _stable_id("emp", cid, su["username"])
                if not su["employee_id"]:
                    conn.execute(
                        "UPDATE staff_users SET employee_id=? WHERE client_id=? AND username=?",
                        (emp_id, cid, su["username"]),
                    )
                    report.staff_backfilled += 1
                showroom = (su["showroom"] or "").strip()
                bid = branch_id_by_name.get(showroom, "")
                if bid and not su["branch_id"]:
                    conn.execute(
                        "UPDATE staff_users SET branch_id=? WHERE client_id=? AND username=?",
                        (bid, cid, su["username"]),
                    )

                role = su["role"]
                if role == "boss":
                    conn.execute(
                        "UPDATE staff_users SET role='admin' WHERE client_id=? AND username=?",
                        (cid, su["username"]),
                    )
                elif role == "sales_manager":
                    hist_accepted = int(conn.execute(
                        "SELECT COUNT(*) FROM ratings WHERE client_id=? AND accepted_by=?", (cid, su["username"])
                    ).fetchone()[0])
                    hist_assigned = int(conn.execute(
                        "SELECT COUNT(*) FROM ratings WHERE client_id=? AND assigned_to=?", (cid, su["username"])
                    ).fetchone()[0])
                    bm_sections = json.dumps(["overview", "leads", "stock", "new_lead", "calls"])
                    bm_caps = json.dumps(["view", "edit", "call", "assign"])
                    has_valid_branch = bool(showroom and showroom in valid_config_branches)
                    if has_valid_branch:
                        conn.execute(
                            """UPDATE staff_users
                               SET role='branch_manager', branch_id=?, requires_branch_assignment=0,
                                   role_label='Branch Manager', allowed_sections=?, capabilities=?
                               WHERE client_id=? AND username=?""",
                            (bid, bm_sections, bm_caps, cid, su["username"]),
                        )
                        report.sales_managers_migrated.append({
                            "username": su["username"],
                            "employee_id": emp_id,
                            "branch": showroom,
                            "status": "migrated_to_branch_manager",
                            "historical_accepted": hist_accepted,
                            "historical_assigned": hist_assigned,
                        })
                    else:
                        conn.execute(
                            """UPDATE staff_users
                               SET role='branch_manager', active=0, branch_id='', showroom=NULL,
                                   requires_branch_assignment=1, role_label='Branch Manager',
                                   allowed_sections=?, capabilities=?
                               WHERE client_id=? AND username=?""",
                            (bm_sections, bm_caps, cid, su["username"]),
                        )
                        report.users_requiring_manual_branch_assignment.append({
                            "username": su["username"],
                            "employee_id": emp_id,
                            "previous_showroom": showroom or None,
                            "status": "disabled_requires_branch_assignment",
                            "historical_accepted": hist_accepted,
                            "historical_assigned": hist_assigned,
                        })

            for su in conn.execute("SELECT * FROM staff_users WHERE client_id=?", (cid,)).fetchall():
                emp_by_user[su["username"]] = su

            # 4. Backfill customers.customer_id
            cust_id_by_phone: dict[str, str] = {}
            for cu in conn.execute("SELECT phone, customer_id FROM customers WHERE client_id=?", (cid,)).fetchall():
                cid_val = cu["customer_id"] or _stable_id("cust", cid, cu["phone"])
                if not cu["customer_id"]:
                    conn.execute(
                        "UPDATE customers SET customer_id=? WHERE client_id=? AND phone=?",
                        (cid_val, cid, cu["phone"]),
                    )
                cust_id_by_phone[cu["phone"]] = cid_val

            # 5. Historical WhatsApp message reconstruction (fail-closed: default unresolved)
            msgs = conn.execute(
                "SELECT id, phone, meta, ts, direction, number_id, number_attribution_status FROM messages WHERE client_id=? ORDER BY ts ASC",
                (cid,),
            ).fetchall()
            meta_nums_by_phone: dict[str, set[str]] = {}
            parsed_meta_by_id: dict[str, tuple[str, bool, bool]] = {}
            for m in msgs:
                meta_nid = ""
                malformed = False
                conflicting_meta = False
                try:
                    raw_meta = json.loads(m["meta"]) if m["meta"] else {}
                    if isinstance(raw_meta, dict):
                        candidates = {
                            str(raw_meta.get(k) or "").strip()
                            for k in ("number_id", "phone_number_id", "display_number_id", "to_number_id")
                            if str(raw_meta.get(k) or "").strip()
                        }
                        if len(candidates) > 1:
                            conflicting_meta = True
                        elif len(candidates) == 1:
                            meta_nid = next(iter(candidates))
                    else:
                        malformed = True
                except Exception:
                    malformed = True
                    report.malformed_json_messages += 1
                parsed_meta_by_id[m["id"]] = (meta_nid, malformed, conflicting_meta)
                if meta_nid and not conflicting_meta:
                    meta_nums_by_phone.setdefault(m["phone"], set()).add(meta_nid)

            for phone, nids in meta_nums_by_phone.items():
                if len(nids) > 1:
                    report.conflicting_number_phones += 1

            conv_cache: dict[tuple[str, str], str] = {}
            for m in msgs:
                meta_nid, malformed, conflicting_meta = parsed_meta_by_id[m["id"]]
                if meta_nid and not malformed and not conflicting_meta:
                    resolved_nid = meta_nid
                    attr_status = "resolved"
                    if resolved_nid not in active_number_ids:
                        attr_status = "retired_number"
                        report.retired_number_messages += 1
                        ex_ret = conn.execute(
                            "SELECT 1 FROM whatsapp_accounts WHERE client_id=? AND number_id=?",
                            (cid, resolved_nid),
                        ).fetchone()
                        if not ex_ret:
                            conn.execute(
                                "INSERT INTO whatsapp_accounts VALUES (?, ?, ?, '', ?, '', 'retired', ?, NULL)",
                                (cid, resolved_nid, resolved_nid, f"Retired ({resolved_nid})", now_str),
                            )
                    report.messages_resolved += 1
                else:
                    # Missing, conflicting, or malformed metadata -> fail closed (Admin-only)
                    resolved_nid = UNRESOLVED_NUMBER_ID
                    attr_status = "conflicting" if conflicting_meta else "unresolved"
                    report.messages_unresolved += 1
                    # Their conversation needs an account row (Postgres enforces the foreign key, and the
                    # move tool's validator rejects orphans). A 'retired' placeholder can never send, and
                    # authz keeps UNRESOLVED_NUMBER_ID admin-only.
                    if not conn.execute(
                        "SELECT 1 FROM whatsapp_accounts WHERE client_id=? AND number_id=?",
                        (cid, UNRESOLVED_NUMBER_ID),
                    ).fetchone():
                        conn.execute(
                            "INSERT INTO whatsapp_accounts VALUES (?, ?, ?, '', ?, '', 'retired', ?, NULL)",
                            (cid, UNRESOLVED_NUMBER_ID, UNRESOLVED_NUMBER_ID,
                             "Unresolved number (admin only)", now_str),
                        )

                conv_key = (resolved_nid, m["phone"])
                if conv_key not in conv_cache:
                    ex_conv = conn.execute(
                        "SELECT conversation_id FROM whatsapp_conversations WHERE client_id=? AND number_id=? AND phone=?",
                        (cid, resolved_nid, m["phone"]),
                    ).fetchone()
                    if ex_conv:
                        conv_id = ex_conv["conversation_id"]
                    else:
                        conv_id = _stable_id("conv", cid, resolved_nid, m["phone"])
                        cust_row = conn.execute(
                            "SELECT bot_paused, paused_at, paused_reason, last_inbound_at, last_outbound_at, last_read_at, created_at FROM customers WHERE client_id=? AND phone=?",
                            (cid, m["phone"]),
                        ).fetchone()
                        c_id = cust_id_by_phone.get(m["phone"], "")
                        conn.execute(
                            """INSERT INTO whatsapp_conversations (
                                client_id, conversation_id, number_id, customer_id, phone,
                                bot_paused, paused_at, paused_reason, last_inbound_at,
                                last_outbound_at, last_read_at, attribution_status, created_at, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)""",
                            (
                                cid, conv_id, resolved_nid, c_id, m["phone"],
                                int(cust_row["bot_paused"]) if cust_row else 0,
                                cust_row["paused_at"] if cust_row else None,
                                cust_row["paused_reason"] if cust_row else None,
                                cust_row["last_inbound_at"] if cust_row else None,
                                cust_row["last_outbound_at"] if cust_row else None,
                                cust_row["last_read_at"] if cust_row else None,
                                attr_status,
                                cust_row["created_at"] if cust_row else m["ts"],
                            ),
                        )
                        report.conversations_reconstructed += 1
                    conv_cache[conv_key] = conv_id
                else:
                    conv_id = conv_cache[conv_key]

                conn.execute(
                    """UPDATE messages
                       SET number_id=?, conversation_id=?, number_attribution_status=?
                       WHERE client_id=? AND id=?""",
                    (resolved_nid, conv_id, attr_status, cid, m["id"]),
                )

            # 6. Backfill ratings -> canonical sales_opportunities + lead_assignments
            for r in conn.execute("SELECT * FROM ratings WHERE client_id=?", (cid,)).fetchall():
                ex_opp = conn.execute(
                    "SELECT lead_id FROM sales_opportunities WHERE client_id=? AND legacy_rating_phone=?",
                    (cid, r["phone"]),
                ).fetchone()
                if ex_opp:
                    continue
                lead_id = _stable_id("opp", cid, r["phone"], r["created_at"])
                c_id = cust_id_by_phone.get(r["phone"], "")
                bid = branch_id_by_name.get((r["showroom"] or "").strip(), "")
                fwd_user = r["forwarded_by"] or ""
                fwd_emp = emp_by_user.get(fwd_user)
                fwd_emp_id = fwd_emp["employee_id"] if fwd_emp else ""
                fwd_name = fwd_emp["name"] if fwd_emp else fwd_user
                fwd_phone = (fwd_emp["phone"] or "") if fwd_emp else ""
                ass_user = r["assigned_to"] or ""
                ass_emp = emp_by_user.get(ass_user)
                ass_emp_id = ass_emp["employee_id"] if ass_emp else ""

                # Determine source_number_id only if unambiguous in reconstructed conversations
                phone_convs = [nid for (nid, p) in conv_cache if p == r["phone"] and nid != UNRESOLVED_NUMBER_ID]
                src_nid = phone_convs[0] if len(phone_convs) == 1 else ""
                conv_id = conv_cache.get((src_nid, r["phone"]), "") if src_nid else ""
                status = _STAGE_TO_STATUS.get(r["stage"], "new_enquiry")
                veh_id = r["sold_car_id"] if "sold_car_id" in r.keys() else ""
                sale_id = r["sale_id"] if "sale_id" in r.keys() else ""

                conn.execute(
                    """INSERT INTO sales_opportunities (
                        client_id, lead_id, customer_id, phone, conversation_id, source_number_id,
                        vehicle_id, original_branch_id, branch_id,
                        original_mm_employee_id, original_mm_name, original_mm_phone,
                        forwarding_mm_employee_id, forwarding_mm_name, forwarding_mm_phone,
                        initial_exec_employee_id, current_exec_employee_id,
                        priority, status, requirements_text, conversation_summary, notes,
                        duplicate_of_lead_id, sale_id, legacy_rating_phone,
                        created_at, assigned_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?, ?, ?)""",
                    (
                        cid, lead_id, c_id, r["phone"], conv_id, src_nid,
                        veh_id, bid, bid,
                        fwd_emp_id, fwd_name, fwd_phone,
                        fwd_emp_id, fwd_name, fwd_phone,
                        ass_emp_id, ass_emp_id,
                        r["temp"], status, r["reason"], r["forward_note"] or "", "",
                        sale_id, r["phone"],
                        r["created_at"], r["accepted_at"] or r["updated_at"], r["updated_at"],
                    ),
                )
                report.opportunities_backfilled += 1
                if ass_emp_id or fwd_emp_id:
                    conn.execute(
                        """INSERT INTO lead_assignments VALUES (?, ?, ?, ?, ?, '', ?, ?, ?, ?, 'Legacy migration', ?)""",
                        (
                            cid, _stable_id("la", cid, lead_id), lead_id, veh_id, bid,
                            ass_emp_id, fwd_emp_id, fwd_emp_id, src_nid,
                            r["accepted_at"] or r["updated_at"] or r["created_at"],
                        ),
                    )
                    report.historical_lead_assignments_backfilled += 1

        checksum = hashlib.sha256(_V2_TABLES_SQL.encode()).hexdigest()[:16]
        conn.execute(
            "INSERT INTO schema_migrations VALUES (?, ?, ?, ?)",
            (MIGRATION_VERSION, MIGRATION_NAME, now_str, checksum),
        )
        report.after_message_count = int(conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0])
        if report.after_message_count != report.before_message_count:
            raise RuntimeError(
                f"Message count mismatch during migration: {report.before_message_count} -> {report.after_message_count}"
            )
        conn.execute("COMMIT")
        return report
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Phase 2 SQLite migrations safely.")
    parser.add_argument("--db", required=True, help="Path to SQLite database copy")
    parser.add_argument("--clients-dir", default="clients", help="Path to clients/ config directory")
    parser.add_argument("--backup-dir", default="", help="Optional backup directory before migrating")
    args = parser.parse_args()

    db_path = Path(args.db)
    if args.backup_dir:
        b = backup_and_verify(db_path, Path(args.backup_dir))
        print("Backup verified:", json.dumps(b, indent=2))
    rep = run_v2_migrations(db_path, clients_dir=Path(args.clients_dir))
    print("Migration report:", json.dumps(rep.__dict__, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
