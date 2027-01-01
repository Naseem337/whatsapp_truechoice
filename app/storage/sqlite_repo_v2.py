"""Phase 2/3 canonical CRM, WhatsApp isolation, and governance repository mixin."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

from app.dashboard.authz import UNRESOLVED_NUMBER_ID, AuthContext, AuthPolicy, normalize_role
from app.storage.models import new_id


class SchemaNotMigratedError(RuntimeError):
    """Raised when a Phase 2/3 canonical CRM operation is invoked on an unmigrated database."""


class DuplicateOpportunityError(ValueError):
    """Raised when an active opportunity for the same customer and vehicle already exists."""


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).isoformat() if dt.tzinfo else dt.replace(tzinfo=timezone.utc).isoformat()


def _stable_id(prefix: str, *parts: str) -> str:
    return f"{prefix}_{hashlib.sha256(':'.join(parts).encode()).hexdigest()[:16]}"


class SQLiteV2Mixin:
    """Mixin inherited by SQLiteRepository providing Phase 2/3 runtime persistence."""

    _connection: sqlite3.Connection
    _lock: Any

    def has_v2_schema(self) -> bool:
        with self._lock:
            has_mig = self._connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
            ).fetchone()
            if not has_mig:
                return False
            row = self._connection.execute(
                "SELECT 1 FROM schema_migrations WHERE version >= 2 LIMIT 1"
            ).fetchone()
            return row is not None

    def has_v3_schema(self) -> bool:
        with self._lock:
            has_mig = self._connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
            ).fetchone()
            if not has_mig:
                return False
            row = self._connection.execute(
                "SELECT 1 FROM schema_migrations WHERE version >= 3 LIMIT 1"
            ).fetchone()
            return row is not None

    def has_v4_schema(self) -> bool:
        with self._lock:
            has_mig = self._connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
            ).fetchone()
            if not has_mig:
                return False
            row = self._connection.execute(
                "SELECT 1 FROM schema_migrations WHERE version >= 4 LIMIT 1"
            ).fetchone()
            return row is not None

    def has_v11_schema(self) -> bool:
        with self._lock:
            has_mig = self._connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
            ).fetchone()
            if not has_mig:
                return False
            row = self._connection.execute(
                "SELECT 1 FROM schema_migrations WHERE version >= 11 LIMIT 1"
            ).fetchone()
            return row is not None

    def require_v11_schema(self) -> None:
        if not self.has_v11_schema():
            raise SchemaNotMigratedError("Phase 10 schema migration (v11) has not been applied.")

    def has_v12_schema(self) -> bool:
        with self._lock:
            has_mig = self._connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
            ).fetchone()
            if not has_mig:
                return False
            row = self._connection.execute(
                "SELECT 1 FROM schema_migrations WHERE version >= 12 LIMIT 1"
            ).fetchone()
            return row is not None

    def require_v12_schema(self) -> None:
        if not self.has_v12_schema():
            raise SchemaNotMigratedError("Phase 11 schema migration (v12) has not been applied.")

    def has_v10_schema(self) -> bool:
        with self._lock:
            has_mig = self._connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
            ).fetchone()
            if not has_mig:
                return False
            row = self._connection.execute(
                "SELECT 1 FROM schema_migrations WHERE version >= 10 LIMIT 1"
            ).fetchone()
            return row is not None

    def require_v10_schema(self) -> None:
        if not self.has_v10_schema():
            raise SchemaNotMigratedError("Phase 9A schema migration (v10) has not been applied.")

    def list_claimed_sold_vehicle_ids(self, client_id: str) -> set[str]:
        """Return vehicle IDs with an active canonical sale claim or yard_cars sold status."""
        sold: set[str] = set()
        with self._lock:
            if self._table_exists("inventory_sale_claims"):
                for r in self._connection.execute(
                    "SELECT vehicle_id FROM inventory_sale_claims WHERE client_id=? AND claim_status='active'",
                    (client_id,),
                ).fetchall():
                    vid = (r["vehicle_id"] or "").strip()
                    if vid:
                        sold.add(vid)
                        if vid.startswith("yard:"):
                            sold.add(vid[5:])
            if self._table_exists("yard_cars"):
                for r in self._connection.execute(
                    "SELECT car_id FROM yard_cars WHERE client_id=? AND LOWER(status)='sold'",
                    (client_id,),
                ).fetchall():
                    cid_car = (r["car_id"] or "").strip()
                    if cid_car:
                        sold.add(cid_car)
                        sold.add(f"yard:{cid_car}")
        return sold

    def has_v9_schema(self) -> bool:
        with self._lock:
            has_mig = self._connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
            ).fetchone()
            if not has_mig:
                return False
            row = self._connection.execute(
                "SELECT 1 FROM schema_migrations WHERE version >= 9 LIMIT 1"
            ).fetchone()
            return row is not None

    def require_v9_schema(self) -> None:
        if not self.has_v9_schema():
            raise SchemaNotMigratedError("Phase 8 schema migration (v9) has not been applied.")

    def has_v8_schema(self) -> bool:
        with self._lock:
            has_mig = self._connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
            ).fetchone()
            if not has_mig:
                return False
            row = self._connection.execute(
                "SELECT 1 FROM schema_migrations WHERE version >= 8 LIMIT 1"
            ).fetchone()
            return row is not None

    def require_v8_schema(self) -> None:
        if not self.has_v8_schema():
            raise SchemaNotMigratedError("Phase 7 schema migration (v8) has not been applied.")

    def has_v7_schema(self) -> bool:
        with self._lock:
            has_mig = self._connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
            ).fetchone()
            if not has_mig:
                return False
            row = self._connection.execute(
                "SELECT 1 FROM schema_migrations WHERE version >= 7 LIMIT 1"
            ).fetchone()
            return row is not None

    def require_v7_schema(self) -> None:
        if not self.has_v7_schema():
            raise SchemaNotMigratedError("Phase 5.1 schema migration (v7) has not been applied.")

    def has_v6_schema(self) -> bool:
        with self._lock:
            has_mig = self._connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
            ).fetchone()
            if not has_mig:
                return False
            row = self._connection.execute(
                "SELECT 1 FROM schema_migrations WHERE version >= 6 LIMIT 1"
            ).fetchone()
            return row is not None

    def require_v6_schema(self) -> None:
        if not self.has_v6_schema():
            raise SchemaNotMigratedError("Phase 4.2 schema migration (v6) has not been applied.")

    def has_v5_schema(self) -> bool:
        with self._lock:
            has_mig = self._connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
            ).fetchone()
            if not has_mig:
                return False
            row = self._connection.execute(
                "SELECT 1 FROM schema_migrations WHERE version >= 5 LIMIT 1"
            ).fetchone()
            return row is not None

    def require_v5_schema(self) -> None:
        if not self.has_v5_schema():
            raise SchemaNotMigratedError(
                "Database has not been migrated to v5 schema; run explicit v5 migration first."
            )

    def require_v4_schema(self) -> None:
        if not self.has_v4_schema():
            raise SchemaNotMigratedError(
                "Database has not been migrated to v4 schema; run explicit v4 migration first."
            )

    def require_v2_schema(self) -> None:
        if not self.has_v2_schema():
            raise SchemaNotMigratedError(
                "Database has not been migrated to v2/v3 schema; run explicit migration before enabling canonical CRM."
            )

    def require_v3_schema(self) -> None:
        if not self.has_v3_schema():
            raise SchemaNotMigratedError(
                "Database has not been migrated to v3 schema; run explicit v3 migration first."
            )

    def _table_exists(self, table: str) -> bool:
        row = self._connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
        return row is not None

    def _table_has_col(self, table: str, col: str) -> bool:
        cols = {r[1] for r in self._connection.execute(f'PRAGMA table_info("{table}")').fetchall()}
        return col in cols

    def list_opportunity_exec_ids_for_phone(self, client_id: str, phone: str) -> list[str]:
        """Return current_exec_employee_id values for all sales opportunities matching phone."""
        with self._lock:
            rows = self._connection.execute(
                "SELECT current_exec_employee_id FROM sales_opportunities WHERE client_id=? AND phone=?",
                (client_id, phone),
            ).fetchall()
            return [row["current_exec_employee_id"] or "" for row in rows]

    # --- Auth version & session invalidation ---

    def get_auth_version(self, client_id: str, username: str) -> int:
        with self._lock:
            if username == "admin":
                row = self._connection.execute(
                    "SELECT value FROM client_settings WHERE client_id=? AND key='admin_auth_version'",
                    (client_id,),
                ).fetchone()
                return int(row["value"]) if row and str(row["value"]).isdigit() else 1
            if not self._table_has_col("staff_users", "auth_version"):
                return 1
            row = self._connection.execute(
                "SELECT auth_version FROM staff_users WHERE client_id=? AND username=?",
                (client_id, username),
            ).fetchone()
            return int(row["auth_version"]) if row else 1

    def bump_auth_version(self, client_id: str, username: str) -> int:
        with self._lock:
            if username == "admin":
                cur = self.get_auth_version(client_id, "admin") + 1
                now_str = datetime.now(timezone.utc).isoformat()
                self._connection.execute(
                    """INSERT INTO client_settings (client_id, key, value, updated_at) VALUES (?, 'admin_auth_version', ?, ?)
                       ON CONFLICT (client_id, key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at""",
                    (client_id, str(cur), now_str),
                )
                self._connection.commit()
                return cur
            if not self._table_has_col("staff_users", "auth_version"):
                return 1
            self._connection.execute(
                "UPDATE staff_users SET auth_version = COALESCE(auth_version, 1) + 1 WHERE client_id=? AND username=?",
                (client_id, username),
            )
            self._connection.commit()
            return self.get_auth_version(client_id, username)

    # --- Branches ---

    def ensure_branch(self, client_id: str, name: str, *, is_main: bool = False, branch_id: str = "") -> dict[str, Any]:
        self.require_v2_schema()
        now_str = datetime.now(timezone.utc).isoformat()
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM branches WHERE client_id=? AND LOWER(name)=LOWER(?)",
                (client_id, name.strip()),
            ).fetchone()
            if row:
                return dict(row)
            bid = branch_id or _stable_id("br", client_id, name.strip().lower())
            self._connection.execute(
                "INSERT INTO branches VALUES (?, ?, ?, ?, 1, ?, NULL)",
                (client_id, bid, name.strip(), 1 if is_main else 0, now_str),
            )
            self._connection.commit()
            return dict(
                self._connection.execute(
                    "SELECT * FROM branches WHERE client_id=? AND branch_id=?", (client_id, bid)
                ).fetchone()
            )

    def list_branches(self, client_id: str) -> list[dict[str, Any]]:
        if not self.has_v2_schema():
            return []
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM branches WHERE client_id=? AND active=1 ORDER BY is_main DESC, name ASC",
                (client_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    # --- WhatsApp accounts & assignment periods ---

    def get_assigned_number_ids(self, client_id: str, *, username: str = "", employee_id: str = "") -> list[str]:
        if not self.has_v2_schema():
            return []
        with self._lock:
            if employee_id:
                rows = self._connection.execute(
                    """SELECT DISTINCT number_id FROM whatsapp_number_assignments
                       WHERE client_id=? AND employee_id=? AND ended_at IS NULL""",
                    (client_id, employee_id),
                ).fetchall()
            else:
                rows = self._connection.execute(
                    """SELECT DISTINCT number_id FROM whatsapp_number_assignments
                       WHERE client_id=? AND username=? AND ended_at IS NULL""",
                    (client_id, username),
                ).fetchall()
            return [r["number_id"] for r in rows]

    def upsert_whatsapp_account(
        self,
        client_id: str,
        number_id: str,
        *,
        phone_number_id: str = "",
        display_phone: str = "",
        label: str = "",
        branch_id: str = "",
        status: str = "active",
    ) -> dict[str, Any]:
        """Same as PostgresRepository.upsert_whatsapp_account."""
        self.require_v2_schema()
        ts = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._connection.execute(
                """INSERT INTO whatsapp_accounts (
                    client_id, number_id, phone_number_id, display_phone, label, branch_id, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (client_id, number_id) DO UPDATE SET
                    phone_number_id=excluded.phone_number_id, display_phone=excluded.display_phone,
                    label=excluded.label, branch_id=excluded.branch_id, status=excluded.status,
                    updated_at=excluded.updated_at""",
                (client_id, number_id, phone_number_id or number_id, display_phone, label, branch_id, status, ts, ts),
            )
            self._connection.commit()
            row = self._connection.execute(
                "SELECT * FROM whatsapp_accounts WHERE client_id=? AND number_id=?", (client_id, number_id),
            ).fetchone()
        return dict(row)

    def list_whatsapp_accounts(self, client_id: str, ctx: AuthContext | None = None) -> list[dict[str, Any]]:
        if not self.has_v2_schema():
            return []
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM whatsapp_accounts WHERE client_id=? ORDER BY status ASC, label ASC",
                (client_id,),
            ).fetchall()
        items = [dict(r) for r in rows]
        if ctx is None:
            return items
        return [it for it in items if AuthPolicy.can_access_whatsapp_inbox(ctx, client_id, it["number_id"])]

    def list_whatsapp_assignment_periods(self, client_id: str, number_id: str | None = None) -> list[dict[str, Any]]:
        if not self.has_v2_schema():
            return []
        sql = "SELECT * FROM whatsapp_number_assignments WHERE client_id=?"
        params: list[Any] = [client_id]
        if number_id:
            sql += " AND number_id=?"
            params.append(number_id)
        sql += " ORDER BY started_at ASC"
        with self._lock:
            return [dict(r) for r in self._connection.execute(sql, tuple(params)).fetchall()]

    def assign_whatsapp_number(
        self,
        client_id: str,
        number_id: str,
        *,
        employee_id: str,
        username: str,
        authorized_by_employee_id: str,
        allow_historical_handover: bool = False,
        at: datetime | None = None,
    ) -> str:
        """Close any active assignment period for number_id, start a new one, and bump affected auth_versions."""
        self.require_v2_schema()
        ts = _iso(at) or datetime.now(timezone.utc).isoformat()
        assign_id = f"waa_{new_id()}"
        prev_usernames: list[str] = []
        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                prev_rows = self._connection.execute(
                    "SELECT username FROM whatsapp_number_assignments WHERE client_id=? AND number_id=? AND ended_at IS NULL",
                    (client_id, number_id),
                ).fetchall()
                prev_usernames = [r["username"] for r in prev_rows if r["username"]]
                self._connection.execute(
                    "UPDATE whatsapp_number_assignments SET ended_at=? WHERE client_id=? AND number_id=? AND ended_at IS NULL",
                    (ts, client_id, number_id),
                )
                self._connection.execute(
                    """INSERT INTO whatsapp_number_assignments (
                        client_id, assignment_id, number_id, employee_id, username,
                        authorized_by_employee_id, started_at, ended_at, allow_historical_handover
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?)""",
                    (
                        client_id,
                        assign_id,
                        number_id,
                        employee_id,
                        username,
                        authorized_by_employee_id,
                        ts,
                        1 if allow_historical_handover else 0,
                    ),
                )
                if self._table_has_col("staff_users", "auth_version"):
                    for uname in set(prev_usernames + [username]):
                        self._connection.execute(
                            "UPDATE staff_users SET auth_version = COALESCE(auth_version, 1) + 1 WHERE client_id=? AND username=?",
                            (client_id, uname),
                        )
                self._connection.commit()
            except Exception:
                self._connection.rollback()
                raise
        return assign_id

    # --- Conversation isolation (client_id, number_id, phone) ---

    def get_or_create_conversation(
        self,
        client_id: str,
        number_id: str,
        phone: str,
        now: datetime,
    ) -> dict[str, Any]:
        self.require_v2_schema()
        if not number_id or number_id == UNRESOLVED_NUMBER_ID:
            raise ValueError(f"Invalid number_id for conversation: {number_id!r}")
        now_str = _iso(now)
        conv_id = _stable_id("conv", client_id, number_id, phone)
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM whatsapp_conversations WHERE client_id=? AND number_id=? AND phone=?",
                (client_id, number_id, phone),
            ).fetchone()
            if row:
                return dict(row)
            # Ensure whatsapp_accounts FK target exists for active configured numbers
            wa_row = self._connection.execute(
                "SELECT 1 FROM whatsapp_accounts WHERE client_id=? AND number_id=?",
                (client_id, number_id),
            ).fetchone()
            if not wa_row:
                self._connection.execute(
                    "INSERT INTO whatsapp_accounts VALUES (?, ?, ?, '', ?, '', 'active', ?, NULL)",
                    (client_id, number_id, number_id, number_id, now_str),
                )
            cu_row = self._connection.execute(
                "SELECT customer_id FROM customers WHERE client_id=? AND phone=?",
                (client_id, phone),
            ).fetchone()
            cust_id = (cu_row["customer_id"] if cu_row and cu_row["customer_id"] else _stable_id("cust", client_id, phone))
            self._connection.execute(
                """INSERT INTO whatsapp_conversations (
                    client_id, conversation_id, number_id, customer_id, phone,
                    bot_paused, paused_at, paused_reason, last_inbound_at, last_outbound_at,
                    last_read_at, attribution_status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 0, NULL, NULL, ?, NULL, NULL, 'resolved', ?, ?)""",
                (client_id, conv_id, number_id, cust_id, phone, now_str, now_str, now_str),
            )
            self._connection.commit()
            return dict(
                self._connection.execute(
                    "SELECT * FROM whatsapp_conversations WHERE client_id=? AND conversation_id=?",
                    (client_id, conv_id),
                ).fetchone()
            )

    def set_conversation_paused(
        self,
        client_id: str,
        number_id: str,
        phone: str,
        paused: bool,
        at: datetime,
        reason: str | None = None,
    ) -> None:
        self.require_v2_schema()
        conv = self.get_or_create_conversation(client_id, number_id, phone, at)
        ts = _iso(at)
        with self._lock:
            self._connection.execute(
                """UPDATE whatsapp_conversations
                   SET bot_paused=?, paused_at=?, paused_reason=?, updated_at=?
                   WHERE client_id=? AND conversation_id=?""",
                (1 if paused else 0, ts if paused else None, reason if paused else None, ts, client_id, conv["conversation_id"]),
            )
            self._connection.commit()

    def list_conversations_scoped(self, ctx: AuthContext, client_id: str) -> list[dict[str, Any]]:
        if not AuthPolicy.can_access_tenant(ctx, client_id) or not self.has_v2_schema():
            return []
        if ctx.role not in ("admin", "marketing_manager"):
            return []
        with self._lock:
            if ctx.role == "admin":
                rows = self._connection.execute(
                    "SELECT * FROM whatsapp_conversations WHERE client_id=? ORDER BY COALESCE(last_inbound_at, created_at) DESC",
                    (client_id,),
                ).fetchall()
                return [dict(r) for r in rows]
            if not ctx.assigned_number_ids:
                return []
            placeholders = ",".join("?" for _ in ctx.assigned_number_ids)
            rows = self._connection.execute(
                f"""SELECT * FROM whatsapp_conversations
                    WHERE client_id=? AND number_id IN ({placeholders})
                    ORDER BY COALESCE(last_inbound_at, created_at) DESC""",
                (client_id, *sorted(ctx.assigned_number_ids)),
            ).fetchall()
            return [dict(r) for r in rows]

    # --- Canonical sales_opportunities & lead assignments ---

    def create_sales_opportunity(
        self,
        *,
        client_id: str,
        phone: str,
        source_number_id: str = "",
        conversation_id: str = "",
        vehicle_id: str = "",
        branch_id: str = "",
        original_mm_employee_id: str = "",
        original_mm_name: str = "",
        original_mm_phone: str = "",
        priority: str = "cold",
        status: str = "new_enquiry",
        requirements_text: str = "",
        conversation_summary: str = "",
        notes: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        self.require_v2_schema()
        lead_id = f"opp_{new_id()}"
        ts = _iso(now) or datetime.now(timezone.utc).isoformat()
        with self._lock:
            cu_row = self._connection.execute(
                "SELECT customer_id FROM customers WHERE client_id=? AND phone=?",
                (client_id, phone),
            ).fetchone()
            cust_id = cu_row["customer_id"] if cu_row and cu_row["customer_id"] else _stable_id("cust", client_id, phone)
            self._connection.execute(
                """INSERT INTO sales_opportunities (
                    client_id, lead_id, customer_id, phone, conversation_id, source_number_id,
                    vehicle_id, original_branch_id, branch_id,
                    original_mm_employee_id, original_mm_name, original_mm_phone,
                    forwarding_mm_employee_id, forwarding_mm_name, forwarding_mm_phone,
                    initial_exec_employee_id, current_exec_employee_id,
                    priority, status, requirements_text, conversation_summary, notes,
                    duplicate_of_lead_id, sale_id, legacy_rating_phone,
                    created_at, assigned_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', '', ?, ?, ?, ?, ?, '', '', '', ?, NULL, ?)""",
                (
                    client_id,
                    lead_id,
                    cust_id,
                    phone,
                    conversation_id,
                    source_number_id,
                    vehicle_id,
                    branch_id,
                    branch_id,
                    original_mm_employee_id,
                    original_mm_name,
                    original_mm_phone,
                    original_mm_employee_id,
                    original_mm_name,
                    original_mm_phone,
                    priority,
                    status,
                    requirements_text,
                    conversation_summary,
                    notes,
                    ts,
                    ts,
                ),
            )
            self._connection.commit()
            return dict(
                self._connection.execute(
                    "SELECT * FROM sales_opportunities WHERE client_id=? AND lead_id=?",
                    (client_id, lead_id),
                ).fetchone()
            )

    def get_sales_opportunity(self, client_id: str, lead_id: str, *, ctx: AuthContext | None = None) -> dict[str, Any] | None:
        if not self.has_v2_schema():
            return None
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM sales_opportunities WHERE client_id=? AND lead_id=?",
                (client_id, lead_id),
            ).fetchone()
        if not row:
            return None
        rec = dict(row)
        if ctx is not None and not AuthPolicy.can_view_lead(ctx, rec):
            return None
        return rec

    def list_sales_opportunities(self, ctx: AuthContext, client_id: str) -> list[dict[str, Any]]:
        if not AuthPolicy.can_access_tenant(ctx, client_id) or not self.has_v2_schema():
            return []
        with self._lock:
            if ctx.role == "admin":
                rows = self._connection.execute(
                    "SELECT * FROM sales_opportunities WHERE client_id=? ORDER BY created_at DESC",
                    (client_id,),
                ).fetchall()
            elif ctx.role == "marketing_manager":
                if not ctx.employee_id:
                    return []
                rows = self._connection.execute(
                    """SELECT * FROM sales_opportunities
                       WHERE client_id=? AND (original_mm_employee_id=? OR forwarding_mm_employee_id=?)
                       ORDER BY created_at DESC""",
                    (client_id, ctx.employee_id, ctx.employee_id),
                ).fetchall()
            elif ctx.role == "branch_manager":
                if not ctx.has_valid_branch:
                    return []
                rows = self._connection.execute(
                    "SELECT * FROM sales_opportunities WHERE client_id=? AND branch_id=? ORDER BY created_at DESC",
                    (client_id, ctx.branch_id),
                ).fetchall()
            elif ctx.role == "sales_executive":
                if not ctx.employee_id:
                    return []
                rows = self._connection.execute(
                    "SELECT * FROM sales_opportunities WHERE client_id=? AND current_exec_employee_id=? ORDER BY created_at DESC",
                    (client_id, ctx.employee_id),
                ).fetchall()
            else:
                return []
        return [dict(r) for r in rows]

    def assign_sales_opportunity(
        self,
        ctx: AuthContext,
        *,
        client_id: str,
        lead_id: str,
        vehicle_id: str,
        target_exec_username: str,
        reason: str = "",
        idempotency_key: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Atomically validate vehicle branch, target exec branch, and assign/reassign lead."""
        self.require_v2_schema()
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Tenant access denied")
        ts = _iso(now) or datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                if idempotency_key:
                    dup = self._connection.execute(
                        "SELECT 1 FROM audit_logs WHERE client_id=? AND action='lead.assign' AND updated_value LIKE ?",
                        (client_id, f'%"idempotency_key": "{idempotency_key}"%'),
                    ).fetchone()
                    if dup:
                        existing = self._connection.execute(
                            "SELECT * FROM sales_opportunities WHERE client_id=? AND lead_id=?",
                            (client_id, lead_id),
                        ).fetchone()
                        self._connection.commit()
                        return dict(existing)

                lead_row = self._connection.execute(
                    "SELECT * FROM sales_opportunities WHERE client_id=? AND lead_id=?",
                    (client_id, lead_id),
                ).fetchone()
                if not lead_row:
                    raise ValueError("Lead not found")
                lead_dict = dict(lead_row)
                if lead_dict["status"] in ("sold", "converted_sold", "sale_pending_verification", "sale_rejected") or lead_dict.get("sale_verification_status") in ("pending_verification", "rejected", "verified"):
                    raise PermissionError("Cannot reassign an opportunity with a submitted or verified sale")

                # Resolve authoritative vehicle branch from yard_cars when present
                v_branch_id = lead_dict["branch_id"]
                v_branch_name = ""
                if vehicle_id:
                    car_row = self._connection.execute(
                        "SELECT branch, branch_id FROM yard_cars WHERE client_id=? AND car_id=?",
                        (client_id, vehicle_id),
                    ).fetchone()
                    if car_row:
                        v_branch_name = car_row["branch"] or ""
                        v_branch_id = car_row["branch_id"] or ""
                        if not v_branch_id and v_branch_name:
                            br_row = self._connection.execute(
                                "SELECT branch_id FROM branches WHERE client_id=? AND LOWER(name)=LOWER(?)",
                                (client_id, v_branch_name),
                            ).fetchone()
                            if br_row:
                                v_branch_id = br_row["branch_id"]

                exec_row = self._connection.execute(
                    "SELECT * FROM staff_users WHERE client_id=? AND username=?",
                    (client_id, target_exec_username),
                ).fetchone()
                if not exec_row or not bool(exec_row["active"]):
                    raise PermissionError("Target sales executive is inactive or missing")
                exec_branch_id = exec_row["branch_id"] if "branch_id" in exec_row.keys() else ""
                exec_branch_name = exec_row["showroom"] or ""
                exec_emp_id = exec_row["employee_id"] if "employee_id" in exec_row.keys() else ""

                is_reassignment = bool(lead_dict.get("current_exec_employee_id"))
                allowed = (
                    AuthPolicy.can_reassign_lead(
                        ctx,
                        lead_dict,
                        target_exec_active=bool(exec_row["active"]),
                        target_exec_branch_id=exec_branch_id,
                        target_exec_branch_name=exec_branch_name,
                    )
                    if is_reassignment
                    else AuthPolicy.can_assign_lead(
                        ctx,
                        client_id=client_id,
                        vehicle_branch_id=v_branch_id,
                        vehicle_branch_name=v_branch_name,
                        target_exec_active=bool(exec_row["active"]),
                        target_exec_branch_id=exec_branch_id,
                        target_exec_branch_name=exec_branch_name,
                    )
                )
                if not allowed:
                    raise PermissionError("Assignment not authorized for this branch/executive")

                prev_exec = lead_dict["current_exec_employee_id"]
                init_exec = lead_dict["initial_exec_employee_id"] or exec_emp_id
                new_status = "assigned" if lead_dict["status"] in ("new_enquiry", "qualified") else lead_dict["status"]
                eff_branch_id = v_branch_id or exec_branch_id

                # Preserve original_mm attribution; never overwrite it
                orig_mm_id = lead_dict["original_mm_employee_id"] or (ctx.employee_id if ctx.role == "marketing_manager" else "")
                orig_mm_name = lead_dict["original_mm_name"] or (ctx.username if ctx.role == "marketing_manager" else "")

                self._connection.execute(
                    """UPDATE sales_opportunities
                       SET vehicle_id=?, branch_id=?, initial_exec_employee_id=?, current_exec_employee_id=?,
                           original_mm_employee_id=?, original_mm_name=?,
                           status=?, assigned_at=COALESCE(assigned_at, ?), updated_at=?
                       WHERE client_id=? AND lead_id=?""",
                    (
                        vehicle_id or lead_dict["vehicle_id"],
                        eff_branch_id,
                        init_exec,
                        exec_emp_id,
                        orig_mm_id,
                        orig_mm_name,
                        new_status,
                        ts,
                        ts,
                        client_id,
                        lead_id,
                    ),
                )
                self._connection.execute(
                    """INSERT INTO lead_assignments VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        client_id,
                        f"la_{new_id()}",
                        lead_id,
                        vehicle_id or lead_dict["vehicle_id"],
                        eff_branch_id,
                        prev_exec,
                        exec_emp_id,
                        ctx.employee_id,
                        orig_mm_id,
                        lead_dict["source_number_id"],
                        reason,
                        ts,
                    ),
                )
                self._connection.execute(
                    """INSERT INTO lead_status_history VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        client_id,
                        f"lsh_{new_id()}",
                        lead_id,
                        lead_dict["status"],
                        new_status,
                        ctx.employee_id,
                        ctx.username,
                        ctx.role,
                        eff_branch_id,
                        reason or f"Assigned to {target_exec_username}",
                        ts,
                    ),
                )
                # Phase 7 / Phase 8: automatic pending follow-up transfer + preserve appointments for BM review
                if prev_exec and prev_exec != exec_emp_id:
                    if self._table_exists("opportunity_followups"):
                        if self._table_exists("followup_transfer_history"):
                            pend_fus = [
                                dict(r)
                                for r in self._connection.execute(
                                    "SELECT followup_id, owner_employee_id FROM opportunity_followups WHERE client_id=? AND lead_id=? AND status='pending' AND owner_employee_id!=?",
                                    (client_id, lead_id, exec_emp_id),
                                ).fetchall()
                            ]
                            for pf in pend_fus:
                                self._connection.execute(
                                    "UPDATE opportunity_followups SET owner_employee_id=?, needs_bm_review=0, updated_at=? WHERE client_id=? AND followup_id=?",
                                    (exec_emp_id, ts, client_id, pf["followup_id"]),
                                )
                                self._connection.execute(
                                    """INSERT INTO followup_transfer_history (
                                        client_id, transfer_id, followup_id, lead_id, assignment_id,
                                        from_exec_employee_id, to_exec_employee_id, transferred_by_employee_id, created_at
                                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                                    (
                                        client_id, f"fth_{new_id()}", pf["followup_id"], lead_id,
                                        "", pf["owner_employee_id"], exec_emp_id, ctx.employee_id, ts,
                                    ),
                                )
                            if pend_fus and exec_emp_id:
                                self._connection.execute(
                                    """INSERT INTO notifications (
                                        client_id, notification_id, recipient_employee_id, recipient_role,
                                        branch_id, kind, title, body, entity_type, entity_id, is_read, created_at
                                    ) VALUES (?, ?, ?, 'sales_executive', ?, 'followup_transferred', 'Follow-ups transferred', ?, 'sales_opportunity', ?, 0, ?)""",
                                    (client_id, f"ntf_{new_id()}", exec_emp_id, eff_branch_id, f"{len(pend_fus)} pending follow-up(s) transferred to you for {lead_id}", lead_id, ts),
                                )
                        else:
                            self._connection.execute(
                                "UPDATE opportunity_followups SET needs_bm_review=1, updated_at=? WHERE client_id=? AND lead_id=? AND status='pending'",
                                (ts, client_id, lead_id),
                            )
                    if self._table_exists("opportunity_appointments"):
                        self._connection.execute(
                            "UPDATE opportunity_appointments SET needs_bm_review=1, updated_at=? WHERE client_id=? AND lead_id=? AND status='scheduled'",
                            (ts, client_id, lead_id),
                        )
                    if self._table_exists("sales_support_requests") and self._table_has_col("sales_support_requests", "current_exec_employee_id"):
                        self._connection.execute(
                            "UPDATE sales_support_requests SET current_exec_employee_id=?, updated_at=? WHERE client_id=? AND lead_id=? AND status NOT IN ('resolved', 'cancelled')",
                            (exec_emp_id, ts, client_id, lead_id),
                        )
                if self._table_exists("opportunity_activities"):
                    act_summary = f"Reassigned to {target_exec_username}" if prev_exec else f"Assigned to {target_exec_username}"
                    if reason:
                        act_summary += f" ({reason})"
                    self._connection.execute(
                        """INSERT INTO opportunity_activities (
                            client_id, activity_id, lead_id, branch_id, actor_employee_id, actor_username,
                            actor_name, actor_role, actor_source, activity_type, summary, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'human', 'lifecycle', ?, ?)""",
                        (
                            client_id, f"act_{new_id()}", lead_id, eff_branch_id, ctx.employee_id, ctx.username,
                            ctx.username, ctx.role, act_summary, ts,
                        ),
                    )
                # Notify target executive
                if exec_emp_id:
                    self._connection.execute(
                        """INSERT INTO notifications (
                            client_id, notification_id, recipient_employee_id, recipient_role,
                            branch_id, kind, title, body, entity_type, entity_id, is_read, created_at
                        ) VALUES (?, ?, ?, 'sales_executive', ?, 'lead_assigned', 'Lead assigned', ?, 'sales_opportunity', ?, 0, ?)""",
                        (client_id, f"ntf_{new_id()}", exec_emp_id, eff_branch_id, f"Lead {lead_id} assigned to you", lead_id, ts),
                    )
                # Audit log
                self._connection.execute(
                    """INSERT INTO audit_logs (
                        client_id, audit_id, actor_employee_id, actor_name, actor_role,
                        action, lead_id, vehicle_id, branch_id, previous_value, updated_value, remarks, created_at
                    ) VALUES (?, ?, ?, ?, ?, 'lead.assign', ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        client_id,
                        f"aud_{new_id()}",
                        ctx.employee_id,
                        ctx.username,
                        ctx.role,
                        lead_id,
                        vehicle_id or lead_dict["vehicle_id"],
                        eff_branch_id,
                        prev_exec,
                        json.dumps({"to_exec": exec_emp_id, "branch_id": eff_branch_id, "idempotency_key": idempotency_key}),
                        reason,
                        ts,
                    ),
                )
                self._connection.commit()
                return dict(
                    self._connection.execute(
                        "SELECT * FROM sales_opportunities WHERE client_id=? AND lead_id=?",
                        (client_id, lead_id),
                    ).fetchone()
                )
            except Exception:
                self._connection.rollback()
                raise

    # --- Notifications, support requests, incentives, audit logs (scoped) ---

    def list_notifications_scoped(self, ctx: AuthContext, client_id: str) -> list[dict[str, Any]]:
        if not AuthPolicy.can_access_tenant(ctx, client_id) or not self.has_v2_schema():
            return []
        with self._lock:
            if ctx.role == "admin":
                rows = self._connection.execute(
                    "SELECT * FROM notifications WHERE client_id=? ORDER BY created_at DESC", (client_id,)
                ).fetchall()
            elif ctx.employee_id:
                rows = self._connection.execute(
                    "SELECT * FROM notifications WHERE client_id=? AND recipient_employee_id=? ORDER BY created_at DESC",
                    (client_id, ctx.employee_id),
                ).fetchall()
            else:
                return []
        return [dict(r) for r in rows]

    def list_sales_support_requests_scoped(self, ctx: AuthContext, client_id: str) -> list[dict[str, Any]]:
        if not AuthPolicy.can_access_tenant(ctx, client_id) or not self.has_v2_schema():
            return []
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM sales_support_requests WHERE client_id=? ORDER BY created_at DESC", (client_id,)
            ).fetchall()
        return [dict(r) for r in rows if AuthPolicy.can_access_sales_support(ctx, r)]

    def list_incentives_scoped(self, ctx: AuthContext, client_id: str) -> list[dict[str, Any]]:
        if not AuthPolicy.can_access_tenant(ctx, client_id) or not self.has_v2_schema():
            return []
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM incentive_transactions WHERE client_id=? ORDER BY created_at DESC", (client_id,)
            ).fetchall()
        return [dict(r) for r in rows if AuthPolicy.can_view_incentive(ctx, r)]

    def list_audit_logs_scoped(self, ctx: AuthContext, client_id: str, limit: int = 100) -> list[dict[str, Any]]:
        if not AuthPolicy.can_view_audit_logs(ctx, client_id) or not self.has_v2_schema():
            return []
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM audit_logs WHERE client_id=? ORDER BY created_at DESC LIMIT ?",
                (client_id, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    # --- Sales conversions & duplicate-sale prevention (v3) ---

    def submit_sale_conversion(
        self,
        ctx: AuthContext,
        *,
        client_id: str,
        lead_id: str,
        vehicle_id: str,
        inventory_sale_ref: str,
        final_sale_value_paise: int,
        discount_paise: int = 0,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        self.require_v3_schema()
        if self.has_v10_schema():
            raise ValueError("Legacy submit_sale_conversion cannot bypass V10 canonical sale claims; use submit_canonical_sale.")
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Tenant access denied")
        clean_ref = (inventory_sale_ref or "").strip()
        if not clean_ref:
            raise ValueError("inventory_sale_ref is required to prevent duplicate sale verification.")
        if final_sale_value_paise <= 0:
            raise ValueError("final_sale_value_paise must be positive")
        ts = _iso(now) or datetime.now(timezone.utc).isoformat()
        sale_id = f"sale_{new_id()}"
        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                lead = self._connection.execute(
                    "SELECT * FROM sales_opportunities WHERE client_id=? AND lead_id=?",
                    (client_id, lead_id),
                ).fetchone()
                if not lead:
                    raise ValueError("Lead not found")
                if not AuthPolicy.can_modify_lead(ctx, dict(lead)):
                    raise PermissionError("Not authorized to submit sale for this lead")
                self._connection.execute(
                    """INSERT INTO sales_conversions (
                        client_id, sale_id, lead_id, vehicle_id, branch_id,
                        converting_exec_employee_id, submitted_by_employee_id, verified_by_employee_id,
                        verified_at, final_sale_value_paise, discount_paise, status, created_at, inventory_sale_ref
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, '', NULL, ?, ?, 'pending_verification', ?, ?)""",
                    (
                        client_id,
                        sale_id,
                        lead_id,
                        vehicle_id or lead["vehicle_id"],
                        lead["branch_id"],
                        lead["current_exec_employee_id"],
                        ctx.employee_id,
                        int(final_sale_value_paise),
                        int(discount_paise),
                        ts,
                        clean_ref,
                    ),
                )
                self._connection.commit()
                return dict(
                    self._connection.execute(
                        "SELECT * FROM sales_conversions WHERE client_id=? AND sale_id=?",
                        (client_id, sale_id),
                    ).fetchone()
                )
            except Exception:
                self._connection.rollback()
                raise

    def verify_sale_conversion(
        self,
        ctx: AuthContext,
        *,
        client_id: str,
        sale_id: str,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        self.require_v3_schema()
        if self.has_v10_schema():
            raise ValueError("Legacy verify_sale_conversion cannot bypass V10; use verify_canonical_sale.")
        ts = _iso(now) or datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                sale = self._connection.execute(
                    "SELECT * FROM sales_conversions WHERE client_id=? AND sale_id=?",
                    (client_id, sale_id),
                ).fetchone()
                if not sale:
                    raise ValueError("Sale conversion not found")
                if not AuthPolicy.can_verify_sale(ctx, dict(sale)):
                    raise PermissionError("Not authorized to verify this sale")
                if sale["status"] != "pending_verification":
                    raise ValueError(f"Sale is already {sale['status']}")
                if not (sale["inventory_sale_ref"] or "").strip():
                    raise ValueError("Missing inventory_sale_ref")
                self._connection.execute(
                    """UPDATE sales_conversions
                       SET status='verified', verified_by_employee_id=?, verified_at=?
                       WHERE client_id=? AND sale_id=?""",
                    (ctx.employee_id, ts, client_id, sale_id),
                )
                self._connection.execute(
                    """UPDATE sales_opportunities
                       SET status='converted_sold', sale_id=?, sale_verified_by_employee_id=?,
                           sale_verified_at=?, sale_verification_status='verified', updated_at=?
                       WHERE client_id=? AND lead_id=?""",
                    (sale_id, ctx.employee_id, ts, ts, client_id, sale["lead_id"]),
                )
                self._connection.commit()
                return dict(
                    self._connection.execute(
                        "SELECT * FROM sales_conversions WHERE client_id=? AND sale_id=?",
                        (client_id, sale_id),
                    ).fetchone()
                )
            except Exception:
                self._connection.rollback()
                raise


    # --- Phase 4: WhatsApp Account Management, Handovers, & Unresolved Reconciliation ---

    def list_whatsapp_accounts_with_stats(self, ctx: AuthContext, client_id: str) -> list[dict[str, Any]]:
        """Admin-only list of WhatsApp accounts with assignment and conversation stats (no tokens)."""
        if not AuthPolicy.can_access_tenant(ctx, client_id) or not ctx.is_admin:
            raise PermissionError("Admin access required.")
        self.require_v2_schema()
        with self._lock:
            accounts = self._connection.execute(
                "SELECT * FROM whatsapp_accounts WHERE client_id=? ORDER BY status ASC, label ASC, number_id ASC",
                (client_id,),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for acc in accounts:
                nid = acc["number_id"]
                active_assign = self._connection.execute(
                    """SELECT a.*, s.name AS staff_name
                       FROM whatsapp_number_assignments a
                       LEFT JOIN staff_users s ON s.client_id=a.client_id AND s.username=a.username
                       WHERE a.client_id=? AND a.number_id=? AND a.ended_at IS NULL
                       ORDER BY a.started_at DESC LIMIT 1""",
                    (client_id, nid),
                ).fetchone()
                conv_stats = self._connection.execute(
                    """SELECT COUNT(*) AS total_convs,
                              MAX(COALESCE(last_inbound_at, last_outbound_at, created_at)) AS last_activity
                       FROM whatsapp_conversations
                       WHERE client_id=? AND number_id=?""",
                    (client_id, nid),
                ).fetchone()
                unread_convs = self._connection.execute(
                    """SELECT COUNT(*) FROM whatsapp_conversations c
                       WHERE c.client_id=? AND c.number_id=?
                         AND c.last_inbound_at IS NOT NULL
                         AND (c.last_read_at IS NULL OR c.last_inbound_at > c.last_read_at)""",
                    (client_id, nid),
                ).fetchone()[0]
                out.append({
                    "client_id": acc["client_id"],
                    "number_id": nid,
                    "phone_number_id": acc["phone_number_id"],
                    "display_phone": acc["display_phone"],
                    "label": acc["label"],
                    "branch_id": acc["branch_id"],
                    "status": acc["status"],
                    "assigned_username": active_assign["username"] if active_assign else "",
                    "assigned_employee_id": active_assign["employee_id"] if active_assign else "",
                    "assigned_name": (active_assign["staff_name"] or active_assign["username"]) if active_assign else "",
                    "assignment_started_at": active_assign["started_at"] if active_assign else None,
                    "total_conversations": int(conv_stats["total_convs"] or 0) if conv_stats else 0,
                    "unread_conversations": int(unread_convs or 0),
                    "last_activity_at": conv_stats["last_activity"] if conv_stats else None,
                })
            return out

    def update_whatsapp_account_label(self, ctx: AuthContext, client_id: str, number_id: str, label: str) -> None:
        if not AuthPolicy.can_access_tenant(ctx, client_id) or not ctx.is_admin:
            raise PermissionError("Admin access required.")
        self.require_v2_schema()
        now_str = datetime.now(timezone.utc).isoformat()
        clean_label = (label or "").strip()[:100]
        with self._lock:
            cur = self._connection.execute(
                "UPDATE whatsapp_accounts SET label=?, updated_at=? WHERE client_id=? AND number_id=?",
                (clean_label, now_str, client_id, number_id),
            )
            if cur.rowcount == 0:
                raise ValueError("WhatsApp account not found.")
            self._connection.execute(
                """INSERT INTO audit_logs (
                    client_id, audit_id, actor_employee_id, actor_name, actor_role,
                    action, lead_id, vehicle_id, branch_id, previous_value, updated_value, remarks, created_at
                ) VALUES (?, ?, ?, ?, ?, 'whatsapp.label_update', '', '', '', ?, ?, '', ?)""",
                (client_id, f"aud_{new_id()}", ctx.employee_id, ctx.username, ctx.role, number_id, clean_label, now_str),
            )
            self._connection.commit()

    def assign_whatsapp_number_strict(
        self,
        ctx: AuthContext,
        client_id: str,
        number_id: str,
        target_username: str,
        *,
        reason: str = "",
        at: datetime | None = None,
    ) -> str:
        """Strictly assign a WhatsApp number to one active Marketing Manager in the same tenant."""
        if not AuthPolicy.can_access_tenant(ctx, client_id) or not ctx.is_admin:
            raise PermissionError("Admin access required.")
        self.require_v4_schema()
        ts = _iso(at) or datetime.now(timezone.utc).isoformat()
        assign_id = f"waa_{new_id()}"
        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                acc = self._connection.execute(
                    "SELECT * FROM whatsapp_accounts WHERE client_id=? AND number_id=?",
                    (client_id, number_id),
                ).fetchone()
                if not acc:
                    raise ValueError("WhatsApp account not found in this tenant.")
                staff = self._connection.execute(
                    "SELECT * FROM staff_users WHERE client_id=? AND username=?",
                    (client_id, target_username),
                ).fetchone()
                if not staff:
                    raise ValueError("Employee not found in this tenant.")
                if not bool(staff["active"]):
                    raise PermissionError("Cannot assign WhatsApp number to an inactive employee.")
                if normalize_role(staff["role"]) != "marketing_manager":
                    raise PermissionError("WhatsApp numbers can only be assigned to Marketing Managers.")
                emp_id = staff["employee_id"] if "employee_id" in staff.keys() and staff["employee_id"] else ""
                if not emp_id:
                    raise ValueError("Employee lacks a stable employee_id.")

                # Enforce 1 active number per Marketing Manager
                other_num = self._connection.execute(
                    """SELECT number_id FROM whatsapp_number_assignments
                       WHERE client_id=? AND employee_id=? AND ended_at IS NULL AND number_id!=?""",
                    (client_id, emp_id, number_id),
                ).fetchone()
                if other_num:
                    raise ValueError(
                        f"Marketing Manager '{target_username}' already has active number '{other_num['number_id']}'. Unassign it first."
                    )

                prev_rows = self._connection.execute(
                    """SELECT assignment_id, username, employee_id
                       FROM whatsapp_number_assignments
                       WHERE client_id=? AND number_id=? AND ended_at IS NULL""",
                    (client_id, number_id),
                ).fetchall()
                prev_usernames = [r["username"] for r in prev_rows if r["username"]]
                prev_emp_ids = [r["employee_id"] for r in prev_rows if r["employee_id"]]

                # End previous active assignment(s)
                self._connection.execute(
                    "UPDATE whatsapp_number_assignments SET ended_at=? WHERE client_id=? AND number_id=? AND ended_at IS NULL",
                    (ts, client_id, number_id),
                )
                self._connection.execute(
                    """INSERT INTO whatsapp_number_assignments (
                        client_id, assignment_id, number_id, employee_id, username,
                        authorized_by_employee_id, started_at, ended_at, allow_historical_handover
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, 0)""",
                    (client_id, assign_id, number_id, emp_id, target_username, ctx.employee_id, ts),
                )
                # Clear pending actions & conversation summaries for this number so restricted state doesn't transfer
                if self._table_exists("conversation_pending_actions"):
                    self._connection.execute(
                        "DELETE FROM conversation_pending_actions WHERE client_id=? AND number_id=?",
                        (client_id, number_id),
                    )
                if self._table_has_col("staff_users", "auth_version"):
                    for uname in set(prev_usernames + [target_username]):
                        self._connection.execute(
                            "UPDATE staff_users SET auth_version = COALESCE(auth_version, 1) + 1 WHERE client_id=? AND username=?",
                            (client_id, uname),
                        )
                # Notifications & audit log
                for old_emp in prev_emp_ids:
                    if old_emp != emp_id:
                        self._connection.execute(
                            """INSERT INTO notifications (
                                client_id, notification_id, recipient_employee_id, recipient_role,
                                branch_id, kind, title, body, entity_type, entity_id, is_read, created_at
                            ) VALUES (?, ?, ?, 'marketing_manager', '', 'whatsapp_unassigned', 'WhatsApp number reassigned', ?, 'whatsapp_account', ?, 0, ?)""",
                            (client_id, f"ntf_{new_id()}", old_emp, f"Access to WhatsApp {number_id} was reassigned.", number_id, ts),
                        )
                self._connection.execute(
                    """INSERT INTO notifications (
                        client_id, notification_id, recipient_employee_id, recipient_role,
                        branch_id, kind, title, body, entity_type, entity_id, is_read, created_at
                    ) VALUES (?, ?, ?, 'marketing_manager', '', 'whatsapp_assigned', 'WhatsApp number assigned', ?, 'whatsapp_account', ?, 0, ?)""",
                    (client_id, f"ntf_{new_id()}", emp_id, f"You have been assigned WhatsApp {number_id}.", number_id, ts),
                )
                self._connection.execute(
                    """INSERT INTO audit_logs (
                        client_id, audit_id, actor_employee_id, actor_name, actor_role,
                        action, lead_id, vehicle_id, branch_id, previous_value, updated_value, remarks, created_at
                    ) VALUES (?, ?, ?, ?, ?, 'whatsapp.assign', '', '', '', ?, ?, ?, ?)""",
                    (
                        client_id,
                        f"aud_{new_id()}",
                        ctx.employee_id,
                        ctx.username,
                        ctx.role,
                        json.dumps({"previous_usernames": prev_usernames}),
                        json.dumps({"number_id": number_id, "to_username": target_username, "assignment_id": assign_id}),
                        reason,
                        ts,
                    ),
                )
                self._connection.commit()
            except Exception:
                self._connection.rollback()
                raise
        return assign_id

    def unassign_whatsapp_number(
        self,
        ctx: AuthContext,
        client_id: str,
        number_id: str,
        *,
        reason: str = "",
        at: datetime | None = None,
    ) -> int:
        if not AuthPolicy.can_access_tenant(ctx, client_id) or not ctx.is_admin:
            raise PermissionError("Admin access required.")
        self.require_v4_schema()
        ts = _iso(at) or datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                prev_rows = self._connection.execute(
                    "SELECT username, employee_id FROM whatsapp_number_assignments WHERE client_id=? AND number_id=? AND ended_at IS NULL",
                    (client_id, number_id),
                ).fetchall()
                cur = self._connection.execute(
                    "UPDATE whatsapp_number_assignments SET ended_at=? WHERE client_id=? AND number_id=? AND ended_at IS NULL",
                    (ts, client_id, number_id),
                )
                if self._table_has_col("staff_users", "auth_version"):
                    for r in prev_rows:
                        self._connection.execute(
                            "UPDATE staff_users SET auth_version = COALESCE(auth_version, 1) + 1 WHERE client_id=? AND username=?",
                            (client_id, r["username"]),
                        )
                self._connection.execute(
                    """INSERT INTO audit_logs (
                        client_id, audit_id, actor_employee_id, actor_name, actor_role,
                        action, lead_id, vehicle_id, branch_id, previous_value, updated_value, remarks, created_at
                    ) VALUES (?, ?, ?, ?, ?, 'whatsapp.unassign', '', '', '', ?, '', ?, ?)""",
                    (
                        client_id, f"aud_{new_id()}", ctx.employee_id, ctx.username, ctx.role,
                        json.dumps({"number_id": number_id, "previous": [r["username"] for r in prev_rows]}),
                        reason, ts,
                    ),
                )
                self._connection.commit()
                return cur.rowcount
            except Exception:
                self._connection.rollback()
                raise

    def grant_historical_handover(
        self,
        ctx: AuthContext,
        client_id: str,
        number_id: str,
        to_username: str,
        *,
        scope_type: str = "conversation",
        phone: str = "",
        conversation_id: str = "",
        date_from: str | None = None,
        date_to: str | None = None,
        reason: str = "",
        at: datetime | None = None,
    ) -> dict[str, Any]:
        if not AuthPolicy.can_access_tenant(ctx, client_id) or not ctx.is_admin:
            raise PermissionError("Admin access required.")
        self.require_v4_schema()
        if scope_type not in ("conversation", "period", "date_range"):
            raise ValueError("scope_type must be 'conversation', 'period', or 'date_range'")
        if scope_type == "conversation" and not (phone or conversation_id):
            raise ValueError("phone or conversation_id is required for conversation handover scope")
        ts = _iso(at) or datetime.now(timezone.utc).isoformat()
        ho_id = f"ho_{new_id()}"
        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                staff = self._connection.execute(
                    "SELECT * FROM staff_users WHERE client_id=? AND username=?",
                    (client_id, to_username),
                ).fetchone()
                if not staff or not bool(staff["active"]) or normalize_role(staff["role"]) != "marketing_manager":
                    raise PermissionError("Historical handover target must be an active Marketing Manager.")
                to_emp = staff["employee_id"] if "employee_id" in staff.keys() else ""
                new_assign = self._connection.execute(
                    "SELECT assignment_id FROM whatsapp_number_assignments WHERE client_id=? AND number_id=? AND ended_at IS NULL",
                    (client_id, number_id),
                ).fetchone()
                prev_assign = self._connection.execute(
                    "SELECT assignment_id, employee_id FROM whatsapp_number_assignments WHERE client_id=? AND number_id=? AND ended_at IS NOT NULL ORDER BY ended_at DESC LIMIT 1",
                    (client_id, number_id),
                ).fetchone()
                self._connection.execute(
                    """INSERT INTO whatsapp_historical_handovers (
                        client_id, handover_id, number_id, from_employee_id, to_employee_id,
                        previous_assignment_id, new_assignment_id, scope_type, phone, conversation_id,
                        date_from, date_to, authorized_by_employee_id, reason, status, created_at,
                        revoked_at, revoked_by_employee_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, NULL, '')""",
                    (
                        client_id, ho_id, number_id,
                        prev_assign["employee_id"] if prev_assign else "",
                        to_emp,
                        prev_assign["assignment_id"] if prev_assign else "",
                        new_assign["assignment_id"] if new_assign else "",
                        scope_type, phone, conversation_id, date_from, date_to,
                        ctx.employee_id, reason, ts,
                    ),
                )
                self._connection.execute(
                    """INSERT INTO audit_logs (
                        client_id, audit_id, actor_employee_id, actor_name, actor_role,
                        action, lead_id, vehicle_id, branch_id, previous_value, updated_value, remarks, created_at
                    ) VALUES (?, ?, ?, ?, ?, 'whatsapp.handover_grant', '', '', '', '', ?, ?, ?)""",
                    (
                        client_id, f"aud_{new_id()}", ctx.employee_id, ctx.username, ctx.role,
                        json.dumps({"handover_id": ho_id, "number_id": number_id, "to": to_username, "scope_type": scope_type, "phone": phone}),
                        reason, ts,
                    ),
                )
                self._connection.commit()
                return dict(
                    self._connection.execute(
                        "SELECT * FROM whatsapp_historical_handovers WHERE client_id=? AND handover_id=?",
                        (client_id, ho_id),
                    ).fetchone()
                )
            except Exception:
                self._connection.rollback()
                raise

    def revoke_historical_handover(
        self,
        ctx: AuthContext,
        client_id: str,
        handover_id: str,
        *,
        reason: str = "",
        at: datetime | None = None,
    ) -> None:
        if not AuthPolicy.can_access_tenant(ctx, client_id) or not ctx.is_admin:
            raise PermissionError("Admin access required.")
        self.require_v4_schema()
        ts = _iso(at) or datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                cur = self._connection.execute(
                    """UPDATE whatsapp_historical_handovers
                       SET status='revoked', revoked_at=?, revoked_by_employee_id=?
                       WHERE client_id=? AND handover_id=? AND status='active'""",
                    (ts, ctx.employee_id, client_id, handover_id),
                )
                if cur.rowcount == 0:
                    raise ValueError("Active handover not found.")
                self._connection.execute(
                    """INSERT INTO audit_logs (
                        client_id, audit_id, actor_employee_id, actor_name, actor_role,
                        action, lead_id, vehicle_id, branch_id, previous_value, updated_value, remarks, created_at
                    ) VALUES (?, ?, ?, ?, ?, 'whatsapp.handover_revoke', '', '', '', ?, 'revoked', ?, ?)""",
                    (client_id, f"aud_{new_id()}", ctx.employee_id, ctx.username, ctx.role, handover_id, reason, ts),
                )
                self._connection.commit()
            except Exception:
                self._connection.rollback()
                raise

    def list_historical_handovers(self, client_id: str, number_id: str | None = None, *, active_only: bool = False) -> list[dict[str, Any]]:
        if not self.has_v4_schema():
            return []
        sql = "SELECT * FROM whatsapp_historical_handovers WHERE client_id=?"
        params: list[Any] = [client_id]
        if number_id:
            sql += " AND number_id=?"
            params.append(number_id)
        if active_only:
            sql += " AND status='active'"
        sql += " ORDER BY created_at DESC"
        with self._lock:
            return [dict(r) for r in self._connection.execute(sql, tuple(params)).fetchall()]

    def list_unresolved_messages(self, ctx: AuthContext, client_id: str, limit: int = 100) -> list[dict[str, Any]]:
        if not AuthPolicy.can_access_tenant(ctx, client_id) or not ctx.is_admin:
            raise PermissionError("Admin access required.")
        self.require_v2_schema()
        with self._lock:
            rows = self._connection.execute(
                """SELECT id, phone, direction, text, ts, source, meta, number_id, number_attribution_status
                   FROM messages
                   WHERE client_id=? AND COALESCE(number_attribution_status, 'resolved') IN ('unresolved', 'conflicting')
                   ORDER BY ts DESC LIMIT ?""",
                (client_id, max(1, min(int(limit), 200))),  # LIMIT -1 would mean every row
            ).fetchall()
            return [dict(r) for r in rows]

    def reconcile_unresolved_message(
        self,
        ctx: AuthContext,
        client_id: str,
        message_id: str,
        target_number_id: str,
        *,
        reason: str = "",
        at: datetime | None = None,
    ) -> None:
        if not AuthPolicy.can_access_tenant(ctx, client_id) or not ctx.is_admin:
            raise PermissionError("Admin access required.")
        self.require_v2_schema()
        ts = _iso(at) or datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                acc = self._connection.execute(
                    "SELECT 1 FROM whatsapp_accounts WHERE client_id=? AND number_id=?",
                    (client_id, target_number_id),
                ).fetchone()
                if not acc:
                    raise ValueError("Target WhatsApp account not found.")
                msg = self._connection.execute(
                    "SELECT * FROM messages WHERE client_id=? AND id=?",
                    (client_id, message_id),
                ).fetchone()
                if not msg:
                    raise ValueError("Message not found.")
                conv_id = _stable_id("conv", client_id, target_number_id, msg["phone"])
                self._connection.execute(
                    """INSERT INTO whatsapp_conversations (
                        client_id, conversation_id, number_id, customer_id, phone,
                        bot_paused, paused_at, paused_reason, last_inbound_at, last_outbound_at,
                        last_read_at, attribution_status, created_at, updated_at
                    ) VALUES (?, ?, ?, '', ?, 0, NULL, NULL, ?, NULL, NULL, 'resolved', ?, ?)
                    ON CONFLICT (client_id, conversation_id) DO NOTHING""",
                    (client_id, conv_id, target_number_id, msg["phone"], msg["ts"], ts, ts),
                )
                self._connection.execute(
                    """UPDATE messages
                       SET number_id=?, conversation_id=?, number_attribution_status='resolved'
                       WHERE client_id=? AND id=?""",
                    (target_number_id, conv_id, client_id, message_id),
                )
                self._connection.execute(
                    """INSERT INTO audit_logs (
                        client_id, audit_id, actor_employee_id, actor_name, actor_role,
                        action, lead_id, vehicle_id, branch_id, previous_value, updated_value, remarks, created_at
                    ) VALUES (?, ?, ?, ?, ?, 'whatsapp.reconcile_message', '', '', '', ?, ?, ?, ?)""",
                    (
                        client_id, f"aud_{new_id()}", ctx.employee_id, ctx.username, ctx.role,
                        msg["number_attribution_status"] if "number_attribution_status" in msg.keys() else "unresolved",
                        json.dumps({"message_id": message_id, "target_number_id": target_number_id}),
                        reason, ts,
                    ),
                )
                self._connection.commit()
            except Exception:
                self._connection.rollback()
                raise


    # --- Phase 5: Direct Vehicle-Based Hot Lead Assignment & Canonical Opportunities ---

    def list_eligible_executives_for_branch(
        self,
        client_id: str,
        *,
        branch_id: str = "",
        branch_name: str = "",
    ) -> list[dict[str, Any]]:
        """Return active sales_executive employees belonging to the specified branch."""
        if not (branch_id or branch_name):
            return []
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM staff_users WHERE client_id=? AND active=1 ORDER BY name ASC",
                (client_id,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            if normalize_role(r["role"]) != "sales_executive":
                continue
            emp_id = r["employee_id"] if "employee_id" in r.keys() and r["employee_id"] else ""
            if not emp_id:
                continue
            r_bid = r["branch_id"] if "branch_id" in r.keys() and r["branch_id"] else ""
            r_bname = (r["showroom"] or "").strip()
            match_id = bool(branch_id and r_bid and branch_id == r_bid)
            match_name = bool(branch_name and r_bname and branch_name.strip().lower() == r_bname.lower())
            if match_id or match_name:
                out.append({
                    "employee_id": emp_id,
                    "username": r["username"],
                    "name": r["name"],
                    "phone": r["phone"] or "",
                    "branch_id": r_bid,
                    "branch_name": r_bname,
                })
        return out

    def get_branch_manager_for_branch(
        self,
        client_id: str,
        *,
        branch_id: str = "",
        branch_name: str = "",
    ) -> dict[str, Any] | None:
        if not (branch_id or branch_name):
            return None
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM staff_users WHERE client_id=? AND active=1 ORDER BY name ASC",
                (client_id,),
            ).fetchall()
        for r in rows:
            if normalize_role(r["role"]) != "branch_manager":
                continue
            if "requires_branch_assignment" in r.keys() and r["requires_branch_assignment"]:
                continue
            r_bid = r["branch_id"] if "branch_id" in r.keys() and r["branch_id"] else ""
            r_bname = (r["showroom"] or "").strip()
            if (branch_id and r_bid and branch_id == r_bid) or (
                branch_name and r_bname and branch_name.strip().lower() == r_bname.lower()
            ):
                return {
                    "employee_id": r["employee_id"] if "employee_id" in r.keys() else "",
                    "username": r["username"],
                    "name": r["name"],
                    "phone": r["phone"] or "",
                    "branch_id": r_bid,
                    "branch_name": r_bname,
                }
        return None

    def check_duplicate_opportunity(
        self,
        ctx: AuthContext,
        client_id: str,
        phone: str,
        vehicle_id: str,
    ) -> dict[str, Any]:
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Tenant access denied.")
        self.require_v5_schema()
        if not phone or not vehicle_id:
            return {"duplicate": False}
        with self._lock:
            row = self._connection.execute(
                """SELECT lead_id, status, branch_id, original_mm_employee_id, current_exec_employee_id
                   FROM sales_opportunities
                   WHERE client_id=? AND phone=? AND vehicle_id=?
                     AND status NOT IN ('sold', 'converted_sold', 'lost', 'cancelled')
                   LIMIT 1""",
                (client_id, phone, vehicle_id),
            ).fetchone()
        if not row:
            return {"duplicate": False}
        same_owner = bool(ctx.employee_id and row["original_mm_employee_id"] == ctx.employee_id)
        return {
            "duplicate": True,
            "same_owner": same_owner,
            "lead_id": row["lead_id"] if (same_owner or ctx.is_admin) else "",
            "status": row["status"],
            "message": (
                "You already have an active opportunity for this customer and vehicle."
                if same_owner
                else "An active opportunity for this customer and vehicle already exists with another Marketing Manager."
            ),
        }

    def assign_hot_lead_from_conversation(
        self,
        ctx: AuthContext,
        *,
        client_id: str,
        phone: str,
        customer_name: str = "",
        source_number_id: str,
        vehicle_id: str,
        vehicle_title: str,
        vehicle_price: int | None,
        vehicle_branch_name: str,
        vehicle_status: str = "available",
        target_exec_username: str,
        requirements_text: str = "",
        conversation_summary: str = "",
        notes: str = "",
        idempotency_key: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Atomically create a canonical hot sales_opportunity directly assigned to a branch Sales Executive."""
        self.require_v5_schema()
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Tenant access denied.")
        if ctx.role not in ("marketing_manager", "admin"):
            raise PermissionError("Only Marketing Managers or Admin can assign hot leads from conversations.")
        if not source_number_id or source_number_id == UNRESOLVED_NUMBER_ID:
            raise PermissionError("Valid source WhatsApp number is required.")
        if ctx.role == "marketing_manager" and source_number_id not in ctx.assigned_number_ids:
            raise PermissionError("You are not authorized to assign leads from this WhatsApp number.")
        if not (vehicle_id or "").strip():
            raise ValueError("Vehicle selection is required.")
        if (vehicle_status or "").strip().lower() != "available":
            raise ValueError(f"Vehicle is not available for assignment (status: {vehicle_status}).")
        clean_vbranch = (vehicle_branch_name or "").strip()
        if not clean_vbranch:
            raise ValueError("Selected vehicle does not have a valid physical branch location.")

        ts = _iso(now) or datetime.now(timezone.utc).isoformat()
        clean_idem = (idempotency_key or "").strip()[:80]

        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                if clean_idem:
                    existing_idem = self._connection.execute(
                        "SELECT * FROM sales_opportunities WHERE client_id=? AND idempotency_key=?",
                        (client_id, clean_idem),
                    ).fetchone()
                    if existing_idem:
                        self._connection.commit()
                        return dict(existing_idem)

                # Validate conversation belongs to source_number_id (and MM if MM)
                cust_row = self._connection.execute(
                    "SELECT * FROM customers WHERE client_id=? AND phone=?",
                    (client_id, phone),
                ).fetchone()
                conv_row = self._connection.execute(
                    "SELECT * FROM whatsapp_conversations WHERE client_id=? AND number_id=? AND phone=?",
                    (client_id, source_number_id, phone),
                ).fetchone()
                if ctx.role == "marketing_manager":
                    if not conv_row and (not cust_row or cust_row["number_id"] != source_number_id):
                        raise PermissionError("Conversation does not belong to your authorized WhatsApp number.")
                conv_id = conv_row["conversation_id"] if conv_row else _stable_id("conv", client_id, source_number_id, phone)
                cust_id = (
                    cust_row["customer_id"]
                    if cust_row and "customer_id" in cust_row.keys() and cust_row["customer_id"]
                    else _stable_id("cust", client_id, phone)
                )
                eff_cust_name = (customer_name or (cust_row["name"] if cust_row and cust_row["name"] else "") or "").strip()

                # Resolve authoritative branch_id
                br_row = self._connection.execute(
                    "SELECT * FROM branches WHERE client_id=? AND LOWER(name)=LOWER(?) AND active=1",
                    (client_id, clean_vbranch),
                ).fetchone()
                if not br_row:
                    br_id = _stable_id("br", client_id, clean_vbranch.lower())
                    self._connection.execute(
                        "INSERT INTO branches VALUES (?, ?, ?, 0, 1, ?, NULL)",
                        (client_id, br_id, clean_vbranch, ts),
                    )
                else:
                    br_id = br_row["branch_id"]

                # Validate target executive: active, same tenant, sales_executive, valid employee_id, same branch
                exec_row = self._connection.execute(
                    "SELECT * FROM staff_users WHERE client_id=? AND username=?",
                    (client_id, target_exec_username.strip().lower()),
                ).fetchone()
                if not exec_row:
                    raise PermissionError("Selected Sales Executive not found.")
                if not bool(exec_row["active"]):
                    raise PermissionError("Selected Sales Executive is inactive.")
                if normalize_role(exec_row["role"]) != "sales_executive":
                    raise PermissionError("Lead can only be assigned to a Sales Executive.")
                exec_emp_id = exec_row["employee_id"] if "employee_id" in exec_row.keys() else ""
                if not exec_emp_id:
                    raise PermissionError("Selected Sales Executive lacks a stable employee_id.")
                exec_bid = exec_row["branch_id"] if "branch_id" in exec_row.keys() else ""
                exec_bname = (exec_row["showroom"] or "").strip()
                if not AuthPolicy.can_assign_lead(
                    ctx,
                    client_id=client_id,
                    vehicle_branch_id=br_id,
                    vehicle_branch_name=clean_vbranch,
                    target_exec_active=True,
                    target_exec_branch_id=exec_bid,
                    target_exec_branch_name=exec_bname,
                ):
                    raise PermissionError(
                        f"Selected executive '{target_exec_username}' does not belong to vehicle branch '{clean_vbranch}'."
                    )

                # Check duplicate active opportunity for same customer + vehicle
                dup = self._connection.execute(
                    """SELECT lead_id, original_mm_employee_id FROM sales_opportunities
                       WHERE client_id=? AND phone=? AND vehicle_id=?
                         AND status NOT IN ('sold', 'converted_sold', 'lost', 'cancelled')
                       LIMIT 1""",
                    (client_id, phone, vehicle_id),
                ).fetchone()
                if dup:
                    same_owner = bool(ctx.employee_id and dup["original_mm_employee_id"] == ctx.employee_id)
                    raise DuplicateOpportunityError(
                        "You already have an active opportunity for this customer and vehicle."
                        if same_owner
                        else "An active opportunity for this customer and vehicle already exists with another Marketing Manager."
                    )

                # Server-side immutable Marketing Manager & WhatsApp account attribution
                actor_row = self._connection.execute(
                    "SELECT name, phone, employee_id FROM staff_users WHERE client_id=? AND username=?",
                    (client_id, ctx.username),
                ).fetchone()
                mm_emp_id = ctx.employee_id or (actor_row["employee_id"] if actor_row and "employee_id" in actor_row.keys() else "") or _stable_id("emp", client_id, ctx.username)
                mm_name = (actor_row["name"] if actor_row else "") or ctx.username
                mm_phone = (actor_row["phone"] if actor_row else "") or ""

                wa_row = self._connection.execute(
                    "SELECT display_phone FROM whatsapp_accounts WHERE client_id=? AND number_id=?",
                    (client_id, source_number_id),
                ).fetchone()
                src_wa_num = (wa_row["display_phone"] if wa_row else "") or ""

                lead_id = f"opp_{new_id()}"
                self._connection.execute(
                    """INSERT INTO sales_opportunities (
                        client_id, lead_id, customer_id, phone, conversation_id, source_number_id,
                        vehicle_id, original_branch_id, branch_id,
                        original_mm_employee_id, original_mm_name, original_mm_phone,
                        forwarding_mm_employee_id, forwarding_mm_name, forwarding_mm_phone,
                        initial_exec_employee_id, current_exec_employee_id,
                        priority, status, requirements_text, conversation_summary, notes,
                        duplicate_of_lead_id, sale_id, legacy_rating_phone,
                        created_at, assigned_at, updated_at,
                        original_mm_username, source_whatsapp_number, vehicle_title, vehicle_price,
                        customer_name, idempotency_key
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'hot', 'assigned', ?, ?, ?, '', '', '', ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        client_id, lead_id, cust_id, phone, conv_id, source_number_id,
                        vehicle_id, br_id, br_id,
                        mm_emp_id, mm_name, mm_phone,
                        mm_emp_id, mm_name, mm_phone,
                        exec_emp_id, exec_emp_id,
                        requirements_text.strip(), conversation_summary.strip(), notes.strip(),
                        ts, ts, ts,
                        ctx.username, src_wa_num, vehicle_title.strip(), vehicle_price,
                        eff_cust_name, clean_idem,
                    ),
                )
                self._connection.execute(
                    """INSERT INTO lead_assignments VALUES (?, ?, ?, ?, ?, '', ?, ?, ?, ?, ?, ?)""",
                    (
                        client_id, f"la_{new_id()}", lead_id, vehicle_id, br_id,
                        exec_emp_id, mm_emp_id, mm_emp_id, source_number_id,
                        notes.strip() or "Hot lead assigned directly", ts,
                    ),
                )
                self._connection.execute(
                    """INSERT INTO lead_status_history VALUES (?, ?, ?, 'qualified', 'assigned', ?, ?, ?, ?, ?, ?)""",
                    (
                        client_id, f"lsh_{new_id()}", lead_id,
                        mm_emp_id, mm_name, ctx.role, br_id,
                        notes.strip() or f"Assigned {vehicle_title} to {exec_row['name']}", ts,
                    ),
                )
                # Notify Sales Executive
                self._connection.execute(
                    """INSERT INTO notifications (
                        client_id, notification_id, recipient_employee_id, recipient_role,
                        branch_id, kind, title, body, entity_type, entity_id, is_read, created_at
                    ) VALUES (?, ?, ?, 'sales_executive', ?, 'hot_lead_assigned', 'New Hot Lead Assigned', ?, 'sales_opportunity', ?, 0, ?)""",
                    (
                        client_id, f"ntf_{new_id()}", exec_emp_id, br_id,
                        f"Customer: {eff_cust_name or phone} · Vehicle: {vehicle_title} · Forwarded by: {mm_name} · Branch: {clean_vbranch}",
                        lead_id, ts,
                    ),
                )
                # Notify corresponding Branch Manager(s)
                bm_rows = self._connection.execute(
                    "SELECT employee_id, role, branch_id, showroom, active, requires_branch_assignment FROM staff_users WHERE client_id=? AND active=1",
                    (client_id,),
                ).fetchall()
                for bm in bm_rows:
                    if normalize_role(bm["role"]) != "branch_manager":
                        continue
                    if "requires_branch_assignment" in bm.keys() and bm["requires_branch_assignment"]:
                        continue
                    bm_bid = bm["branch_id"] if "branch_id" in bm.keys() else ""
                    bm_bname = (bm["showroom"] or "").strip()
                    if (bm_bid and bm_bid == br_id) or (bm_bname and bm_bname.lower() == clean_vbranch.lower()):
                        bm_emp = bm["employee_id"] if "employee_id" in bm.keys() else ""
                        if bm_emp:
                            self._connection.execute(
                                """INSERT INTO notifications (
                                    client_id, notification_id, recipient_employee_id, recipient_role,
                                    branch_id, kind, title, body, entity_type, entity_id, is_read, created_at
                                ) VALUES (?, ?, ?, 'branch_manager', ?, 'branch_lead_assigned', 'New Hot Lead Assignment', ?, 'sales_opportunity', ?, 0, ?)""",
                                (
                                    client_id, f"ntf_{new_id()}", bm_emp, br_id,
                                    f"{mm_name} assigned {vehicle_title} enquiry to {exec_row['name']} in {clean_vbranch}.",
                                    lead_id, ts,
                                ),
                            )
                self._connection.execute(
                    """INSERT INTO audit_logs (
                        client_id, audit_id, actor_employee_id, actor_name, actor_role,
                        action, lead_id, vehicle_id, branch_id, previous_value, updated_value, remarks, created_at
                    ) VALUES (?, ?, ?, ?, ?, 'lead.assign_hot', ?, ?, ?, '', ?, ?, ?)""",
                    (
                        client_id, f"aud_{new_id()}", mm_emp_id, mm_name, ctx.role,
                        lead_id, vehicle_id, br_id,
                        json.dumps({
                            "exec_employee_id": exec_emp_id,
                            "exec_username": target_exec_username,
                            "original_mm_employee_id": mm_emp_id,
                            "source_number_id": source_number_id,
                            "conversation_id": conv_id,
                            "priority": "hot",
                            "status": "assigned",
                        }),
                        notes.strip(), ts,
                    ),
                )
                if self._table_has_col("sales_opportunities", "qualification_assignment_id"):
                    qual_row = self._connection.execute(
                        """SELECT assignment_id, responsible_mm_employee_id, responsible_mm_username
                           FROM conversation_qualifications
                           WHERE client_id=? AND conversation_id=?
                           ORDER BY updated_at DESC LIMIT 1""",
                        (client_id, conv_id),
                    ).fetchone()
                    if qual_row:
                        self._connection.execute(
                            """UPDATE sales_opportunities
                               SET qualification_assignment_id=?, qualified_mm_employee_id=?, qualified_mm_username=?
                               WHERE client_id=? AND lead_id=?""",
                            (
                                qual_row["assignment_id"],
                                qual_row["responsible_mm_employee_id"],
                                qual_row["responsible_mm_username"],
                                client_id,
                                lead_id,
                            ),
                        )
                if self._table_has_col("conversation_qualifications", "review_state"):
                    self._connection.execute(
                        """UPDATE conversation_qualifications
                           SET review_state='forwarded',
                               forwarded_opportunity_count=COALESCE(forwarded_opportunity_count, 0) + 1,
                               reviewed_by_employee_id=CASE WHEN reviewed_by_employee_id='' THEN ? ELSE reviewed_by_employee_id END,
                               reviewed_by_username=CASE WHEN reviewed_by_username='' THEN ? ELSE reviewed_by_username END,
                               reviewed_at=COALESCE(reviewed_at, ?),
                               updated_at=?
                           WHERE client_id=? AND conversation_id=?""",
                        (mm_emp_id, ctx.username, ts, ts, client_id, conv_id),
                    )
                self._connection.commit()
                return dict(
                    self._connection.execute(
                        "SELECT * FROM sales_opportunities WHERE client_id=? AND lead_id=?",
                        (client_id, lead_id),
                    ).fetchone()
                )
            except Exception:
                self._connection.rollback()
                raise

    def list_opportunities_enriched(
        self,
        ctx: AuthContext,
        client_id: str,
        *,
        status: str = "",
        branch_id: str = "",
        exec_username: str = "",
        mm_username: str = "",
        vehicle_id: str = "",
    ) -> list[dict[str, Any]]:
        if not AuthPolicy.can_access_tenant(ctx, client_id) or not self.has_v2_schema():
            return []
        base_items = self.list_sales_opportunities(ctx, client_id)
        with self._lock:
            branches_by_id = {
                b["branch_id"]: b["name"]
                for b in self._connection.execute("SELECT branch_id, name FROM branches WHERE client_id=?", (client_id,)).fetchall()
            }
            staff_by_emp = {
                s["employee_id"]: dict(s)
                for s in self._connection.execute(
                    "SELECT employee_id, username, name, phone, role, showroom FROM staff_users WHERE client_id=? AND employee_id!=''",
                    (client_id,),
                ).fetchall()
            }
        out: list[dict[str, Any]] = []
        for it in base_items:
            if status and it.get("status") != status:
                continue
            if branch_id and it.get("branch_id") != branch_id:
                continue
            if vehicle_id and it.get("vehicle_id") != vehicle_id:
                continue
            cur_exec = staff_by_emp.get(it.get("current_exec_employee_id") or "")
            init_exec = staff_by_emp.get(it.get("initial_exec_employee_id") or "")
            if exec_username and (not cur_exec or cur_exec["username"] != exec_username):
                continue
            if mm_username and it.get("original_mm_username", "") != mm_username:
                mm_emp = staff_by_emp.get(it.get("original_mm_employee_id") or "")
                if not mm_emp or mm_emp["username"] != mm_username:
                    continue
            b_name = branches_by_id.get(it.get("branch_id") or "", "")
            bm_info = self.get_branch_manager_for_branch(client_id, branch_id=it.get("branch_id") or "", branch_name=b_name)
            enriched = dict(it)
            enriched["branch_name"] = b_name
            enriched["current_exec_name"] = cur_exec["name"] if cur_exec else ""
            enriched["current_exec_username"] = cur_exec["username"] if cur_exec else ""
            enriched["current_exec_phone"] = cur_exec["phone"] if cur_exec else ""
            enriched["initial_exec_name"] = init_exec["name"] if init_exec else ""
            enriched["branch_manager"] = bm_info
            out.append(enriched)
        return out

    def get_opportunity_detail(self, ctx: AuthContext, client_id: str, lead_id: str) -> dict[str, Any] | None:
        opp = self.get_sales_opportunity(client_id, lead_id, ctx=ctx)
        if not opp:
            return None
        enriched_list = self.list_opportunities_enriched(ctx, client_id)
        enriched = next((x for x in enriched_list if x["lead_id"] == lead_id), opp)
        with self._lock:
            staff_by_emp = {
                s["employee_id"]: dict(s)
                for s in self._connection.execute(
                    "SELECT employee_id, username, name, phone, role FROM staff_users WHERE client_id=? AND employee_id!=''",
                    (client_id,),
                ).fetchall()
            }
            assign_hist = []
            for r in self._connection.execute(
                "SELECT * FROM lead_assignments WHERE client_id=? AND lead_id=? ORDER BY created_at DESC",
                (client_id, lead_id),
            ).fetchall():
                d = dict(r)
                d["from_exec_name"] = (staff_by_emp.get(d.get("from_exec_employee_id") or "") or {}).get("name", "")
                d["to_exec_name"] = (staff_by_emp.get(d.get("to_exec_employee_id") or "") or {}).get("name", "")
                actor = staff_by_emp.get(d.get("assigned_by_employee_id") or "") or {}
                d["assigned_by_name"] = actor.get("name", "")
                d["assigned_by_role"] = actor.get("role", "")
                assign_hist.append(d)
            status_hist = [
                dict(r)
                for r in self._connection.execute(
                    "SELECT * FROM lead_status_history WHERE client_id=? AND lead_id=? ORDER BY created_at DESC",
                    (client_id, lead_id),
                ).fetchall()
            ]
            handoffs = (
                [
                    dict(r)
                    for r in self._connection.execute(
                        "SELECT handoff_id, reason, summary, routing_status, opportunity_id, created_at FROM handoff_events WHERE client_id=? AND opportunity_id=? ORDER BY created_at DESC",
                        (client_id, lead_id),
                    ).fetchall()
                ]
                if self._table_exists("handoff_events")
                else []
            )
            conv_row = (
                self._connection.execute(
                    "SELECT * FROM sales_conversions WHERE client_id=? AND lead_id=? ORDER BY created_at DESC LIMIT 1",
                    (client_id, lead_id),
                ).fetchone()
                if self._table_exists("sales_conversions")
                else None
            )
            notifs = (
                [
                    dict(r)
                    for r in self._connection.execute(
                        "SELECT * FROM notifications WHERE client_id=? AND entity_id=? ORDER BY created_at DESC LIMIT 20",
                        (client_id, lead_id),
                    ).fetchall()
                    if AuthPolicy.can_view_notification(ctx, dict(r))
                ]
                if self._table_exists("notifications")
                else []
            )
            activities = (
                [
                    dict(r)
                    for r in self._connection.execute(
                        "SELECT * FROM opportunity_activities WHERE client_id=? AND lead_id=? ORDER BY created_at DESC LIMIT 100",
                        (client_id, lead_id),
                    ).fetchall()
                ]
                if self._table_exists("opportunity_activities")
                else []
            )
            followups = (
                [
                    dict(r)
                    for r in self._connection.execute(
                        "SELECT * FROM opportunity_followups WHERE client_id=? AND lead_id=? ORDER BY due_at ASC",
                        (client_id, lead_id),
                    ).fetchall()
                ]
                if self._table_exists("opportunity_followups")
                else []
            )
            appointments = (
                [
                    dict(r)
                    for r in self._connection.execute(
                        "SELECT * FROM opportunity_appointments WHERE client_id=? AND lead_id=? ORDER BY scheduled_at ASC",
                        (client_id, lead_id),
                    ).fetchall()
                ]
                if self._table_exists("opportunity_appointments")
                else []
            )
            conv_row_wa = (
                self._connection.execute(
                    "SELECT bot_paused FROM whatsapp_conversations WHERE client_id=? AND number_id=? AND phone=?",
                    (client_id, enriched.get("source_number_id") or "", enriched.get("phone") or ""),
                ).fetchone()
                if self._table_exists("whatsapp_conversations")
                else None
            )
            ai_status = "paused" if (conv_row_wa and int(conv_row_wa["bot_paused"] or 0) == 1) else "active"
        return {
            "opportunity": enriched,
            "assignment_history": assign_hist,
            "status_history": status_hist,
            "handoffs": handoffs,
            "conversion": dict(conv_row) if conv_row else None,
            "notifications": notifs,
            "activities": activities,
            "followups": followups,
            "appointments": appointments,
            "ai_status": ai_status,
        }

    # --- Phase 4.2: Conversation-scoped isolation, qualifications, alerts & handoff routing ---

    def latest_human_outbound_at_for_number(
        self, client_id: str, phone: str, number_id: str = ""
    ) -> datetime | None:
        from app.storage.models import HUMAN_OUTBOUND_SOURCES
        from app.storage.sqlite_repo import _read_dt

        marks = ", ".join("?" for _ in HUMAN_OUTBOUND_SOURCES)
        if number_id and self._table_has_col("messages", "number_id"):
            row = self._one(
                f"SELECT MAX(ts) AS last_ts FROM messages WHERE client_id=? AND phone=? AND number_id=? "
                f"AND direction='out' AND source IN ({marks})",
                (client_id, phone, number_id, *sorted(HUMAN_OUTBOUND_SOURCES)),
            )
        else:
            row = self._one(
                f"SELECT MAX(ts) AS last_ts FROM messages WHERE client_id=? AND phone=? "
                f"AND direction='out' AND source IN ({marks})",
                (client_id, phone, *sorted(HUMAN_OUTBOUND_SOURCES)),
            )
        return _read_dt(row["last_ts"]) if row and row["last_ts"] else None

    def set_conversation_paused_v2(
        self,
        client_id: str,
        number_id: str,
        phone: str,
        paused: bool,
        *,
        at: datetime,
        reason: str | None = None,
    ) -> None:
        ts = _iso(at) or datetime.now(timezone.utc).isoformat()
        if number_id and self.has_v2_schema():
            self.get_or_create_conversation(client_id, number_id, phone, at)
            with self._lock:
                self._connection.execute(
                    """UPDATE whatsapp_conversations
                       SET bot_paused=?, paused_at=?, paused_reason=?, updated_at=?
                       WHERE client_id=? AND number_id=? AND phone=?""",
                    (int(paused), ts if paused else None, reason if paused else None, ts, client_id, number_id, phone),
                )
                self._connection.commit()
            self._emit(
                client_id,
                "conversation.updated",
                {"phone": phone, "number_id": number_id, "bot_paused": paused, "reason": reason},
            )
            return
        self.set_bot_paused(client_id, phone, paused, at=at, reason=reason)

    def list_paused_conversations_v2(self, client_id: str) -> list[dict[str, Any]]:
        if not self.has_v2_schema():
            return []
        with self._lock:
            rows = self._connection.execute(
                """SELECT * FROM whatsapp_conversations
                   WHERE client_id=? AND bot_paused=1
                   ORDER BY paused_at DESC""",
                (client_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def mark_conversation_read_v2(
        self, client_id: str, number_id: str, phone: str, at: datetime
    ) -> None:
        if not number_id or not self.has_v6_schema():
            return
        ts = _iso(at) or datetime.now(timezone.utc).isoformat()
        self.get_or_create_conversation(client_id, number_id, phone, at)
        with self._lock:
            self._connection.execute(
                """UPDATE whatsapp_conversations
                   SET last_read_at=?, updated_at=?
                   WHERE client_id=? AND number_id=? AND phone=?""",
                (ts, ts, client_id, number_id, phone),
            )
            self._connection.commit()

    def _active_wa_assignment_for_number(self, client_id: str, number_id: str) -> dict[str, Any] | None:
        if not number_id or not self.has_v2_schema():
            return None
        with self._lock:
            row = self._connection.execute(
                """SELECT a.*, s.username AS staff_username, s.name AS staff_name, s.active AS staff_active
                   FROM whatsapp_number_assignments a
                   LEFT JOIN staff_users s ON s.client_id=a.client_id AND s.employee_id=a.employee_id
                   WHERE a.client_id=? AND a.number_id=? AND a.ended_at IS NULL
                   ORDER BY a.started_at DESC LIMIT 1""",
                (client_id, number_id),
            ).fetchone()
        return dict(row) if row else None

    def upsert_conversation_qualification(
        self,
        *,
        client_id: str,
        number_id: str,
        phone: str,
        temperature: str,
        reason: str,
        now: datetime,
        supporting_event_id: str = "",
        interested_vehicle_id: str = "",
        recommended_vehicle_ids: list[str] | tuple[str, ...] = (),
        vehicle_interests: list[str] | tuple[str, ...] = (),
        source: str = "auto",
    ) -> dict[str, Any] | None:
        """Persist conversation- & assignment-period-scoped AI qualification."""
        if not number_id or not self.has_v6_schema():
            return None
        from app.leads.rating import rank

        conv = self.get_or_create_conversation(client_id, number_id, phone, now)
        conv_id = str(conv["conversation_id"])
        active_assign = self._active_wa_assignment_for_number(client_id, number_id)
        assign_id = str(active_assign["assignment_id"]) if active_assign else ""
        mm_emp_id = str(active_assign["employee_id"]) if active_assign else ""
        mm_user = str(active_assign.get("staff_username") or "") if active_assign else ""
        ts = _iso(now) or datetime.now(timezone.utc).isoformat()
        rec_list = [str(v).strip() for v in recommended_vehicle_ids if str(v).strip()]
        int_list = [str(v).strip() for v in vehicle_interests if str(v).strip()]

        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                existing = self._connection.execute(
                    """SELECT * FROM conversation_qualifications
                       WHERE client_id=? AND conversation_id=? AND assignment_id=?""",
                    (client_id, conv_id, assign_id),
                ).fetchone()
                if existing is None:
                    qual_id = f"qual_{new_id()}"
                    self._connection.execute(
                        """INSERT INTO conversation_qualifications (
                            client_id, qualification_id, conversation_id, number_id, phone,
                            assignment_id, responsible_mm_employee_id, responsible_mm_username,
                            temperature, reason, source, supporting_event_id,
                            interested_vehicle_id, recommended_vehicle_ids, vehicle_interests,
                            manual_override_by_employee_id, manual_override_at, qualified_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', NULL, ?, ?)""",
                        (
                            client_id, qual_id, conv_id, number_id, phone,
                            assign_id, mm_emp_id, mm_user,
                            temperature, reason, source, supporting_event_id,
                            interested_vehicle_id, json.dumps(rec_list), json.dumps(int_list),
                            ts, ts,
                        ),
                    )
                else:
                    ex = dict(existing)
                    new_temp = ex["temperature"]
                    new_reason = ex["reason"]
                    # Manual overrides are never overwritten by automatic turns
                    if ex["source"] != "manual" and rank(temperature) > rank(ex["temperature"]):
                        new_temp = temperature
                        new_reason = reason
                    merged_rec = list(dict.fromkeys([*json.loads(ex["recommended_vehicle_ids"] or "[]"), *rec_list]))
                    merged_int = list(dict.fromkeys([*json.loads(ex["vehicle_interests"] or "[]"), *int_list]))
                    eff_vehicle = interested_vehicle_id or ex["interested_vehicle_id"]
                    self._connection.execute(
                        """UPDATE conversation_qualifications
                           SET temperature=?, reason=?, supporting_event_id=?,
                               interested_vehicle_id=?, recommended_vehicle_ids=?, vehicle_interests=?,
                               updated_at=?
                           WHERE client_id=? AND qualification_id=?""",
                        (
                            new_temp, new_reason, supporting_event_id or ex["supporting_event_id"],
                            eff_vehicle, json.dumps(merged_rec), json.dumps(merged_int),
                            ts, client_id, ex["qualification_id"],
                        ),
                    )
                self._connection.commit()
                row = self._connection.execute(
                    """SELECT * FROM conversation_qualifications
                       WHERE client_id=? AND conversation_id=? AND assignment_id=?""",
                    (client_id, conv_id, assign_id),
                ).fetchone()
                return dict(row) if row else None
            except Exception:
                self._connection.rollback()
                raise

    def override_conversation_qualification(
        self,
        ctx: AuthContext,
        client_id: str,
        number_id: str,
        phone: str,
        *,
        temperature: str,
        reason: str,
        interested_vehicle_id: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        self.require_v6_schema()
        if not AuthPolicy.can_access_whatsapp_inbox(ctx, client_id, number_id):
            raise PermissionError("Not authorized to override qualification for this WhatsApp account.")
        if temperature not in ("hot", "warm", "cold"):
            raise ValueError("Temperature must be hot, warm, or cold.")
        eff_now = now or datetime.now(timezone.utc)
        ts = _iso(eff_now) or datetime.now(timezone.utc).isoformat()
        conv = self.get_or_create_conversation(client_id, number_id, phone, eff_now)
        conv_id = str(conv["conversation_id"])
        active_assign = self._active_wa_assignment_for_number(client_id, number_id)
        assign_id = str(active_assign["assignment_id"]) if active_assign else ""
        mm_emp_id = str(active_assign["employee_id"]) if active_assign else ""
        mm_user = str(active_assign.get("staff_username") or "") if active_assign else ""

        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                existing = self._connection.execute(
                    """SELECT * FROM conversation_qualifications
                       WHERE client_id=? AND conversation_id=? AND assignment_id=?""",
                    (client_id, conv_id, assign_id),
                ).fetchone()
                prev_val = json.dumps({"temperature": existing["temperature"], "reason": existing["reason"]}) if existing else ""
                if existing is None:
                    qual_id = f"qual_{new_id()}"
                    self._connection.execute(
                        """INSERT INTO conversation_qualifications (
                            client_id, qualification_id, conversation_id, number_id, phone,
                            assignment_id, responsible_mm_employee_id, responsible_mm_username,
                            temperature, reason, source, supporting_event_id,
                            interested_vehicle_id, recommended_vehicle_ids, vehicle_interests,
                            manual_override_by_employee_id, manual_override_at, qualified_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'manual', '', ?, '[]', '[]', ?, ?, ?, ?)""",
                        (
                            client_id, qual_id, conv_id, number_id, phone,
                            assign_id, mm_emp_id, mm_user,
                            temperature, reason.strip() or "Manual override",
                            interested_vehicle_id, ctx.employee_id, ts, ts, ts,
                        ),
                    )
                else:
                    qual_id = existing["qualification_id"]
                    self._connection.execute(
                        """UPDATE conversation_qualifications
                           SET temperature=?, reason=?, source='manual',
                               interested_vehicle_id=CASE WHEN ?!='' THEN ? ELSE interested_vehicle_id END,
                               manual_override_by_employee_id=?, manual_override_at=?, updated_at=?
                           WHERE client_id=? AND qualification_id=?""",
                        (
                            temperature, reason.strip() or existing["reason"],
                            interested_vehicle_id, interested_vehicle_id,
                            ctx.employee_id, ts, ts, client_id, qual_id,
                        ),
                    )
                self._connection.execute(
                    """INSERT INTO audit_logs (
                        client_id, audit_id, actor_employee_id, actor_name, actor_role,
                        action, lead_id, vehicle_id, branch_id, previous_value, updated_value, remarks, created_at
                    ) VALUES (?, ?, ?, ?, ?, 'qualification.override', ?, ?, '', ?, ?, ?, ?)""",
                    (
                        client_id, f"aud_{new_id()}", ctx.employee_id, ctx.username, ctx.role,
                        qual_id, interested_vehicle_id, prev_val,
                        json.dumps({"temperature": temperature, "reason": reason, "number_id": number_id}),
                        reason.strip(), ts,
                    ),
                )
                self._connection.commit()
                return dict(
                    self._connection.execute(
                        "SELECT * FROM conversation_qualifications WHERE client_id=? AND qualification_id=?",
                        (client_id, qual_id),
                    ).fetchone()
                )
            except Exception:
                self._connection.rollback()
                raise

    def _can_view_qualification_row(
        self,
        ctx: AuthContext,
        row: dict[str, Any],
        periods_by_num: dict[str, list[dict[str, Any]]],
        handovers_by_num: dict[str, list[dict[str, Any]]],
    ) -> bool:
        if ctx.role == "admin":
            return True
        if ctx.role != "marketing_manager":
            return False
        nid = str(row.get("number_id") or "")
        if not AuthPolicy.can_access_whatsapp_inbox(ctx, row.get("client_id"), nid):
            return False
        assign_id = str(row.get("assignment_id") or "")
        periods = periods_by_num.get(nid, [])
        active_ids = {
            str(p["assignment_id"])
            for p in periods
            if p.get("ended_at") is None
            and ((ctx.employee_id and p.get("employee_id") == ctx.employee_id) or p.get("username") == ctx.username)
        }
        if assign_id and assign_id in active_ids:
            return True
        # Check explicit active historical handovers
        q_ts = str(row.get("updated_at") or row.get("qualified_at") or "")
        for ho in handovers_by_num.get(nid, []):
            if ho.get("status") != "active" or ho.get("to_employee_id") != ctx.employee_id:
                continue
            d_from = ho.get("date_from")
            d_to = ho.get("date_to")
            if d_from and q_ts < str(d_from):
                continue
            if d_to and q_ts > str(d_to):
                continue
            scope = ho.get("scope_type") or "period"
            if scope == "conversation":
                if (ho.get("phone") and row.get("phone") == ho.get("phone")) or (
                    ho.get("conversation_id") and row.get("conversation_id") == ho.get("conversation_id")
                ):
                    return True
            elif scope in ("period", "date_range"):
                return True
        return False

    def get_conversation_qualification_for_user(
        self, ctx: AuthContext, client_id: str, number_id: str, phone: str
    ) -> dict[str, Any] | None:
        if not self.has_v6_schema() or not AuthPolicy.can_access_whatsapp_inbox(ctx, client_id, number_id):
            return None
        with self._lock:
            rows = [
                dict(r)
                for r in self._connection.execute(
                    """SELECT * FROM conversation_qualifications
                       WHERE client_id=? AND number_id=? AND phone=?
                       ORDER BY updated_at DESC""",
                    (client_id, number_id, phone),
                ).fetchall()
            ]
        if not rows:
            return None
        periods = {number_id: self.list_whatsapp_assignment_periods(client_id, number_id)}
        handovers = {number_id: self.list_historical_handovers(client_id, number_id, active_only=True)}
        for r in rows:
            if self._can_view_qualification_row(ctx, r, periods, handovers):
                return r
        return None

    def list_conversation_qualifications_scoped(
        self,
        ctx: AuthContext,
        client_id: str,
        *,
        number_id: str = "",
        temperature: str = "",
    ) -> list[dict[str, Any]]:
        if not self.has_v6_schema() or not AuthPolicy.can_access_tenant(ctx, client_id):
            return []
        if ctx.role not in ("admin", "marketing_manager"):
            return []
        sql = "SELECT * FROM conversation_qualifications WHERE client_id=?"
        params: list[Any] = [client_id]
        if number_id:
            sql += " AND number_id=?"
            params.append(number_id)
        if temperature:
            sql += " AND temperature=?"
            params.append(temperature)
        sql += " ORDER BY updated_at DESC"
        with self._lock:
            rows = [dict(r) for r in self._connection.execute(sql, tuple(params)).fetchall()]
        periods_by_num: dict[str, list[dict[str, Any]]] = {}
        handovers_by_num: dict[str, list[dict[str, Any]]] = {}
        visible: list[dict[str, Any]] = []
        for r in rows:
            nid = str(r.get("number_id") or "")
            if nid not in periods_by_num:
                periods_by_num[nid] = self.list_whatsapp_assignment_periods(client_id, nid)
                handovers_by_num[nid] = self.list_historical_handovers(client_id, nid, active_only=True)
            if self._can_view_qualification_row(ctx, r, periods_by_num, handovers_by_num):
                visible.append(r)
        return visible

    def list_inbox_conversations_v2(
        self,
        ctx: AuthContext,
        client_id: str,
        *,
        filter_name: str = "all",
        search: str = "",
        number_id: str = "",
        limit: int = 80,
        offset: int = 0,
        auto_resume_cutoff: datetime,
        manual_reasons: frozenset[str],
    ) -> tuple[list[dict[str, Any]], int, dict[str, int]]:
        """Canonical (client_id, number_id, phone) inbox listing from whatsapp_conversations."""
        from app.storage.sqlite_repo import _read_dt

        if not self.has_v2_schema() or not AuthPolicy.can_access_tenant(ctx, client_id):
            return [], 0, {"all": 0, "unread": 0, "read": 0, "ai_active": 0, "ai_paused": 0, "handoff": 0}
        if ctx.role not in ("admin", "marketing_manager"):
            return [], 0, {"all": 0, "unread": 0, "read": 0, "ai_active": 0, "ai_paused": 0, "handoff": 0}

        with self._lock:
            conv_rows = [
                dict(r)
                for r in self._connection.execute(
                    """SELECT * FROM whatsapp_conversations
                       WHERE client_id=? AND number_id != ?
                       ORDER BY updated_at DESC""",
                    (client_id, UNRESOLVED_NUMBER_ID),
                ).fetchall()
            ]
            seen_pairs = {(str(c["number_id"]), str(c["phone"])) for c in conv_rows}
            extra_pairs = self._connection.execute(
                """SELECT DISTINCT number_id, phone, MAX(ts) AS max_ts
                   FROM messages
                   WHERE client_id=? AND number_id != '' AND number_id != ?
                   GROUP BY number_id, phone""",
                (client_id, UNRESOLVED_NUMBER_ID),
            ).fetchall()
            for ep in extra_pairs:
                pair = (str(ep["number_id"]), str(ep["phone"]))
                if pair not in seen_pairs:
                    seen_pairs.add(pair)
                    conv_rows.append({
                        "client_id": client_id,
                        "conversation_id": _stable_id("conv", client_id, pair[0], pair[1]),
                        "number_id": pair[0],
                        "phone": pair[1],
                        "bot_paused": 0,
                        "paused_at": None,
                        "paused_reason": None,
                        "updated_at": ep["max_ts"],
                    })

        scoped_convs: list[dict[str, Any]] = []
        for cv in conv_rows:
            nid = str(cv["number_id"] or "")
            if not AuthPolicy.can_access_whatsapp_inbox(ctx, client_id, nid):
                continue
            if number_id and nid != number_id:
                continue
            scoped_convs.append(cv)

        needle = (search or "").strip().lower()
        cutoff_iso = _iso(auto_resume_cutoff) or ""
        has_last_read_col = self._table_has_col("whatsapp_conversations", "last_read_at")
        enriched: list[dict[str, Any]] = []
        counts = {"all": 0, "unread": 0, "read": 0, "ai_active": 0, "ai_paused": 0, "handoff": 0}

        for cv in scoped_convs:
            nid = str(cv["number_id"])
            phone = str(cv["phone"])
            cust = self.get_customer(client_id, phone)
            last_read = (cv.get("last_read_at") if has_last_read_col else None) or (
                _iso(cust.last_read_at) if cust and cust.last_read_at else None
            )
            msgs = self.list_messages(client_id, phone, limit=200, number_id=nid)
            # Assignment-period & handover filtering for Marketing Manager
            if ctx.role == "marketing_manager":
                periods = self.list_whatsapp_assignment_periods(client_id, nid)
                handovers = self.list_historical_handovers(client_id, nid, active_only=True)
                msgs = [
                    m for m in msgs
                    if AuthPolicy.can_access_message(
                        ctx, client_id, m, assignment_periods=periods, handovers=handovers
                    )
                ]

            last_msg = msgs[-1] if msgs else None
            unread = sum(
                1 for m in msgs
                if m.direction == "in"
                and not (m.meta or {}).get("history_read")
                and (not last_read or (_iso(m.ts) or "") > str(last_read))
            )
            paused = bool(cv.get("bot_paused"))
            paused_at = str(cv.get("paused_at") or "")
            paused_reason = str(cv.get("paused_reason") or "")
            eff_paused = paused and (not paused_at or paused_at > cutoff_iso)
            is_handoff = eff_paused and paused_reason not in manual_reasons

            if needle:
                name_hit = cust and cust.name and needle in cust.name.lower()
                phone_hit = needle in phone.lower()
                msg_hit = any(needle in (m.text or "").lower() for m in msgs)
                if not (name_hit or phone_hit or msg_hit):
                    continue

            counts["all"] += 1
            if unread > 0:
                counts["unread"] += 1
            else:
                counts["read"] += 1
            if eff_paused:
                counts["ai_paused"] += 1
                if is_handoff:
                    counts["handoff"] += 1
            else:
                counts["ai_active"] += 1

            if filter_name == "unread" and unread == 0:
                continue
            if filter_name == "read" and unread > 0:
                continue
            if filter_name == "ai_active" and eff_paused:
                continue
            if filter_name == "ai_paused" and not eff_paused:
                continue
            if filter_name == "handoff" and not is_handoff:
                continue

            enriched.append({
                "conversation": cv,
                "conversation_id": cv["conversation_id"],
                "number_id": nid,
                "phone": phone,
                "customer": cust,
                "unread_count": unread,
                "last_message": last_msg,
                "bot_paused": eff_paused,
                "paused_at": _read_dt(paused_at) if paused_at else None,
                "paused_reason": paused_reason or None,
                "handoff": is_handoff,
            })

        enriched.sort(
            key=lambda x: (
                _iso(x["last_message"].ts) if x["last_message"] else str(x["conversation"].get("updated_at") or "")
            ),
            reverse=True,
        )
        total_filtered = len(enriched)
        return enriched[offset : offset + limit], total_filtered, counts

    def resolve_and_record_handoff(
        self,
        *,
        client_id: str,
        number_id: str,
        phone: str,
        reason: str,
        summary: str,
        now: datetime,
        vehicle_id: str = "",
    ) -> dict[str, Any]:
        """Resolve authorized handoff recipients (pre-assignment MM vs post-assignment Exec+BM) and record event."""
        ts = _iso(now) or datetime.now(timezone.utc).isoformat()
        recipients: list[dict[str, Any]] = []
        routing_status = "missing_recipient"
        opp_id = ""
        conv_id = ""

        with self._lock:
            if self.has_v2_schema():
                if number_id:
                    conv_row = self._connection.execute(
                        "SELECT conversation_id FROM whatsapp_conversations WHERE client_id=? AND number_id=? AND phone=?",
                        (client_id, number_id, phone),
                    ).fetchone()
                    if conv_row:
                        conv_id = str(conv_row["conversation_id"])

                active_opps = [
                    dict(r)
                    for r in self._connection.execute(
                        """SELECT * FROM sales_opportunities
                           WHERE client_id=? AND phone=?
                             AND status NOT IN ('sold', 'converted_sold', 'lost', 'cancelled')
                           ORDER BY updated_at DESC""",
                        (client_id, phone),
                    ).fetchall()
                ]
                target_opp: dict[str, Any] | None = None
                if vehicle_id:
                    matched = [o for o in active_opps if o.get("vehicle_id") == vehicle_id]
                    if len(matched) == 1:
                        target_opp = matched[0]
                    elif len(matched) > 1:
                        routing_status = "admin_review"
                elif len(active_opps) == 1:
                    target_opp = active_opps[0]
                elif len(active_opps) > 1:
                    # Multiple active opportunities for same customer — narrow by source_number_id if unique
                    num_opps = [o for o in active_opps if number_id and o.get("source_number_id") == number_id]
                    if len(num_opps) == 1:
                        target_opp = num_opps[0]
                    else:
                        routing_status = "admin_review"

                if target_opp is not None:
                    opp_id = str(target_opp["lead_id"])
                    exec_emp_id = str(target_opp.get("current_exec_employee_id") or "")
                    br_id = str(target_opp.get("branch_id") or "")
                    if exec_emp_id:
                        ex = self._connection.execute(
                            "SELECT employee_id, username, name, phone, role, active FROM staff_users WHERE client_id=? AND employee_id=? AND active=1",
                            (client_id, exec_emp_id),
                        ).fetchone()
                        if ex and ex["phone"]:
                            recipients.append({**dict(ex), "recipient_role": "sales_executive"})
                    if br_id:
                        bm_rows = self._connection.execute(
                            """SELECT employee_id, username, name, phone, role, branch_id, active, requires_branch_assignment
                               FROM staff_users WHERE client_id=? AND active=1""",
                            (client_id,),
                        ).fetchall()
                        for bm in bm_rows:
                            if normalize_role(bm["role"]) != "branch_manager":
                                continue
                            if "requires_branch_assignment" in bm.keys() and bm["requires_branch_assignment"]:
                                continue
                            if bm["branch_id"] == br_id and bm["phone"]:
                                recipients.append({**dict(bm), "recipient_role": "branch_manager"})
                    routing_status = "notified_assigned" if recipients else "missing_recipient"
                elif routing_status != "admin_review" and number_id:
                    # Pre-assignment: notify active Marketing Manager assigned to number_id
                    mm_row = self._connection.execute(
                        """SELECT s.employee_id, s.username, s.name, s.phone, s.role, s.active
                           FROM whatsapp_number_assignments a
                           JOIN staff_users s ON s.client_id=a.client_id AND s.employee_id=a.employee_id
                           WHERE a.client_id=? AND a.number_id=? AND a.ended_at IS NULL AND s.active=1
                           LIMIT 1""",
                        (client_id, number_id),
                    ).fetchone()
                    if mm_row and mm_row["phone"]:
                        recipients.append({**dict(mm_row), "recipient_role": "marketing_manager"})
                        routing_status = "notified_mm"
                    else:
                        routing_status = "missing_recipient"

                handoff_id = f"ho_{new_id()}"
                rec_emp_ids = [str(r["employee_id"]) for r in recipients if r.get("employee_id")]
                if self._table_exists("handoff_events"):
                    self._connection.execute(
                        """INSERT INTO handoff_events (
                            client_id, handoff_id, conversation_id, number_id, phone,
                            reason, summary, routing_status, recipient_employee_ids, opportunity_id, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            client_id, handoff_id, conv_id, number_id, phone,
                            reason, summary, routing_status, json.dumps(rec_emp_ids), opp_id, ts,
                        ),
                    )
                # Write in-app notification for each resolved recipient (or Admin review if missing/ambiguous)
                for rec in recipients:
                    emp_id = str(rec.get("employee_id") or "")
                    if not emp_id:
                        continue
                    self._connection.execute(
                        """INSERT INTO notifications (
                            client_id, notification_id, recipient_employee_id, recipient_role,
                            branch_id, kind, title, body, entity_type, entity_id, is_read, created_at
                        ) VALUES (?, ?, ?, ?, ?, 'handoff_alert', 'Customer Needs Human Follow-Up', ?, 'handoff', ?, 0, ?)""",
                        (
                            client_id, f"ntf_{new_id()}", emp_id, rec["recipient_role"],
                            str(rec.get("branch_id") or ""),
                            f"Customer {phone} ({reason}): {summary[:140]}",
                            opp_id or handoff_id, ts,
                        ),
                    )
                self._connection.commit()
                return {
                    "handoff_id": handoff_id,
                    "routing_status": routing_status,
                    "recipients": recipients,
                    "opportunity_id": opp_id,
                }
        return {
            "handoff_id": "",
            "routing_status": "legacy",
            "recipients": [],
            "opportunity_id": "",
        }

    def claim_conversation_alert(self, alert: Any) -> bool:
        """Claim an alert scoped by (client_id, number_id, phone, car_id) when v6 exists."""
        from app.storage.sqlite_repo import _dt

        if not self.has_v6_schema():
            return self.claim_alert(alert)
        with self._lock:
            cursor = self._connection.execute(
                """INSERT INTO conversation_alerts (
                    client_id, number_id, phone, car_id, requirement_id, kind, status,
                    batch_id, wa_message_id, reason, conversation_id, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?)
                ON CONFLICT (client_id, number_id, phone, car_id) DO UPDATE SET
                  requirement_id=excluded.requirement_id, kind=excluded.kind,
                  created_at=excluded.created_at, status='pending', batch_id=excluded.batch_id,
                  wa_message_id=NULL, reason=NULL, updated_at=excluded.updated_at,
                  conversation_id=excluded.conversation_id
                WHERE conversation_alerts.status IN ('failed', 'dry_run')""",
                (
                    alert.client_id, alert.number_id or "", alert.phone, alert.car_id,
                    alert.requirement_id, alert.kind, alert.batch_id, alert.wa_message_id,
                    alert.reason, alert.conversation_id or "", _dt(alert.created_at), _dt(alert.updated_at or alert.created_at),
                ),
            )
            self._connection.commit()
            return cursor.rowcount == 1

    def mark_conversation_alert(
        self,
        client_id: str,
        number_id: str,
        phone: str,
        car_id: str,
        status: str,
        *,
        at: datetime,
        wa_message_id: str | None = None,
        reason: str | None = None,
    ) -> None:
        from app.storage.sqlite_repo import _dt

        if not self.has_v6_schema():
            return self.mark_alert(client_id, phone, car_id, status, at=at, wa_message_id=wa_message_id, reason=reason)
        with self._lock:
            self._connection.execute(
                """UPDATE conversation_alerts
                   SET status=?, updated_at=?, wa_message_id=?, reason=?
                   WHERE client_id=? AND number_id=? AND phone=? AND car_id=?""",
                (status, _dt(at), wa_message_id, reason, client_id, number_id or "", phone, car_id),
            )
            self._connection.commit()

    def alerted_car_ids_for_number(self, client_id: str, phone: str, number_id: str = "") -> set[str]:
        if not self.has_v6_schema():
            return self.alerted_car_ids(client_id, phone)
        with self._lock:
            rows = self._connection.execute(
                """SELECT car_id FROM conversation_alerts
                   WHERE client_id=? AND number_id=? AND phone=? AND status IN ('pending', 'sent')""",
                (client_id, number_id or "", phone),
            ).fetchall()
        return {r["car_id"] for r in rows}

    def list_conversation_alerts(
        self,
        client_id: str,
        *,
        phone: str | None = None,
        number_id: str | None = None,
        since: datetime | None = None,
        limit: int = 200,
    ) -> list[Any]:
        from app.storage.models import AlertLog
        from app.storage.sqlite_repo import _dt, _read_dt

        if not self.has_v6_schema():
            return self.list_alerts(client_id, phone=phone, since=since, limit=limit)
        sql = "SELECT * FROM conversation_alerts WHERE client_id=?"
        params: list[Any] = [client_id]
        if phone is not None:
            sql += " AND phone=?"
            params.append(phone)
        if number_id is not None:
            sql += " AND number_id=?"
            params.append(number_id)
        if since is not None:
            sql += " AND created_at>=?"
            params.append(_dt(since))
        sql += " ORDER BY created_at DESC, car_id DESC LIMIT ?"
        params.append(limit)
        with self._lock:
            rows = self._connection.execute(sql, tuple(params)).fetchall()
        return [
            AlertLog(
                client_id=r["client_id"],
                phone=r["phone"],
                car_id=r["car_id"],
                requirement_id=r["requirement_id"],
                kind=r["kind"],
                created_at=_read_dt(r["created_at"]),
                status=r["status"],
                batch_id=r["batch_id"],
                wa_message_id=r["wa_message_id"],
                reason=r["reason"],
                updated_at=_read_dt(r["updated_at"]),
                number_id=r["number_id"],
                conversation_id=r["conversation_id"],
            )
            for r in rows
        ]

    # --- Phase 5.1: Marketing Manager AI Lead Dashboard, Review & Notifications ---

    def _enrich_qualification_row(
        self,
        ctx: AuthContext,
        client_id: str,
        row: dict[str, Any],
        *,
        accounts_by_num: dict[str, dict[str, Any]],
        periods_by_num: dict[str, list[dict[str, Any]]],
        handovers_by_num: dict[str, list[dict[str, Any]]],
        opps_by_phone: dict[str, list[dict[str, Any]]],
    ) -> dict[str, Any]:
        nid = str(row.get("number_id") or "")
        phone = str(row.get("phone") or "")
        cust = self.get_customer(client_id, phone)
        acc = accounts_by_num.get(nid, {})
        reqs = self.list_requirements(client_id, "active", phone, number_id=nid)
        enqs = self.list_enquiries(client_id, limit=10, phone=phone, number_id=nid)
        # Filter requirements & enquiries by assignment-period boundary for Marketing Managers
        if ctx.role == "marketing_manager":
            periods = periods_by_num.get(nid, [])
            handovers = handovers_by_num.get(nid, [])
            reqs = [
                rq for rq in reqs
                if AuthPolicy.can_access_message(
                    ctx,
                    client_id,
                    {"client_id": client_id, "phone": phone, "number_id": nid, "ts": rq.created_at.isoformat(), "meta": {"number_id": nid}},
                    assignment_periods=periods,
                    handovers=handovers,
                )
            ]
            enqs = [
                eq for eq in enqs
                if AuthPolicy.can_access_message(
                    ctx,
                    client_id,
                    {"client_id": client_id, "phone": phone, "number_id": nid, "ts": eq.created_at.isoformat(), "meta": {"number_id": nid}},
                    assignment_periods=periods,
                    handovers=handovers,
                )
            ]
        latest_req = reqs[0] if reqs else None
        latest_enq = enqs[0] if enqs else None

        with self._lock:
            conv_row = self._connection.execute(
                "SELECT bot_paused, paused_reason, paused_at, updated_at FROM whatsapp_conversations WHERE client_id=? AND number_id=? AND phone=?",
                (client_id, nid, phone),
            ).fetchone()
            ho_rows = (
                [
                    dict(h)
                    for h in self._connection.execute(
                        "SELECT * FROM handoff_events WHERE client_id=? AND number_id=? AND phone=? ORDER BY created_at DESC LIMIT 5",
                        (client_id, nid, phone),
                    ).fetchall()
                ]
                if self._table_exists("handoff_events")
                else []
            )
            sup_msg = None
            if row.get("supporting_event_id"):
                sup_row = self._connection.execute(
                    "SELECT id, text, ts, direction, number_id, conversation_id, meta FROM messages WHERE client_id=? AND id=?",
                    (client_id, row["supporting_event_id"]),
                ).fetchone()
                if sup_row:
                    sup_dict = dict(sup_row)
                    if ctx.role == "admin" or AuthPolicy.can_access_message(
                        ctx,
                        client_id,
                        sup_dict,
                        assignment_periods=periods_by_num.get(nid, []),
                        handovers=handovers_by_num.get(nid, []),
                    ):
                        sup_msg = sup_dict["text"]

        bot_paused = bool(conv_row["bot_paused"]) if conv_row else False
        paused_reason = str(conv_row["paused_reason"] or "") if conv_row else ""
        has_handoff = bool(ho_rows) or (bot_paused and paused_reason not in ("", "dashboard", "dashboard_reply", "dashboard_resume"))
        ai_state = "handoff" if (bot_paused and paused_reason not in ("", "dashboard", "dashboard_reply", "dashboard_resume")) else ("ai_paused" if bot_paused else "ai_active")

        rel_opps = [
            o for o in opps_by_phone.get(phone, [])
            if (o.get("source_number_id") == nid or not o.get("source_number_id"))
        ]
        eff_review_state = str(row.get("review_state") or "new")
        if rel_opps and eff_review_state == "new":
            eff_review_state = "forwarded"
        elif has_handoff and eff_review_state == "new":
            eff_review_state = "human_attention"

        rec_ids = json.loads(row.get("recommended_vehicle_ids") or "[]")
        interests = json.loads(row.get("vehicle_interests") or "[]")
        enq_text = f"{latest_enq.interest or ''} {latest_enq.notes or ''}".lower() if latest_enq else ""

        item = dict(row)
        item.update({
            "customer_name": (cust.name if cust and cust.name else "") or (latest_enq.name if latest_enq and latest_enq.name else ""),
            "whatsapp_account_label": acc.get("label") or nid,
            "whatsapp_display_phone": acc.get("display_phone") or nid,
            "recommended_vehicle_ids": rec_ids,
            "vehicle_interests": interests,
            "budget_max": (latest_req.budget_max if latest_req else None) or (latest_enq.budget if latest_enq else None),
            "fuel": latest_req.fuel if latest_req else None,
            "model": latest_req.model if latest_req else None,
            "make": latest_req.make if latest_req else None,
            "notes": (latest_req.notes if latest_req else None) or (latest_enq.notes if latest_enq else None),
            "callback_requested": "call" in enq_text or "callback" in enq_text,
            "visit_requested": "visit" in enq_text or "showroom" in enq_text,
            "test_drive_requested": "test drive" in enq_text or "test_drive" in enq_text,
            "finance_requested": "emi" in enq_text or "loan" in enq_text or "finance" in enq_text,
            "supporting_message_text": sup_msg,
            "review_state": eff_review_state,
            "ai_state": ai_state,
            "bot_paused": bot_paused,
            "human_attention_required": has_handoff,
            "last_interaction": (conv_row["updated_at"] if conv_row else None) or row.get("updated_at"),
            "related_opportunities": rel_opps,
            "forwarded_count": len(rel_opps),
        })
        return item

    def get_mm_dashboard_summary(self, ctx: AuthContext, client_id: str) -> dict[str, Any]:
        if not AuthPolicy.can_access_tenant(ctx, client_id) or ctx.role not in ("admin", "marketing_manager"):
            raise PermissionError("Marketing Manager or Admin access required.")
        quals = self.list_qualifications_enriched_paginated(ctx, client_id, page=1, page_size=1000)["items"]
        opps = self.list_sales_opportunities(ctx, client_id)
        notifs = self.list_notifications_scoped(ctx, client_id)
        accounts = self.list_whatsapp_accounts(client_id, ctx=ctx)

        assigned_account = None
        if ctx.role == "marketing_manager":
            assigned_account = next(
                (a for a in accounts if a.get("number_id") in ctx.assigned_number_ids),
                None,
            )

        hot_q = sum(1 for q in quals if q["temperature"] == "hot")
        warm_q = sum(1 for q in quals if q["temperature"] == "warm")
        cold_q = sum(1 for q in quals if q["temperature"] == "cold")
        pending_rev = sum(1 for q in quals if q["review_state"] == "new")
        human_att = sum(1 for q in quals if q["human_attention_required"] or q["review_state"] == "human_attention")

        closed_statuses = {"sold", "converted_sold", "lost", "cancelled"}
        conv_statuses = {"sold", "converted_sold"}
        lost_statuses = {"lost", "cancelled"}
        return {
            "assigned_account": assigned_account,
            "account_unassigned": bool(ctx.role == "marketing_manager" and assigned_account is None),
            "counts": {
                "hot_qualifications": hot_q,
                "warm_qualifications": warm_q,
                "cold_qualifications": cold_q,
                "pending_review": pending_rev,
                "human_attention": human_att,
                "total_qualifications": len(quals),
                "forwarded_opportunities": len(opps),
                "active_forwarded_opportunities": sum(1 for o in opps if o.get("status") not in closed_statuses),
                "converted_opportunities": sum(1 for o in opps if o.get("status") in conv_statuses),
                "lost_or_cancelled_opportunities": sum(1 for o in opps if o.get("status") in lost_statuses),
                "unread_notifications": sum(1 for n in notifs if not n.get("is_read")),
            },
        }

    def list_qualifications_enriched_paginated(
        self,
        ctx: AuthContext,
        client_id: str,
        *,
        number_id: str = "",
        temperature: str = "",
        source: str = "",
        review_state: str = "",
        search: str = "",
        date_from: str = "",
        date_to: str = "",
        assigned_state: str = "",
        human_attention: str = "",
        ai_state: str = "",
        page: int = 1,
        page_size: int = 25,
    ) -> dict[str, Any]:
        if not AuthPolicy.can_access_tenant(ctx, client_id) or ctx.role not in ("admin", "marketing_manager"):
            return {"items": [], "total": 0, "page": 1, "page_size": page_size, "total_pages": 1}
        raw = self.list_conversation_qualifications_scoped(
            ctx, client_id, number_id=number_id, temperature=temperature
        )
        accounts = self.list_whatsapp_accounts(client_id, ctx=ctx)
        accounts_by_num = {str(a["number_id"]): a for a in accounts}
        periods_by_num: dict[str, list[dict[str, Any]]] = {}
        handovers_by_num: dict[str, list[dict[str, Any]]] = {}
        for r in raw:
            nid = str(r.get("number_id") or "")
            if nid not in periods_by_num:
                periods_by_num[nid] = self.list_whatsapp_assignment_periods(client_id, nid)
                handovers_by_num[nid] = self.list_historical_handovers(client_id, nid, active_only=True)
        opps_by_phone: dict[str, list[dict[str, Any]]] = {}
        for o in self.list_opportunities_enriched(ctx, client_id):
            opps_by_phone.setdefault(str(o.get("phone") or ""), []).append(o)

        enriched = [
            self._enrich_qualification_row(
                ctx,
                client_id,
                r,
                accounts_by_num=accounts_by_num,
                periods_by_num=periods_by_num,
                handovers_by_num=handovers_by_num,
                opps_by_phone=opps_by_phone,
            )
            for r in raw
        ]
        needle = search.strip().lower()
        filtered: list[dict[str, Any]] = []
        for it in enriched:
            if source and it.get("source") != source:
                continue
            if review_state and it.get("review_state") != review_state:
                continue
            if assigned_state == "assigned" and not it.get("related_opportunities"):
                continue
            if assigned_state == "unassigned" and it.get("related_opportunities"):
                continue
            if human_attention == "yes" and not it.get("human_attention_required"):
                continue
            if ai_state and it.get("ai_state") != ai_state:
                continue
            q_ts = str(it.get("updated_at") or it.get("qualified_at") or "")
            if date_from and q_ts[:10] < date_from:
                continue
            if date_to and q_ts[:10] > date_to:
                continue
            if needle:
                hay = " ".join(
                    str(x or "")
                    for x in (
                        it.get("customer_name"),
                        it.get("phone"),
                        it.get("reason"),
                        it.get("model"),
                        it.get("make"),
                        it.get("interested_vehicle_id"),
                        " ".join(it.get("recommended_vehicle_ids") or []),
                    )
                ).lower()
                if needle not in hay:
                    continue
            filtered.append(it)

        filtered.sort(
            key=lambda x: (str(x.get("updated_at") or ""), str(x.get("qualification_id") or "")),
            reverse=True,
        )
        total = len(filtered)
        eff_size = max(1, min(100, int(page_size or 25)))
        total_pages = max(1, (total + eff_size - 1) // eff_size)
        eff_page = max(1, min(total_pages, int(page or 1)))
        start = (eff_page - 1) * eff_size
        return {
            "items": filtered[start : start + eff_size],
            "total": total,
            "page": eff_page,
            "page_size": eff_size,
            "total_pages": total_pages,
        }

    def get_qualification_detail(
        self, ctx: AuthContext, client_id: str, qualification_id: str
    ) -> dict[str, Any] | None:
        if not self.has_v6_schema() or not AuthPolicy.can_access_tenant(ctx, client_id):
            return None
        if ctx.role not in ("admin", "marketing_manager"):
            return None
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM conversation_qualifications WHERE client_id=? AND qualification_id=?",
                (client_id, qualification_id),
            ).fetchone()
        if not row:
            return None
        q = dict(row)
        nid = str(q["number_id"] or "")
        phone = str(q["phone"] or "")
        periods = {nid: self.list_whatsapp_assignment_periods(client_id, nid)}
        handovers = {nid: self.list_historical_handovers(client_id, nid, active_only=True)}
        if not self._can_view_qualification_row(ctx, q, periods, handovers):
            return None
        accounts_by_num = {str(a["number_id"]): a for a in self.list_whatsapp_accounts(client_id, ctx=ctx)}
        opps = self.list_opportunities_enriched(ctx, client_id)
        opps_by_phone = {phone: [o for o in opps if o.get("phone") == phone]}
        enriched = self._enrich_qualification_row(
            ctx,
            client_id,
            q,
            accounts_by_num=accounts_by_num,
            periods_by_num=periods,
            handovers_by_num=handovers,
            opps_by_phone=opps_by_phone,
        )
        msgs = self.list_messages(client_id, phone, limit=60, number_id=nid)
        if ctx.role == "marketing_manager":
            msgs = [
                m for m in msgs
                if AuthPolicy.can_access_message(
                    ctx, client_id, m, assignment_periods=periods[nid], handovers=handovers[nid]
                )
            ]
        reqs = self.list_requirements(client_id, None, phone, number_id=nid)
        enqs = self.list_enquiries(client_id, limit=20, phone=phone, number_id=nid)
        if ctx.role == "marketing_manager":
            reqs = [
                rq for rq in reqs
                if AuthPolicy.can_access_message(
                    ctx, client_id, {"client_id": client_id, "phone": phone, "number_id": nid, "ts": rq.created_at.isoformat(), "meta": {"number_id": nid}},
                    assignment_periods=periods[nid], handovers=handovers[nid],
                )
            ]
            enqs = [
                eq for eq in enqs
                if AuthPolicy.can_access_message(
                    ctx, client_id, {"client_id": client_id, "phone": phone, "number_id": nid, "ts": eq.created_at.isoformat(), "meta": {"number_id": nid}},
                    assignment_periods=periods[nid], handovers=handovers[nid],
                )
            ]
        return {
            "qualification": enriched,
            "messages": [
                {
                    "id": m.id,
                    "direction": m.direction,
                    "text": m.text,
                    "ts": m.ts.isoformat(),
                    "source": m.source,
                }
                for m in msgs
            ],
            "requirements": [
                {
                    "id": rq.id,
                    "make": rq.make,
                    "model": rq.model,
                    "budget_max": rq.budget_max,
                    "min_year": rq.min_year,
                    "fuel": rq.fuel,
                    "status": rq.status,
                    "notes": rq.notes,
                    "created_at": rq.created_at.isoformat(),
                }
                for rq in reqs
            ],
            "enquiries": [
                {
                    "id": eq.id,
                    "name": eq.name,
                    "interest": eq.interest,
                    "budget": eq.budget,
                    "notes": eq.notes,
                    "created_at": eq.created_at.isoformat(),
                }
                for eq in enqs
            ],
        }

    def mark_qualification_reviewed(
        self,
        ctx: AuthContext,
        client_id: str,
        qualification_id: str,
        *,
        review_state: str = "reviewed",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        if not AuthPolicy.can_access_tenant(ctx, client_id) or ctx.role not in ("admin", "marketing_manager"):
            raise PermissionError("Not authorized to review qualifications.")
        if review_state not in ("new", "reviewed", "human_attention"):
            raise ValueError("Invalid review_state.")
        detail = self.get_qualification_detail(ctx, client_id, qualification_id)
        if not detail:
            raise ValueError("Qualification not found or outside authorized scope.")
        ts = _iso(now) or datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                if self._table_has_col("conversation_qualifications", "review_state"):
                    self._connection.execute(
                        """UPDATE conversation_qualifications
                           SET review_state=?, reviewed_by_employee_id=?, reviewed_by_username=?, reviewed_at=?, updated_at=?
                           WHERE client_id=? AND qualification_id=?""",
                        (review_state, ctx.employee_id, ctx.username, ts, ts, client_id, qualification_id),
                    )
                self._connection.execute(
                    """INSERT INTO audit_logs (
                        client_id, audit_id, actor_employee_id, actor_name, actor_role,
                        action, lead_id, vehicle_id, branch_id, previous_value, updated_value, remarks, created_at
                    ) VALUES (?, ?, ?, ?, ?, 'qualification.review', ?, '', '', ?, ?, ?, ?)""",
                    (
                        client_id, f"aud_{new_id()}", ctx.employee_id, ctx.username, ctx.role,
                        qualification_id, detail["qualification"].get("review_state", ""), review_state,
                        f"Marked qualification {review_state}", ts,
                    ),
                )
                self._connection.commit()
                return dict(
                    self._connection.execute(
                        "SELECT * FROM conversation_qualifications WHERE client_id=? AND qualification_id=?",
                        (client_id, qualification_id),
                    ).fetchone()
                )
            except Exception:
                self._connection.rollback()
                raise

    def mark_notification_read(
        self, ctx: AuthContext, client_id: str, notification_id: str
    ) -> bool:
        if not AuthPolicy.can_access_tenant(ctx, client_id) or not self.has_v2_schema():
            return False
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM notifications WHERE client_id=? AND notification_id=?",
                (client_id, notification_id),
            ).fetchone()
            if not row or not AuthPolicy.can_view_notification(ctx, dict(row)):
                raise PermissionError("Not authorized to update this notification.")
            self._connection.execute(
                "UPDATE notifications SET is_read=1 WHERE client_id=? AND notification_id=?",
                (client_id, notification_id),
            )
            self._connection.commit()
        return True

    def mark_all_notifications_read(self, ctx: AuthContext, client_id: str) -> int:
        if not AuthPolicy.can_access_tenant(ctx, client_id) or not self.has_v2_schema():
            return 0
        with self._lock:
            if ctx.role == "admin":
                cur = self._connection.execute(
                    "UPDATE notifications SET is_read=1 WHERE client_id=? AND is_read=0",
                    (client_id,),
                )
            elif ctx.employee_id:
                cur = self._connection.execute(
                    "UPDATE notifications SET is_read=1 WHERE client_id=? AND recipient_employee_id=? AND is_read=0",
                    (client_id, ctx.employee_id),
                )
            else:
                return 0
            self._connection.commit()
            return int(cur.rowcount or 0)

    def list_notifications_paginated(
        self,
        ctx: AuthContext,
        client_id: str,
        *,
        status: str = "all",
        kind: str = "",
        date_from: str = "",
        date_to: str = "",
        page: int = 1,
        page_size: int = 25,
    ) -> dict[str, Any]:
        all_rows = self.list_notifications_scoped(ctx, client_id)
        unread_count = sum(1 for r in all_rows if not int(r.get("is_read") or 0))
        filtered = all_rows
        st = (status or "all").strip().lower()
        if st == "unread":
            filtered = [r for r in filtered if not int(r.get("is_read") or 0)]
        elif st == "read":
            filtered = [r for r in filtered if int(r.get("is_read") or 0)]
        if kind.strip():
            k_low = kind.strip().lower()
            filtered = [r for r in filtered if str(r.get("kind") or "").lower() == k_low]
        if date_from.strip():
            filtered = [r for r in filtered if str(r.get("created_at") or "") >= date_from.strip()]
        if date_to.strip():
            d_to = date_to.strip()
            end_bound = d_to + "T23:59:59" if len(d_to) == 10 else d_to
            filtered = [r for r in filtered if str(r.get("created_at") or "") <= end_bound]
        total = len(filtered)
        psize = max(1, min(int(page_size or 25), 100))
        total_pages = max(1, -(-total // psize))
        cur_page = min(max(int(page or 1), 1), total_pages)
        page_items = filtered[(cur_page - 1) * psize : cur_page * psize]
        return {
            "notifications": page_items,
            "items": page_items,
            "total": total,
            "unread_count": unread_count,
            "page": cur_page,
            "page_size": psize,
            "total_pages": total_pages,
        }

    # --- Phase 6: Branch Manager Operational Dashboard, Workload, Inventory & Reports ---

    def _resolve_authorized_branch(
        self, ctx: AuthContext, client_id: str, requested_branch_id: str = ""
    ) -> tuple[str, str]:
        """Resolve (branch_id, branch_name) strictly from AuthContext; fail closed on invalid/cross-branch."""
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Unauthorized tenant access.")
        if ctx.role not in ("admin", "branch_manager"):
            raise PermissionError("Branch Manager or Admin access required.")
        self.require_v2_schema()
        req = (requested_branch_id or "").strip()
        with self._lock:
            branches = [
                dict(r)
                for r in self._connection.execute(
                    "SELECT branch_id, name, active FROM branches WHERE client_id=? AND active=1",
                    (client_id,),
                ).fetchall()
            ]
        if ctx.role == "branch_manager":
            if not ctx.has_valid_branch:
                raise PermissionError("Branch Manager does not have a valid branch assignment.")
            matched = None
            for b in branches:
                if ctx.branch_id and b["branch_id"] == ctx.branch_id:
                    matched = b
                    break
                if ctx.branch_name and b["name"].strip().lower() == ctx.branch_name.strip().lower():
                    matched = b
                    break
            if not matched:
                raise PermissionError("Assigned branch not found or inactive.")
            if req and req != matched["branch_id"] and req.lower() != matched["name"].strip().lower():
                raise PermissionError("Branch Manager cannot access another branch.")
            return matched["branch_id"], matched["name"]

        # Admin: optional branch filter or tenant-wide ("", "")
        if not req:
            return "", ""
        for b in branches:
            if b["branch_id"] == req or b["name"].strip().lower() == req.lower():
                return b["branch_id"], b["name"]
        raise ValueError(f"Branch '{req}' not found.")

    def _enrich_opportunities_rows(self, client_id: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not rows:
            return []
        with self._lock:
            branches_by_id = {
                b["branch_id"]: b["name"]
                for b in self._connection.execute("SELECT branch_id, name FROM branches WHERE client_id=?", (client_id,)).fetchall()
            }
            staff_by_emp = {
                s["employee_id"]: dict(s)
                for s in self._connection.execute(
                    "SELECT employee_id, username, name, phone, role, showroom FROM staff_users WHERE client_id=? AND employee_id!=''",
                    (client_id,),
                ).fetchall()
            }
            conv_by_lead = {
                c["lead_id"]: dict(c)
                for c in self._connection.execute(
                    "SELECT lead_id, status, verified_at FROM sales_conversions WHERE client_id=?",
                    (client_id,),
                ).fetchall()
            }
            handoff_counts: dict[str, int] = {}
            for h in self._connection.execute(
                "SELECT opportunity_id, COUNT(*) AS cnt FROM handoff_events WHERE client_id=? AND opportunity_id!='' GROUP BY opportunity_id",
                (client_id,),
            ).fetchall():
                handoff_counts[h["opportunity_id"]] = int(h["cnt"] or 0)
        out: list[dict[str, Any]] = []
        for it in rows:
            cur_exec = staff_by_emp.get(it.get("current_exec_employee_id") or "")
            init_exec = staff_by_emp.get(it.get("initial_exec_employee_id") or "")
            mm_emp = staff_by_emp.get(it.get("original_mm_employee_id") or "")
            b_name = branches_by_id.get(it.get("branch_id") or "", "")
            conv = conv_by_lead.get(it["lead_id"])
            enriched = dict(it)
            enriched["branch_name"] = b_name
            enriched["original_mm_name"] = it.get("original_mm_name") or (mm_emp["name"] if mm_emp else "")
            enriched["original_mm_phone"] = it.get("original_mm_phone") or (mm_emp["phone"] if mm_emp else "")
            enriched["original_mm_username"] = it.get("original_mm_username") or (mm_emp["username"] if mm_emp else "")
            enriched["initial_exec_name"] = init_exec["name"] if init_exec else ""
            enriched["initial_exec_phone"] = init_exec["phone"] if init_exec else ""
            enriched["current_exec_name"] = cur_exec["name"] if cur_exec else ""
            enriched["current_exec_username"] = cur_exec["username"] if cur_exec else ""
            enriched["current_exec_phone"] = cur_exec["phone"] if cur_exec else ""
            enriched["conversion_status"] = (conv["status"] if conv else (it.get("sale_verification_status") or "none")) or "none"
            enriched["handoff_count"] = handoff_counts.get(it["lead_id"], 0)
            out.append(enriched)
        return out

    def list_branch_executives_workload(
        self, ctx: AuthContext, client_id: str, *, branch_id: str = ""
    ) -> list[dict[str, Any]]:
        b_id, b_name = self._resolve_authorized_branch(ctx, client_id, branch_id)
        with self._lock:
            exec_sql = (
                "SELECT employee_id, username, name, phone, showroom, branch_id, active "
                "FROM staff_users WHERE client_id=? AND active=1 AND role IN ('sales_executive', 'salesman')"
            )
            params: list[Any] = [client_id]
            if b_id:
                exec_sql += " AND (branch_id=? OR LOWER(showroom)=LOWER(?))"
                params.extend([b_id, b_name])
            exec_sql += " ORDER BY name"
            execs = [dict(r) for r in self._connection.execute(exec_sql, tuple(params)).fetchall()]

            opp_sql = "SELECT lead_id, current_exec_employee_id, priority, status, updated_at, branch_id FROM sales_opportunities WHERE client_id=?"
            opp_params: list[Any] = [client_id]
            if b_id:
                opp_sql += " AND branch_id=?"
                opp_params.append(b_id)
            opps = [dict(r) for r in self._connection.execute(opp_sql, tuple(opp_params)).fetchall()]

            conv_sql = "SELECT converting_exec_employee_id, status FROM sales_conversions WHERE client_id=? AND status='verified'"
            conv_params: list[Any] = [client_id]
            if b_id:
                conv_sql += " AND branch_id=?"
                conv_params.append(b_id)
            convs = [dict(r) for r in self._connection.execute(conv_sql, tuple(conv_params)).fetchall()]

            has_fu = self._table_exists("opportunity_followups")
            fu_rows: list[dict[str, Any]] = []
            if has_fu:
                fu_sql = "SELECT owner_employee_id, due_at FROM opportunity_followups WHERE client_id=? AND status='pending'"
                fu_params: list[Any] = [client_id]
                if b_id:
                    fu_sql += " AND branch_id=?"
                    fu_params.append(b_id)
                fu_rows = [dict(r) for r in self._connection.execute(fu_sql, tuple(fu_params)).fetchall()]

        now_iso = datetime.now(timezone.utc).isoformat()
        closed = {"sold", "converted_sold", "lost", "cancelled"}
        out: list[dict[str, Any]] = []
        for ex in execs:
            eid = ex.get("employee_id") or ""
            mine = [o for o in opps if eid and o.get("current_exec_employee_id") == eid]
            active_opps = [o for o in mine if (o.get("status") or "").lower() not in closed]
            hot_opps = [o for o in active_opps if (o.get("priority") or "").lower() == "hot"]
            verified_cnt = sum(1 for c in convs if eid and c.get("converting_exec_employee_id") == eid)
            last_act = max((o.get("updated_at") or "" for o in mine), default="")
            if has_fu:
                my_fu = [f for f in fu_rows if eid and f.get("owner_employee_id") == eid]
                pend_fu: int | None = len(my_fu)
                over_fu: int | None = sum(1 for f in my_fu if (f.get("due_at") or "") < now_iso)
            else:
                pend_fu = None
                over_fu = None
            out.append({
                "employee_id": eid,
                "username": ex["username"],
                "name": ex["name"],
                "phone": ex.get("phone") or "",
                "branch_id": ex.get("branch_id") or b_id,
                "branch_name": ex.get("showroom") or b_name,
                "active": bool(ex["active"]),
                "active_opportunities": len(active_opps),
                "hot_opportunities": len(hot_opps),
                "pending_followups": pend_fu,
                "overdue_followups": over_fu,
                "verified_conversions": verified_cnt,
                "last_activity_at": last_act or None,
            })
        return out

    def list_branch_inventory(
        self,
        ctx: AuthContext,
        client_id: str,
        *,
        runtime_inventory: Any = None,
        branch_id: str = "",
        q: str = "",
        status: str = "",
        page: int = 1,
        page_size: int = 25,
    ) -> dict[str, Any]:
        b_id, b_name = self._resolve_authorized_branch(ctx, client_id, branch_id)
        exp_fn = getattr(self, "expire_reserved_yard_cars", None)
        if exp_fn is not None:
            exp_fn(client_id, datetime.now(timezone.utc))

        items: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        with self._lock:
            yc_sql = "SELECT * FROM yard_cars WHERE client_id=?"
            yc_params: list[Any] = [client_id]
            if b_id:
                yc_sql += " AND (branch_id=? OR LOWER(branch)=LOWER(?))"
                yc_params.extend([b_id, b_name])
            for row in self._connection.execute(yc_sql, tuple(yc_params)).fetchall():
                yc = dict(row)
                cid_car = yc["car_id"]
                seen_ids.add(cid_car)
                items.append({
                    "vehicle_id": cid_car,
                    "source": "yard",
                    "make": yc["make"],
                    "model": yc["model"],
                    "variant": yc.get("variant") or "",
                    "title": f"{yc['year']} {yc['make']} {yc['model']}".strip(),
                    "registration": "",
                    "year": yc["year"],
                    "fuel": yc.get("fuel") or "",
                    "transmission": yc.get("transmission") or "",
                    "price": yc["price"],
                    "branch_name": yc.get("branch") or b_name,
                    "status": (yc.get("status") or "available").lower(),
                })

            opp_sql = "SELECT vehicle_id, COUNT(*) AS cnt FROM sales_opportunities WHERE client_id=? AND status NOT IN ('sold','converted_sold','lost','cancelled')"
            opp_params: list[Any] = [client_id]
            if b_id:
                opp_sql += " AND branch_id=?"
                opp_params.append(b_id)
            opp_sql += " GROUP BY vehicle_id"
            opp_counts = {
                r["vehicle_id"]: int(r["cnt"] or 0)
                for r in self._connection.execute(opp_sql, tuple(opp_params)).fetchall()
                if r["vehicle_id"]
            }

        if runtime_inventory is not None:
            try:
                ext_cars = runtime_inventory.list_all_cars()
            except Exception:
                ext_cars = []
            for c in ext_cars:
                vid = (getattr(c, "source_id", "") or c.id).strip()
                if vid in seen_ids:
                    continue
                loc = (getattr(c, "location", "") or getattr(c, "branch", "") or "").strip()
                if b_name and loc.lower() != b_name.strip().lower():
                    continue
                if not loc:
                    continue
                seen_ids.add(vid)
                items.append({
                    "vehicle_id": vid,
                    "source": "inventory",
                    "make": c.make,
                    "model": c.model,
                    "variant": getattr(c, "variant", "") or "",
                    "title": getattr(c, "title", "") or f"{c.year} {c.make} {c.model}".strip(),
                    "registration": getattr(c, "registration", "") or "",
                    "year": c.year,
                    "fuel": c.fuel,
                    "transmission": getattr(c, "transmission", "") or "",
                    "price": c.price,
                    "branch_name": loc,
                    "status": (getattr(c, "status", "available") or "available").lower(),
                })

        claimed_sold = self.list_claimed_sold_vehicle_ids(client_id)
        needle = q.strip().lower()
        st_filter = status.strip().lower()
        filtered: list[dict[str, Any]] = []
        for it in items:
            if it["vehicle_id"] in claimed_sold or f"yard:{it['vehicle_id']}" in claimed_sold:
                it["status"] = "sold"
            if st_filter and it["status"] != st_filter:
                continue
            if needle:
                hay = f"{it['vehicle_id']} {it['title']} {it['make']} {it['model']} {it['variant']} {it['fuel']} {it['branch_name']} {it['registration']}".lower()
                if needle not in hay:
                    continue
            it["related_opportunities_count"] = opp_counts.get(it["vehicle_id"], 0)
            filtered.append(it)

        filtered.sort(key=lambda x: (0 if x["source"] == "yard" else 1, 0 if x["status"] == "available" else 1, x["title"]))
        total = len(filtered)
        psize = max(1, min(page_size, 100))
        total_pages = max(1, -(-total // psize))
        cur_page = min(max(page, 1), total_pages)
        page_items = filtered[(cur_page - 1) * psize:cur_page * psize]
        return {
            "branch_id": b_id,
            "branch_name": b_name,
            "items": page_items,
            "total": total,
            "available_total": sum(1 for x in items if x["status"] == "available"),
            "reserved_total": sum(1 for x in items if x["status"] == "reserved"),
            "sold_total": sum(1 for x in items if x["status"] == "sold"),
            "page": cur_page,
            "page_size": psize,
            "total_pages": total_pages,
        }

    def list_branch_opportunities_paginated(
        self,
        ctx: AuthContext,
        client_id: str,
        *,
        branch_id: str = "",
        search: str = "",
        priority: str = "",
        status: str = "",
        exec_username: str = "",
        mm_username: str = "",
        date_from: str = "",
        date_to: str = "",
        conversion_status: str = "",
        page: int = 1,
        page_size: int = 25,
    ) -> dict[str, Any]:
        b_id, b_name = self._resolve_authorized_branch(ctx, client_id, branch_id)
        with self._lock:
            sql = "SELECT * FROM sales_opportunities WHERE client_id=?"
            params: list[Any] = [client_id]
            if b_id:
                sql += " AND branch_id=?"
                params.append(b_id)
            if priority.strip():
                sql += " AND LOWER(priority)=LOWER(?)"
                params.append(priority.strip())
            if status.strip():
                sql += " AND LOWER(status)=LOWER(?)"
                params.append(status.strip())
            if date_from.strip():
                sql += " AND substr(COALESCE(assigned_at, created_at), 1, 10) >= ?"
                params.append(date_from.strip()[:10])
            if date_to.strip():
                sql += " AND substr(COALESCE(assigned_at, created_at), 1, 10) <= ?"
                params.append(date_to.strip()[:10])
            sql += " ORDER BY COALESCE(assigned_at, created_at) DESC, lead_id DESC"
            raw_rows = [dict(r) for r in self._connection.execute(sql, tuple(params)).fetchall()]

        enriched = self._enrich_opportunities_rows(client_id, raw_rows)
        needle = search.strip().lower()
        filtered: list[dict[str, Any]] = []
        for it in enriched:
            if exec_username.strip() and it.get("current_exec_username", "").lower() != exec_username.strip().lower():
                continue
            if mm_username.strip() and it.get("original_mm_username", "").lower() != mm_username.strip().lower():
                continue
            if conversion_status.strip() and it.get("conversion_status", "none").lower() != conversion_status.strip().lower():
                continue
            if needle:
                hay = f"{it.get('lead_id','')} {it.get('customer_name','')} {it.get('phone','')} {it.get('vehicle_title','')} {it.get('vehicle_id','')} {it.get('current_exec_name','')} {it.get('original_mm_name','')}".lower()
                if needle not in hay:
                    continue
            filtered.append(it)

        total = len(filtered)
        psize = max(1, min(page_size, 100))
        total_pages = max(1, -(-total // psize))
        cur_page = min(max(page, 1), total_pages)
        return {
            "branch_id": b_id,
            "branch_name": b_name,
            "opportunities": filtered[(cur_page - 1) * psize:cur_page * psize],
            "total": total,
            "page": cur_page,
            "page_size": psize,
            "total_pages": total_pages,
        }

    def list_branch_activity_feed(
        self,
        ctx: AuthContext,
        client_id: str,
        *,
        branch_id: str = "",
        date_from: str = "",
        date_to: str = "",
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        b_id, b_name = self._resolve_authorized_branch(ctx, client_id, branch_id)
        with self._lock:
            staff_by_emp = {
                s["employee_id"]: dict(s)
                for s in self._connection.execute(
                    "SELECT employee_id, username, name, phone, role FROM staff_users WHERE client_id=? AND employee_id!=''",
                    (client_id,),
                ).fetchall()
            }
            branches_by_id = {
                b["branch_id"]: b["name"]
                for b in self._connection.execute("SELECT branch_id, name FROM branches WHERE client_id=?", (client_id,)).fetchall()
            }
            sql = (
                "SELECT la.*, so.customer_name, so.phone AS customer_phone, so.vehicle_title, so.vehicle_id, "
                "so.original_mm_name, so.original_mm_phone "
                "FROM lead_assignments la "
                "JOIN sales_opportunities so ON so.client_id=la.client_id AND so.lead_id=la.lead_id "
                "WHERE la.client_id=?"
            )
            params: list[Any] = [client_id]
            if b_id:
                sql += " AND la.branch_id=?"
                params.append(b_id)
            if date_from.strip():
                sql += " AND substr(la.created_at, 1, 10) >= ?"
                params.append(date_from.strip()[:10])
            if date_to.strip():
                sql += " AND substr(la.created_at, 1, 10) <= ?"
                params.append(date_to.strip()[:10])
            sql += " ORDER BY la.created_at DESC LIMIT ?"
            params.append(max(1, min(limit, 200)))
            rows = [dict(r) for r in self._connection.execute(sql, tuple(params)).fetchall()]

        feed: list[dict[str, Any]] = []
        for r in rows:
            from_emp = staff_by_emp.get(r.get("from_exec_employee_id") or "")
            to_emp = staff_by_emp.get(r.get("to_exec_employee_id") or "")
            actor = staff_by_emp.get(r.get("assigned_by_employee_id") or "")
            mm_emp = staff_by_emp.get(r.get("original_mm_employee_id") or "")
            feed.append({
                "assignment_id": r["assignment_id"],
                "lead_id": r["lead_id"],
                "event_type": "reassignment" if r.get("from_exec_employee_id") else "initial_assignment",
                "customer_name": r.get("customer_name") or "",
                "customer_phone": r.get("customer_phone") or "",
                "vehicle_id": r.get("vehicle_id") or "",
                "vehicle_title": r.get("vehicle_title") or "",
                "branch_id": r.get("branch_id") or "",
                "branch_name": branches_by_id.get(r.get("branch_id") or "", b_name),
                "original_mm_name": r.get("original_mm_name") or (mm_emp["name"] if mm_emp else ""),
                "original_mm_phone": r.get("original_mm_phone") or (mm_emp["phone"] if mm_emp else ""),
                "from_exec_name": from_emp["name"] if from_emp else "",
                "to_exec_name": to_emp["name"] if to_emp else "",
                "to_exec_phone": to_emp["phone"] if to_emp else "",
                "actor_name": actor["name"] if actor else "",
                "actor_role": actor["role"] if actor else "",
                "reason": r.get("reason") or "",
                "created_at": r["created_at"],
            })
        return feed

    def get_branch_overview(
        self,
        ctx: AuthContext,
        client_id: str,
        *,
        runtime_inventory: Any = None,
        branch_id: str = "",
        date_from: str = "",
        date_to: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        from app.core.clock import to_ist

        b_id, b_name = self._resolve_authorized_branch(ctx, client_id, branch_id)
        cur_now = now or datetime.now(timezone.utc)
        today_ist = to_ist(cur_now).date().isoformat()
        with self._lock:
            opp_sql = "SELECT * FROM sales_opportunities WHERE client_id=?"
            opp_params: list[Any] = [client_id]
            if b_id:
                opp_sql += " AND branch_id=?"
                opp_params.append(b_id)
            opps = [dict(r) for r in self._connection.execute(opp_sql, tuple(opp_params)).fetchall()]

            la_sql = "SELECT assignment_id, lead_id, created_at FROM lead_assignments WHERE client_id=?"
            la_params: list[Any] = [client_id]
            if b_id:
                la_sql += " AND branch_id=?"
                la_params.append(b_id)
            assigns = [dict(r) for r in self._connection.execute(la_sql, tuple(la_params)).fetchall()]

            conv_sql = "SELECT sale_id, status, verified_at, created_at FROM sales_conversions WHERE client_id=?"
            conv_params: list[Any] = [client_id]
            if b_id:
                conv_sql += " AND branch_id=?"
                conv_params.append(b_id)
            convs = [dict(r) for r in self._connection.execute(conv_sql, tuple(conv_params)).fetchall()]

            opp_ids = {o["lead_id"] for o in opps}
            handoffs = [
                dict(r)
                for r in self._connection.execute(
                    "SELECT handoff_id, opportunity_id, routing_status FROM handoff_events WHERE client_id=? AND opportunity_id!=''",
                    (client_id,),
                ).fetchall()
                if r["opportunity_id"] in opp_ids
            ]

        closed = {"sold", "converted_sold", "lost", "cancelled"}
        active_opps = [o for o in opps if (o.get("status") or "").lower() not in closed]
        hot_opps = [o for o in active_opps if (o.get("priority") or "").lower() == "hot"]
        new_today = sum(1 for a in assigns if (a.get("created_at") or "")[:10] == today_ist or (to_ist(datetime.fromisoformat(a["created_at"])).date().isoformat() == today_ist if "T" in (a.get("created_at") or "") else False))
        in_range = sum(
            1
            for a in assigns
            if (not date_from or (a.get("created_at") or "")[:10] >= date_from[:10])
            and (not date_to or (a.get("created_at") or "")[:10] <= date_to[:10])
        )
        visits_td = sum(1 for o in active_opps if (o.get("status") or "").lower() in ("visit_scheduled", "test_drive", "test_drive_scheduled"))
        bookings = sum(1 for o in active_opps if (o.get("status") or "").lower() in ("booked", "booking"))
        lost_cancelled = sum(1 for o in opps if (o.get("status") or "").lower() in ("lost", "cancelled"))
        verified_convs = sum(1 for c in convs if (c.get("status") or "").lower() == "verified")
        pending_handoffs = sum(1 for h in handoffs if (h.get("routing_status") or "").lower() in ("routed", "pending", "open"))

        execs = self.list_branch_executives_workload(ctx, client_id, branch_id=b_id)
        inv = self.list_branch_inventory(ctx, client_id, runtime_inventory=runtime_inventory, branch_id=b_id, page=1, page_size=1)
        activity = self.list_branch_activity_feed(ctx, client_id, branch_id=b_id, date_from=date_from, date_to=date_to, limit=15)

        has_v8_fu = self._table_exists("opportunity_followups")
        has_v8_appt = self._table_exists("opportunity_appointments")
        pend_fu_total: int | None = None
        over_fu_total: int | None = None
        due_today_total: int | None = None
        if has_v8_fu:
            with self._lock:
                fu_sql = "SELECT due_at FROM opportunity_followups WHERE client_id=? AND status='pending'"
                fu_params: list[Any] = [client_id]
                if b_id:
                    fu_sql += " AND branch_id=?"
                    fu_params.append(b_id)
                fu_list = [dict(r) for r in self._connection.execute(fu_sql, tuple(fu_params)).fetchall()]
            pend_fu_total = len(fu_list)
            now_iso = cur_now.isoformat()
            over_fu_total = sum(1 for f in fu_list if (f.get("due_at") or "") < now_iso)
            due_today_total = sum(
                1 for f in fu_list
                if to_ist(datetime.fromisoformat(f["due_at"])).date().isoformat() == today_ist
            )
        if has_v8_appt:
            with self._lock:
                ap_sql = "SELECT COUNT(*) AS cnt FROM opportunity_appointments WHERE client_id=? AND status='scheduled'"
                ap_params: list[Any] = [client_id]
                if b_id:
                    ap_sql += " AND branch_id=?"
                    ap_params.append(b_id)
                visits_td = int(self._connection.execute(ap_sql, tuple(ap_params)).fetchone()["cnt"] or 0)

        return {
            "branch_id": b_id,
            "branch_name": b_name,
            "counts": {
                "active_opportunities": len(active_opps),
                "hot_opportunities": len(hot_opps),
                "new_assignments_today": new_today,
                "assignments_in_range": in_range,
                "active_executives": len(execs),
                "available_branch_inventory": inv["available_total"],
                "pending_followups": pend_fu_total,
                "followups_due_today": due_today_total,
                "overdue_followups": over_fu_total,
                "scheduled_visits_test_drives": visits_td,
                "bookings": bookings,
                "verified_conversions": verified_convs,
                "lost_cancelled_opportunities": lost_cancelled,
                "pending_handoffs": pending_handoffs,
            },
            "unsupported_metrics": [] if has_v8_fu else ["pending_followups", "overdue_followups"],
            "metric_definitions": {
                "active_opportunities": "Branch opportunities in sales_opportunities whose status is not sold, converted_sold, lost, or cancelled.",
                "hot_opportunities": "Active branch opportunities with priority='hot'.",
                "new_assignments_today": "Branch assignment events in lead_assignments created today (IST).",
                "assignments_in_range": "Branch assignment events in lead_assignments within the selected date_from..date_to range.",
                "active_executives": "Active sales_executive users belonging to the authorized branch.",
                "available_branch_inventory": "Yard + external vehicles physically located in the branch with status='available'.",
                "verified_conversions": "Canonical sales_conversions rows in this branch with status='verified'.",
                "pending_followups": "Unsupported until Phase 7 Sales Executive follow-up lifecycle; returned as null.",
                "overdue_followups": "Unsupported until Phase 7 Sales Executive follow-up lifecycle; returned as null.",
            },
            "executives": execs,
            "recent_activity": activity,
        }

    def get_branch_reports(
        self,
        ctx: AuthContext,
        client_id: str,
        *,
        branch_id: str = "",
        date_from: str = "",
        date_to: str = "",
    ) -> dict[str, Any]:
        b_id, b_name = self._resolve_authorized_branch(ctx, client_id, branch_id)
        with self._lock:
            opp_sql = "SELECT * FROM sales_opportunities WHERE client_id=?"
            opp_params: list[Any] = [client_id]
            if b_id:
                opp_sql += " AND branch_id=?"
                opp_params.append(b_id)
            if date_from.strip():
                opp_sql += " AND substr(COALESCE(assigned_at, created_at), 1, 10) >= ?"
                opp_params.append(date_from.strip()[:10])
            if date_to.strip():
                opp_sql += " AND substr(COALESCE(assigned_at, created_at), 1, 10) <= ?"
                opp_params.append(date_to.strip()[:10])
            opps = [dict(r) for r in self._connection.execute(opp_sql, tuple(opp_params)).fetchall()]

            conv_sql = "SELECT * FROM sales_conversions WHERE client_id=?"
            conv_params: list[Any] = [client_id]
            if b_id:
                conv_sql += " AND branch_id=?"
                conv_params.append(b_id)
            if date_from.strip():
                conv_sql += " AND substr(created_at, 1, 10) >= ?"
                conv_params.append(date_from.strip()[:10])
            if date_to.strip():
                conv_sql += " AND substr(created_at, 1, 10) <= ?"
                conv_params.append(date_to.strip()[:10])
            convs = [dict(r) for r in self._connection.execute(conv_sql, tuple(conv_params)).fetchall()]

        enriched = self._enrich_opportunities_rows(client_id, opps)
        by_priority: dict[str, int] = {}
        by_status: dict[str, int] = {}
        by_mm: dict[str, int] = {}
        by_exec: dict[str, int] = {}
        by_date: dict[str, int] = {}
        lost_rows: list[list[Any]] = []
        for o in enriched:
            p = (o.get("priority") or "warm").lower()
            s = (o.get("status") or "assigned").lower()
            mm = o.get("original_mm_name") or o.get("original_mm_username") or "Unattributed"
            ex = o.get("current_exec_name") or o.get("current_exec_username") or "Unassigned"
            dt = str(o.get("assigned_at") or o.get("created_at") or "")[:10]
            by_priority[p] = by_priority.get(p, 0) + 1
            by_status[s] = by_status.get(s, 0) + 1
            by_mm[mm] = by_mm.get(mm, 0) + 1
            by_exec[ex] = by_exec.get(ex, 0) + 1
            if dt:
                by_date[dt] = by_date.get(dt, 0) + 1
            if s in ("lost", "cancelled"):
                lost_rows.append([o["lead_id"], o.get("customer_name") or "", o.get("vehicle_title") or "", o.get("notes") or "Unspecified", dt])

        verified_rows = [
            [c["sale_id"], c["lead_id"], c.get("vehicle_id") or "", int((c.get("final_sale_value_paise") or 0) // 100), (c.get("verified_at") or c.get("created_at") or "")[:10]]
            for c in convs
            if (c.get("status") or "").lower() == "verified"
        ]
        unverified_count = sum(1 for c in convs if (c.get("status") or "").lower() != "verified")
        exec_workload = [
            [e["name"], e["active_opportunities"], e["hot_opportunities"], e["verified_conversions"]]
            for e in self.list_branch_executives_workload(ctx, client_id, branch_id=b_id)
        ]

        return {
            "branch_id": b_id,
            "branch_name": b_name,
            "date_from": date_from,
            "date_to": date_to,
            "opportunities_by_priority": [[k, v] for k, v in sorted(by_priority.items())],
            "opportunities_by_status": [[k, v] for k, v in sorted(by_status.items())],
            "assignments_by_mm": [[k, v] for k, v in sorted(by_mm.items(), key=lambda kv: -kv[1])],
            "assignments_by_exec": [[k, v] for k, v in sorted(by_exec.items(), key=lambda kv: -kv[1])],
            "executive_workload": exec_workload,
            "assignment_activity_over_time": [[k, v] for k, v in sorted(by_date.items())],
            "verified_conversions": verified_rows,
            "unverified_sales_count": unverified_count,
            "lost_opportunities": lost_rows,
        }

    # --- Phase 7: Sales Executive CRM, Follow-ups, Appointments, Activity & Reminders ---

    _CLOSED_OPP_STATUSES = frozenset({"sold", "converted_sold", "lost", "cancelled"})
    _EXEC_OPERATIONAL_STATUSES = frozenset({
        "assigned", "contact_attempted", "contacted", "follow_up",
        "visit_scheduled", "test_drive", "negotiation",
    })
    _CONTACT_OUTCOMES = frozenset({
        "contact_attempted", "no_answer", "customer_contacted", "callback_requested",
        "customer_unavailable", "invalid_number", "not_interested", "other",
    })
    _CONTACT_METHODS = frozenset({"phone_call", "whatsapp", "showroom_walkin", "other"})
    _FOLLOWUP_TYPES = frozenset({"call", "whatsapp_followup", "visit_checkin", "document_check", "other"})
    _APPOINTMENT_TYPES = frozenset({"showroom_visit", "test_drive"})

    @staticmethod
    def _parse_iso_dt(value: str, field_name: str = "timestamp") -> datetime:
        from app.core.clock import IST

        clean = (value or "").strip()
        if not clean:
            raise ValueError(f"{field_name} is required.")
        try:
            dt = datetime.fromisoformat(clean.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(f"Invalid {field_name} format (expected ISO-8601).") from exc
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=IST)
        return dt.astimezone(timezone.utc)

    def _get_authorized_opp_for_mutation(
        self, ctx: AuthContext, client_id: str, lead_id: str
    ) -> dict[str, Any]:
        """Must be called inside self._lock / transaction. Revalidates live ownership & active status."""
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Unauthorized tenant access.")
        row = self._connection.execute(
            "SELECT * FROM sales_opportunities WHERE client_id=? AND lead_id=?",
            (client_id, lead_id),
        ).fetchone()
        if not row:
            raise ValueError("Opportunity not found.")
        opp = dict(row)
        if not AuthPolicy.can_view_lead(ctx, opp) or not AuthPolicy.can_modify_lead(ctx, opp):
            raise PermissionError("You are not authorized to modify this opportunity.")
        if (opp.get("status") or "").lower() in self._CLOSED_OPP_STATUSES:
            raise ValueError("Closed or converted opportunities cannot be modified.")
        return opp

    def get_exec_dashboard_summary(
        self,
        ctx: AuthContext,
        client_id: str,
        *,
        date_from: str = "",
        date_to: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        from app.core.clock import to_ist

        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Unauthorized tenant access.")
        if ctx.role not in ("sales_executive", "admin"):
            raise PermissionError("Sales Executive access required.")
        if ctx.role == "sales_executive" and not ctx.employee_id:
            raise PermissionError("Sales Executive employee identity missing.")
        self.require_v8_schema()

        cur_now = now or datetime.now(timezone.utc)
        today_ist = to_ist(cur_now).date().isoformat()
        now_iso = cur_now.isoformat()

        with self._lock:
            opp_sql = "SELECT * FROM sales_opportunities WHERE client_id=?"
            opp_params: list[Any] = [client_id]
            if ctx.role == "sales_executive":
                opp_sql += " AND current_exec_employee_id=?"
                opp_params.append(ctx.employee_id)
            opps = [dict(r) for r in self._connection.execute(opp_sql, tuple(opp_params)).fetchall()]

            fu_sql = "SELECT * FROM opportunity_followups WHERE client_id=?"
            fu_params: list[Any] = [client_id]
            if ctx.role == "sales_executive":
                fu_sql += " AND owner_employee_id=?"
                fu_params.append(ctx.employee_id)
            followups = [dict(r) for r in self._connection.execute(fu_sql, tuple(fu_params)).fetchall()]

            ap_sql = "SELECT * FROM opportunity_appointments WHERE client_id=?"
            ap_params: list[Any] = [client_id]
            if ctx.role == "sales_executive":
                ap_sql += " AND owner_employee_id=?"
                ap_params.append(ctx.employee_id)
            appts = [dict(r) for r in self._connection.execute(ap_sql, tuple(ap_params)).fetchall()]

            conv_sql = "SELECT COUNT(*) AS cnt FROM sales_conversions WHERE client_id=? AND status='verified'"
            conv_params: list[Any] = [client_id]
            if ctx.role == "sales_executive":
                conv_sql += " AND converting_exec_employee_id=?"
                conv_params.append(ctx.employee_id)
            verified_convs = int(self._connection.execute(conv_sql, tuple(conv_params)).fetchone()["cnt"] or 0)

            unread_notifs = int(
                self._connection.execute(
                    "SELECT COUNT(*) AS cnt FROM notifications WHERE client_id=? AND recipient_employee_id=? AND is_read=0",
                    (client_id, ctx.employee_id),
                ).fetchone()["cnt"]
                or 0
            )

        active_opps = [o for o in opps if (o.get("status") or "").lower() not in self._CLOSED_OPP_STATUSES]
        if date_from or date_to:
            in_range_opps = [
                o for o in opps
                if (not date_from or (o.get("assigned_at") or o.get("created_at") or "")[:10] >= date_from[:10])
                and (not date_to or (o.get("assigned_at") or o.get("created_at") or "")[:10] <= date_to[:10])
            ]
        else:
            in_range_opps = [
                o for o in opps
                if (o.get("assigned_at") or o.get("created_at") or "")[:10] == today_ist
                or ("T" in (o.get("assigned_at") or "") and to_ist(datetime.fromisoformat(o["assigned_at"])).date().isoformat() == today_ist)
            ]

        pend_fu = [f for f in followups if f["status"] == "pending"]
        due_today_fu = sum(1 for f in pend_fu if to_ist(datetime.fromisoformat(f["due_at"])).date().isoformat() == today_ist)
        overdue_fu = sum(1 for f in pend_fu if f["due_at"] < now_iso)
        sched_appts = [a for a in appts if a["status"] == "scheduled" and a["scheduled_at"] >= now_iso]

        return {
            "employee_id": ctx.employee_id,
            "branch_name": ctx.branch_name,
            "counts": {
                "active_opportunities": len(active_opps),
                "newly_assigned": len(in_range_opps),
                "hot_opportunities": sum(1 for o in active_opps if (o.get("priority") or "").lower() == "hot"),
                "contact_attempted": sum(1 for o in active_opps if (o.get("status") or "").lower() == "contact_attempted"),
                "customers_contacted": sum(1 for o in active_opps if (o.get("status") or "").lower() == "contacted"),
                "followups_due_today": due_today_fu,
                "overdue_followups": overdue_fu,
                "upcoming_showroom_visits": sum(1 for a in sched_appts if a["appointment_type"] == "showroom_visit"),
                "upcoming_test_drives": sum(1 for a in sched_appts if a["appointment_type"] == "test_drive"),
                "under_negotiation": sum(1 for o in active_opps if (o.get("status") or "").lower() == "negotiation"),
                "pending_notifications": unread_notifs,
                "verified_conversions": verified_convs,
                "lost_cancelled": sum(1 for o in opps if (o.get("status") or "").lower() in ("lost", "cancelled")),
            },
            "metric_definitions": {
                "active_opportunities": "Assigned opportunities not in sold, converted_sold, lost, or cancelled.",
                "followups_due_today": "Pending follow-ups owned by the executive whose due_at falls on today (IST).",
                "overdue_followups": "Pending follow-ups owned by the executive with due_at < current UTC timestamp.",
                "upcoming_showroom_visits": "Scheduled showroom_visit appointments with scheduled_at >= now.",
                "upcoming_test_drives": "Scheduled test_drive appointments with scheduled_at >= now.",
                "verified_conversions": "Canonical sales_conversions rows with status='verified' for this executive.",
            },
        }

    def list_exec_opportunities_paginated(
        self,
        ctx: AuthContext,
        client_id: str,
        *,
        search: str = "",
        priority: str = "",
        status: str = "",
        date_from: str = "",
        date_to: str = "",
        page: int = 1,
        page_size: int = 25,
    ) -> dict[str, Any]:
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Unauthorized tenant access.")
        if ctx.role not in ("sales_executive", "admin"):
            raise PermissionError("Sales Executive access required.")
        if ctx.role == "sales_executive" and not ctx.employee_id:
            raise PermissionError("Sales Executive employee identity missing.")
        self.require_v2_schema()

        with self._lock:
            sql = "SELECT * FROM sales_opportunities WHERE client_id=?"
            params: list[Any] = [client_id]
            if ctx.role == "sales_executive":
                sql += " AND current_exec_employee_id=?"
                params.append(ctx.employee_id)
            if priority.strip():
                sql += " AND LOWER(priority)=LOWER(?)"
                params.append(priority.strip())
            if status.strip():
                sql += " AND LOWER(status)=LOWER(?)"
                params.append(status.strip())
            if date_from.strip():
                sql += " AND substr(COALESCE(assigned_at, created_at), 1, 10) >= ?"
                params.append(date_from.strip()[:10])
            if date_to.strip():
                sql += " AND substr(COALESCE(assigned_at, created_at), 1, 10) <= ?"
                params.append(date_to.strip()[:10])
            sql += " ORDER BY COALESCE(assigned_at, created_at) DESC, lead_id DESC"
            raw_rows = [dict(r) for r in self._connection.execute(sql, tuple(params)).fetchall()]

        enriched = self._enrich_opportunities_rows(client_id, raw_rows)
        has_v8 = self._table_exists("opportunity_followups")
        with self._lock:
            bm_cache: dict[str, dict[str, Any] | None] = {}
            for it in enriched:
                bid = it.get("branch_id") or ""
                if bid not in bm_cache:
                    bm_cache[bid] = self.get_branch_manager_for_branch(client_id, branch_id=bid, branch_name=it.get("branch_name") or "")
                it["branch_manager"] = bm_cache[bid]
                if has_v8:
                    fu = self._connection.execute(
                        "SELECT followup_id, due_at, purpose, followup_type FROM opportunity_followups WHERE client_id=? AND lead_id=? AND status='pending' ORDER BY due_at ASC LIMIT 1",
                        (client_id, it["lead_id"]),
                    ).fetchone()
                    ap = self._connection.execute(
                        "SELECT appointment_id, scheduled_at, appointment_type FROM opportunity_appointments WHERE client_id=? AND lead_id=? AND status='scheduled' ORDER BY scheduled_at ASC LIMIT 1",
                        (client_id, it["lead_id"]),
                    ).fetchone()
                    act = self._connection.execute(
                        "SELECT created_at, summary FROM opportunity_activities WHERE client_id=? AND lead_id=? ORDER BY created_at DESC LIMIT 1",
                        (client_id, it["lead_id"]),
                    ).fetchone()
                    it["next_followup"] = dict(fu) if fu else None
                    it["upcoming_appointment"] = dict(ap) if ap else None
                    it["last_activity_at"] = act["created_at"] if act else it.get("updated_at")
                else:
                    it["next_followup"] = None
                    it["upcoming_appointment"] = None
                    it["last_activity_at"] = it.get("updated_at")

        needle = search.strip().lower()
        if needle:
            enriched = [
                it for it in enriched
                if needle in f"{it.get('lead_id','')} {it.get('customer_name','')} {it.get('phone','')} {it.get('vehicle_title','')} {it.get('vehicle_id','')}".lower()
            ]
        total = len(enriched)
        psize = max(1, min(page_size, 100))
        total_pages = max(1, -(-total // psize))
        cur_page = min(max(page, 1), total_pages)
        return {
            "opportunities": enriched[(cur_page - 1) * psize:cur_page * psize],
            "total": total,
            "page": cur_page,
            "page_size": psize,
            "total_pages": total_pages,
        }

    def log_opportunity_contact(
        self,
        ctx: AuthContext,
        client_id: str,
        lead_id: str,
        *,
        contact_method: str = "phone_call",
        contact_outcome: str,
        notes: str = "",
        idempotency_key: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        self.require_v8_schema()
        method = (contact_method or "phone_call").strip().lower()
        outcome = (contact_outcome or "").strip().lower()
        if method not in self._CONTACT_METHODS:
            raise ValueError(f"Unsupported contact_method: {method}")
        if outcome not in self._CONTACT_OUTCOMES:
            raise ValueError(f"Unsupported contact_outcome: {outcome}")
        clean_notes = (notes or "").strip()[:1000]
        if outcome == "other" and not clean_notes:
            raise ValueError("Notes are required when contact_outcome is 'other'.")
        clean_idem = (idempotency_key or "").strip()[:80]
        ts = _iso(now) or datetime.now(timezone.utc).isoformat()

        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                opp = self._get_authorized_opp_for_mutation(ctx, client_id, lead_id)
                if clean_idem:
                    existing = self._connection.execute(
                        "SELECT * FROM opportunity_activities WHERE client_id=? AND lead_id=? AND idempotency_key=?",
                        (client_id, lead_id, clean_idem),
                    ).fetchone()
                    if existing:
                        self._connection.commit()
                        return dict(existing)

                act_id = f"act_{new_id()}"
                summary = f"{method.replace('_', ' ').title()}: {outcome.replace('_', ' ').title()}"
                if clean_notes:
                    summary += f" — {clean_notes}"
                self._connection.execute(
                    """INSERT INTO opportunity_activities (
                        client_id, activity_id, lead_id, branch_id, actor_employee_id, actor_username,
                        actor_name, actor_role, actor_source, activity_type, contact_method,
                        contact_outcome, summary, idempotency_key, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'human', 'contact_attempt', ?, ?, ?, ?, ?)""",
                    (
                        client_id, act_id, lead_id, opp.get("branch_id") or "", ctx.employee_id,
                        ctx.username, ctx.username, ctx.role, method, outcome, summary, clean_idem, ts,
                    ),
                )
                cur_status = (opp.get("status") or "assigned").lower()
                new_status = cur_status
                if outcome == "customer_contacted" and cur_status in ("assigned", "contact_attempted"):
                    new_status = "contacted"
                elif outcome in ("contact_attempted", "no_answer", "callback_requested", "customer_unavailable") and cur_status == "assigned":
                    new_status = "contact_attempted"
                if new_status != cur_status:
                    self._connection.execute(
                        "UPDATE sales_opportunities SET status=?, updated_at=? WHERE client_id=? AND lead_id=?",
                        (new_status, ts, client_id, lead_id),
                    )
                    self._connection.execute(
                        "INSERT INTO lead_status_history VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            client_id, f"lsh_{new_id()}", lead_id, cur_status, new_status,
                            ctx.employee_id, ctx.username, ctx.role, opp.get("branch_id") or "",
                            summary[:200], ts,
                        ),
                    )
                else:
                    self._connection.execute(
                        "UPDATE sales_opportunities SET updated_at=? WHERE client_id=? AND lead_id=?",
                        (ts, client_id, lead_id),
                    )
                self._connection.commit()
                return dict(
                    self._connection.execute(
                        "SELECT * FROM opportunity_activities WHERE client_id=? AND activity_id=?",
                        (client_id, act_id),
                    ).fetchone()
                )
            except Exception:
                self._connection.rollback()
                raise

    def record_opportunity_note_or_negotiation(
        self,
        ctx: AuthContext,
        client_id: str,
        lead_id: str,
        *,
        activity_type: str = "note",
        summary: str,
        details: dict[str, Any] | None = None,
        idempotency_key: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        self.require_v8_schema()
        atype = (activity_type or "note").strip().lower()
        if atype not in ("note", "negotiation", "closure_request"):
            raise ValueError(f"Unsupported activity_type: {atype}")
        clean_summary = (summary or "").strip()[:1000]
        if not clean_summary:
            raise ValueError("Summary is required.")
        clean_idem = (idempotency_key or "").strip()[:80]
        ts = _iso(now) or datetime.now(timezone.utc).isoformat()

        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                opp = self._get_authorized_opp_for_mutation(ctx, client_id, lead_id)
                if clean_idem:
                    existing = self._connection.execute(
                        "SELECT * FROM opportunity_activities WHERE client_id=? AND lead_id=? AND idempotency_key=?",
                        (client_id, lead_id, clean_idem),
                    ).fetchone()
                    if existing:
                        self._connection.commit()
                        return dict(existing)

                act_id = f"act_{new_id()}"
                self._connection.execute(
                    """INSERT INTO opportunity_activities (
                        client_id, activity_id, lead_id, branch_id, actor_employee_id, actor_username,
                        actor_name, actor_role, actor_source, activity_type, summary, details_json,
                        idempotency_key, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'human', ?, ?, ?, ?, ?)""",
                    (
                        client_id, act_id, lead_id, opp.get("branch_id") or "", ctx.employee_id,
                        ctx.username, ctx.username, ctx.role, atype, clean_summary,
                        json.dumps(details or {}), clean_idem, ts,
                    ),
                )
                self._connection.execute(
                    "UPDATE sales_opportunities SET updated_at=? WHERE client_id=? AND lead_id=?",
                    (ts, client_id, lead_id),
                )
                if atype == "closure_request":
                    bm = self.get_branch_manager_for_branch(client_id, branch_id=opp.get("branch_id") or "")
                    if bm and bm.get("employee_id"):
                        self._connection.execute(
                            """INSERT INTO notifications (
                                client_id, notification_id, recipient_employee_id, recipient_role,
                                branch_id, kind, title, body, entity_type, entity_id, is_read, created_at
                            ) VALUES (?, ?, ?, 'branch_manager', ?, 'closure_request', 'Closure recommendation', ?, 'sales_opportunity', ?, 0, ?)""",
                            (client_id, f"ntf_{new_id()}", bm["employee_id"], opp.get("branch_id") or "", f"{ctx.username} requested closure review: {clean_summary[:120]}", lead_id, ts),
                        )
                self._connection.commit()
                return dict(
                    self._connection.execute(
                        "SELECT * FROM opportunity_activities WHERE client_id=? AND activity_id=?",
                        (client_id, act_id),
                    ).fetchone()
                )
            except Exception:
                self._connection.rollback()
                raise

    def update_opportunity_lifecycle(
        self,
        ctx: AuthContext,
        client_id: str,
        lead_id: str,
        *,
        new_status: str,
        notes: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        self.require_v8_schema()
        clean_st = (new_status or "").strip().lower()
        if clean_st in self._CLOSED_OPP_STATUSES:
            raise PermissionError("Direct closure or sale completion is not permitted through lifecycle update.")
        if clean_st not in self._EXEC_OPERATIONAL_STATUSES:
            raise ValueError(f"Invalid lifecycle status: {clean_st}")
        ts = _iso(now) or datetime.now(timezone.utc).isoformat()

        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                opp = self._get_authorized_opp_for_mutation(ctx, client_id, lead_id)
                prev_st = (opp.get("status") or "").lower()
                if prev_st != clean_st:
                    self._connection.execute(
                        "UPDATE sales_opportunities SET status=?, updated_at=? WHERE client_id=? AND lead_id=?",
                        (clean_st, ts, client_id, lead_id),
                    )
                    self._connection.execute(
                        "INSERT INTO lead_status_history VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            client_id, f"lsh_{new_id()}", lead_id, prev_st, clean_st,
                            ctx.employee_id, ctx.username, ctx.role, opp.get("branch_id") or "",
                            notes.strip()[:300], ts,
                        ),
                    )
                    self._connection.execute(
                        """INSERT INTO opportunity_activities (
                            client_id, activity_id, lead_id, branch_id, actor_employee_id, actor_username,
                            actor_name, actor_role, actor_source, activity_type, summary, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'human', 'lifecycle', ?, ?)""",
                        (
                            client_id, f"act_{new_id()}", lead_id, opp.get("branch_id") or "",
                            ctx.employee_id, ctx.username, ctx.username, ctx.role,
                            f"Lifecycle: {prev_st} -> {clean_st}" + (f" ({notes.strip()})" if notes.strip() else ""),
                            ts,
                        ),
                    )
                self._connection.commit()
                return dict(
                    self._connection.execute(
                        "SELECT * FROM sales_opportunities WHERE client_id=? AND lead_id=?",
                        (client_id, lead_id),
                    ).fetchone()
                )
            except Exception:
                self._connection.rollback()
                raise

    def create_opportunity_followup(
        self,
        ctx: AuthContext,
        client_id: str,
        lead_id: str,
        *,
        due_at: str,
        followup_type: str = "call",
        purpose: str,
        notes: str = "",
        idempotency_key: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        self.require_v8_schema()
        ftype = (followup_type or "call").strip().lower()
        if ftype not in self._FOLLOWUP_TYPES:
            raise ValueError(f"Invalid followup_type: {ftype}")
        clean_purpose = (purpose or "").strip()[:300]
        if not clean_purpose:
            raise ValueError("Follow-up purpose is required.")
        due_utc = self._parse_iso_dt(due_at, "due_at")
        clean_notes = (notes or "").strip()[:1000]
        clean_idem = (idempotency_key or "").strip()[:80]
        ts = _iso(now) or datetime.now(timezone.utc).isoformat()

        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                opp = self._get_authorized_opp_for_mutation(ctx, client_id, lead_id)
                if clean_idem:
                    existing = self._connection.execute(
                        "SELECT * FROM opportunity_followups WHERE client_id=? AND lead_id=? AND idempotency_key=?",
                        (client_id, lead_id, clean_idem),
                    ).fetchone()
                    if existing:
                        self._connection.commit()
                        return dict(existing)

                fu_id = f"fu_{new_id()}"
                owner_emp = opp.get("current_exec_employee_id") or ctx.employee_id
                self._connection.execute(
                    """INSERT INTO opportunity_followups (
                        client_id, followup_id, lead_id, branch_id, owner_employee_id, created_by_employee_id,
                        followup_type, purpose, notes, due_at, status, idempotency_key, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)""",
                    (
                        client_id, fu_id, lead_id, opp.get("branch_id") or "", owner_emp, ctx.employee_id,
                        ftype, clean_purpose, clean_notes, due_utc.isoformat(), clean_idem, ts, ts,
                    ),
                )
                self._connection.execute(
                    """INSERT INTO opportunity_activities (
                        client_id, activity_id, lead_id, branch_id, actor_employee_id, actor_username,
                        actor_name, actor_role, actor_source, activity_type, summary, related_followup_id, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'human', 'followup', ?, ?, ?)""",
                    (
                        client_id, f"act_{new_id()}", lead_id, opp.get("branch_id") or "", ctx.employee_id,
                        ctx.username, ctx.username, ctx.role,
                        f"Follow-up scheduled ({ftype}): {clean_purpose}", fu_id, ts,
                    ),
                )
                self._connection.execute(
                    "UPDATE sales_opportunities SET updated_at=? WHERE client_id=? AND lead_id=?",
                    (ts, client_id, lead_id),
                )
                self._connection.commit()
                return dict(
                    self._connection.execute(
                        "SELECT * FROM opportunity_followups WHERE client_id=? AND followup_id=?",
                        (client_id, fu_id),
                    ).fetchone()
                )
            except Exception:
                self._connection.rollback()
                raise

    def list_followups_scoped(
        self,
        ctx: AuthContext,
        client_id: str,
        *,
        bucket: str = "",
        search: str = "",
        priority: str = "",
        followup_type: str = "",
        date_from: str = "",
        date_to: str = "",
        page: int = 1,
        page_size: int = 25,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        from app.core.clock import to_ist

        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Unauthorized tenant access.")
        if ctx.role not in ("sales_executive", "branch_manager", "admin"):
            raise PermissionError("Forbidden")
        self.require_v8_schema()

        cur_now = now or datetime.now(timezone.utc)
        today_ist = to_ist(cur_now).date().isoformat()
        now_iso = cur_now.isoformat()

        with self._lock:
            sql = (
                "SELECT f.*, so.customer_name, so.phone, so.vehicle_title, so.vehicle_id, "
                "so.priority, so.current_exec_employee_id, so.branch_id AS opp_branch_id "
                "FROM opportunity_followups f "
                "JOIN sales_opportunities so ON so.client_id=f.client_id AND so.lead_id=f.lead_id "
                "WHERE f.client_id=?"
            )
            params: list[Any] = [client_id]
            if ctx.role == "sales_executive":
                sql += " AND (so.current_exec_employee_id=? AND f.owner_employee_id=?)"
                params.extend([ctx.employee_id, ctx.employee_id])
            elif ctx.role == "branch_manager":
                b_id, _ = self._resolve_authorized_branch(ctx, client_id, "")
                sql += " AND f.branch_id=?"
                params.append(b_id)
            sql += " ORDER BY f.due_at ASC"
            rows = [dict(r) for r in self._connection.execute(sql, tuple(params)).fetchall()]

        counts = {
            "due_today": 0,
            "overdue": 0,
            "upcoming": 0,
            "completed": 0,
            "cancelled": 0,
        }
        enriched: list[dict[str, Any]] = []
        for r in rows:
            is_overdue = r["status"] == "pending" and r["due_at"] < now_iso
            due_ist = to_ist(datetime.fromisoformat(r["due_at"])).date().isoformat()
            r["is_overdue"] = is_overdue
            r["due_ist_date"] = due_ist
            if r["status"] == "pending":
                if is_overdue:
                    counts["overdue"] += 1
                if due_ist == today_ist:
                    counts["due_today"] += 1
                elif not is_overdue and due_ist > today_ist:
                    counts["upcoming"] += 1
            elif r["status"] == "completed":
                counts["completed"] += 1
            elif r["status"] == "cancelled":
                counts["cancelled"] += 1
            enriched.append(r)

        bkt = bucket.strip().lower()
        needle = search.strip().lower()
        filtered: list[dict[str, Any]] = []
        for r in enriched:
            if bkt == "due_today" and not (r["status"] == "pending" and r["due_ist_date"] == today_ist):
                continue
            if bkt == "overdue" and not r["is_overdue"]:
                continue
            if bkt == "upcoming" and not (r["status"] == "pending" and not r["is_overdue"] and r["due_ist_date"] > today_ist):
                continue
            if bkt == "completed" and r["status"] != "completed":
                continue
            if bkt == "cancelled" and r["status"] != "cancelled":
                continue
            if priority.strip() and (r.get("priority") or "").lower() != priority.strip().lower():
                continue
            if followup_type.strip() and (r.get("followup_type") or "").lower() != followup_type.strip().lower():
                continue
            if date_from.strip() and r["due_ist_date"] < date_from.strip()[:10]:
                continue
            if date_to.strip() and r["due_ist_date"] > date_to.strip()[:10]:
                continue
            if needle:
                hay = f"{r.get('customer_name','')} {r.get('phone','')} {r.get('vehicle_title','')} {r.get('purpose','')} {r.get('lead_id','')}".lower()
                if needle not in hay:
                    continue
            filtered.append(r)

        total = len(filtered)
        psize = max(1, min(page_size, 100))
        total_pages = max(1, -(-total // psize))
        cur_page = min(max(page, 1), total_pages)
        return {
            "followups": filtered[(cur_page - 1) * psize:cur_page * psize],
            "counts": counts,
            "total": total,
            "page": cur_page,
            "page_size": psize,
            "total_pages": total_pages,
        }

    def complete_opportunity_followup(
        self,
        ctx: AuthContext,
        client_id: str,
        followup_id: str,
        *,
        outcome_notes: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        self.require_v8_schema()
        ts = _iso(now) or datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                fu = self._connection.execute(
                    "SELECT * FROM opportunity_followups WHERE client_id=? AND followup_id=?",
                    (client_id, followup_id),
                ).fetchone()
                if not fu:
                    raise ValueError("Follow-up not found.")
                fu_d = dict(fu)
                opp = self._get_authorized_opp_for_mutation(ctx, client_id, fu_d["lead_id"])
                if ctx.role == "sales_executive" and fu_d["owner_employee_id"] != ctx.employee_id:
                    raise PermissionError("You are not authorized to complete this follow-up.")
                if fu_d["status"] != "pending":
                    raise ValueError(f"Cannot complete follow-up in status '{fu_d['status']}'.")
                self._connection.execute(
                    "UPDATE opportunity_followups SET status='completed', completed_at=?, completed_by_employee_id=?, needs_bm_review=0, updated_at=? WHERE client_id=? AND followup_id=?",
                    (ts, ctx.employee_id, ts, client_id, followup_id),
                )
                summary = f"Follow-up completed: {fu_d['purpose']}"
                if outcome_notes.strip():
                    summary += f" — {outcome_notes.strip()[:400]}"
                self._connection.execute(
                    """INSERT INTO opportunity_activities (
                        client_id, activity_id, lead_id, branch_id, actor_employee_id, actor_username,
                        actor_name, actor_role, actor_source, activity_type, summary, related_followup_id, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'human', 'followup', ?, ?, ?)""",
                    (
                        client_id, f"act_{new_id()}", fu_d["lead_id"], opp.get("branch_id") or "",
                        ctx.employee_id, ctx.username, ctx.username, ctx.role, summary, followup_id, ts,
                    ),
                )
                self._connection.commit()
                return dict(
                    self._connection.execute(
                        "SELECT * FROM opportunity_followups WHERE client_id=? AND followup_id=?",
                        (client_id, followup_id),
                    ).fetchone()
                )
            except Exception:
                self._connection.rollback()
                raise

    def reschedule_opportunity_followup(
        self,
        ctx: AuthContext,
        client_id: str,
        followup_id: str,
        *,
        new_due_at: str,
        reason: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        self.require_v8_schema()
        due_utc = self._parse_iso_dt(new_due_at, "new_due_at")
        ts = _iso(now) or datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                fu = self._connection.execute(
                    "SELECT * FROM opportunity_followups WHERE client_id=? AND followup_id=?",
                    (client_id, followup_id),
                ).fetchone()
                if not fu:
                    raise ValueError("Follow-up not found.")
                fu_d = dict(fu)
                opp = self._get_authorized_opp_for_mutation(ctx, client_id, fu_d["lead_id"])
                if ctx.role == "sales_executive" and fu_d["owner_employee_id"] != ctx.employee_id:
                    raise PermissionError("You are not authorized to reschedule this follow-up.")
                if fu_d["status"] != "pending":
                    raise ValueError(f"Cannot reschedule follow-up in status '{fu_d['status']}'.")
                self._connection.execute(
                    "UPDATE opportunity_followups SET status='rescheduled', updated_at=? WHERE client_id=? AND followup_id=?",
                    (ts, client_id, followup_id),
                )
                new_id_fu = f"fu_{new_id()}"
                self._connection.execute(
                    """INSERT INTO opportunity_followups (
                        client_id, followup_id, lead_id, branch_id, owner_employee_id, created_by_employee_id,
                        followup_type, purpose, notes, due_at, status, rescheduled_from_id, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)""",
                    (
                        client_id, new_id_fu, fu_d["lead_id"], fu_d["branch_id"], fu_d["owner_employee_id"],
                        ctx.employee_id, fu_d["followup_type"], fu_d["purpose"], fu_d["notes"],
                        due_utc.isoformat(), followup_id, ts, ts,
                    ),
                )
                summary = f"Follow-up rescheduled: {fu_d['purpose']}" + (f" ({reason.strip()})" if reason.strip() else "")
                self._connection.execute(
                    """INSERT INTO opportunity_activities (
                        client_id, activity_id, lead_id, branch_id, actor_employee_id, actor_username,
                        actor_name, actor_role, actor_source, activity_type, summary, related_followup_id, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'human', 'followup', ?, ?, ?)""",
                    (
                        client_id, f"act_{new_id()}", fu_d["lead_id"], opp.get("branch_id") or "",
                        ctx.employee_id, ctx.username, ctx.username, ctx.role, summary, new_id_fu, ts,
                    ),
                )
                self._connection.commit()
                return dict(
                    self._connection.execute(
                        "SELECT * FROM opportunity_followups WHERE client_id=? AND followup_id=?",
                        (client_id, new_id_fu),
                    ).fetchone()
                )
            except Exception:
                self._connection.rollback()
                raise

    def cancel_opportunity_followup(
        self,
        ctx: AuthContext,
        client_id: str,
        followup_id: str,
        *,
        reason: str,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        self.require_v8_schema()
        clean_reason = (reason or "").strip()[:500]
        if not clean_reason:
            raise ValueError("Cancellation reason is required.")
        ts = _iso(now) or datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                fu = self._connection.execute(
                    "SELECT * FROM opportunity_followups WHERE client_id=? AND followup_id=?",
                    (client_id, followup_id),
                ).fetchone()
                if not fu:
                    raise ValueError("Follow-up not found.")
                fu_d = dict(fu)
                opp = self._get_authorized_opp_for_mutation(ctx, client_id, fu_d["lead_id"])
                if ctx.role == "sales_executive" and fu_d["owner_employee_id"] != ctx.employee_id:
                    raise PermissionError("You are not authorized to cancel this follow-up.")
                if fu_d["status"] != "pending":
                    raise ValueError(f"Cannot cancel follow-up in status '{fu_d['status']}'.")
                self._connection.execute(
                    "UPDATE opportunity_followups SET status='cancelled', cancel_reason=?, updated_at=? WHERE client_id=? AND followup_id=?",
                    (clean_reason, ts, client_id, followup_id),
                )
                self._connection.execute(
                    """INSERT INTO opportunity_activities (
                        client_id, activity_id, lead_id, branch_id, actor_employee_id, actor_username,
                        actor_name, actor_role, actor_source, activity_type, summary, related_followup_id, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'human', 'followup', ?, ?, ?)""",
                    (
                        client_id, f"act_{new_id()}", fu_d["lead_id"], opp.get("branch_id") or "",
                        ctx.employee_id, ctx.username, ctx.username, ctx.role,
                        f"Follow-up cancelled: {fu_d['purpose']} — {clean_reason}", followup_id, ts,
                    ),
                )
                self._connection.commit()
                return dict(
                    self._connection.execute(
                        "SELECT * FROM opportunity_followups WHERE client_id=? AND followup_id=?",
                        (client_id, followup_id),
                    ).fetchone()
                )
            except Exception:
                self._connection.rollback()
                raise

    def create_opportunity_appointment(
        self,
        ctx: AuthContext,
        client_id: str,
        lead_id: str,
        *,
        appointment_type: str,
        scheduled_at: str,
        vehicle_id: str = "",
        notes: str = "",
        idempotency_key: str = "",
        runtime_inventory: Any = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        self.require_v8_schema()
        atype = (appointment_type or "").strip().lower()
        if atype not in self._APPOINTMENT_TYPES:
            raise ValueError(f"Invalid appointment_type: {atype}")
        sched_utc = self._parse_iso_dt(scheduled_at, "scheduled_at")
        clean_notes = (notes or "").strip()[:1000]
        clean_idem = (idempotency_key or "").strip()[:80]
        ts = _iso(now) or datetime.now(timezone.utc).isoformat()

        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                opp = self._get_authorized_opp_for_mutation(ctx, client_id, lead_id)
                if clean_idem:
                    existing = self._connection.execute(
                        "SELECT * FROM opportunity_appointments WHERE client_id=? AND lead_id=? AND idempotency_key=?",
                        (client_id, lead_id, clean_idem),
                    ).fetchone()
                    if existing:
                        self._connection.commit()
                        return dict(existing)

                target_vid = (vehicle_id or opp.get("vehicle_id") or "").strip()
                # Validate vehicle availability if in yard_cars
                if target_vid:
                    yc = self._connection.execute(
                        "SELECT status FROM yard_cars WHERE client_id=? AND car_id=?",
                        (client_id, target_vid),
                    ).fetchone()
                    if yc and (yc["status"] or "").lower() in ("sold",):
                        raise ValueError(f"Cannot schedule appointment: vehicle {target_vid} is sold.")

                appt_id = f"apt_{new_id()}"
                owner_emp = opp.get("current_exec_employee_id") or ctx.employee_id
                self._connection.execute(
                    """INSERT INTO opportunity_appointments (
                        client_id, appointment_id, lead_id, branch_id, vehicle_id, owner_employee_id,
                        created_by_employee_id, appointment_type, scheduled_at, status, notes,
                        idempotency_key, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'scheduled', ?, ?, ?, ?)""",
                    (
                        client_id, appt_id, lead_id, opp.get("branch_id") or "", target_vid,
                        owner_emp, ctx.employee_id, atype, sched_utc.isoformat(), clean_notes,
                        clean_idem, ts, ts,
                    ),
                )
                self._connection.execute(
                    """INSERT INTO opportunity_activities (
                        client_id, activity_id, lead_id, branch_id, actor_employee_id, actor_username,
                        actor_name, actor_role, actor_source, activity_type, summary, related_appointment_id, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'human', 'appointment', ?, ?, ?)""",
                    (
                        client_id, f"act_{new_id()}", lead_id, opp.get("branch_id") or "",
                        ctx.employee_id, ctx.username, ctx.username, ctx.role,
                        f"Scheduled {atype.replace('_', ' ')} for {target_vid or 'branch visit'}", appt_id, ts,
                    ),
                )
                self._connection.execute(
                    "UPDATE sales_opportunities SET updated_at=? WHERE client_id=? AND lead_id=?",
                    (ts, client_id, lead_id),
                )
                self._connection.commit()
                return dict(
                    self._connection.execute(
                        "SELECT * FROM opportunity_appointments WHERE client_id=? AND appointment_id=?",
                        (client_id, appt_id),
                    ).fetchone()
                )
            except Exception:
                self._connection.rollback()
                raise

    def list_appointments_scoped(
        self,
        ctx: AuthContext,
        client_id: str,
        *,
        bucket: str = "",
        appointment_type: str = "",
        status: str = "",
        date_from: str = "",
        date_to: str = "",
        page: int = 1,
        page_size: int = 25,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        from app.core.clock import to_ist

        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Unauthorized tenant access.")
        if ctx.role not in ("sales_executive", "branch_manager", "admin"):
            raise PermissionError("Forbidden")
        self.require_v8_schema()

        cur_now = now or datetime.now(timezone.utc)
        today_ist = to_ist(cur_now).date().isoformat()
        now_iso = cur_now.isoformat()

        with self._lock:
            sql = (
                "SELECT a.*, so.customer_name, so.phone, so.vehicle_title, so.priority, b.name AS branch_name "
                "FROM opportunity_appointments a "
                "JOIN sales_opportunities so ON so.client_id=a.client_id AND so.lead_id=a.lead_id "
                "LEFT JOIN branches b ON b.client_id=a.client_id AND b.branch_id=a.branch_id "
                "WHERE a.client_id=?"
            )
            params: list[Any] = [client_id]
            if ctx.role == "sales_executive":
                sql += " AND so.current_exec_employee_id=?"
                params.append(ctx.employee_id)
            elif ctx.role == "branch_manager":
                b_id, _ = self._resolve_authorized_branch(ctx, client_id, "")
                sql += " AND a.branch_id=?"
                params.append(b_id)
            sql += " ORDER BY a.scheduled_at ASC"
            rows = [dict(r) for r in self._connection.execute(sql, tuple(params)).fetchall()]

        bkt = bucket.strip().lower()
        atype = appointment_type.strip().lower()
        st = status.strip().lower()
        filtered: list[dict[str, Any]] = []
        for r in rows:
            sched_ist = to_ist(datetime.fromisoformat(r["scheduled_at"])).date().isoformat()
            r["scheduled_ist_date"] = sched_ist
            if bkt == "today" and not (r["status"] == "scheduled" and sched_ist == today_ist):
                continue
            if bkt == "upcoming" and not (r["status"] == "scheduled" and r["scheduled_at"] >= now_iso):
                continue
            if atype and r["appointment_type"] != atype:
                continue
            if st and r["status"] != st:
                continue
            if date_from.strip() and sched_ist < date_from.strip()[:10]:
                continue
            if date_to.strip() and sched_ist > date_to.strip()[:10]:
                continue
            filtered.append(r)

        total = len(filtered)
        psize = max(1, min(page_size, 100))
        total_pages = max(1, -(-total // psize))
        cur_page = min(max(page, 1), total_pages)
        return {
            "appointments": filtered[(cur_page - 1) * psize:cur_page * psize],
            "total": total,
            "page": cur_page,
            "page_size": psize,
            "total_pages": total_pages,
        }

    def update_opportunity_appointment(
        self,
        ctx: AuthContext,
        client_id: str,
        appointment_id: str,
        *,
        action: str,
        scheduled_at: str = "",
        outcome_notes: str = "",
        reason: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        self.require_v8_schema()
        act = (action or "").strip().lower()
        if act not in ("complete", "reschedule", "cancel", "no_show"):
            raise ValueError(f"Unsupported appointment action: {act}")
        ts = _iso(now) or datetime.now(timezone.utc).isoformat()

        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                ap = self._connection.execute(
                    "SELECT * FROM opportunity_appointments WHERE client_id=? AND appointment_id=?",
                    (client_id, appointment_id),
                ).fetchone()
                if not ap:
                    raise ValueError("Appointment not found.")
                ap_d = dict(ap)
                opp = self._get_authorized_opp_for_mutation(ctx, client_id, ap_d["lead_id"])
                if ctx.role == "sales_executive":
                    if int(ap_d.get("needs_bm_review") or 0) == 1:
                        raise PermissionError("Appointment responsibility must be confirmed by Branch Manager first.")
                    if ap_d["owner_employee_id"] != ctx.employee_id:
                        raise PermissionError("You are not authorized to update this appointment.")
                if ap_d["status"] != "scheduled":
                    raise ValueError(f"Cannot {act} appointment in status '{ap_d['status']}'.")

                if act == "reschedule":
                    sched_utc = self._parse_iso_dt(scheduled_at, "scheduled_at")
                    self._connection.execute(
                        "UPDATE opportunity_appointments SET status='rescheduled', updated_at=? WHERE client_id=? AND appointment_id=?",
                        (ts, client_id, appointment_id),
                    )
                    new_ap_id = f"apt_{new_id()}"
                    self._connection.execute(
                        """INSERT INTO opportunity_appointments (
                            client_id, appointment_id, lead_id, branch_id, vehicle_id, owner_employee_id,
                            created_by_employee_id, appointment_type, scheduled_at, status, notes,
                            rescheduled_from_id, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'scheduled', ?, ?, ?, ?)""",
                        (
                            client_id, new_ap_id, ap_d["lead_id"], ap_d["branch_id"], ap_d["vehicle_id"],
                            ap_d["owner_employee_id"], ctx.employee_id, ap_d["appointment_type"],
                            sched_utc.isoformat(), ap_d["notes"], appointment_id, ts, ts,
                        ),
                    )
                    target_id = new_ap_id
                    summary = f"Rescheduled {ap_d['appointment_type'].replace('_', ' ')}" + (f": {reason.strip()}" if reason.strip() else "")
                else:
                    new_st = {"complete": "completed", "cancel": "cancelled", "no_show": "no_show"}[act]
                    clean_out = (outcome_notes or reason or "").strip()[:500]
                    if act == "cancel" and not clean_out:
                        raise ValueError("Cancellation reason is required.")
                    self._connection.execute(
                        "UPDATE opportunity_appointments SET status=?, outcome_notes=?, needs_bm_review=0, updated_at=? WHERE client_id=? AND appointment_id=?",
                        (new_st, clean_out, ts, client_id, appointment_id),
                    )
                    target_id = appointment_id
                    summary = f"Appointment {new_st}: {ap_d['appointment_type'].replace('_', ' ')}" + (f" — {clean_out}" if clean_out else "")

                self._connection.execute(
                    """INSERT INTO opportunity_activities (
                        client_id, activity_id, lead_id, branch_id, actor_employee_id, actor_username,
                        actor_name, actor_role, actor_source, activity_type, summary, related_appointment_id, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'human', 'appointment', ?, ?, ?)""",
                    (
                        client_id, f"act_{new_id()}", ap_d["lead_id"], opp.get("branch_id") or "",
                        ctx.employee_id, ctx.username, ctx.username, ctx.role, summary, target_id, ts,
                    ),
                )
                self._connection.commit()
                return dict(
                    self._connection.execute(
                        "SELECT * FROM opportunity_appointments WHERE client_id=? AND appointment_id=?",
                        (client_id, target_id),
                    ).fetchone()
                )
            except Exception:
                self._connection.rollback()
                raise

    def generate_due_internal_reminders(self, client_id: str, *, now: datetime | None = None) -> int:
        """Create deduplicated internal notifications for due/overdue follow-ups and upcoming appointments."""
        from datetime import timedelta

        if not self.has_v8_schema():
            return 0
        cur_now = now or datetime.now(timezone.utc)
        now_iso = cur_now.isoformat()
        soon_iso = (cur_now + timedelta(hours=2)).isoformat()
        created = 0
        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                # Overdue follow-ups (active opportunities only, current authorized executive)
                for r in self._connection.execute(
                    """SELECT f.*, so.status AS opp_status, so.current_exec_employee_id
                       FROM opportunity_followups f
                       JOIN sales_opportunities so ON so.client_id=f.client_id AND so.lead_id=f.lead_id
                       WHERE f.client_id=? AND f.status='pending' AND f.due_at < ? AND f.overdue_reminder_sent_at IS NULL""",
                    (client_id, now_iso),
                ).fetchall():
                    if (r["opp_status"] or "").lower() in self._CLOSED_OPP_STATUSES or (r["opp_status"] or "").lower() in ("sale_pending_verification", "sale_rejected"):
                        continue
                    target_emp = r["current_exec_employee_id"] or r["owner_employee_id"]
                    if target_emp and target_emp == r["owner_employee_id"]:
                        self._connection.execute(
                            """INSERT INTO notifications (
                                client_id, notification_id, recipient_employee_id, recipient_role,
                                branch_id, kind, title, body, entity_type, entity_id, is_read, created_at
                            ) VALUES (?, ?, ?, 'sales_executive', ?, 'followup_overdue', 'Overdue follow-up', ?, 'sales_opportunity', ?, 0, ?)""",
                            (client_id, f"ntf_{new_id()}", target_emp, r["branch_id"], f"Overdue: {r['purpose']}", r["lead_id"], now_iso),
                        )
                        created += 1
                    self._connection.execute(
                        "UPDATE opportunity_followups SET overdue_reminder_sent_at=? WHERE client_id=? AND followup_id=?",
                        (now_iso, client_id, r["followup_id"]),
                    )
                # Due soon follow-ups (active opportunities only, current authorized executive)
                for r in self._connection.execute(
                    """SELECT f.*, so.status AS opp_status, so.current_exec_employee_id
                       FROM opportunity_followups f
                       JOIN sales_opportunities so ON so.client_id=f.client_id AND so.lead_id=f.lead_id
                       WHERE f.client_id=? AND f.status='pending' AND f.due_at >= ? AND f.due_at <= ? AND f.reminder_sent_at IS NULL""",
                    (client_id, now_iso, soon_iso),
                ).fetchall():
                    if (r["opp_status"] or "").lower() in self._CLOSED_OPP_STATUSES or (r["opp_status"] or "").lower() in ("sale_pending_verification", "sale_rejected"):
                        continue
                    target_emp = r["current_exec_employee_id"] or r["owner_employee_id"]
                    if target_emp and target_emp == r["owner_employee_id"]:
                        self._connection.execute(
                            """INSERT INTO notifications (
                                client_id, notification_id, recipient_employee_id, recipient_role,
                                branch_id, kind, title, body, entity_type, entity_id, is_read, created_at
                            ) VALUES (?, ?, ?, 'sales_executive', ?, 'followup_due', 'Follow-up due soon', ?, 'sales_opportunity', ?, 0, ?)""",
                            (client_id, f"ntf_{new_id()}", target_emp, r["branch_id"], f"Due: {r['purpose']}", r["lead_id"], now_iso),
                        )
                        created += 1
                    self._connection.execute(
                        "UPDATE opportunity_followups SET reminder_sent_at=? WHERE client_id=? AND followup_id=?",
                        (now_iso, client_id, r["followup_id"]),
                    )
                # Upcoming appointments (skip closed opps & appointments awaiting BM responsibility confirmation)
                for a in self._connection.execute(
                    """SELECT a.*, so.status AS opp_status, so.current_exec_employee_id
                       FROM opportunity_appointments a
                       JOIN sales_opportunities so ON so.client_id=a.client_id AND so.lead_id=a.lead_id
                       WHERE a.client_id=? AND a.status='scheduled' AND a.needs_bm_review=0
                         AND a.scheduled_at >= ? AND a.scheduled_at <= ? AND a.reminder_sent_at IS NULL""",
                    (client_id, now_iso, soon_iso),
                ).fetchall():
                    if (a["opp_status"] or "").lower() in self._CLOSED_OPP_STATUSES or (a["opp_status"] or "").lower() in ("sale_pending_verification", "sale_rejected"):
                        continue
                    target_emp = a["current_exec_employee_id"] or a["owner_employee_id"]
                    if target_emp and target_emp == a["owner_employee_id"]:
                        self._connection.execute(
                            """INSERT INTO notifications (
                                client_id, notification_id, recipient_employee_id, recipient_role,
                                branch_id, kind, title, body, entity_type, entity_id, is_read, created_at
                            ) VALUES (?, ?, ?, 'sales_executive', ?, 'appointment_upcoming', 'Upcoming appointment', ?, 'sales_opportunity', ?, 0, ?)""",
                            (client_id, f"ntf_{new_id()}", target_emp, a["branch_id"], f"Upcoming {a['appointment_type'].replace('_', ' ')}", a["lead_id"], now_iso),
                        )
                        created += 1
                    self._connection.execute(
                        "UPDATE opportunity_appointments SET reminder_sent_at=? WHERE client_id=? AND appointment_id=?",
                        (now_iso, client_id, a["appointment_id"]),
                    )
                self._connection.commit()
                return created
            except Exception:
                self._connection.rollback()
                raise

    # --- Phase 8: Support, Appointment Responsibility, Closure, Reopening, WhatsApp Assistance & AI Facts ---

    _SUPPORT_CATEGORIES = frozenset({
        "price_negotiation", "finance", "vehicle_info", "exchange",
        "showroom_visit", "test_drive", "documentation",
        "customer_escalation", "whatsapp_assistance", "other",
    })
    _SUPPORT_PRIORITIES = frozenset({"low", "normal", "high", "urgent"})
    _SUPPORT_STATUSES = frozenset({
        "open", "in_progress", "awaiting_clarification", "resolved", "escalated", "cancelled",
    })
    _WA_ASSIST_STATUSES = frozenset({"requested", "acknowledged", "in_progress", "resolved", "escalated"})

    def list_pending_appointment_reviews(
        self, ctx: AuthContext, client_id: str, *, branch_id: str = ""
    ) -> list[dict[str, Any]]:
        b_id, _ = self._resolve_authorized_branch(ctx, client_id, branch_id)
        self.require_v9_schema()
        with self._lock:
            staff_by_emp = {
                s["employee_id"]: dict(s)
                for s in self._connection.execute(
                    "SELECT employee_id, username, name, phone FROM staff_users WHERE client_id=? AND employee_id!=''",
                    (client_id,),
                ).fetchall()
            }
            sql = (
                "SELECT a.*, so.customer_name, so.phone, so.vehicle_title, so.current_exec_employee_id "
                "FROM opportunity_appointments a "
                "JOIN sales_opportunities so ON so.client_id=a.client_id AND so.lead_id=a.lead_id "
                "WHERE a.client_id=? AND a.needs_bm_review=1 AND a.status='scheduled'"
            )
            params: list[Any] = [client_id]
            if b_id:
                sql += " AND a.branch_id=?"
                params.append(b_id)
            sql += " ORDER BY a.scheduled_at ASC"
            rows = [dict(r) for r in self._connection.execute(sql, tuple(params)).fetchall()]
        for r in rows:
            prev_ex = staff_by_emp.get(r.get("owner_employee_id") or "") or {}
            cur_ex = staff_by_emp.get(r.get("current_exec_employee_id") or "") or {}
            r["previous_exec_name"] = prev_ex.get("name", "")
            r["current_exec_name"] = cur_ex.get("name", "")
            r["current_exec_username"] = cur_ex.get("username", "")
        return rows

    def confirm_appointment_responsibility(
        self,
        ctx: AuthContext,
        client_id: str,
        appointment_id: str,
        *,
        expected_exec_employee_id: str = "",
        notes: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Unauthorized tenant access.")
        if ctx.role not in ("branch_manager", "admin"):
            raise PermissionError("Only Branch Manager or Admin can confirm appointment responsibility.")
        self.require_v9_schema()
        ts = _iso(now) or datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                ap = self._connection.execute(
                    "SELECT * FROM opportunity_appointments WHERE client_id=? AND appointment_id=?",
                    (client_id, appointment_id),
                ).fetchone()
                if not ap:
                    raise ValueError("Appointment not found.")
                ap_d = dict(ap)
                if ap_d["status"] != "scheduled":
                    raise ValueError("Only scheduled appointments can be confirmed.")
                opp = self._connection.execute(
                    "SELECT * FROM sales_opportunities WHERE client_id=? AND lead_id=?",
                    (client_id, ap_d["lead_id"]),
                ).fetchone()
                if not opp:
                    raise ValueError("Opportunity not found.")
                opp_d = dict(opp)
                if ctx.role == "branch_manager" and not AuthPolicy.can_view_lead(ctx, opp_d):
                    raise PermissionError("Cannot confirm appointment outside your branch.")
                if (opp_d.get("status") or "").lower() in self._CLOSED_OPP_STATUSES:
                    raise ValueError("Cannot confirm appointment on a closed opportunity.")
                cur_exec = opp_d.get("current_exec_employee_id") or ""
                if not cur_exec:
                    raise ValueError("Opportunity has no current assigned executive.")
                if expected_exec_employee_id and expected_exec_employee_id != cur_exec:
                    raise ValueError("Opportunity was reassigned again; refresh before confirming.")
                exec_row = self._connection.execute(
                    "SELECT employee_id, username, name, active, branch_id, showroom FROM staff_users WHERE client_id=? AND employee_id=?",
                    (client_id, cur_exec),
                ).fetchone()
                if not exec_row or not exec_row["active"]:
                    raise ValueError("Current assigned executive is inactive.")

                prev_owner = ap_d["owner_employee_id"]
                self._connection.execute(
                    "UPDATE opportunity_appointments SET owner_employee_id=?, needs_bm_review=0, updated_at=? WHERE client_id=? AND appointment_id=?",
                    (cur_exec, ts, client_id, appointment_id),
                )
                self._connection.execute(
                    """INSERT INTO appointment_responsibility_history (
                        client_id, history_id, appointment_id, lead_id,
                        previous_exec_employee_id, new_exec_employee_id, confirmed_by_employee_id, notes, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (client_id, f"arh_{new_id()}", appointment_id, ap_d["lead_id"], prev_owner, cur_exec, ctx.employee_id, notes.strip()[:500], ts),
                )
                self._connection.execute(
                    """INSERT INTO opportunity_activities (
                        client_id, activity_id, lead_id, branch_id, actor_employee_id, actor_username,
                        actor_name, actor_role, actor_source, activity_type, summary, related_appointment_id, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'human', 'appointment', ?, ?, ?)""",
                    (
                        client_id, f"act_{new_id()}", ap_d["lead_id"], opp_d.get("branch_id") or "",
                        ctx.employee_id, ctx.username, ctx.username, ctx.role,
                        f"Confirmed appointment responsibility to {exec_row['name']}", appointment_id, ts,
                    ),
                )
                self._connection.execute(
                    """INSERT INTO notifications (
                        client_id, notification_id, recipient_employee_id, recipient_role,
                        branch_id, kind, title, body, entity_type, entity_id, is_read, created_at
                    ) VALUES (?, ?, ?, 'sales_executive', ?, 'appointment_responsibility_confirmed', 'Appointment confirmed', ?, 'sales_opportunity', ?, 0, ?)""",
                    (client_id, f"ntf_{new_id()}", cur_exec, opp_d.get("branch_id") or "", f"You are confirmed to handle {ap_d['appointment_type'].replace('_', ' ')}", ap_d["lead_id"], ts),
                )
                self._connection.commit()
                return dict(
                    self._connection.execute(
                        "SELECT * FROM opportunity_appointments WHERE client_id=? AND appointment_id=?",
                        (client_id, appointment_id),
                    ).fetchone()
                )
            except Exception:
                self._connection.rollback()
                raise

    def create_support_request(
        self,
        ctx: AuthContext,
        client_id: str,
        lead_id: str,
        *,
        category: str,
        subject: str,
        description: str,
        priority: str = "normal",
        idempotency_key: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        self.require_v9_schema()
        cat = (category or "").strip().lower()
        prio = (priority or "normal").strip().lower()
        subj = (subject or "").strip()[:200]
        desc = (description or "").strip()[:2000]
        if cat not in self._SUPPORT_CATEGORIES:
            raise ValueError(f"Invalid support category: {cat}")
        if prio not in self._SUPPORT_PRIORITIES:
            raise ValueError(f"Invalid support priority: {prio}")
        if not subj or not desc:
            raise ValueError("Subject and description are required.")
        clean_idem = (idempotency_key or "").strip()[:80]
        ts = _iso(now) or datetime.now(timezone.utc).isoformat()

        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                opp = self._get_authorized_opp_for_mutation(ctx, client_id, lead_id)
                if opp.get("sale_verification_status") in ("pending_verification", "rejected", "verified") or (opp.get("status") or "").lower() in ("sale_pending_verification", "sale_rejected", "sold", "converted_sold"):
                    raise ValueError("Cannot request closure for an opportunity with a submitted or verified sale.")
                if ctx.role == "marketing_manager":
                    raise PermissionError("Marketing Managers cannot create internal sales support requests.")
                if clean_idem:
                    existing = self._connection.execute(
                        "SELECT * FROM sales_support_requests WHERE client_id=? AND lead_id=? AND idempotency_key=?",
                        (client_id, lead_id, clean_idem),
                    ).fetchone()
                    if existing:
                        self._connection.commit()
                        return dict(existing)

                req_id = f"ssr_{new_id()}"
                bm = self.get_branch_manager_for_branch(client_id, branch_id=opp.get("branch_id") or "")
                bm_emp = (bm or {}).get("employee_id", "")
                cur_exec = opp.get("current_exec_employee_id") or ctx.employee_id
                self._connection.execute(
                    """INSERT INTO sales_support_requests (
                        client_id, request_id, lead_id, vehicle_id, branch_id,
                        executive_employee_id, branch_manager_employee_id, category, question,
                        priority, status, created_at, current_exec_employee_id, subject,
                        idempotency_key, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, ?, ?, ?, ?)""",
                    (
                        client_id, req_id, lead_id, opp.get("vehicle_id") or "", opp.get("branch_id") or "",
                        ctx.employee_id, bm_emp, cat, desc, prio, ts, cur_exec, subj, clean_idem, ts,
                    ),
                )
                if bm_emp and bm_emp != ctx.employee_id:
                    self._connection.execute(
                        """INSERT INTO notifications (
                            client_id, notification_id, recipient_employee_id, recipient_role,
                            branch_id, kind, title, body, entity_type, entity_id, is_read, created_at
                        ) VALUES (?, ?, ?, 'branch_manager', ?, 'support_request', 'New sales support request', ?, 'sales_opportunity', ?, 0, ?)""",
                        (client_id, f"ntf_{new_id()}", bm_emp, opp.get("branch_id") or "", f"[{prio.upper()}] {subj}", lead_id, ts),
                    )
                self._connection.execute(
                    """INSERT INTO opportunity_activities (
                        client_id, activity_id, lead_id, branch_id, actor_employee_id, actor_username,
                        actor_name, actor_role, actor_source, activity_type, summary, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'human', 'note', ?, ?)""",
                    (client_id, f"act_{new_id()}", lead_id, opp.get("branch_id") or "", ctx.employee_id, ctx.username, ctx.username, ctx.role, f"Support requested ({cat}): {subj}", ts),
                )
                self._connection.commit()
                return dict(
                    self._connection.execute(
                        "SELECT * FROM sales_support_requests WHERE client_id=? AND request_id=?",
                        (client_id, req_id),
                    ).fetchone()
                )
            except Exception:
                self._connection.rollback()
                raise

    def list_support_requests_paginated(
        self,
        ctx: AuthContext,
        client_id: str,
        *,
        status: str = "",
        priority: str = "",
        category: str = "",
        exec_username: str = "",
        search: str = "",
        date_from: str = "",
        date_to: str = "",
        page: int = 1,
        page_size: int = 25,
    ) -> dict[str, Any]:
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Unauthorized tenant access.")
        if ctx.role not in ("sales_executive", "branch_manager", "admin"):
            raise PermissionError("Forbidden")
        self.require_v9_schema()

        with self._lock:
            staff_by_emp = {
                s["employee_id"]: dict(s)
                for s in self._connection.execute(
                    "SELECT employee_id, username, name, phone FROM staff_users WHERE client_id=? AND employee_id!=''",
                    (client_id,),
                ).fetchall()
            }
            sql = (
                "SELECT sr.*, so.customer_name, so.phone, so.vehicle_title, so.original_mm_name, "
                "so.original_mm_phone, so.current_exec_employee_id AS opp_cur_exec, b.name AS branch_name "
                "FROM sales_support_requests sr "
                "JOIN sales_opportunities so ON so.client_id=sr.client_id AND so.lead_id=sr.lead_id "
                "LEFT JOIN branches b ON b.client_id=sr.client_id AND b.branch_id=sr.branch_id "
                "WHERE sr.client_id=?"
            )
            params: list[Any] = [client_id]
            if ctx.role == "sales_executive":
                sql += " AND so.current_exec_employee_id=?"
                params.append(ctx.employee_id)
            elif ctx.role == "branch_manager":
                b_id, _ = self._resolve_authorized_branch(ctx, client_id, "")
                sql += " AND sr.branch_id=?"
                params.append(b_id)
            sql += " ORDER BY sr.created_at DESC"
            rows = [dict(r) for r in self._connection.execute(sql, tuple(params)).fetchall()]

        counts = {"open": 0, "in_progress": 0, "awaiting_clarification": 0, "escalated": 0, "resolved": 0, "urgent": 0}
        for r in rows:
            st = (r.get("status") or "open").lower()
            if st in counts:
                counts[st] += 1
            if (r.get("priority") or "").lower() == "urgent" and st not in ("resolved", "cancelled"):
                counts["urgent"] += 1
            cur_ex = staff_by_emp.get(r.get("opp_cur_exec") or "") or {}
            orig_ex = staff_by_emp.get(r.get("executive_employee_id") or "") or {}
            r["current_exec_name"] = cur_ex.get("name", "")
            r["current_exec_username"] = cur_ex.get("username", "")
            r["creator_name"] = orig_ex.get("name", "")

        needle = search.strip().lower()
        filtered = []
        for r in rows:
            if status.strip() and (r.get("status") or "").lower() != status.strip().lower():
                continue
            if priority.strip() and (r.get("priority") or "").lower() != priority.strip().lower():
                continue
            if category.strip() and (r.get("category") or "").lower() != category.strip().lower():
                continue
            if exec_username.strip() and r.get("current_exec_username", "").lower() != exec_username.strip().lower():
                continue
            if date_from.strip() and (r.get("created_at") or "")[:10] < date_from.strip()[:10]:
                continue
            if date_to.strip() and (r.get("created_at") or "")[:10] > date_to.strip()[:10]:
                continue
            if needle:
                hay = f"{r.get('request_id','')} {r.get('subject','')} {r.get('question','')} {r.get('customer_name','')} {r.get('vehicle_title','')} {r.get('lead_id','')}".lower()
                if needle not in hay:
                    continue
            filtered.append(r)

        total = len(filtered)
        psize = max(1, min(page_size, 100))
        total_pages = max(1, -(-total // psize))
        cur_page = min(max(page, 1), total_pages)
        return {
            "requests": filtered[(cur_page - 1) * psize:cur_page * psize],
            "counts": counts,
            "total": total,
            "page": cur_page,
            "page_size": psize,
            "total_pages": total_pages,
        }

    def get_support_request_detail(self, ctx: AuthContext, client_id: str, request_id: str) -> dict[str, Any] | None:
        if not AuthPolicy.can_access_tenant(ctx, client_id) or ctx.role not in ("sales_executive", "branch_manager", "admin"):
            return None
        self.require_v9_schema()
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM sales_support_requests WHERE client_id=? AND request_id=?",
                (client_id, request_id),
            ).fetchone()
            if not row:
                return None
            req = dict(row)
            opp = self._connection.execute(
                "SELECT * FROM sales_opportunities WHERE client_id=? AND lead_id=?",
                (client_id, req["lead_id"]),
            ).fetchone()
            if not opp or not AuthPolicy.can_view_lead(ctx, dict(opp)):
                return None
            staff_by_emp = {
                s["employee_id"]: dict(s)
                for s in self._connection.execute(
                    "SELECT employee_id, username, name, phone FROM staff_users WHERE client_id=? AND employee_id!=''",
                    (client_id,),
                ).fetchall()
            }
            responses = []
            for resp in self._connection.execute(
                "SELECT * FROM sales_support_responses WHERE client_id=? AND request_id=? ORDER BY created_at ASC",
                (client_id, request_id),
            ).fetchall():
                d = dict(resp)
                d["actor_name"] = (staff_by_emp.get(d["actor_employee_id"]) or {}).get("name", d["actor_employee_id"])
                responses.append(d)
        return {"request": req, "responses": responses, "opportunity": dict(opp)}

    def respond_to_support_request(
        self,
        ctx: AuthContext,
        client_id: str,
        request_id: str,
        *,
        message: str,
        response_type: str = "response",
        new_status: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Unauthorized tenant access.")
        if ctx.role not in ("sales_executive", "branch_manager", "admin"):
            raise PermissionError("Forbidden")
        self.require_v9_schema()
        clean_msg = (message or "").strip()[:2000]
        if not clean_msg:
            raise ValueError("Response message is required.")
        rtype = (response_type or "response").strip().lower()
        target_st = (new_status or "").strip().lower()
        if target_st and target_st not in self._SUPPORT_STATUSES:
            raise ValueError(f"Invalid support status: {target_st}")
        ts = _iso(now) or datetime.now(timezone.utc).isoformat()

        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                row = self._connection.execute(
                    "SELECT * FROM sales_support_requests WHERE client_id=? AND request_id=?",
                    (client_id, request_id),
                ).fetchone()
                if not row:
                    raise ValueError("Support request not found.")
                req = dict(row)
                opp = self._connection.execute(
                    "SELECT * FROM sales_opportunities WHERE client_id=? AND lead_id=?",
                    (client_id, req["lead_id"]),
                ).fetchone()
                if not opp or not AuthPolicy.can_view_lead(ctx, dict(opp)):
                    raise PermissionError("Not authorized for this support request.")
                opp_d = dict(opp)
                cur_st = (req.get("status") or "open").lower()
                if cur_st in ("resolved", "cancelled"):
                    raise ValueError(f"Support request is already {cur_st}.")

                if ctx.role == "sales_executive":
                    if rtype not in ("clarification_reply", "response") and target_st != "cancelled":
                        raise PermissionError("Sales Executives can only provide clarification or cancel open requests.")
                    eff_st = "cancelled" if target_st == "cancelled" else "in_progress"
                else:
                    if not target_st:
                        eff_st = {
                            "clarification_request": "awaiting_clarification",
                            "resolution": "resolved",
                            "escalation": "escalated",
                        }.get(rtype, "in_progress")
                    else:
                        eff_st = target_st

                resp_id = f"srp_{new_id()}"
                self._connection.execute(
                    """INSERT INTO sales_support_responses (
                        client_id, response_id, request_id, actor_employee_id, actor_role,
                        message, created_at, response_type, resulting_status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (client_id, resp_id, request_id, ctx.employee_id, ctx.role, clean_msg, ts, rtype, eff_st),
                )
                extra_sets = ""
                extra_params: list[Any] = []
                if eff_st == "resolved":
                    extra_sets += ", resolved_at=?, resolved_by_employee_id=?"
                    extra_params.extend([ts, ctx.employee_id])
                elif eff_st == "escalated":
                    extra_sets += ", escalated_at=?, escalated_by_employee_id=?, escalation_reason=?"
                    extra_params.extend([ts, ctx.employee_id, clean_msg[:500]])
                elif not req.get("responded_at"):
                    extra_sets += ", responded_at=?"
                    extra_params.append(ts)

                self._connection.execute(
                    f"UPDATE sales_support_requests SET status=?, updated_at=?{extra_sets} WHERE client_id=? AND request_id=?",
                    tuple([eff_st, ts] + extra_params + [client_id, request_id]),
                )

                # Notify stakeholders
                cur_exec = opp_d.get("current_exec_employee_id") or ""
                if ctx.role in ("branch_manager", "admin") and cur_exec and cur_exec != ctx.employee_id:
                    n_kind = "clarification_requested" if eff_st == "awaiting_clarification" else ("support_resolved" if eff_st == "resolved" else "support_response")
                    self._connection.execute(
                        """INSERT INTO notifications (
                            client_id, notification_id, recipient_employee_id, recipient_role,
                            branch_id, kind, title, body, entity_type, entity_id, is_read, created_at
                        ) VALUES (?, ?, ?, 'sales_executive', ?, ?, 'Support update', ?, 'sales_opportunity', ?, 0, ?)""",
                        (client_id, f"ntf_{new_id()}", cur_exec, opp_d.get("branch_id") or "", n_kind, f"{req.get('subject') or 'Support'}: {eff_st}", req["lead_id"], ts),
                    )
                elif ctx.role == "sales_executive" and req.get("branch_manager_employee_id"):
                    self._connection.execute(
                        """INSERT INTO notifications (
                            client_id, notification_id, recipient_employee_id, recipient_role,
                            branch_id, kind, title, body, entity_type, entity_id, is_read, created_at
                        ) VALUES (?, ?, ?, 'branch_manager', ?, 'clarification_received', 'Clarification received', ?, 'sales_opportunity', ?, 0, ?)""",
                        (client_id, f"ntf_{new_id()}", req["branch_manager_employee_id"], opp_d.get("branch_id") or "", f"{ctx.username}: {clean_msg[:120]}", req["lead_id"], ts),
                    )
                if eff_st == "escalated":
                    for adm in self._connection.execute(
                        "SELECT employee_id FROM staff_users WHERE client_id=? AND active=1 AND role IN ('admin', 'boss') AND employee_id!=''",
                        (client_id,),
                    ).fetchall():
                        self._connection.execute(
                            """INSERT INTO notifications (
                                client_id, notification_id, recipient_employee_id, recipient_role,
                                branch_id, kind, title, body, entity_type, entity_id, is_read, created_at
                            ) VALUES (?, ?, ?, 'admin', ?, 'support_escalated', 'Support request escalated', ?, 'sales_opportunity', ?, 0, ?)""",
                            (client_id, f"ntf_{new_id()}", adm["employee_id"], opp_d.get("branch_id") or "", f"Escalated: {req.get('subject') or request_id}", req["lead_id"], ts),
                        )

                self._connection.execute(
                    """INSERT INTO audit_logs (
                        client_id, audit_id, actor_employee_id, actor_name, actor_role,
                        action, lead_id, vehicle_id, branch_id, previous_value, updated_value, remarks, created_at
                    ) VALUES (?, ?, ?, ?, ?, 'support.respond', ?, ?, ?, ?, ?, ?, ?)""",
                    (client_id, f"aud_{new_id()}", ctx.employee_id, ctx.username, ctx.role, req["lead_id"], opp_d.get("vehicle_id") or "", opp_d.get("branch_id") or "", cur_st, eff_st, clean_msg[:300], ts),
                )
                self._connection.commit()
                return dict(
                    self._connection.execute(
                        "SELECT * FROM sales_support_requests WHERE client_id=? AND request_id=?",
                        (client_id, request_id),
                    ).fetchone()
                )
            except Exception:
                self._connection.rollback()
                raise

    def request_opportunity_closure(
        self,
        ctx: AuthContext,
        client_id: str,
        lead_id: str,
        *,
        requested_outcome: str,
        reason: str,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        self.require_v9_schema()
        out = (requested_outcome or "").strip().lower()
        if out not in ("lost", "cancelled"):
            raise ValueError("Requested closure outcome must be 'lost' or 'cancelled'.")
        clean_reason = (reason or "").strip()[:1000]
        if not clean_reason:
            raise ValueError("Closure reason is required.")
        ts = _iso(now) or datetime.now(timezone.utc).isoformat()

        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                opp = self._get_authorized_opp_for_mutation(ctx, client_id, lead_id)
                if opp.get("sale_verification_status") in ("pending_verification", "rejected", "verified") or (opp.get("status") or "").lower() in ("sale_pending_verification", "sale_rejected", "sold", "converted_sold"):
                    raise ValueError("Cannot request closure for an opportunity with a submitted or verified sale.")
                if ctx.role == "marketing_manager":
                    raise PermissionError("Marketing Managers cannot request opportunity closure.")
                existing = self._connection.execute(
                    "SELECT closure_id FROM opportunity_closure_requests WHERE client_id=? AND lead_id=? AND status='pending'",
                    (client_id, lead_id),
                ).fetchone()
                if existing:
                    raise ValueError("A pending closure request already exists for this opportunity.")

                cid_req = f"cls_{new_id()}"
                self._connection.execute(
                    """INSERT INTO opportunity_closure_requests (
                        client_id, closure_id, lead_id, branch_id, requested_by_employee_id,
                        requested_outcome, reason, status, previous_opp_status, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)""",
                    (client_id, cid_req, lead_id, opp.get("branch_id") or "", ctx.employee_id, out, clean_reason, opp.get("status") or "", ts, ts),
                )
                self._connection.execute(
                    """INSERT INTO opportunity_activities (
                        client_id, activity_id, lead_id, branch_id, actor_employee_id, actor_username,
                        actor_name, actor_role, actor_source, activity_type, summary, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'human', 'closure_request', ?, ?)""",
                    (client_id, f"act_{new_id()}", lead_id, opp.get("branch_id") or "", ctx.employee_id, ctx.username, ctx.username, ctx.role, f"Requested {out} closure: {clean_reason}", ts),
                )
                bm = self.get_branch_manager_for_branch(client_id, branch_id=opp.get("branch_id") or "")
                if bm and bm.get("employee_id") and bm["employee_id"] != ctx.employee_id:
                    self._connection.execute(
                        """INSERT INTO notifications (
                            client_id, notification_id, recipient_employee_id, recipient_role,
                            branch_id, kind, title, body, entity_type, entity_id, is_read, created_at
                        ) VALUES (?, ?, ?, 'branch_manager', ?, 'closure_request', 'Closure approval needed', ?, 'sales_opportunity', ?, 0, ?)""",
                        (client_id, f"ntf_{new_id()}", bm["employee_id"], opp.get("branch_id") or "", f"{ctx.username} requested {out} closure: {clean_reason[:120]}", lead_id, ts),
                    )
                self._connection.commit()
                return dict(
                    self._connection.execute(
                        "SELECT * FROM opportunity_closure_requests WHERE client_id=? AND closure_id=?",
                        (client_id, cid_req),
                    ).fetchone()
                )
            except Exception:
                self._connection.rollback()
                raise

    def list_closure_requests_scoped(
        self, ctx: AuthContext, client_id: str, *, status: str = ""
    ) -> list[dict[str, Any]]:
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Unauthorized tenant access.")
        if ctx.role not in ("sales_executive", "branch_manager", "admin"):
            raise PermissionError("Forbidden")
        self.require_v9_schema()
        with self._lock:
            staff_by_emp = {
                s["employee_id"]: dict(s)
                for s in self._connection.execute(
                    "SELECT employee_id, username, name FROM staff_users WHERE client_id=? AND employee_id!=''",
                    (client_id,),
                ).fetchall()
            }
            sql = (
                "SELECT cr.*, so.customer_name, so.phone, so.vehicle_title, so.status AS opp_status, "
                "so.original_mm_name, so.current_exec_employee_id "
                "FROM opportunity_closure_requests cr "
                "JOIN sales_opportunities so ON so.client_id=cr.client_id AND so.lead_id=cr.lead_id "
                "WHERE cr.client_id=?"
            )
            params: list[Any] = [client_id]
            if ctx.role == "sales_executive":
                sql += " AND so.current_exec_employee_id=?"
                params.append(ctx.employee_id)
            elif ctx.role == "branch_manager":
                b_id, _ = self._resolve_authorized_branch(ctx, client_id, "")
                sql += " AND cr.branch_id=?"
                params.append(b_id)
            if status.strip():
                sql += " AND LOWER(cr.status)=LOWER(?)"
                params.append(status.strip())
            sql += " ORDER BY cr.created_at DESC"
            rows = [dict(r) for r in self._connection.execute(sql, tuple(params)).fetchall()]
            for r in rows:
                r["requested_by_name"] = (staff_by_emp.get(r["requested_by_employee_id"]) or {}).get("name", "")
                r["current_exec_name"] = (staff_by_emp.get(r.get("current_exec_employee_id") or "") or {}).get("name", "")
                r["pending_followups_count"] = int(
                    self._connection.execute(
                        "SELECT COUNT(*) AS cnt FROM opportunity_followups WHERE client_id=? AND lead_id=? AND status='pending'",
                        (client_id, r["lead_id"]),
                    ).fetchone()["cnt"] or 0
                )
                r["scheduled_appointments_count"] = int(
                    self._connection.execute(
                        "SELECT COUNT(*) AS cnt FROM opportunity_appointments WHERE client_id=? AND lead_id=? AND status='scheduled'",
                        (client_id, r["lead_id"]),
                    ).fetchone()["cnt"] or 0
                )
        return rows

    def decide_closure_request(
        self,
        ctx: AuthContext,
        client_id: str,
        closure_id: str,
        *,
        decision: str,
        reason: str,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Unauthorized tenant access.")
        if ctx.role not in ("branch_manager", "admin"):
            raise PermissionError("Only Branch Manager or Admin can approve or reject closure requests.")
        self.require_v9_schema()
        dec = (decision or "").strip().lower()
        if dec not in ("approve", "reject"):
            raise ValueError("Decision must be 'approve' or 'reject'.")
        clean_reason = (reason or "").strip()[:500]
        if not clean_reason:
            raise ValueError("Decision reason is required.")
        ts = _iso(now) or datetime.now(timezone.utc).isoformat()

        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                cr = self._connection.execute(
                    "SELECT * FROM opportunity_closure_requests WHERE client_id=? AND closure_id=?",
                    (client_id, closure_id),
                ).fetchone()
                if not cr:
                    raise ValueError("Closure request not found.")
                cr_d = dict(cr)
                if cr_d["status"] != "pending":
                    raise ValueError(f"Closure request already {cr_d['status']}.")
                opp = self._connection.execute(
                    "SELECT * FROM sales_opportunities WHERE client_id=? AND lead_id=?",
                    (client_id, cr_d["lead_id"]),
                ).fetchone()
                if not opp:
                    raise ValueError("Opportunity not found.")
                opp_d = dict(opp)
                if ctx.role == "branch_manager" and not AuthPolicy.can_view_lead(ctx, opp_d):
                    raise PermissionError("Cannot decide closure request outside your branch.")
                if (opp_d.get("status") or "").lower() in self._CLOSED_OPP_STATUSES or opp_d.get("sale_verification_status") in ("pending_verification", "rejected", "verified") or (opp_d.get("status") or "").lower() in ("sale_pending_verification", "sale_rejected"):
                    raise ValueError("Opportunity is already closed or has an active/verified sale.")

                new_cr_status = "approved" if dec == "approve" else "rejected"
                self._connection.execute(
                    "UPDATE opportunity_closure_requests SET status=?, decided_by_employee_id=?, decision_reason=?, decided_at=?, updated_at=? WHERE client_id=? AND closure_id=?",
                    (new_cr_status, ctx.employee_id, clean_reason, ts, ts, client_id, closure_id),
                )
                if dec == "approve":
                    target_opp_st = cr_d["requested_outcome"]
                    self._connection.execute(
                        "UPDATE sales_opportunities SET status=?, updated_at=? WHERE client_id=? AND lead_id=?",
                        (target_opp_st, ts, client_id, cr_d["lead_id"]),
                    )
                    self._connection.execute(
                        "INSERT INTO lead_status_history VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (client_id, f"lsh_{new_id()}", cr_d["lead_id"], opp_d.get("status") or "", target_opp_st, ctx.employee_id, ctx.username, ctx.role, opp_d.get("branch_id") or "", clean_reason, ts),
                    )
                act_sum = f"Closure {new_cr_status} ({cr_d['requested_outcome']}): {clean_reason}"
                self._connection.execute(
                    """INSERT INTO opportunity_activities (
                        client_id, activity_id, lead_id, branch_id, actor_employee_id, actor_username,
                        actor_name, actor_role, actor_source, activity_type, summary, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'human', 'lifecycle', ?, ?)""",
                    (client_id, f"act_{new_id()}", cr_d["lead_id"], opp_d.get("branch_id") or "", ctx.employee_id, ctx.username, ctx.username, ctx.role, act_sum, ts),
                )
                self._connection.execute(
                    """INSERT INTO audit_logs (
                        client_id, audit_id, actor_employee_id, actor_name, actor_role,
                        action, lead_id, vehicle_id, branch_id, previous_value, updated_value, remarks, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (client_id, f"aud_{new_id()}", ctx.employee_id, ctx.username, ctx.role, f"closure.{new_cr_status}", cr_d["lead_id"], opp_d.get("vehicle_id") or "", opp_d.get("branch_id") or "", opp_d.get("status") or "", cr_d["requested_outcome"] if dec == "approve" else (opp_d.get("status") or ""), clean_reason, ts),
                )
                cur_exec = opp_d.get("current_exec_employee_id") or ""
                if cur_exec:
                    self._connection.execute(
                        """INSERT INTO notifications (
                            client_id, notification_id, recipient_employee_id, recipient_role,
                            branch_id, kind, title, body, entity_type, entity_id, is_read, created_at
                        ) VALUES (?, ?, ?, 'sales_executive', ?, ?, ?, ?, 'sales_opportunity', ?, 0, ?)""",
                        (client_id, f"ntf_{new_id()}", cur_exec, opp_d.get("branch_id") or "", f"closure_{new_cr_status}", f"Closure {new_cr_status}", act_sum[:150], cr_d["lead_id"], ts),
                    )
                self._connection.commit()
                return dict(
                    self._connection.execute(
                        "SELECT * FROM opportunity_closure_requests WHERE client_id=? AND closure_id=?",
                        (client_id, closure_id),
                    ).fetchone()
                )
            except Exception:
                self._connection.rollback()
                raise

    def reopen_closed_opportunity(
        self,
        ctx: AuthContext,
        client_id: str,
        lead_id: str,
        *,
        reason: str,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Unauthorized tenant access.")
        if ctx.role not in ("branch_manager", "admin"):
            raise PermissionError("Only Branch Manager or Admin can reopen closed opportunities.")
        self.require_v9_schema()
        clean_reason = (reason or "").strip()[:500]
        if not clean_reason:
            raise ValueError("Reopening reason is required.")
        ts = _iso(now) or datetime.now(timezone.utc).isoformat()

        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                opp = self._connection.execute(
                    "SELECT * FROM sales_opportunities WHERE client_id=? AND lead_id=?",
                    (client_id, lead_id),
                ).fetchone()
                if not opp:
                    raise ValueError("Opportunity not found.")
                opp_d = dict(opp)
                if ctx.role == "branch_manager" and not AuthPolicy.can_view_lead(ctx, opp_d):
                    raise PermissionError("Cannot reopen opportunity outside your branch.")
                prev_st = (opp_d.get("status") or "").lower()
                if prev_st not in ("lost", "cancelled"):
                    raise ValueError("Only lost or cancelled opportunities can be reopened via this workflow.")
                ver_conv = self._connection.execute(
                    "SELECT sale_id FROM sales_conversions WHERE client_id=? AND lead_id=? AND status='verified'",
                    (client_id, lead_id),
                ).fetchone()
                if ver_conv:
                    raise ValueError("Verified sold opportunities cannot be reopened.")

                # Check active duplicate customer + vehicle
                dup = self._connection.execute(
                    "SELECT lead_id FROM sales_opportunities WHERE client_id=? AND phone=? AND vehicle_id=? AND lead_id!=? AND status NOT IN ('sold','converted_sold','lost','cancelled')",
                    (client_id, opp_d["phone"], opp_d["vehicle_id"], lead_id),
                ).fetchone()
                if dup:
                    raise ValueError(f"Another active opportunity ({dup['lead_id']}) already exists for this customer and vehicle.")

                # Revalidate vehicle availability
                if opp_d.get("vehicle_id"):
                    yc = self._connection.execute(
                        "SELECT status FROM yard_cars WHERE client_id=? AND car_id=?",
                        (client_id, opp_d["vehicle_id"]),
                    ).fetchone()
                    if yc and (yc["status"] or "").lower() != "available":
                        raise ValueError(f"Vehicle {opp_d['vehicle_id']} is no longer available (status: {yc['status']}).")
                    if self._table_exists("inventory_sale_claims"):
                        clm = self._connection.execute(
                            "SELECT claim_id FROM inventory_sale_claims WHERE client_id=? AND vehicle_id=? AND claim_status='active'",
                            (client_id, opp_d["vehicle_id"]),
                        ).fetchone()
                        if clm:
                            raise ValueError(f"Vehicle {opp_d['vehicle_id']} has an active sale claim and is unavailable.")

                # Revalidate executive eligibility
                cur_exec = opp_d.get("current_exec_employee_id") or ""
                exec_row = self._connection.execute(
                    "SELECT active, branch_id FROM staff_users WHERE client_id=? AND employee_id=?",
                    (client_id, cur_exec),
                ).fetchone() if cur_exec else None
                if not exec_row or not exec_row["active"]:
                    raise ValueError("Assigned executive is inactive; assign an active executive before reopening.")

                new_st = "negotiation"
                self._connection.execute(
                    "UPDATE sales_opportunities SET status=?, updated_at=? WHERE client_id=? AND lead_id=?",
                    (new_st, ts, client_id, lead_id),
                )
                self._connection.execute(
                    """INSERT INTO opportunity_reopenings (
                        client_id, reopen_id, lead_id, branch_id, reopened_by_employee_id,
                        previous_status, new_status, reason, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (client_id, f"rop_{new_id()}", lead_id, opp_d.get("branch_id") or "", ctx.employee_id, prev_st, new_st, clean_reason, ts),
                )
                self._connection.execute(
                    "INSERT INTO lead_status_history VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (client_id, f"lsh_{new_id()}", lead_id, prev_st, new_st, ctx.employee_id, ctx.username, ctx.role, opp_d.get("branch_id") or "", f"Reopened: {clean_reason}", ts),
                )
                self._connection.execute(
                    """INSERT INTO opportunity_activities (
                        client_id, activity_id, lead_id, branch_id, actor_employee_id, actor_username,
                        actor_name, actor_role, actor_source, activity_type, summary, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'human', 'lifecycle', ?, ?)""",
                    (client_id, f"act_{new_id()}", lead_id, opp_d.get("branch_id") or "", ctx.employee_id, ctx.username, ctx.username, ctx.role, f"Reopened from {prev_st}: {clean_reason}", ts),
                )
                self._connection.execute(
                    """INSERT INTO audit_logs (
                        client_id, audit_id, actor_employee_id, actor_name, actor_role,
                        action, lead_id, vehicle_id, branch_id, previous_value, updated_value, remarks, created_at
                    ) VALUES (?, ?, ?, ?, ?, 'opportunity.reopen', ?, ?, ?, ?, ?, ?, ?)""",
                    (client_id, f"aud_{new_id()}", ctx.employee_id, ctx.username, ctx.role, lead_id, opp_d.get("vehicle_id") or "", opp_d.get("branch_id") or "", prev_st, new_st, clean_reason, ts),
                )
                self._connection.execute(
                    """INSERT INTO notifications (
                        client_id, notification_id, recipient_employee_id, recipient_role,
                        branch_id, kind, title, body, entity_type, entity_id, is_read, created_at
                    ) VALUES (?, ?, ?, 'sales_executive', ?, 'opportunity_reopened', 'Opportunity reopened', ?, 'sales_opportunity', ?, 0, ?)""",
                    (client_id, f"ntf_{new_id()}", cur_exec, opp_d.get("branch_id") or "", f"Reopened: {clean_reason[:120]}", lead_id, ts),
                )
                self._connection.commit()
                return dict(
                    self._connection.execute(
                        "SELECT * FROM sales_opportunities WHERE client_id=? AND lead_id=?",
                        (client_id, lead_id),
                    ).fetchone()
                )
            except Exception:
                self._connection.rollback()
                raise

    def create_whatsapp_assistance_request(
        self,
        ctx: AuthContext,
        client_id: str,
        lead_id: str,
        *,
        reason: str,
        requested_action: str = "",
        idempotency_key: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        self.require_v9_schema()
        clean_reason = (reason or "").strip()[:1000]
        if not clean_reason:
            raise ValueError("Assistance reason is required.")
        clean_action = (requested_action or "").strip()[:500]
        clean_idem = (idempotency_key or "").strip()[:80]
        ts = _iso(now) or datetime.now(timezone.utc).isoformat()

        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                opp = self._get_authorized_opp_for_mutation(ctx, client_id, lead_id)
                if clean_idem:
                    existing = self._connection.execute(
                        "SELECT * FROM whatsapp_assistance_requests WHERE client_id=? AND lead_id=? AND idempotency_key=?",
                        (client_id, lead_id, clean_idem),
                    ).fetchone()
                    if existing:
                        self._connection.commit()
                        return dict(existing)

                src_nid = opp.get("source_number_id") or ""
                active_wa = self._connection.execute(
                    """SELECT a.employee_id, s.active
                       FROM whatsapp_number_assignments a
                       JOIN staff_users s ON s.client_id=a.client_id AND s.employee_id=a.employee_id
                       WHERE a.client_id=? AND a.number_id=? AND a.ended_at IS NULL AND s.active=1
                       LIMIT 1""",
                    (client_id, src_nid),
                ).fetchone() if src_nid else None
                mm_emp = active_wa["employee_id"] if active_wa else ""

                aid = f"waa_{new_id()}"
                self._connection.execute(
                    """INSERT INTO whatsapp_assistance_requests (
                        client_id, assistance_id, lead_id, branch_id, source_number_id,
                        requested_by_employee_id, assigned_mm_employee_id, reason,
                        requested_action, status, idempotency_key, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'requested', ?, ?, ?)""",
                    (client_id, aid, lead_id, opp.get("branch_id") or "", src_nid, ctx.employee_id, mm_emp, clean_reason, clean_action, clean_idem, ts, ts),
                )
                if mm_emp:
                    self._connection.execute(
                        """INSERT INTO notifications (
                            client_id, notification_id, recipient_employee_id, recipient_role,
                            branch_id, kind, title, body, entity_type, entity_id, is_read, created_at
                        ) VALUES (?, ?, ?, 'marketing_manager', ?, 'whatsapp_assistance', 'WhatsApp assistance requested', ?, 'sales_opportunity', ?, 0, ?)""",
                        (client_id, f"ntf_{new_id()}", mm_emp, opp.get("branch_id") or "", f"{ctx.username}: {clean_reason[:120]}", lead_id, ts),
                    )
                else:
                    for adm in self._connection.execute(
                        "SELECT employee_id FROM staff_users WHERE client_id=? AND active=1 AND role IN ('admin', 'boss') AND employee_id!=''",
                        (client_id,),
                    ).fetchall():
                        self._connection.execute(
                            """INSERT INTO notifications (
                                client_id, notification_id, recipient_employee_id, recipient_role,
                                branch_id, kind, title, body, entity_type, entity_id, is_read, created_at
                            ) VALUES (?, ?, ?, 'admin', ?, 'whatsapp_assistance', 'WhatsApp assistance (unassigned line)', ?, 'sales_opportunity', ?, 0, ?)""",
                            (client_id, f"ntf_{new_id()}", adm["employee_id"], opp.get("branch_id") or "", f"{ctx.username}: {clean_reason[:120]}", lead_id, ts),
                        )
                self._connection.commit()
                return dict(
                    self._connection.execute(
                        "SELECT * FROM whatsapp_assistance_requests WHERE client_id=? AND assistance_id=?",
                        (client_id, aid),
                    ).fetchone()
                )
            except Exception:
                self._connection.rollback()
                raise

    def list_whatsapp_assistance_scoped(
        self, ctx: AuthContext, client_id: str, *, status: str = ""
    ) -> list[dict[str, Any]]:
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Unauthorized tenant access.")
        self.require_v9_schema()
        with self._lock:
            sql = (
                "SELECT wa.*, so.customer_name, so.vehicle_title, so.branch_id AS opp_branch_id "
                "FROM whatsapp_assistance_requests wa "
                "JOIN sales_opportunities so ON so.client_id=wa.client_id AND so.lead_id=wa.lead_id "
                "WHERE wa.client_id=?"
            )
            params: list[Any] = [client_id]
            if ctx.role == "marketing_manager":
                if not ctx.assigned_number_ids:
                    return []
                placeholders = ",".join("?" for _ in ctx.assigned_number_ids)
                sql += f" AND wa.source_number_id IN ({placeholders})"
                params.extend(sorted(ctx.assigned_number_ids))
            elif ctx.role == "branch_manager":
                b_id, _ = self._resolve_authorized_branch(ctx, client_id, "")
                sql += " AND wa.branch_id=?"
                params.append(b_id)
            elif ctx.role == "sales_executive":
                sql += " AND so.current_exec_employee_id=?"
                params.append(ctx.employee_id)
            if status.strip():
                sql += " AND LOWER(wa.status)=LOWER(?)"
                params.append(status.strip())
            sql += " ORDER BY wa.created_at DESC"
            return [dict(r) for r in self._connection.execute(sql, tuple(params)).fetchall()]

    def update_whatsapp_assistance_status(
        self,
        ctx: AuthContext,
        client_id: str,
        assistance_id: str,
        *,
        status: str,
        resolution_notes: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Unauthorized tenant access.")
        if ctx.role not in ("marketing_manager", "admin"):
            raise PermissionError("Only authorized Marketing Manager or Admin can update WhatsApp assistance.")
        self.require_v9_schema()
        st = (status or "").strip().lower()
        if st not in self._WA_ASSIST_STATUSES:
            raise ValueError(f"Invalid assistance status: {st}")
        ts = _iso(now) or datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                row = self._connection.execute(
                    "SELECT * FROM whatsapp_assistance_requests WHERE client_id=? AND assistance_id=?",
                    (client_id, assistance_id),
                ).fetchone()
                if not row:
                    raise ValueError("Assistance request not found.")
                req = dict(row)
                if ctx.role == "marketing_manager" and not AuthPolicy.can_access_whatsapp_inbox(ctx, client_id, req.get("source_number_id") or ""):
                    raise PermissionError("Not authorized for this WhatsApp account.")
                self._connection.execute(
                    "UPDATE whatsapp_assistance_requests SET status=?, resolution_notes=?, resolved_by_employee_id=?, updated_at=? WHERE client_id=? AND assistance_id=?",
                    (st, resolution_notes.strip()[:500], ctx.employee_id, ts, client_id, assistance_id),
                )
                self._connection.commit()
                return dict(
                    self._connection.execute(
                        "SELECT * FROM whatsapp_assistance_requests WHERE client_id=? AND assistance_id=?",
                        (client_id, assistance_id),
                    ).fetchone()
                )
            except Exception:
                self._connection.rollback()
                raise

    def get_customer_facing_opportunity_facts(
        self, client_id: str, phone: str, *, number_id: str = ""
    ) -> str:
        """Deterministic, safe customer-facing facts for active opportunities only (excludes internal notes/closed opps)."""
        if not self.has_v5_schema():
            return ""
        from app.core.clock import to_ist

        with self._lock:
            has_v10 = self.has_v10_schema()
            claimed = self.list_claimed_sold_vehicle_ids(client_id)
            extra_cols = ", so.sale_verification_status, so.vehicle_unavailable" if has_v10 else ""
            sql = (
                f"SELECT so.lead_id, so.vehicle_id, so.vehicle_title, so.status, b.name AS branch_name{extra_cols} "
                "FROM sales_opportunities so "
                "LEFT JOIN branches b ON b.client_id=so.client_id AND b.branch_id=so.branch_id "
                "WHERE so.client_id=? AND so.phone=? AND so.status NOT IN ('sold','converted_sold','lost','cancelled')"
            )
            params: list[Any] = [client_id, phone]
            if number_id:
                sql += " AND so.source_number_id=?"
                params.append(number_id)
            opps = [dict(r) for r in self._connection.execute(sql, tuple(params)).fetchall()]
            if not opps:
                return ""
            lines: list[str] = []
            has_appts = self._table_exists("opportunity_appointments")
            for o in opps:
                title = o.get("vehicle_title") or o.get("vehicle_id") or "vehicle"
                bname = o.get("branch_name") or "branch"
                svs = (o.get("sale_verification_status") or "").lower()
                st_opp = (o.get("status") or "").lower()
                if svs == "pending_verification" or st_opp == "sale_pending_verification":
                    part = f"Sale pending branch verification for {title} at {bname}"
                elif svs == "rejected" or st_opp == "sale_rejected":
                    part = f"Sale correction in progress for {title} at {bname}"
                elif o.get("vehicle_unavailable"):
                    part = f"Vehicle unavailable (sold) for {title} at {bname}; staff can assist with alternatives"
                else:
                    avail = "check live stock"
                    vid = o.get("vehicle_id") or ""
                    if vid and (vid in claimed or f"yard:{vid}" in claimed):
                        avail = "sold"
                    elif vid:
                        yc = self._connection.execute(
                            "SELECT status FROM yard_cars WHERE client_id=? AND car_id=?",
                            (client_id, vid),
                        ).fetchone()
                        if yc:
                            avail = yc["status"]
                    part = f"Active interest: {title} at {bname} (availability: {avail})"
                if has_appts and svs not in ("pending_verification", "rejected"):
                    ap = self._connection.execute(
                        "SELECT appointment_type, scheduled_at FROM opportunity_appointments WHERE client_id=? AND lead_id=? AND status='scheduled' ORDER BY scheduled_at ASC LIMIT 1",
                        (client_id, o["lead_id"]),
                    ).fetchone()
                    if ap:
                        dt_ist = to_ist(datetime.fromisoformat(ap["scheduled_at"])).strftime("%d %b %I:%M %p")
                        part += f"; internally scheduled {ap['appointment_type'].replace('_', ' ')} on {dt_ist} (not customer-confirmed until customer confirms)"
                lines.append(part)
        return " | ".join(lines)

    # ── Phase 9A: Canonical Sale Submission, Immediate Sold Status & BM Verification ──

    def _canonical_sale_enrich(self, row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        d = dict(row)
        d["amount_known"] = d.get("actual_sale_amount_paise") is not None
        return d

    def list_eligible_replacement_vehicles(
        self,
        ctx: AuthContext,
        client_id: str,
        lead_id: str,
        *,
        runtime_inventory: Any = None,
        q: str = "",
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        """List available vehicles in the opportunity's responsible branch eligible for sale replacement."""
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Unauthorized tenant access.")
        self.require_v10_schema()
        with self._lock:
            opp = self._connection.execute(
                "SELECT * FROM sales_opportunities WHERE client_id=? AND lead_id=?",
                (client_id, lead_id),
            ).fetchone()
            if not opp:
                raise ValueError("Opportunity not found.")
            opp_d = dict(opp)
            if not AuthPolicy.can_view_lead(ctx, opp_d):
                raise PermissionError("Forbidden")
            branch_id = opp_d.get("branch_id") or ""
            if not branch_id:
                raise ValueError("Opportunity has no responsible branch.")
            br = self._connection.execute(
                "SELECT name FROM branches WHERE client_id=? AND branch_id=?",
                (client_id, branch_id),
            ).fetchone()
            b_name = br["name"] if br else ""

        # Use branch_id/name directly on inventory (admin/BM/exec may all query own opp's branch)
        claimed_sold = self.list_claimed_sold_vehicle_ids(client_id)
        items: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        with self._lock:
            for row in self._connection.execute(
                "SELECT * FROM yard_cars WHERE client_id=? AND (branch_id=? OR LOWER(branch)=LOWER(?))",
                (client_id, branch_id, b_name),
            ).fetchall():
                yc = dict(row)
                cid_car = yc["car_id"]
                st = (yc.get("status") or "available").lower()
                if cid_car in claimed_sold or f"yard:{cid_car}" in claimed_sold:
                    st = "sold"
                if st != "available":
                    continue
                seen_ids.add(cid_car)
                items.append({
                    "vehicle_id": cid_car,
                    "source": "yard",
                    "title": f"{yc['year']} {yc['make']} {yc['model']}".strip(),
                    "make": yc["make"],
                    "model": yc["model"],
                    "year": yc["year"],
                    "fuel": yc.get("fuel") or "",
                    "price": yc["price"],
                    "branch_id": branch_id,
                    "branch_name": yc.get("branch") or b_name,
                    "status": "available",
                })
        if runtime_inventory is not None:
            try:
                ext_cars = runtime_inventory.list_all_cars()
            except Exception:
                ext_cars = []
            for c in ext_cars:
                vid = (getattr(c, "source_id", "") or c.id).strip()
                if not vid or vid in seen_ids or vid in claimed_sold or f"yard:{vid}" in claimed_sold:
                    continue
                loc = (getattr(c, "location", "") or getattr(c, "branch", "") or "").strip()
                if b_name and loc.lower() != b_name.strip().lower():
                    continue
                st = (getattr(c, "status", "available") or "available").lower()
                if st != "available":
                    continue
                seen_ids.add(vid)
                items.append({
                    "vehicle_id": vid,
                    "source": "inventory",
                    "title": getattr(c, "title", "") or f"{c.year} {c.make} {c.model}".strip(),
                    "make": c.make,
                    "model": c.model,
                    "year": c.year,
                    "fuel": c.fuel,
                    "price": c.price,
                    "branch_id": branch_id,
                    "branch_name": loc or b_name,
                    "status": "available",
                })
        needle = q.strip().lower()
        if needle:
            items = [
                it for it in items
                if needle in f"{it['vehicle_id']} {it['title']} {it['make']} {it['model']} {it['fuel']}".lower()
            ]
        total = len(items)
        psize = max(1, min(page_size, 50))
        total_pages = max(1, -(-total // psize))
        cur_page = min(max(page, 1), total_pages)
        return {
            "items": items[(cur_page - 1) * psize:cur_page * psize],
            "total": total,
            "page": cur_page,
            "page_size": psize,
            "total_pages": total_pages,
            "branch_id": branch_id,
            "branch_name": b_name,
        }

    def submit_canonical_sale(
        self,
        ctx: AuthContext,
        client_id: str,
        lead_id: str,
        *,
        vehicle_id: str,
        sale_date: str,
        actual_sale_amount_paise: int | None = None,
        external_reference: str = "",
        notes: str = "",
        replacement_reason: str = "",
        idempotency_key: str = "",
        runtime_inventory: Any = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Submit a canonical sale as the assigned Sales Executive, immediately marking inventory sold."""
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Unauthorized tenant access.")
        self.require_v10_schema()
        if ctx.role != "sales_executive" or not ctx.employee_id:
            raise PermissionError("Only the assigned Sales Executive can submit a sale.")
        vid = (vehicle_id or "").strip()
        if not vid:
            raise ValueError("Vehicle ID is required.")
        sdate = (sale_date or "").strip()
        if not sdate:
            raise ValueError("Sale date is required.")
        try:
            datetime.strptime(sdate[:10], "%Y-%m-%d")
            sdate = sdate[:10]
        except ValueError:
            raise ValueError("Sale date must be in YYYY-MM-DD format.")
        amt: int | None = None
        if actual_sale_amount_paise is not None:
            amt = int(actual_sale_amount_paise)
            if amt <= 0:
                raise ValueError("Sale amount must be greater than zero when provided.")
        clean_ref = (external_reference or "").strip()[:120]
        clean_notes = (notes or "").strip()[:1000]
        clean_repl_reason = (replacement_reason or "").strip()[:500]
        idem = (idempotency_key or "").strip()[:120]
        ts = _iso(now) or datetime.now(timezone.utc).isoformat()

        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                if idem:
                    existing_idem = self._connection.execute(
                        "SELECT sale_id FROM sales_conversions WHERE client_id=? AND lead_id=? AND idempotency_key=?",
                        (client_id, lead_id, idem),
                    ).fetchone()
                    if existing_idem:
                        self._connection.commit()
                        return self.get_sale_detail(ctx, client_id, existing_idem["sale_id"])

                opp_row = self._connection.execute(
                    "SELECT * FROM sales_opportunities WHERE client_id=? AND lead_id=?",
                    (client_id, lead_id),
                ).fetchone()
                if not opp_row:
                    raise ValueError("Opportunity not found.")
                opp = dict(opp_row)
                if opp.get("current_exec_employee_id") != ctx.employee_id:
                    raise PermissionError("Only the currently assigned Sales Executive can submit this sale.")
                st_opp = (opp.get("status") or "").lower()
                svs = (opp.get("sale_verification_status") or "").lower()
                if st_opp in ("sold", "converted_sold", "lost", "cancelled", "sale_pending_verification", "sale_rejected") or svs in ("pending_verification", "rejected", "verified"):
                    raise ValueError("Opportunity is not eligible for a new sale submission.")
                existing_sale = self._connection.execute(
                    "SELECT sale_id, status FROM sales_conversions WHERE client_id=? AND lead_id=? AND status IN ('pending_verification','rejected','verified')",
                    (client_id, lead_id),
                ).fetchone()
                if existing_sale:
                    raise ValueError(f"A sale ({existing_sale['sale_id']}) already exists for this opportunity.")

                branch_id = opp.get("branch_id") or ""
                br_row = self._connection.execute(
                    "SELECT name FROM branches WHERE client_id=? AND branch_id=?",
                    (client_id, branch_id),
                ).fetchone()
                b_name = br_row["name"] if br_row else ""

                cur_vid = (opp.get("vehicle_id") or "").strip()
                orig_vid = (opp.get("original_vehicle_id") or cur_vid).strip()
                new_title = opp.get("vehicle_title") or vid

                # Resolve vehicle & check availability + branch constraint
                yard_id = vid[5:] if vid.startswith("yard:") else vid
                yc_row = self._connection.execute(
                    "SELECT * FROM yard_cars WHERE client_id=? AND car_id=?",
                    (client_id, yard_id),
                ).fetchone()
                source_type = "yard" if yc_row else "external"
                external_sync_status = "local_only" if yc_row else "pending_external_sync"

                if yc_row:
                    yc = dict(yc_row)
                    yc_bid = yc.get("branch_id") or ""
                    yc_bname = yc.get("branch") or ""
                    same_branch = (yc_bid and yc_bid == branch_id) or (yc_bname and b_name and yc_bname.lower() == b_name.lower())
                    if branch_id and not same_branch:
                        raise PermissionError("Cannot claim a vehicle belonging to another branch.")
                    if (yc.get("status") or "available").lower() != "available":
                        raise ValueError(f"Vehicle {vid} is no longer available (status: {yc.get('status')}).")
                    new_title = f"{yc['year']} {yc['make']} {yc['model']}".strip()
                elif runtime_inventory is not None:
                    ext_car = runtime_inventory.get_car(vid)
                    if ext_car is None:
                        raise ValueError(f"Vehicle {vid} is unavailable or does not exist.")
                    loc = (getattr(ext_car, "location", "") or getattr(ext_car, "branch", "") or "").strip()
                    if b_name and loc.lower() != b_name.lower():
                        raise PermissionError("Cannot claim an external vehicle belonging to another branch.")
                    if (getattr(ext_car, "status", "available") or "available").lower() != "available":
                        raise ValueError(f"Vehicle {vid} is not available.")
                    new_title = getattr(ext_car, "title", "") or f"{ext_car.year} {ext_car.make} {ext_car.model}".strip()
                elif vid != cur_vid:
                    raise ValueError(f"Replacement vehicle {vid} not found in branch inventory.")

                # Enforce active physical vehicle claim uniqueness
                active_claim = self._connection.execute(
                    "SELECT sale_id, lead_id FROM inventory_sale_claims WHERE client_id=? AND vehicle_id=? AND claim_status='active'",
                    (client_id, vid),
                ).fetchone()
                if active_claim:
                    raise ValueError(f"Vehicle {vid} has already been claimed by sale {active_claim['sale_id']}.")

                # If vehicle was replaced, check duplicate active customer+vehicle opportunity and record history
                sale_id = f"sale_{new_id()}"
                if vid != cur_vid:
                    dup_opp = self._connection.execute(
                        "SELECT lead_id FROM sales_opportunities WHERE client_id=? AND phone=? AND vehicle_id=? AND lead_id!=? AND status NOT IN ('sold','converted_sold','lost','cancelled')",
                        (client_id, opp["phone"], vid, lead_id),
                    ).fetchone()
                    if dup_opp:
                        raise ValueError(f"Customer already has an active opportunity ({dup_opp['lead_id']}) for vehicle {vid}.")
                    self._connection.execute(
                        """INSERT INTO opportunity_vehicle_changes (
                            client_id, change_id, lead_id, sale_id, previous_vehicle_id, new_vehicle_id,
                            changed_by_employee_id, reason, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (client_id, f"vchg_{new_id()}", lead_id, sale_id, cur_vid, vid, ctx.employee_id, clean_repl_reason or "Customer purchased replacement vehicle", ts),
                    )

                # Snapshot original MM & initial exec attribution
                orig_mm_emp = opp.get("original_mm_employee_id") or opp.get("forwarding_mm_employee_id") or ""
                orig_mm_name = opp.get("forwarding_mm_name") or ""
                orig_mm_phone = opp.get("forwarding_mm_phone") or ""
                init_exec_emp = opp.get("initial_exec_employee_id") or ctx.employee_id

                # Insert canonical sales_conversions record
                self._connection.execute(
                    """INSERT INTO sales_conversions (
                        client_id, sale_id, lead_id, branch_id, vehicle_id, inventory_sale_ref,
                        final_sale_value_paise, discount_paise, converting_exec_employee_id,
                        submitted_by_employee_id, status,
                        created_at, original_vehicle_id, sale_date, actual_sale_amount_paise,
                        external_reference, notes, original_mm_employee_id, original_mm_name,
                        original_mm_phone, initial_exec_employee_id, current_version,
                        external_sync_status, idempotency_key, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, 'pending_verification', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)""",
                    (
                        client_id, sale_id, lead_id, branch_id, vid, clean_ref or vid,
                        amt if amt is not None else 0, ctx.employee_id,
                        ctx.employee_id,
                        ts, orig_vid, sdate, amt,
                        clean_ref, clean_notes, orig_mm_emp, orig_mm_name,
                        orig_mm_phone, init_exec_emp,
                        external_sync_status, idem, ts,
                    ),
                )

                # Insert version 1 snapshot
                self._connection.execute(
                    """INSERT INTO sale_submission_versions (
                        client_id, version_id, sale_id, lead_id, version_number, vehicle_id,
                        sale_date, actual_sale_amount_paise, external_reference, notes,
                        submitted_by_employee_id, status, idempotency_key, created_at
                    ) VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, 'pending_verification', ?, ?)""",
                    (client_id, f"sver_{new_id()}", sale_id, lead_id, vid, sdate, amt, clean_ref, clean_notes, ctx.employee_id, idem, ts),
                )

                # Claim inventory immediately (local claim + yard_cars sold)
                self._connection.execute(
                    """INSERT INTO inventory_sale_claims (
                        client_id, claim_id, vehicle_id, source_type, sale_id, lead_id,
                        branch_id, claim_status, claimed_by_employee_id, claimed_at, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?)""",
                    (client_id, f"clm_{new_id()}", vid, source_type, sale_id, lead_id, branch_id, ctx.employee_id, ts, ts),
                )
                if yc_row:
                    cur = self._connection.execute(
                        "UPDATE yard_cars SET status='sold', sold_to_lead_key=?, sold_price=?, sold_at=?, sold_by=? WHERE client_id=? AND car_id=? AND LOWER(status)='available'",
                        (lead_id, amt, ts, ctx.username, client_id, yard_id),
                    )
                    if cur.rowcount == 0:
                        raise ValueError(f"Vehicle {vid} could not be marked sold (concurrent modification).")

                # Update opportunity status (preserving original_vehicle_id)
                self._connection.execute(
                    """UPDATE sales_opportunities
                       SET vehicle_id=?, vehicle_title=?, original_vehicle_id=?, status='sale_pending_verification',
                           sale_verification_status='pending_verification', vehicle_unavailable=0, updated_at=?
                       WHERE client_id=? AND lead_id=?""",
                    (vid, new_title, orig_vid, ts, client_id, lead_id),
                )

                # Flag OTHER active opportunities for the same vehicle (do NOT auto-close them)
                other_opps = self._connection.execute(
                    """SELECT * FROM sales_opportunities
                       WHERE client_id=? AND vehicle_id=? AND lead_id!=?
                         AND status NOT IN ('sold','converted_sold','lost','cancelled','sale_pending_verification','sale_rejected')""",
                    (client_id, vid, lead_id),
                ).fetchall()
                for o_row in other_opps:
                    od = dict(o_row)
                    self._connection.execute(
                        "UPDATE sales_opportunities SET vehicle_unavailable=1, vehicle_unavailable_at=?, updated_at=? WHERE client_id=? AND lead_id=?",
                        (ts, ts, client_id, od["lead_id"]),
                    )
                    notified_emps: set[str] = set()
                    if od.get("current_exec_employee_id"):
                        notified_emps.add(od["current_exec_employee_id"])
                        self._connection.execute(
                            """INSERT INTO notifications (
                                client_id, notification_id, recipient_employee_id, recipient_role,
                                branch_id, kind, title, body, entity_type, entity_id, is_read, created_at
                            ) VALUES (?, ?, ?, 'sales_executive', ?, 'vehicle_sold_unavailable', 'Vehicle sold — review opportunity', ?, 'sales_opportunity', ?, 0, ?)""",
                            (client_id, f"ntf_{new_id()}", od["current_exec_employee_id"], od.get("branch_id") or "", f"{new_title} ({vid}) was sold on another opportunity; please review or suggest an alternative.", od["lead_id"], ts),
                        )
                    bm_other = self.get_branch_manager_for_branch(client_id, branch_id=od.get("branch_id") or "")
                    if bm_other and bm_other.get("employee_id") and bm_other["employee_id"] not in notified_emps:
                        notified_emps.add(bm_other["employee_id"])
                        self._connection.execute(
                            """INSERT INTO notifications (
                                client_id, notification_id, recipient_employee_id, recipient_role,
                                branch_id, kind, title, body, entity_type, entity_id, is_read, created_at
                            ) VALUES (?, ?, ?, 'branch_manager', ?, 'vehicle_sold_unavailable', 'Vehicle unavailable on active lead', ?, 'sales_opportunity', ?, 0, ?)""",
                            (client_id, f"ntf_{new_id()}", bm_other["employee_id"], od.get("branch_id") or "", f"{new_title} ({vid}) is now sold; opportunity {od['lead_id']} needs review.", od["lead_id"], ts),
                        )
                    if od.get("original_mm_employee_id") and od["original_mm_employee_id"] not in notified_emps:
                        self._connection.execute(
                            """INSERT INTO notifications (
                                client_id, notification_id, recipient_employee_id, recipient_role,
                                branch_id, kind, title, body, entity_type, entity_id, is_read, created_at
                            ) VALUES (?, ?, ?, 'marketing_manager', ?, 'vehicle_sold_unavailable', 'Forwarded lead vehicle sold', ?, 'sales_opportunity', ?, 0, ?)""",
                            (client_id, f"ntf_{new_id()}", od["original_mm_employee_id"], od.get("branch_id") or "", f"{new_title} ({vid}) was sold; forwarded opportunity {od['lead_id']} remains open for review.", od["lead_id"], ts),
                        )

                # Notify responsible Branch Manager
                bm = self.get_branch_manager_for_branch(client_id, branch_id=branch_id)
                if bm and bm.get("employee_id"):
                    self._connection.execute(
                        """INSERT INTO notifications (
                            client_id, notification_id, recipient_employee_id, recipient_role,
                            branch_id, kind, title, body, entity_type, entity_id, is_read, created_at
                        ) VALUES (?, ?, ?, 'branch_manager', ?, 'sale_submitted', 'Sale verification needed', ?, 'sales_conversion', ?, 0, ?)""",
                        (client_id, f"ntf_{new_id()}", bm["employee_id"], branch_id, f"{ctx.username} submitted a sale for {new_title} ({vid}).", sale_id, ts),
                    )

                self._connection.execute(
                    """INSERT INTO opportunity_activities (
                        client_id, activity_id, lead_id, branch_id, actor_employee_id, actor_username,
                        actor_name, actor_role, actor_source, activity_type, summary, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'human', 'sale_submitted', ?, ?)""",
                    (client_id, f"act_{new_id()}", lead_id, branch_id, ctx.employee_id, ctx.username, ctx.username, ctx.role, f"Submitted sale {sale_id} for {vid} (date {sdate})", ts),
                )
                self._connection.execute(
                    """INSERT INTO audit_logs (
                        client_id, audit_id, actor_employee_id, actor_name, actor_role,
                        action, lead_id, vehicle_id, branch_id, previous_value, updated_value, remarks, created_at
                    ) VALUES (?, ?, ?, ?, ?, 'sale.submit', ?, ?, ?, ?, ?, ?, ?)""",
                    (client_id, f"aud_{new_id()}", ctx.employee_id, ctx.username, ctx.role, lead_id, vid, branch_id, cur_vid, vid, sale_id, ts),
                )
                self._connection.commit()
            except Exception:
                self._connection.rollback()
                raise
        return self.get_sale_detail(ctx, client_id, sale_id)

    def verify_canonical_sale(
        self,
        ctx: AuthContext,
        client_id: str,
        sale_id: str,
        *,
        note: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Verify a submitted sale. Exclusively restricted to the responsible Branch Manager (Decision #16)."""
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Unauthorized tenant access.")
        self.require_v10_schema()
        ts = _iso(now) or datetime.now(timezone.utc).isoformat()
        clean_note = (note or "").strip()[:500]
        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                sale_row = self._connection.execute(
                    "SELECT * FROM sales_conversions WHERE client_id=? AND sale_id=?",
                    (client_id, sale_id),
                ).fetchone()
                if not sale_row:
                    raise ValueError("Sale submission not found.")
                sale = dict(sale_row)
                if not AuthPolicy.can_verify_sale(ctx, sale):
                    raise PermissionError("Only the responsible Branch Manager may verify this sale.")
                if sale["status"] == "verified":
                    raise ValueError("Verified sale is immutable and cannot be modified.")
                if sale["status"] != "pending_verification":
                    raise ValueError(f"Sale cannot be verified from status '{sale['status']}'. Executive must resubmit first.")

                cur_ver = int(sale.get("current_version") or 1)
                self._connection.execute(
                    """UPDATE sales_conversions
                       SET status='verified', verified_by_employee_id=?, verified_by_name=?,
                           verified_at=?, verified_version=?, updated_at=?
                       WHERE client_id=? AND sale_id=?""",
                    (ctx.employee_id, ctx.username, ts, cur_ver, ts, client_id, sale_id),
                )
                self._connection.execute(
                    "UPDATE sale_submission_versions SET status='verified' WHERE client_id=? AND sale_id=? AND version_number=?",
                    (client_id, sale_id, cur_ver),
                )
                self._connection.execute(
                    """UPDATE sales_opportunities
                       SET status='converted_sold', sale_id=?, sale_verified_by_employee_id=?,
                           sale_verified_at=?, sale_verification_status='verified', updated_at=?
                       WHERE client_id=? AND lead_id=?""",
                    (sale_id, ctx.employee_id, ts, ts, client_id, sale["lead_id"]),
                )

                # Notify selling exec & original MM
                exec_emp_id = sale.get("converting_exec_employee_id") or sale.get("submitted_by_employee_id") or ""
                if exec_emp_id:
                    self._connection.execute(
                        """INSERT INTO notifications (
                            client_id, notification_id, recipient_employee_id, recipient_role,
                            branch_id, kind, title, body, entity_type, entity_id, is_read, created_at
                        ) VALUES (?, ?, ?, 'sales_executive', ?, 'sale_verified', 'Sale verified', ?, 'sales_conversion', ?, 0, ?)""",
                        (client_id, f"ntf_{new_id()}", exec_emp_id, sale.get("branch_id") or "", f"Sale {sale_id} verified by {ctx.username}.", sale_id, ts),
                    )
                if sale.get("original_mm_employee_id"):
                    self._connection.execute(
                        """INSERT INTO notifications (
                            client_id, notification_id, recipient_employee_id, recipient_role,
                            branch_id, kind, title, body, entity_type, entity_id, is_read, created_at
                        ) VALUES (?, ?, ?, 'marketing_manager', ?, 'sale_verified', 'Forwarded lead converted', ?, 'sales_conversion', ?, 0, ?)""",
                        (client_id, f"ntf_{new_id()}", sale["original_mm_employee_id"], sale.get("branch_id") or "", f"Forwarded opportunity {sale['lead_id']} verified as sold ({sale_id}).", sale_id, ts),
                    )

                self._connection.execute(
                    """INSERT INTO opportunity_activities (
                        client_id, activity_id, lead_id, branch_id, actor_employee_id, actor_username,
                        actor_name, actor_role, actor_source, activity_type, summary, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'human', 'sale_verified', ?, ?)""",
                    (client_id, f"act_{new_id()}", sale["lead_id"], sale.get("branch_id") or "", ctx.employee_id, ctx.username, ctx.username, ctx.role, f"Verified sale {sale_id} (v{cur_ver})" + (f": {clean_note}" if clean_note else ""), ts),
                )
                self._connection.execute(
                    """INSERT INTO audit_logs (
                        client_id, audit_id, actor_employee_id, actor_name, actor_role,
                        action, lead_id, vehicle_id, branch_id, previous_value, updated_value, remarks, created_at
                    ) VALUES (?, ?, ?, ?, ?, 'sale.verify', ?, ?, ?, 'pending_verification', 'verified', ?, ?)""",
                    (client_id, f"aud_{new_id()}", ctx.employee_id, ctx.username, ctx.role, sale["lead_id"], sale["vehicle_id"], sale.get("branch_id") or "", sale_id, ts),
                )
                self._connection.commit()
            except Exception:
                self._connection.rollback()
                raise
        return self.get_sale_detail(ctx, client_id, sale_id)

    def reject_canonical_sale(
        self,
        ctx: AuthContext,
        client_id: str,
        sale_id: str,
        *,
        reason: str,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Reject a submitted sale with mandatory reason. Exclusively responsible BM. Keeps inventory claim active."""
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Unauthorized tenant access.")
        self.require_v10_schema()
        clean_reason = (reason or "").strip()[:500]
        if not clean_reason:
            raise ValueError("Rejection reason is required.")
        ts = _iso(now) or datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                sale_row = self._connection.execute(
                    "SELECT * FROM sales_conversions WHERE client_id=? AND sale_id=?",
                    (client_id, sale_id),
                ).fetchone()
                if not sale_row:
                    raise ValueError("Sale submission not found.")
                sale = dict(sale_row)
                if not AuthPolicy.can_verify_sale(ctx, sale):
                    raise PermissionError("Only the responsible Branch Manager may reject this sale.")
                if sale["status"] == "verified":
                    raise ValueError("Verified sale is immutable and cannot be rejected.")
                if sale["status"] != "pending_verification":
                    raise ValueError(f"Only pending_verification sales can be rejected (current: {sale['status']}).")

                cur_ver = int(sale.get("current_version") or 1)
                self._connection.execute(
                    """UPDATE sales_conversions
                       SET status='rejected', rejected_by_employee_id=?, rejection_reason=?,
                           rejected_at=?, updated_at=?
                       WHERE client_id=? AND sale_id=?""",
                    (ctx.employee_id, clean_reason, ts, ts, client_id, sale_id),
                )
                self._connection.execute(
                    """UPDATE sale_submission_versions
                       SET status='rejected', rejection_reason=?, rejected_by_employee_id=?, rejected_at=?
                       WHERE client_id=? AND sale_id=? AND version_number=?""",
                    (clean_reason, ctx.employee_id, ts, client_id, sale_id, cur_ver),
                )
                self._connection.execute(
                    """UPDATE sales_opportunities
                       SET status='sale_rejected', sale_verification_status='rejected', updated_at=?
                       WHERE client_id=? AND lead_id=?""",
                    (ts, client_id, sale["lead_id"]),
                )
                exec_emp_id = sale.get("converting_exec_employee_id") or sale.get("submitted_by_employee_id") or ""
                if exec_emp_id:
                    self._connection.execute(
                        """INSERT INTO notifications (
                            client_id, notification_id, recipient_employee_id, recipient_role,
                            branch_id, kind, title, body, entity_type, entity_id, is_read, created_at
                        ) VALUES (?, ?, ?, 'sales_executive', ?, 'sale_rejected', 'Sale submission rejected', ?, 'sales_conversion', ?, 0, ?)""",
                        (client_id, f"ntf_{new_id()}", exec_emp_id, sale.get("branch_id") or "", f"Sale {sale_id} rejected by {ctx.username}: {clean_reason}", sale_id, ts),
                    )
                self._connection.execute(
                    """INSERT INTO opportunity_activities (
                        client_id, activity_id, lead_id, branch_id, actor_employee_id, actor_username,
                        actor_name, actor_role, actor_source, activity_type, summary, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'human', 'sale_rejected', ?, ?)""",
                    (client_id, f"act_{new_id()}", sale["lead_id"], sale.get("branch_id") or "", ctx.employee_id, ctx.username, ctx.username, ctx.role, f"Rejected sale {sale_id} (v{cur_ver}): {clean_reason}", ts),
                )
                self._connection.execute(
                    """INSERT INTO audit_logs (
                        client_id, audit_id, actor_employee_id, actor_name, actor_role,
                        action, lead_id, vehicle_id, branch_id, previous_value, updated_value, remarks, created_at
                    ) VALUES (?, ?, ?, ?, ?, 'sale.reject', ?, ?, ?, 'pending_verification', ?, ?, ?)""",
                    (client_id, f"aud_{new_id()}", ctx.employee_id, ctx.username, ctx.role, sale["lead_id"], sale["vehicle_id"], sale.get("branch_id") or "", clean_reason, sale_id, ts),
                )
                self._connection.commit()
            except Exception:
                self._connection.rollback()
                raise
        return self.get_sale_detail(ctx, client_id, sale_id)

    def resubmit_canonical_sale(
        self,
        ctx: AuthContext,
        client_id: str,
        sale_id: str,
        *,
        sale_date: str = "",
        actual_sale_amount_paise: int | None = None,
        external_reference: str = "",
        notes: str = "",
        vehicle_id: str = "",
        idempotency_key: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Correct and resubmit a rejected sale using the same sale_id and incrementing current_version."""
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Unauthorized tenant access.")
        self.require_v10_schema()
        if ctx.role != "sales_executive" or not ctx.employee_id:
            raise PermissionError("Only the assigned Sales Executive can resubmit a rejected sale.")
        ts = _iso(now) or datetime.now(timezone.utc).isoformat()
        idem = (idempotency_key or "").strip()[:120]
        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                sale_row = self._connection.execute(
                    "SELECT * FROM sales_conversions WHERE client_id=? AND sale_id=?",
                    (client_id, sale_id),
                ).fetchone()
                if not sale_row:
                    raise ValueError("Sale submission not found.")
                sale = dict(sale_row)
                opp_row = self._connection.execute(
                    "SELECT * FROM sales_opportunities WHERE client_id=? AND lead_id=?",
                    (client_id, sale["lead_id"]),
                ).fetchone()
                if not opp_row:
                    raise ValueError("Opportunity not found.")
                opp = dict(opp_row)
                if opp.get("current_exec_employee_id") != ctx.employee_id:
                    raise PermissionError("Only the currently assigned Sales Executive can resubmit this sale.")
                if sale["status"] != "rejected":
                    raise ValueError("Only rejected sales can be resubmitted.")
                if vehicle_id and vehicle_id.strip() != sale["vehicle_id"]:
                    raise ValueError("Cannot change vehicle on a rejected sale submission.")

                sdate = (sale_date or sale.get("sale_date") or "").strip()
                try:
                    datetime.strptime(sdate[:10], "%Y-%m-%d")
                    sdate = sdate[:10]
                except ValueError:
                    raise ValueError("Sale date must be in YYYY-MM-DD format.")

                amt: int | None = None
                if actual_sale_amount_paise is not None:
                    amt = int(actual_sale_amount_paise)
                    if amt <= 0:
                        raise ValueError("Sale amount must be greater than zero when provided.")
                clean_ref = (external_reference or "").strip()[:120]
                clean_notes = (notes or "").strip()[:1000]
                new_ver = int(sale.get("current_version") or 1) + 1

                self._connection.execute(
                    """UPDATE sales_conversions
                       SET status='pending_verification', current_version=?, sale_date=?,
                           actual_sale_amount_paise=?, final_sale_value_paise=?,
                           external_reference=?, notes=?, updated_at=?
                       WHERE client_id=? AND sale_id=?""",
                    (new_ver, sdate, amt, amt if amt is not None else 0, clean_ref, clean_notes, ts, client_id, sale_id),
                )
                self._connection.execute(
                    """INSERT INTO sale_submission_versions (
                        client_id, version_id, sale_id, lead_id, version_number, vehicle_id,
                        sale_date, actual_sale_amount_paise, external_reference, notes,
                        submitted_by_employee_id, status, idempotency_key, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending_verification', ?, ?)""",
                    (client_id, f"sver_{new_id()}", sale_id, sale["lead_id"], new_ver, sale["vehicle_id"], sdate, amt, clean_ref, clean_notes, ctx.employee_id, idem, ts),
                )
                self._connection.execute(
                    """UPDATE sales_opportunities
                       SET status='sale_pending_verification', sale_verification_status='pending_verification', updated_at=?
                       WHERE client_id=? AND lead_id=?""",
                    (ts, client_id, sale["lead_id"]),
                )
                bm = self.get_branch_manager_for_branch(client_id, branch_id=sale.get("branch_id") or "")
                if bm and bm.get("employee_id"):
                    self._connection.execute(
                        """INSERT INTO notifications (
                            client_id, notification_id, recipient_employee_id, recipient_role,
                            branch_id, kind, title, body, entity_type, entity_id, is_read, created_at
                        ) VALUES (?, ?, ?, 'branch_manager', ?, 'sale_resubmitted', 'Sale resubmitted for verification', ?, 'sales_conversion', ?, 0, ?)""",
                        (client_id, f"ntf_{new_id()}", bm["employee_id"], sale.get("branch_id") or "", f"{ctx.username} resubmitted sale {sale_id} (v{new_ver}).", sale_id, ts),
                    )
                self._connection.execute(
                    """INSERT INTO opportunity_activities (
                        client_id, activity_id, lead_id, branch_id, actor_employee_id, actor_username,
                        actor_name, actor_role, actor_source, activity_type, summary, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'human', 'sale_resubmitted', ?, ?)""",
                    (client_id, f"act_{new_id()}", sale["lead_id"], sale.get("branch_id") or "", ctx.employee_id, ctx.username, ctx.username, ctx.role, f"Resubmitted sale {sale_id} (v{new_ver})", ts),
                )
                self._connection.execute(
                    """INSERT INTO audit_logs (
                        client_id, audit_id, actor_employee_id, actor_name, actor_role,
                        action, lead_id, vehicle_id, branch_id, previous_value, updated_value, remarks, created_at
                    ) VALUES (?, ?, ?, ?, ?, 'sale.resubmit', ?, ?, ?, 'rejected', ?, ?, ?)""",
                    (client_id, f"aud_{new_id()}", ctx.employee_id, ctx.username, ctx.role, sale["lead_id"], sale["vehicle_id"], sale.get("branch_id") or "", f"v{new_ver}", sale_id, ts),
                )
                self._connection.commit()
            except Exception:
                self._connection.rollback()
                raise
        return self.get_sale_detail(ctx, client_id, sale_id)

    def list_sales_scoped(
        self,
        ctx: AuthContext,
        client_id: str,
        *,
        status: str = "",
        branch_id: str = "",
        exec_id: str = "",
        q: str = "",
        page: int = 1,
        page_size: int = 25,
    ) -> dict[str, Any]:
        """List sales scoped strictly by role (Admin: all; BM: own branch; MM: own forwarded; Exec: own)."""
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Unauthorized tenant access.")
        self.require_v10_schema()
        with self._lock:
            staff_by_emp = {
                r["employee_id"]: dict(r)
                for r in self._connection.execute(
                    "SELECT employee_id, username, name FROM staff_users WHERE client_id=?",
                    (client_id,),
                ).fetchall()
                if r["employee_id"]
            }
            branches_by_id = {
                r["branch_id"]: r["name"]
                for r in self._connection.execute(
                    "SELECT branch_id, name FROM branches WHERE client_id=?",
                    (client_id,),
                ).fetchall()
            }
            sql = (
                "SELECT sc.*, so.customer_name, so.phone AS customer_phone, so.vehicle_title "
                "FROM sales_conversions sc "
                "JOIN sales_opportunities so ON so.client_id=sc.client_id AND so.lead_id=sc.lead_id "
                "WHERE sc.client_id=?"
            )
            params: list[Any] = [client_id]
            if ctx.role == "admin":
                if branch_id:
                    sql += " AND sc.branch_id=?"
                    params.append(branch_id)
                if exec_id:
                    sql += " AND sc.converting_exec_employee_id=?"
                    params.append(exec_id)
            elif ctx.role == "branch_manager":
                if not ctx.branch_id:
                    return {"items": [], "total": 0, "page": 1, "page_size": page_size, "total_pages": 1, "counts": {}}
                sql += " AND sc.branch_id=?"
                params.append(ctx.branch_id)
                if exec_id:
                    sql += " AND sc.converting_exec_employee_id=?"
                    params.append(exec_id)
            elif ctx.role == "marketing_manager":
                sql += " AND sc.original_mm_employee_id=?"
                params.append(ctx.employee_id)
            elif ctx.role == "sales_executive":
                sql += " AND sc.converting_exec_employee_id=?"
                params.append(ctx.employee_id)
            else:
                raise PermissionError("Forbidden")
            sql += " ORDER BY sc.updated_at DESC, sc.created_at DESC"
            all_rows = [self._canonical_sale_enrich(r) for r in self._connection.execute(sql, tuple(params)).fetchall()]

        counts = {
            "total": len(all_rows),
            "pending_verification": sum(1 for r in all_rows if r["status"] == "pending_verification"),
            "rejected": sum(1 for r in all_rows if r["status"] == "rejected"),
            "verified": sum(1 for r in all_rows if r["status"] == "verified"),
            "verified_amount_known": sum(1 for r in all_rows if r["status"] == "verified" and r["amount_known"]),
            "verified_amount_missing": sum(1 for r in all_rows if r["status"] == "verified" and not r["amount_known"]),
            "verified_total_amount_paise": sum(int(r.get("actual_sale_amount_paise") or 0) for r in all_rows if r["status"] == "verified" and r["amount_known"]),
        }

        st_f = (status or "").strip().lower()
        needle = (q or "").strip().lower()
        filtered: list[dict[str, Any]] = []
        for r in all_rows:
            if st_f and (r.get("status") or "").lower() != st_f:
                continue
            r["branch_name"] = branches_by_id.get(r.get("branch_id") or "", "")
            ex_info = staff_by_emp.get(r.get("converting_exec_employee_id") or "", {})
            r["selling_exec_name"] = ex_info.get("name") or ex_info.get("username") or ""
            r["can_verify"] = AuthPolicy.can_verify_sale(ctx, r) and r["status"] == "pending_verification"
            if needle:
                hay = f"{r['sale_id']} {r['lead_id']} {r.get('customer_name','')} {r.get('customer_phone','')} {r.get('vehicle_id','')} {r.get('vehicle_title','')} {r.get('selling_exec_name','')} {r.get('original_mm_name','')}".lower()
                if needle not in hay:
                    continue
            filtered.append(r)

        total = len(filtered)
        psize = max(1, min(page_size, 100))
        total_pages = max(1, -(-total // psize))
        cur_page = min(max(page, 1), total_pages)
        return {
            "items": filtered[(cur_page - 1) * psize:cur_page * psize],
            "total": total,
            "page": cur_page,
            "page_size": psize,
            "total_pages": total_pages,
            "counts": counts,
        }

    def get_sale_detail(self, ctx: AuthContext, client_id: str, sale_id: str) -> dict[str, Any]:
        """Get scoped sale detail with submission versions, vehicle changes, and active inventory claim."""
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Unauthorized tenant access.")
        self.require_v10_schema()
        with self._lock:
            row = self._connection.execute(
                """SELECT sc.*, so.customer_name, so.phone AS customer_phone, so.vehicle_title,
                          so.current_exec_employee_id, so.status AS opp_status, b.name AS branch_name
                   FROM sales_conversions sc
                   JOIN sales_opportunities so ON so.client_id=sc.client_id AND so.lead_id=sc.lead_id
                   LEFT JOIN branches b ON b.client_id=sc.client_id AND b.branch_id=sc.branch_id
                   WHERE sc.client_id=? AND sc.sale_id=?""",
                (client_id, sale_id),
            ).fetchone()
            if not row:
                raise ValueError("Sale submission not found.")
            d = self._canonical_sale_enrich(row)
            if ctx.role == "admin":
                pass
            elif ctx.role == "branch_manager":
                if not AuthPolicy._matches_branch(ctx, branch_id=d.get("branch_id") or "", branch_name=d.get("branch_name") or ""):
                    raise PermissionError("Forbidden")
            elif ctx.role == "marketing_manager":
                if d.get("original_mm_employee_id") != ctx.employee_id:
                    raise PermissionError("Forbidden")
            elif ctx.role == "sales_executive":
                if ctx.employee_id not in (d.get("converting_exec_employee_id"), d.get("submitted_by_employee_id"), d.get("current_exec_employee_id")):
                    raise PermissionError("Forbidden")
            else:
                raise PermissionError("Forbidden")

            versions = [
                dict(v) for v in self._connection.execute(
                    "SELECT * FROM sale_submission_versions WHERE client_id=? AND sale_id=? ORDER BY version_number DESC",
                    (client_id, sale_id),
                ).fetchall()
            ]
            v_changes = [
                dict(vc) for vc in self._connection.execute(
                    "SELECT * FROM opportunity_vehicle_changes WHERE client_id=? AND lead_id=? ORDER BY created_at DESC",
                    (client_id, d["lead_id"]),
                ).fetchall()
            ]
            claim_row = self._connection.execute(
                "SELECT * FROM inventory_sale_claims WHERE client_id=? AND sale_id=? LIMIT 1",
                (client_id, sale_id),
            ).fetchone()
            d["versions"] = versions
            d["vehicle_changes"] = v_changes
            d["claim"] = dict(claim_row) if claim_row else None
            d["can_verify"] = AuthPolicy.can_verify_sale(ctx, d) and d["status"] == "pending_verification"
            d["can_resubmit"] = (ctx.role == "sales_executive" and ctx.employee_id == d.get("current_exec_employee_id") and d["status"] == "rejected")
            return d

    # ── Phase 10: Admin BI, Employee Performance, AI Analytics & Operational Alerts ──

    def _parse_analytics_range(
        self,
        *,
        preset: str = "last_30_days",
        date_from: str = "",
        date_to: str = "",
        now: datetime | None = None,
    ) -> dict[str, str]:
        from datetime import timedelta
        from app.core.clock import IST, to_ist

        cur_now = now or datetime.now(timezone.utc)
        today_ist = to_ist(cur_now).date()
        p = (preset or "last_30_days").strip().lower()

        if date_from.strip() or date_to.strip():
            try:
                d_from = datetime.strptime(date_from.strip(), "%Y-%m-%d").date() if date_from.strip() else today_ist - timedelta(days=29)
                d_to = datetime.strptime(date_to.strip(), "%Y-%m-%d").date() if date_to.strip() else today_ist
            except ValueError as exc:
                raise ValueError("Invalid date format (expected YYYY-MM-DD).") from exc
            p = "custom"
        elif p == "today":
            d_from = d_to = today_ist
        elif p == "yesterday":
            d_from = d_to = today_ist - timedelta(days=1)
        elif p == "last_7_days":
            d_to = today_ist
            d_from = today_ist - timedelta(days=6)
        elif p == "this_month":
            d_to = today_ist
            d_from = today_ist.replace(day=1)
        elif p == "previous_month":
            first_this = today_ist.replace(day=1)
            d_to = first_this - timedelta(days=1)
            d_from = d_to.replace(day=1)
        elif p == "last_30_days":
            d_to = today_ist
            d_from = today_ist - timedelta(days=29)
        else:
            raise ValueError(f"Unsupported date preset '{preset}'.")

        if d_from > d_to:
            raise ValueError("date_from must be on or before date_to.")
        if (d_to - d_from).days > 366:
            raise ValueError("Date range cannot exceed 366 days.")

        start_utc = datetime(d_from.year, d_from.month, d_from.day, 0, 0, 0, tzinfo=IST).astimezone(timezone.utc)
        end_utc = datetime(d_to.year, d_to.month, d_to.day, 23, 59, 59, 999999, tzinfo=IST).astimezone(timezone.utc)
        return {
            "preset": p,
            "date_from": d_from.isoformat(),
            "date_to": d_to.isoformat(),
            "start_utc": start_utc.isoformat(),
            "end_utc": end_utc.isoformat(),
            "timezone": "Asia/Kolkata",
        }

    def record_ai_usage_event(
        self,
        *,
        client_id: str,
        provider: str,
        model: str = "",
        request_type: str = "llm",
        number_id: str = "",
        conversation_id: str = "",
        request_id: str = "",
        attempt_number: int = 1,
        is_fallback: bool = False,
        recovered_by_fallback: bool = False,
        status: str = "success",
        error: str = "",
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        cached_input_tokens: int | None = None,
        cache_write_tokens: int | None = None,
        reasoning_tokens: int | None = None,
        billable_units: int | None = None,
        billable_unit_type: str = "tokens",
        latency_ms: int | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Record minimal sanitized AI usage event & compute deterministic estimated cost if pricing is known."""
        self.require_v11_schema()
        from app.agent.pricing import (
            classify_error_category,
            estimate_usage_cost_micros,
            sanitize_error_summary,
        )

        ts = _iso(now) or datetime.now(timezone.utc).isoformat()
        ev_id = f"aiu_{new_id()}"
        if request_type in ("stt", "tts"):
            usage_status = "recorded" if billable_units is not None else "unknown"
        else:
            usage_status = "unknown" if (input_tokens is None or output_tokens is None) else "recorded"
        err_cat = classify_error_category(error) if status == "failed" or error else ""
        safe_err = sanitize_error_summary(error) if error else ""

        with self._lock:
            db_rates = [
                dict(r) for r in self._connection.execute(
                    "SELECT * FROM ai_pricing_rates WHERE active=1"
                ).fetchall()
            ]
            est_micros, cost_status, p_ver = estimate_usage_cost_micros(
                provider=provider,
                model=model,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cached_input_tokens=cached_input_tokens,
                usage_status=usage_status,
                event_date=ts[:10],
                db_rates=db_rates,
            )
            self._connection.execute(
                """INSERT INTO ai_usage_events (
                    client_id, event_id, number_id, conversation_id, provider, model,
                    request_type, request_id, attempt_number, is_fallback, recovered_by_fallback,
                    status, error_category, safe_error_summary, input_tokens, output_tokens,
                    cached_input_tokens, cache_write_tokens, reasoning_tokens, billable_units,
                    billable_unit_type, usage_status, latency_ms, pricing_version,
                    estimated_cost_usd_micros, cost_status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    client_id, ev_id, number_id or "", conversation_id or "",
                    (provider or "unknown").strip(), (model or "").strip(),
                    request_type, request_id or "", int(attempt_number),
                    1 if is_fallback else 0, 1 if recovered_by_fallback else 0,
                    status, err_cat, safe_err,
                    input_tokens, output_tokens, cached_input_tokens,
                    cache_write_tokens, reasoning_tokens, billable_units,
                    billable_unit_type, usage_status, latency_ms,
                    p_ver, est_micros, cost_status, ts,
                ),
            )
            self._connection.commit()
            return dict(
                self._connection.execute(
                    "SELECT * FROM ai_usage_events WHERE client_id=? AND event_id=?",
                    (client_id, ev_id),
                ).fetchone()
            )

    def get_analytics_overview(
        self,
        ctx: AuthContext,
        client_id: str,
        *,
        preset: str = "last_30_days",
        date_from: str = "",
        date_to: str = "",
        branch_id: str = "",
        runtime_inventory: Any = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Tenant-wide Admin overview (or branch-scoped BM overview) using canonical records."""
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Unauthorized tenant access.")
        if ctx.role not in ("admin", "branch_manager"):
            raise PermissionError("Forbidden")
        self.require_v10_schema()

        cur_now = now or datetime.now(timezone.utc)
        rng = self._parse_analytics_range(preset=preset, date_from=date_from, date_to=date_to, now=cur_now)
        b_filter = ""
        if ctx.role == "branch_manager":
            if not ctx.branch_id:
                raise PermissionError("Branch assignment required.")
            b_filter = ctx.branch_id
        elif branch_id.strip():
            b_filter = branch_id.strip()

        s_utc, e_utc = rng["start_utc"], rng["end_utc"]
        d_from, d_to = rng["date_from"], rng["date_to"]
        now_iso = cur_now.isoformat()

        inv = self.get_inventory_analytics(ctx, client_id, branch_id=b_filter, runtime_inventory=runtime_inventory)

        with self._lock:
            # Current-state opportunity counts
            opp_where = "client_id=?"
            opp_params: list[Any] = [client_id]
            if b_filter:
                opp_where += " AND branch_id=?"
                opp_params.append(b_filter)

            active_opps = int(self._connection.execute(
                f"SELECT COUNT(*) FROM sales_opportunities WHERE {opp_where} AND status NOT IN ('sold','converted_sold','lost','cancelled')",
                tuple(opp_params),
            ).fetchone()[0])
            period_assigned_opps = int(self._connection.execute(
                f"SELECT COUNT(*) FROM sales_opportunities WHERE {opp_where} AND assigned_at>=? AND assigned_at<=?",
                tuple(opp_params + [s_utc, e_utc]),
            ).fetchone()[0])

            # Sales snapshots & period verified conversions
            sc_where = "client_id=?"
            sc_params: list[Any] = [client_id]
            if b_filter:
                sc_where += " AND branch_id=?"
                sc_params.append(b_filter)
            pending_ver = int(self._connection.execute(
                f"SELECT COUNT(*) FROM sales_conversions WHERE {sc_where} AND status='pending_verification'",
                tuple(sc_params),
            ).fetchone()[0])
            rejected_sales = int(self._connection.execute(
                f"SELECT COUNT(*) FROM sales_conversions WHERE {sc_where} AND status='rejected'",
                tuple(sc_params),
            ).fetchone()[0])
            ver_row = self._connection.execute(
                f"""SELECT COUNT(*) AS cnt,
                           SUM(CASE WHEN actual_sale_amount_paise IS NOT NULL THEN 1 ELSE 0 END) AS known_cnt,
                           SUM(CASE WHEN actual_sale_amount_paise IS NULL THEN 1 ELSE 0 END) AS missing_cnt,
                           COALESCE(SUM(actual_sale_amount_paise), 0) AS total_paise
                    FROM sales_conversions
                    WHERE {sc_where} AND status='verified' AND sale_date>=? AND sale_date<=?""",
                tuple(sc_params + [d_from, d_to]),
            ).fetchone()

            # Follow-ups, appointments, support, closures, WA assistance
            fu_where = "f.client_id=? AND f.status='pending' AND f.due_at < ? AND so.status NOT IN ('sold','converted_sold','lost','cancelled','sale_pending_verification','sale_rejected')"
            fu_params: list[Any] = [client_id, now_iso]
            if b_filter:
                fu_where += " AND f.branch_id=?"
                fu_params.append(b_filter)
            overdue_fu = int(self._connection.execute(
                f"SELECT COUNT(*) FROM opportunity_followups f JOIN sales_opportunities so ON so.client_id=f.client_id AND so.lead_id=f.lead_id WHERE {fu_where}",
                tuple(fu_params),
            ).fetchone()[0])

            ap_where = "client_id=? AND status='scheduled' AND scheduled_at>=?"
            ap_params: list[Any] = [client_id, now_iso]
            if b_filter:
                ap_where += " AND branch_id=?"
                ap_params.append(b_filter)
            upcoming_appts = int(self._connection.execute(
                f"SELECT COUNT(*) FROM opportunity_appointments WHERE {ap_where}",
                tuple(ap_params),
            ).fetchone()[0])
            pending_appt_review = int(self._connection.execute(
                f"SELECT COUNT(*) FROM opportunity_appointments WHERE {ap_where} AND needs_bm_review=1",
                tuple(ap_params),
            ).fetchone()[0])

            sup_where = "client_id=? AND status IN ('open','in_progress','awaiting_clarification','escalated')"
            sup_params: list[Any] = [client_id]
            if b_filter:
                sup_where += " AND branch_id=?"
                sup_params.append(b_filter)
            unresolved_support = int(self._connection.execute(
                f"SELECT COUNT(*) FROM sales_support_requests WHERE {sup_where}",
                tuple(sup_params),
            ).fetchone()[0])

            cls_where = "client_id=? AND status='pending'"
            cls_params: list[Any] = [client_id]
            if b_filter:
                cls_where += " AND branch_id=?"
                cls_params.append(b_filter)
            pending_closures = int(self._connection.execute(
                f"SELECT COUNT(*) FROM opportunity_closure_requests WHERE {cls_where}",
                tuple(cls_params),
            ).fetchone()[0])

            # Tenant-wide conversation / qualification / WA / AI metrics (Admin only; NULL/restricted for BM)
            unique_customers: int | None = None
            total_convs: int | None = None
            active_convs: int | None = None
            qual_total: int | None = None
            qual_hot: int | None = None
            qual_warm: int | None = None
            qual_cold: int | None = None
            qual_pending_review: int | None = None
            pending_wa_assist: int | None = None
            ai_summary: dict[str, Any] | None = None

            if ctx.role == "admin":
                unique_customers = int(self._connection.execute(
                    "SELECT COUNT(DISTINCT phone) FROM customers WHERE client_id=?",
                    (client_id,),
                ).fetchone()[0])
                total_convs = int(self._connection.execute(
                    "SELECT COUNT(*) FROM whatsapp_conversations WHERE client_id=?",
                    (client_id,),
                ).fetchone()[0])
                active_convs = int(self._connection.execute(
                    "SELECT COUNT(*) FROM whatsapp_conversations WHERE client_id=? AND COALESCE(last_inbound_at, last_outbound_at, updated_at)>=? AND COALESCE(last_inbound_at, last_outbound_at, updated_at)<=?",
                    (client_id, s_utc, e_utc),
                ).fetchone()[0])
                q_row = self._connection.execute(
                    """SELECT COUNT(*) AS total,
                              SUM(CASE WHEN LOWER(temperature)='hot' THEN 1 ELSE 0 END) AS hot_cnt,
                              SUM(CASE WHEN LOWER(temperature)='warm' THEN 1 ELSE 0 END) AS warm_cnt,
                              SUM(CASE WHEN LOWER(temperature)='cold' THEN 1 ELSE 0 END) AS cold_cnt,
                              SUM(CASE WHEN review_state='new' THEN 1 ELSE 0 END) AS pending_rev
                       FROM conversation_qualifications
                       WHERE client_id=? AND updated_at>=? AND updated_at<=?""",
                    (client_id, s_utc, e_utc),
                ).fetchone()
                qual_total = int(q_row["total"] or 0)
                qual_hot = int(q_row["hot_cnt"] or 0)
                qual_warm = int(q_row["warm_cnt"] or 0)
                qual_cold = int(q_row["cold_cnt"] or 0)
                qual_pending_review = int(q_row["pending_rev"] or 0)
                pending_wa_assist = int(self._connection.execute(
                    "SELECT COUNT(*) FROM whatsapp_assistance_requests WHERE client_id=? AND status='pending'",
                    (client_id,),
                ).fetchone()[0])

            active_alerts = 0
            if self.has_v11_schema():
                al_where = "client_id=? AND status='active'"
                al_params: list[Any] = [client_id]
                if b_filter:
                    al_where += " AND (branch_id=? OR branch_id='')"
                    al_params.append(b_filter)
                active_alerts = int(self._connection.execute(
                    f"SELECT COUNT(*) FROM operational_alerts WHERE {al_where}",
                    tuple(al_params),
                ).fetchone()[0])

        if ctx.role == "admin" and self.has_v11_schema():
            ai_summary = self.get_ai_analytics(ctx, client_id, preset=preset, date_from=date_from, date_to=date_to, now=cur_now)["summary"]

        return {
            "scope": "branch" if b_filter else "tenant",
            "branch_id": b_filter,
            "date_range": rng,
            "date_semantics": {
                "conversations_and_qualifications": "updated_at / last_message_at within selected IST date range",
                "assigned_opportunities": "assigned_at within selected IST date range",
                "verified_sales": "sale_date within selected IST date range",
                "inventory_and_pending_queues": "current-state snapshot (not filtered by historical date range)",
            },
            "metrics": {
                "unique_customers": unique_customers,
                "whatsapp_conversations": total_convs,
                "active_conversations": active_convs,
                "ai_qualified_conversations": qual_total,
                "hot_qualifications": qual_hot,
                "warm_qualifications": qual_warm,
                "cold_qualifications": qual_cold,
                "qualifications_awaiting_review": qual_pending_review,
                "assigned_opportunities_period": period_assigned_opps,
                "active_opportunities": active_opps,
                "available_vehicles": inv["summary"]["available"],
                "reserved_vehicles": inv["summary"]["reserved"],
                "sold_inventory": inv["summary"]["sold"],
                "pending_sale_verification": pending_ver,
                "rejected_sale_submissions": rejected_sales,
                "verified_sales": int(ver_row["cnt"] or 0),
                "recorded_verified_sale_amount_paise": int(ver_row["total_paise"] or 0),
                "verified_sales_amount_known": int(ver_row["known_cnt"] or 0),
                "verified_sales_amount_missing": int(ver_row["missing_cnt"] or 0),
                "overdue_followups": overdue_fu,
                "upcoming_appointments": upcoming_appts,
                "unresolved_support_requests": unresolved_support,
                "pending_closure_approvals": pending_closures,
                "pending_appointment_reviews": pending_appt_review,
                "pending_whatsapp_assistance": pending_wa_assist,
                "active_operational_alerts": active_alerts,
                "ai_provider_requests": ai_summary["total_requests"] if ai_summary else None,
                "ai_failed_requests": ai_summary["failed_requests"] if ai_summary else None,
                "ai_estimated_cost_usd_micros": ai_summary["estimated_cost_usd_micros"] if ai_summary else None,
            },
        }

    def list_branch_analytics(
        self,
        ctx: AuthContext,
        client_id: str,
        *,
        preset: str = "last_30_days",
        date_from: str = "",
        date_to: str = "",
        q: str = "",
        sort_by: str = "verified_sales",
        page: int = 1,
        page_size: int = 25,
        runtime_inventory: Any = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Branch comparison analytics. Admin: all branches; BM: own branch only; others: 403."""
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Unauthorized tenant access.")
        if ctx.role not in ("admin", "branch_manager"):
            raise PermissionError("Forbidden")
        self.require_v10_schema()

        cur_now = now or datetime.now(timezone.utc)
        rng = self._parse_analytics_range(preset=preset, date_from=date_from, date_to=date_to, now=cur_now)
        s_utc, e_utc = rng["start_utc"], rng["end_utc"]
        d_from, d_to = rng["date_from"], rng["date_to"]
        now_iso = cur_now.isoformat()

        with self._lock:
            br_sql = "SELECT * FROM branches WHERE client_id=?"
            br_params: list[Any] = [client_id]
            if ctx.role == "branch_manager":
                if not ctx.branch_id:
                    return {"items": [], "total": 0, "page": 1, "page_size": page_size, "total_pages": 1, "date_range": rng}
                br_sql += " AND branch_id=?"
                br_params.append(ctx.branch_id)
            branches = [dict(b) for b in self._connection.execute(br_sql, tuple(br_params)).fetchall()]

            items: list[dict[str, Any]] = []
            for br in branches:
                bid = br["branch_id"]
                bname = br["name"]
                if q.strip() and q.strip().lower() not in f"{bid} {bname}".lower():
                    continue
                bm_row = self.get_branch_manager_for_branch(client_id, branch_id=bid)
                active_execs = int(self._connection.execute(
                    "SELECT COUNT(*) FROM staff_users WHERE client_id=? AND role='sales_executive' AND active=1 AND branch_id=?",
                    (client_id, bid),
                ).fetchone()[0])
                opp_row = self._connection.execute(
                    """SELECT SUM(CASE WHEN status NOT IN ('sold','converted_sold','lost','cancelled') THEN 1 ELSE 0 END) AS cur_active,
                              SUM(CASE WHEN assigned_at>=? AND assigned_at<=? THEN 1 ELSE 0 END) AS period_assigned,
                              SUM(CASE WHEN status NOT IN ('sold','converted_sold','lost','cancelled') AND LOWER(priority)='hot' THEN 1 ELSE 0 END) AS hot_opps,
                              SUM(CASE WHEN status NOT IN ('sold','converted_sold','lost','cancelled') AND vehicle_unavailable=1 THEN 1 ELSE 0 END) AS unavail_opps
                       FROM sales_opportunities WHERE client_id=? AND branch_id=?""",
                    (s_utc, e_utc, client_id, bid),
                ).fetchone()
                contact_cnt = int(self._connection.execute(
                    "SELECT COUNT(*) FROM opportunity_activities WHERE client_id=? AND branch_id=? AND activity_type='contact_logged' AND created_at>=? AND created_at<=?",
                    (client_id, bid, s_utc, e_utc),
                ).fetchone()[0])
                fu_row = self._connection.execute(
                    """SELECT COUNT(*) AS pend,
                              SUM(CASE WHEN f.due_at < ? THEN 1 ELSE 0 END) AS overdue
                       FROM opportunity_followups f
                       JOIN sales_opportunities so ON so.client_id=f.client_id AND so.lead_id=f.lead_id
                       WHERE f.client_id=? AND f.branch_id=? AND f.status='pending'
                         AND so.status NOT IN ('sold','converted_sold','lost','cancelled','sale_pending_verification','sale_rejected')""",
                    (now_iso, client_id, bid),
                ).fetchone()
                ap_row = self._connection.execute(
                    """SELECT SUM(CASE WHEN appointment_type='showroom_visit' THEN 1 ELSE 0 END) AS visits,
                              SUM(CASE WHEN appointment_type='test_drive' THEN 1 ELSE 0 END) AS drives
                       FROM opportunity_appointments
                       WHERE client_id=? AND branch_id=? AND scheduled_at>=? AND scheduled_at<=?""",
                    (client_id, bid, s_utc, e_utc),
                ).fetchone()
                sc_row = self._connection.execute(
                    """SELECT SUM(CASE WHEN created_at>=? AND created_at<=? THEN 1 ELSE 0 END) AS submitted,
                              SUM(CASE WHEN status='pending_verification' THEN 1 ELSE 0 END) AS pending_ver,
                              SUM(CASE WHEN status='rejected' THEN 1 ELSE 0 END) AS rejected,
                              SUM(CASE WHEN status='verified' AND sale_date>=? AND sale_date<=? THEN 1 ELSE 0 END) AS verified,
                              COALESCE(SUM(CASE WHEN status='verified' AND sale_date>=? AND sale_date<=? THEN actual_sale_amount_paise ELSE 0 END), 0) AS ver_amt,
                              SUM(CASE WHEN status='verified' AND sale_date>=? AND sale_date<=? AND actual_sale_amount_paise IS NULL THEN 1 ELSE 0 END) AS amt_missing
                       FROM sales_conversions WHERE client_id=? AND branch_id=?""",
                    (s_utc, e_utc, d_from, d_to, d_from, d_to, d_from, d_to, client_id, bid),
                ).fetchone()
                sup_cnt = int(self._connection.execute(
                    "SELECT COUNT(*) FROM sales_support_requests WHERE client_id=? AND branch_id=? AND status IN ('open','in_progress','awaiting_clarification','escalated')",
                    (client_id, bid),
                ).fetchone()[0])

                inv_b = self.get_inventory_analytics(ctx, client_id, branch_id=bid, runtime_inventory=runtime_inventory)
                items.append({
                    "branch_id": bid,
                    "branch_name": bname,
                    "responsible_bm": {"employee_id": bm_row["employee_id"], "name": bm_row["name"], "username": bm_row["username"]} if bm_row else None,
                    "active_executives": active_execs,
                    "current_assigned_opportunities": int(opp_row["cur_active"] or 0),
                    "period_assignments": int(opp_row["period_assigned"] or 0),
                    "hot_opportunities": int(opp_row["hot_opps"] or 0),
                    "vehicle_unavailable_opportunities": int(opp_row["unavail_opps"] or 0),
                    "contact_activity": contact_cnt,
                    "pending_followups": int(fu_row["pend"] or 0),
                    "overdue_followups": int(fu_row["overdue"] or 0),
                    "showroom_visits": int(ap_row["visits"] or 0),
                    "test_drives": int(ap_row["drives"] or 0),
                    "submitted_sales": int(sc_row["submitted"] or 0),
                    "pending_verification": int(sc_row["pending_ver"] or 0),
                    "rejected_submissions": int(sc_row["rejected"] or 0),
                    "verified_sales": int(sc_row["verified"] or 0),
                    "verified_sale_amount_paise": int(sc_row["ver_amt"] or 0),
                    "missing_amount_count": int(sc_row["amt_missing"] or 0),
                    "available_vehicles": inv_b["summary"]["available"],
                    "reserved_vehicles": inv_b["summary"]["reserved"],
                    "sold_vehicles": inv_b["summary"]["sold"],
                    "unresolved_support_requests": sup_cnt,
                })

        sort_key = sort_by if sort_by in ("verified_sales", "period_assignments", "current_assigned_opportunities", "available_vehicles", "branch_name") else "verified_sales"
        items.sort(key=lambda x: x[sort_key], reverse=(sort_key != "branch_name"))
        total = len(items)
        psize = max(1, min(page_size, 100))
        total_pages = max(1, -(-total // psize))
        cur_page = min(max(page, 1), total_pages)
        return {
            "items": items[(cur_page - 1) * psize:cur_page * psize],
            "total": total,
            "page": cur_page,
            "page_size": psize,
            "total_pages": total_pages,
            "date_range": rng,
        }

    def get_branch_analytics_detail(
        self,
        ctx: AuthContext,
        client_id: str,
        branch_id: str,
        *,
        preset: str = "last_30_days",
        date_from: str = "",
        date_to: str = "",
        runtime_inventory: Any = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Unauthorized tenant access.")
        if ctx.role not in ("admin", "branch_manager"):
            raise PermissionError("Forbidden")
        if ctx.role == "branch_manager" and ctx.branch_id != branch_id:
            raise PermissionError("Cannot view analytics for another branch.")
        res = self.list_branch_analytics(
            ctx, client_id, preset=preset, date_from=date_from, date_to=date_to,
            page=1, page_size=100, runtime_inventory=runtime_inventory, now=now,
        )
        branch_summary = next((b for b in res["items"] if b["branch_id"] == branch_id), None)
        if not branch_summary:
            raise ValueError("Branch not found.")
        execs = self.list_employee_analytics(
            ctx, client_id, role_filter="sales_executive", branch_id=branch_id,
            preset=preset, date_from=date_from, date_to=date_to, page=1, page_size=100, now=now,
        )["items"]
        inv = self.get_inventory_analytics(ctx, client_id, branch_id=branch_id, runtime_inventory=runtime_inventory)
        return {
            "branch": branch_summary,
            "executives": execs,
            "inventory": inv,
            "date_range": res["date_range"],
        }

    def _compute_employee_metrics(
        self,
        client_id: str,
        user_row: dict[str, Any],
        *,
        s_utc: str,
        e_utc: str,
        d_from: str,
        d_to: str,
        now_iso: str,
    ) -> dict[str, Any]:
        emp_id = user_row["employee_id"]
        role = user_row["role"]
        base: dict[str, Any] = {
            "employee_id": emp_id,
            "username": user_row["username"],
            "name": user_row["name"],
            "role": role,
            "branch_id": user_row.get("branch_id") or "",
            "branch_name": user_row.get("showroom") or "",
            "active": bool(user_row.get("active", 1)),
        }
        if role == "marketing_manager":
            q_row = self._connection.execute(
                """SELECT COUNT(*) AS handled,
                          SUM(CASE WHEN LOWER(temperature)='hot' THEN 1 ELSE 0 END) AS hot_q,
                          SUM(CASE WHEN LOWER(temperature)='warm' THEN 1 ELSE 0 END) AS warm_q,
                          SUM(CASE WHEN LOWER(temperature)='cold' THEN 1 ELSE 0 END) AS cold_q,
                          SUM(CASE WHEN review_state='reviewed' THEN 1 ELSE 0 END) AS reviewed_q,
                          SUM(CASE WHEN review_state='new' THEN 1 ELSE 0 END) AS pending_q,
                          SUM(CASE WHEN manual_override_at IS NOT NULL THEN 1 ELSE 0 END) AS overrides
                   FROM conversation_qualifications
                   WHERE client_id=? AND responsible_mm_employee_id=? AND updated_at>=? AND updated_at<=?""",
                (client_id, emp_id, s_utc, e_utc),
            ).fetchone()
            opp_row = self._connection.execute(
                """SELECT COUNT(DISTINCT lead_id) AS unique_fwd,
                          SUM(CASE WHEN status NOT IN ('sold','converted_sold','lost','cancelled') THEN 1 ELSE 0 END) AS active_fwd
                   FROM sales_opportunities
                   WHERE client_id=? AND original_mm_employee_id=? AND assigned_at>=? AND assigned_at<=?""",
                (client_id, emp_id, s_utc, e_utc),
            ).fetchone()
            assign_ev = int(self._connection.execute(
                "SELECT COUNT(*) FROM lead_assignments WHERE client_id=? AND assigned_by_employee_id=? AND created_at>=? AND created_at<=?",
                (client_id, emp_id, s_utc, e_utc),
            ).fetchone()[0])
            sc_row = self._connection.execute(
                """SELECT COUNT(*) AS sub_cnt,
                          SUM(CASE WHEN status='pending_verification' THEN 1 ELSE 0 END) AS pend_cnt,
                          SUM(CASE WHEN status='rejected' THEN 1 ELSE 0 END) AS rej_cnt,
                          SUM(CASE WHEN status='verified' AND sale_date>=? AND sale_date<=? THEN 1 ELSE 0 END) AS ver_cnt,
                          COALESCE(SUM(CASE WHEN status='verified' AND sale_date>=? AND sale_date<=? THEN actual_sale_amount_paise ELSE 0 END), 0) AS ver_amt,
                          SUM(CASE WHEN status='verified' AND sale_date>=? AND sale_date<=? AND actual_sale_amount_paise IS NULL THEN 1 ELSE 0 END) AS amt_missing
                   FROM sales_conversions WHERE client_id=? AND original_mm_employee_id=?""",
                (d_from, d_to, d_from, d_to, d_from, d_to, client_id, emp_id),
            ).fetchone()
            wa_assist = int(self._connection.execute(
                "SELECT COUNT(*) FROM whatsapp_assistance_requests WHERE client_id=? AND assigned_mm_employee_id=? AND updated_at>=? AND updated_at<=?",
                (client_id, emp_id, s_utc, e_utc),
            ).fetchone()[0])
            base["metrics"] = {
                "qualifications_handled": int(q_row["handled"] or 0),
                "hot_qualifications": int(q_row["hot_q"] or 0),
                "warm_qualifications": int(q_row["warm_q"] or 0),
                "cold_qualifications": int(q_row["cold_q"] or 0),
                "qualifications_reviewed": int(q_row["reviewed_q"] or 0),
                "qualifications_awaiting_review": int(q_row["pending_q"] or 0),
                "manual_overrides": int(q_row["overrides"] or 0),
                "unique_opportunities_forwarded": int(opp_row["unique_fwd"] or 0),
                "assignment_events": assign_ev,
                "forwarded_active": int(opp_row["active_fwd"] or 0),
                "attributed_submitted_sales": int(sc_row["sub_cnt"] or 0),
                "attributed_pending_verification": int(sc_row["pend_cnt"] or 0),
                "attributed_rejected_sales": int(sc_row["rej_cnt"] or 0),
                "attributed_verified_sales": int(sc_row["ver_cnt"] or 0),
                "verified_sale_amount_paise": int(sc_row["ver_amt"] or 0),
                "missing_amount_count": int(sc_row["amt_missing"] or 0),
                "whatsapp_assistance_activity": wa_assist,
            }
        elif role == "sales_executive":
            assigned_period = int(self._connection.execute(
                "SELECT COUNT(DISTINCT lead_id) FROM lead_assignments WHERE client_id=? AND to_exec_employee_id=? AND created_at>=? AND created_at<=?",
                (client_id, emp_id, s_utc, e_utc),
            ).fetchone()[0])
            cur_active = int(self._connection.execute(
                "SELECT COUNT(*) FROM sales_opportunities WHERE client_id=? AND current_exec_employee_id=? AND status NOT IN ('sold','converted_sold','lost','cancelled')",
                (client_id, emp_id),
            ).fetchone()[0])
            act_row = self._connection.execute(
                """SELECT SUM(CASE WHEN activity_type='contact_logged' THEN 1 ELSE 0 END) AS contacts,
                          SUM(CASE WHEN activity_type='contact_logged' AND LOWER(summary) LIKE '%customer_contacted%' THEN 1 ELSE 0 END) AS successful_contacts,
                          SUM(CASE WHEN activity_type IN ('negotiation','note') THEN 1 ELSE 0 END) AS neg_notes
                   FROM opportunity_activities
                   WHERE client_id=? AND actor_employee_id=? AND created_at>=? AND created_at<=?""",
                (client_id, emp_id, s_utc, e_utc),
            ).fetchone()
            fu_row = self._connection.execute(
                """SELECT COUNT(*) AS created_cnt,
                          SUM(CASE WHEN status='completed' THEN 1 ELSE 0 END) AS completed_cnt,
                          SUM(CASE WHEN status='pending' AND due_at < ? THEN 1 ELSE 0 END) AS overdue_cnt
                   FROM opportunity_followups
                   WHERE client_id=? AND owner_employee_id=? AND created_at>=? AND created_at<=?""",
                (now_iso, client_id, emp_id, s_utc, e_utc),
            ).fetchone()
            ap_row = self._connection.execute(
                """SELECT SUM(CASE WHEN appointment_type='showroom_visit' THEN 1 ELSE 0 END) AS visits_sched,
                          SUM(CASE WHEN appointment_type='showroom_visit' AND status='completed' THEN 1 ELSE 0 END) AS visits_done,
                          SUM(CASE WHEN appointment_type='test_drive' THEN 1 ELSE 0 END) AS drives_sched,
                          SUM(CASE WHEN appointment_type='test_drive' AND status='completed' THEN 1 ELSE 0 END) AS drives_done
                   FROM opportunity_appointments
                   WHERE client_id=? AND owner_employee_id=? AND scheduled_at>=? AND scheduled_at<=?""",
                (client_id, emp_id, s_utc, e_utc),
            ).fetchone()
            sup_cnt = int(self._connection.execute(
                "SELECT COUNT(*) FROM sales_support_requests WHERE client_id=? AND executive_employee_id=? AND created_at>=? AND created_at<=?",
                (client_id, emp_id, s_utc, e_utc),
            ).fetchone()[0])
            sc_row = self._connection.execute(
                """SELECT SUM(CASE WHEN created_at>=? AND created_at<=? THEN 1 ELSE 0 END) AS sub_cnt,
                          SUM(CASE WHEN status='pending_verification' THEN 1 ELSE 0 END) AS pend_cnt,
                          SUM(CASE WHEN status='rejected' THEN 1 ELSE 0 END) AS rej_cnt,
                          SUM(CASE WHEN status='verified' AND sale_date>=? AND sale_date<=? THEN 1 ELSE 0 END) AS ver_cnt,
                          COALESCE(SUM(CASE WHEN status='verified' AND sale_date>=? AND sale_date<=? THEN actual_sale_amount_paise ELSE 0 END), 0) AS ver_amt,
                          SUM(CASE WHEN status='verified' AND sale_date>=? AND sale_date<=? AND actual_sale_amount_paise IS NULL THEN 1 ELSE 0 END) AS amt_missing
                   FROM sales_conversions WHERE client_id=? AND converting_exec_employee_id=?""",
                (s_utc, e_utc, d_from, d_to, d_from, d_to, d_from, d_to, client_id, emp_id),
            ).fetchone()
            base["metrics"] = {
                "opportunities_assigned_period": assigned_period,
                "current_active_opportunities": cur_active,
                "contact_attempts": int(act_row["contacts"] or 0),
                "successful_contacts": int(act_row["successful_contacts"] or 0),
                "negotiation_activities": int(act_row["neg_notes"] or 0),
                "followups_created": int(fu_row["created_cnt"] or 0),
                "followups_completed": int(fu_row["completed_cnt"] or 0),
                "followups_overdue": int(fu_row["overdue_cnt"] or 0),
                "showroom_visits_scheduled": int(ap_row["visits_sched"] or 0),
                "showroom_visits_completed": int(ap_row["visits_done"] or 0),
                "test_drives_scheduled": int(ap_row["drives_sched"] or 0),
                "test_drives_completed": int(ap_row["drives_done"] or 0),
                "support_requests": sup_cnt,
                "submitted_sales": int(sc_row["sub_cnt"] or 0),
                "pending_verification": int(sc_row["pend_cnt"] or 0),
                "rejected_submissions": int(sc_row["rej_cnt"] or 0),
                "verified_sales": int(sc_row["ver_cnt"] or 0),
                "verified_sale_amount_paise": int(sc_row["ver_amt"] or 0),
                "missing_amount_count": int(sc_row["amt_missing"] or 0),
            }
        elif role == "branch_manager":
            bid = user_row.get("branch_id") or ""
            ver_rows = self._connection.execute(
                "SELECT created_at, verified_at FROM sales_conversions WHERE client_id=? AND verified_by_employee_id=? AND status='verified' AND verified_at>=? AND verified_at<=?",
                (client_id, emp_id, s_utc, e_utc),
            ).fetchall()
            turnaround_mins: list[float] = []
            for vr in ver_rows:
                if vr["created_at"] and vr["verified_at"]:
                    try:
                        t1 = datetime.fromisoformat(vr["created_at"])
                        t2 = datetime.fromisoformat(vr["verified_at"])
                        turnaround_mins.append(max(0.0, (t2 - t1).total_seconds() / 60.0))
                    except Exception:
                        pass
            avg_turnaround = round(sum(turnaround_mins) / len(turnaround_mins), 1) if turnaround_mins else None
            rej_cnt = int(self._connection.execute(
                "SELECT COUNT(*) FROM sales_conversions WHERE client_id=? AND rejected_by_employee_id=? AND rejected_at>=? AND rejected_at<=?",
                (client_id, emp_id, s_utc, e_utc),
            ).fetchone()[0])
            sup_res = int(self._connection.execute(
                "SELECT COUNT(*) FROM sales_support_responses WHERE client_id=? AND responder_employee_id=? AND created_at>=? AND created_at<=?",
                (client_id, emp_id, s_utc, e_utc),
            ).fetchone()[0])
            sup_resolved = int(self._connection.execute(
                "SELECT COUNT(*) FROM sales_support_requests WHERE client_id=? AND resolved_by_employee_id=? AND resolved_at>=? AND resolved_at<=?",
                (client_id, emp_id, s_utc, e_utc),
            ).fetchone()[0])
            cls_dec = int(self._connection.execute(
                "SELECT COUNT(*) FROM opportunity_closure_requests WHERE client_id=? AND decided_by_employee_id=? AND decided_at>=? AND decided_at<=?",
                (client_id, emp_id, s_utc, e_utc),
            ).fetchone()[0])
            reopen_cnt = int(self._connection.execute(
                "SELECT COUNT(*) FROM opportunity_reopenings WHERE client_id=? AND reopened_by_employee_id=? AND created_at>=? AND created_at<=?",
                (client_id, emp_id, s_utc, e_utc),
            ).fetchone()[0])
            reass_cnt = int(self._connection.execute(
                "SELECT COUNT(*) FROM lead_assignments WHERE client_id=? AND assigned_by_employee_id=? AND created_at>=? AND created_at<=?",
                (client_id, emp_id, s_utc, e_utc),
            ).fetchone()[0])
            branch_pending_ver = int(self._connection.execute(
                "SELECT COUNT(*) FROM sales_conversions WHERE client_id=? AND branch_id=? AND status='pending_verification'",
                (client_id, bid),
            ).fetchone()[0]) if bid else 0
            base["metrics"] = {
                "branch_pending_verification": branch_pending_ver,
                "sales_verified_by_bm": len(ver_rows),
                "sales_rejected_by_bm": rej_cnt,
                "avg_verification_turnaround_minutes": avg_turnaround,
                "support_responses": sup_res,
                "support_resolved": sup_resolved,
                "closure_decisions": cls_dec,
                "reopening_decisions": reopen_cnt,
                "reassignments_performed": reass_cnt,
            }
        else:
            base["metrics"] = {}
        return base

    def list_employee_analytics(
        self,
        ctx: AuthContext,
        client_id: str,
        *,
        role_filter: str = "",
        branch_id: str = "",
        preset: str = "last_30_days",
        date_from: str = "",
        date_to: str = "",
        q: str = "",
        page: int = 1,
        page_size: int = 50,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Role-scoped employee performance & independent rankings (no combined score)."""
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Unauthorized tenant access.")
        if ctx.role not in ("admin", "branch_manager"):
            raise PermissionError("Forbidden")
        self.require_v10_schema()

        cur_now = now or datetime.now(timezone.utc)
        rng = self._parse_analytics_range(preset=preset, date_from=date_from, date_to=date_to, now=cur_now)
        s_utc, e_utc = rng["start_utc"], rng["end_utc"]
        d_from, d_to = rng["date_from"], rng["date_to"]
        now_iso = cur_now.isoformat()

        rf = (role_filter or "").strip().lower()
        bf = (branch_id or "").strip()
        if ctx.role == "branch_manager":
            if not ctx.branch_id:
                return {"items": [], "total": 0, "page": 1, "page_size": page_size, "total_pages": 1, "rankings": {}, "date_range": rng}
            bf = ctx.branch_id

        with self._lock:
            sql = "SELECT * FROM staff_users WHERE client_id=? AND role IN ('marketing_manager','branch_manager','sales_executive')"
            params: list[Any] = [client_id]
            if ctx.role == "branch_manager":
                sql += " AND branch_id=? AND role IN ('branch_manager','sales_executive')"
                params.append(bf)
            elif bf:
                sql += " AND branch_id=?"
                params.append(bf)
            if rf:
                sql += " AND role=?"
                params.append(rf)
            users = [dict(r) for r in self._connection.execute(sql, tuple(params)).fetchall()]

            needle = q.strip().lower()
            items: list[dict[str, Any]] = []
            for u in users:
                if needle and needle not in f"{u['name']} {u['username']} {u.get('showroom','')}".lower():
                    continue
                items.append(self._compute_employee_metrics(client_id, u, s_utc=s_utc, e_utc=e_utc, d_from=d_from, d_to=d_to, now_iso=now_iso))

        # Independent, comparable-role rankings (Decision #27: NO combined score)
        execs = [e for e in items if e["role"] == "sales_executive"]
        mms = [e for e in items if e["role"] == "marketing_manager"]
        bms = [e for e in items if e["role"] == "branch_manager"]

        def _rank(pool: list[dict[str, Any]], key_name: str, *, asc: bool = False) -> list[dict[str, Any]]:
            valid = [e for e in pool if e["metrics"].get(key_name) is not None]
            valid.sort(key=lambda e: (e["metrics"][key_name], e["name"]), reverse=not asc)
            return [
                {"employee_id": e["employee_id"], "name": e["name"], "branch_name": e["branch_name"], "value": e["metrics"][key_name]}
                for e in valid
            ]

        rankings = {
            "sales_executive_verified_sales": _rank(execs, "verified_sales"),
            "sales_executive_contact_activity": _rank(execs, "contact_attempts"),
            "sales_executive_followups_completed": _rank(execs, "followups_completed"),
            "sales_executive_appointments_completed": [
                {"employee_id": e["employee_id"], "name": e["name"], "branch_name": e["branch_name"], "value": e["metrics"]["showroom_visits_completed"] + e["metrics"]["test_drives_completed"]}
                for e in sorted(execs, key=lambda x: (x["metrics"]["showroom_visits_completed"] + x["metrics"]["test_drives_completed"], x["name"]), reverse=True)
            ],
            "marketing_manager_unique_forwarded": _rank(mms, "unique_opportunities_forwarded"),
            "marketing_manager_verified_sales": _rank(mms, "attributed_verified_sales"),
            "branch_manager_support_resolved": _rank(bms, "support_resolved"),
            "branch_manager_verification_turnaround_min": _rank(bms, "avg_verification_turnaround_minutes", asc=True),
        }

        total = len(items)
        psize = max(1, min(page_size, 100))
        total_pages = max(1, -(-total // psize))
        cur_page = min(max(page, 1), total_pages)
        return {
            "items": items[(cur_page - 1) * psize:cur_page * psize],
            "total": total,
            "page": cur_page,
            "page_size": psize,
            "total_pages": total_pages,
            "rankings": rankings,
            "date_range": rng,
        }

    def get_employee_analytics_detail(
        self,
        ctx: AuthContext,
        client_id: str,
        employee_id: str,
        *,
        preset: str = "last_30_days",
        date_from: str = "",
        date_to: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Unauthorized tenant access.")
        self.require_v10_schema()
        cur_now = now or datetime.now(timezone.utc)
        rng = self._parse_analytics_range(preset=preset, date_from=date_from, date_to=date_to, now=cur_now)
        with self._lock:
            u = self._connection.execute(
                "SELECT * FROM staff_users WHERE client_id=? AND employee_id=?",
                (client_id, employee_id),
            ).fetchone()
            if not u:
                raise ValueError("Employee not found.")
            ud = dict(u)
            if ctx.role == "admin":
                pass
            elif ctx.role == "branch_manager":
                if ud.get("branch_id") != ctx.branch_id or ud.get("role") not in ("branch_manager", "sales_executive"):
                    raise PermissionError("Forbidden")
            elif ctx.employee_id != employee_id:
                raise PermissionError("Forbidden")
            data = self._compute_employee_metrics(
                client_id, ud, s_utc=rng["start_utc"], e_utc=rng["end_utc"],
                d_from=rng["date_from"], d_to=rng["date_to"], now_iso=cur_now.isoformat(),
            )
            data["date_range"] = rng
            return data

    def get_personal_analytics(
        self,
        ctx: AuthContext,
        client_id: str,
        *,
        preset: str = "last_30_days",
        date_from: str = "",
        date_to: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        if not ctx.employee_id:
            raise PermissionError("Employee identity required.")
        return self.get_employee_analytics_detail(
            ctx, client_id, ctx.employee_id, preset=preset, date_from=date_from, date_to=date_to, now=now,
        )

    def get_conversion_analytics(
        self,
        ctx: AuthContext,
        client_id: str,
        *,
        preset: str = "last_30_days",
        date_from: str = "",
        date_to: str = "",
        branch_id: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Canonical conversion analytics with explicit cohort & counting-unit separation."""
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Unauthorized tenant access.")
        if ctx.role not in ("admin", "branch_manager", "marketing_manager"):
            raise PermissionError("Forbidden")
        self.require_v10_schema()

        cur_now = now or datetime.now(timezone.utc)
        rng = self._parse_analytics_range(preset=preset, date_from=date_from, date_to=date_to, now=cur_now)
        s_utc, e_utc = rng["start_utc"], rng["end_utc"]
        d_from, d_to = rng["date_from"], rng["date_to"]
        bf = ctx.branch_id if ctx.role == "branch_manager" else branch_id.strip()

        with self._lock:
            opp_where = "client_id=? AND assigned_at>=? AND assigned_at<=?"
            opp_params: list[Any] = [client_id, s_utc, e_utc]
            if bf:
                opp_where += " AND branch_id=?"
                opp_params.append(bf)
            if ctx.role == "marketing_manager":
                opp_where += " AND original_mm_employee_id=?"
                opp_params.append(ctx.employee_id)

            cohort_opps = int(self._connection.execute(
                f"SELECT COUNT(DISTINCT lead_id) FROM sales_opportunities WHERE {opp_where}",
                tuple(opp_params),
            ).fetchone()[0])
            cohort_contacted = int(self._connection.execute(
                f"SELECT COUNT(DISTINCT lead_id) FROM sales_opportunities WHERE {opp_where} AND status NOT IN ('assigned')",
                tuple(opp_params),
            ).fetchone()[0])
            cohort_verified = int(self._connection.execute(
                f"""SELECT COUNT(DISTINCT so.lead_id)
                    FROM sales_opportunities so
                    JOIN sales_conversions sc ON sc.client_id=so.client_id AND sc.lead_id=so.lead_id
                    WHERE {opp_where.replace('client_id', 'so.client_id').replace('assigned_at', 'so.assigned_at').replace('branch_id', 'so.branch_id').replace('original_mm_employee_id', 'so.original_mm_employee_id')}
                      AND sc.status='verified'""",
                tuple(opp_params),
            ).fetchone()[0])

            sc_where = "client_id=?"
            sc_params: list[Any] = [client_id]
            if bf:
                sc_where += " AND branch_id=?"
                sc_params.append(bf)
            if ctx.role == "marketing_manager":
                sc_where += " AND original_mm_employee_id=?"
                sc_params.append(ctx.employee_id)

            sc_stats = self._connection.execute(
                f"""SELECT COUNT(*) AS unique_submissions,
                           SUM(CASE WHEN status='pending_verification' THEN 1 ELSE 0 END) AS pending_ver,
                           SUM(CASE WHEN status='rejected' THEN 1 ELSE 0 END) AS rejected,
                           SUM(CASE WHEN status='verified' AND sale_date>=? AND sale_date<=? THEN 1 ELSE 0 END) AS verified_period,
                           COALESCE(SUM(CASE WHEN status='verified' AND sale_date>=? AND sale_date<=? THEN actual_sale_amount_paise ELSE 0 END), 0) AS ver_amt,
                           SUM(CASE WHEN status='verified' AND sale_date>=? AND sale_date<=? AND actual_sale_amount_paise IS NULL THEN 1 ELSE 0 END) AS missing_amt,
                           SUM(CASE WHEN status='verified' AND sale_date>=? AND sale_date<=? AND actual_sale_amount_paise IS NOT NULL THEN 1 ELSE 0 END) AS known_amt,
                           SUM(CASE WHEN original_vehicle_id!='' AND original_vehicle_id!=vehicle_id AND status='verified' AND sale_date>=? AND sale_date<=? THEN 1 ELSE 0 END) AS repl_ver
                    FROM sales_conversions WHERE {sc_where}""",
                tuple([d_from, d_to] * 5 + sc_params),
            ).fetchone()

            convs_period: int | None = None
            quals_period: int | None = None
            quals_reviewed: int | None = None
            if ctx.role == "admin" and not bf:
                convs_period = int(self._connection.execute(
                    "SELECT COUNT(*) FROM whatsapp_conversations WHERE client_id=? AND COALESCE(last_inbound_at, last_outbound_at, updated_at)>=? AND COALESCE(last_inbound_at, last_outbound_at, updated_at)<=?",
                    (client_id, s_utc, e_utc),
                ).fetchone()[0])
                q_st = self._connection.execute(
                    """SELECT COUNT(*) AS total,
                              SUM(CASE WHEN review_state='reviewed' THEN 1 ELSE 0 END) AS rev
                       FROM conversation_qualifications WHERE client_id=? AND updated_at>=? AND updated_at<=?""",
                    (client_id, s_utc, e_utc),
                ).fetchone()
                quals_period = int(q_st["total"] or 0)
                quals_reviewed = int(q_st["rev"] or 0)

        ver_cnt = int(sc_stats["verified_period"] or 0)
        known_cnt = int(sc_stats["known_amt"] or 0)
        return {
            "date_range": rng,
            "cohort_definition": "Assigned opportunity cohort within selected date range; later verified conversions included as of current timestamp.",
            "stage_volumes": {
                "conversations_unit": convs_period,
                "qualifications_unit": quals_period,
                "reviewed_qualifications_unit": quals_reviewed,
                "forwarded_opportunities_cohort": cohort_opps,
                "contacted_in_cohort": cohort_contacted,
                "verified_in_cohort": cohort_verified,
                "cohort_verified_conversion_rate_pct": round((cohort_verified / cohort_opps) * 100, 1) if cohort_opps else None,
            },
            "sales_oversight": {
                "unique_sale_submissions": int(sc_stats["unique_submissions"] or 0),
                "pending_verification": int(sc_stats["pending_ver"] or 0),
                "rejected_submissions": int(sc_stats["rejected"] or 0),
                "verified_conversions_period": ver_cnt,
                "replacement_vehicle_verified": int(sc_stats["repl_ver"] or 0),
                "recorded_verified_sale_amount_paise": int(sc_stats["ver_amt"] or 0),
                "verified_amount_known_count": known_cnt,
                "verified_amount_missing_count": int(sc_stats["missing_amt"] or 0),
                "amount_coverage_pct": round((known_cnt / ver_cnt) * 100, 1) if ver_cnt else None,
            },
        }

    def get_inventory_analytics(
        self,
        ctx: AuthContext,
        client_id: str,
        *,
        branch_id: str = "",
        runtime_inventory: Any = None,
    ) -> dict[str, Any]:
        """Tenant or branch-scoped inventory intelligence respecting active sold claims."""
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Unauthorized tenant access.")
        if ctx.role not in ("admin", "branch_manager"):
            raise PermissionError("Forbidden")
        self.require_v10_schema()

        inv_res = self.list_branch_inventory(
            ctx, client_id, runtime_inventory=runtime_inventory,
            branch_id=branch_id, page=1, page_size=1000,
        )
        items = inv_res["items"]
        claimed_ids = self.list_claimed_sold_vehicle_ids(client_id)

        with self._lock:
            clm_rows = self._connection.execute(
                """SELECT clm.vehicle_id, sc.status AS sale_status
                   FROM inventory_sale_claims clm
                   JOIN sales_conversions sc ON sc.client_id=clm.client_id AND sc.sale_id=clm.sale_id
                   WHERE clm.client_id=? AND clm.claim_status='active'""",
                (client_id,),
            ).fetchall()
            claim_status_by_vid = {r["vehicle_id"]: r["sale_status"] for r in clm_rows}

            unavail_opps = int(self._connection.execute(
                "SELECT COUNT(*) FROM sales_opportunities WHERE client_id=? AND vehicle_unavailable=1 AND status NOT IN ('sold','converted_sold','lost','cancelled')"
                + (" AND branch_id=?" if (ctx.role == "branch_manager" or branch_id) else ""),
                tuple([client_id] + ([ctx.branch_id if ctx.role == "branch_manager" else branch_id] if (ctx.role == "branch_manager" or branch_id) else [])),
            ).fetchone()[0])

            # Demand intelligence (confirmed interests vs AI recommendations vs stock-alerts kept separate)
            top_confirmed = [
                {"vehicle_id": r["vehicle_id"], "vehicle_title": r["vehicle_title"], "count": int(r["cnt"])}
                for r in self._connection.execute(
                    """SELECT vehicle_id, MAX(vehicle_title) AS vehicle_title, COUNT(*) AS cnt
                       FROM sales_opportunities WHERE client_id=? AND status NOT IN ('lost','cancelled')
                       GROUP BY vehicle_id ORDER BY cnt DESC LIMIT 10""",
                    (client_id,),
                ).fetchall()
            ]
            top_alerts: list[dict[str, Any]] = []
            if ctx.role == "admin":
                top_alerts = [
                    {"model": r["model"], "count": int(r["cnt"])}
                    for r in self._connection.execute(
                        "SELECT model, COUNT(*) AS cnt FROM requirements WHERE client_id=? AND status='open' AND model IS NOT NULL AND model!='' GROUP BY model ORDER BY cnt DESC LIMIT 10",
                        (client_id,),
                    ).fetchall()
                ]

        by_source: dict[str, int] = {}
        avail = resv = sold = clm_pend = clm_rej = clm_ver = 0
        for it in items:
            src = it.get("source") or "yard"
            by_source[src] = by_source.get(src, 0) + 1
            st = it.get("status") or "available"
            vid = it["vehicle_id"]
            if vid in claimed_ids or f"yard:{vid}" in claimed_ids:
                st = "sold"
            if st == "available":
                avail += 1
            elif st == "reserved":
                resv += 1
            elif st == "sold":
                sold += 1
            cs = claim_status_by_vid.get(vid) or claim_status_by_vid.get(f"yard:{vid}")
            if cs == "pending_verification":
                clm_pend += 1
            elif cs == "rejected":
                clm_rej += 1
            elif cs == "verified":
                clm_ver += 1

        return {
            "summary": {
                "total": len(items),
                "available": avail,
                "reserved": resv,
                "sold": sold,
                "claimed_pending_verification": clm_pend,
                "claimed_rejected": clm_rej,
                "claimed_verified": clm_ver,
                "vehicle_unavailable_opportunities": unavail_opps,
                "by_source": by_source,
            },
            "demand": {
                "confirmed_opportunity_vehicles": top_confirmed,
                "stock_alert_waiting_models": top_alerts,
            },
        }

    def get_whatsapp_monitoring(
        self,
        ctx: AuthContext,
        client_id: str,
        *,
        number_id: str = "",
        preset: str = "last_30_days",
        date_from: str = "",
        date_to: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """WhatsApp account monitoring. Admin: all accounts; MM: only currently assigned; BM/Exec: 403."""
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Unauthorized tenant access.")
        if ctx.role not in ("admin", "marketing_manager"):
            raise PermissionError("Forbidden")
        self.require_v6_schema()

        cur_now = now or datetime.now(timezone.utc)
        rng = self._parse_analytics_range(preset=preset, date_from=date_from, date_to=date_to, now=cur_now)
        s_utc, e_utc = rng["start_utc"], rng["end_utc"]

        with self._lock:
            accounts = [
                dict(a) for a in self._connection.execute(
                    "SELECT * FROM whatsapp_accounts WHERE client_id=? ORDER BY number_id ASC",
                    (client_id,),
                ).fetchall()
            ]
            if ctx.role == "marketing_manager":
                if number_id and number_id not in ctx.assigned_number_ids:
                    raise PermissionError("Forbidden")
                accounts = [a for a in accounts if a["number_id"] in ctx.assigned_number_ids]
            elif number_id:
                accounts = [a for a in accounts if a["number_id"] == number_id]

            out_accounts: list[dict[str, Any]] = []
            for a in accounts:
                nid = a["number_id"]
                cur_assign = self._connection.execute(
                    """SELECT a.*, u.name AS mm_name, u.username AS mm_username
                       FROM whatsapp_number_assignments a
                       JOIN staff_users u ON u.client_id=a.client_id AND u.employee_id=a.employee_id
                       WHERE a.client_id=? AND a.number_id=? AND a.ended_at IS NULL LIMIT 1""",
                    (client_id, nid),
                ).fetchone()
                hist = [
                    dict(h) for h in self._connection.execute(
                        """SELECT a.assignment_id, a.employee_id, u.name AS mm_name, a.started_at, a.ended_at
                           FROM whatsapp_number_assignments a
                           LEFT JOIN staff_users u ON u.client_id=a.client_id AND u.employee_id=a.employee_id
                           WHERE a.client_id=? AND a.number_id=? ORDER BY a.started_at DESC LIMIT 10""",
                        (client_id, nid),
                    ).fetchall()
                ]
                convs_cnt = int(self._connection.execute(
                    "SELECT COUNT(*) FROM whatsapp_conversations WHERE client_id=? AND number_id=?",
                    (client_id, nid),
                ).fetchone()[0])
                unread_cnt = int(self._connection.execute(
                    "SELECT COUNT(*) FROM whatsapp_conversations WHERE client_id=? AND number_id=? AND last_inbound_at IS NOT NULL AND (last_read_at IS NULL OR last_inbound_at > last_read_at)",
                    (client_id, nid),
                ).fetchone()[0])
                msg_row = self._connection.execute(
                    """SELECT SUM(CASE WHEN direction='in' THEN 1 ELSE 0 END) AS in_cnt,
                              SUM(CASE WHEN direction='out' AND source='ai_agent' THEN 1 ELSE 0 END) AS ai_out,
                              SUM(CASE WHEN direction='out' AND source!='ai_agent' THEN 1 ELSE 0 END) AS human_out,
                              SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END) AS fail_cnt,
                              MAX(ts) AS last_ts
                       FROM messages WHERE client_id=? AND number_id=? AND ts>=? AND ts<=?""",
                    (client_id, nid, s_utc, e_utc),
                ).fetchone()
                pend_assist = int(self._connection.execute(
                    "SELECT COUNT(*) FROM whatsapp_assistance_requests WHERE client_id=? AND source_number_id=? AND status='pending'",
                    (client_id, nid),
                ).fetchone()[0]) if self._table_exists("whatsapp_assistance_requests") else 0
                out_accounts.append({
                    "number_id": nid,
                    "label": a.get("label") or nid,
                    "display_phone": a.get("display_phone") or "",
                    "config_status": a.get("status") or "active",
                    "assigned_mm": dict(cur_assign) if cur_assign else None,
                    "assignment_history": hist,
                    "conversation_count": convs_cnt,
                    "unread_conversation_count": unread_cnt,
                    "inbound_messages": int(msg_row["in_cnt"] or 0),
                    "ai_outbound_messages": int(msg_row["ai_out"] or 0),
                    "human_outbound_messages": int(msg_row["human_out"] or 0),
                    "delivery_failures": int(msg_row["fail_cnt"] or 0),
                    "pending_assistance_count": pend_assist,
                    "last_recorded_activity": msg_row["last_ts"],
                })

            unresolved_attr = 0
            if ctx.role == "admin":
                unresolved_attr = int(self._connection.execute(
                    "SELECT COUNT(*) FROM messages WHERE client_id=? AND (number_id='' OR number_id='__unresolved__')",
                    (client_id,),
                ).fetchone()[0])

        return {"accounts": out_accounts, "unresolved_attribution_count": unresolved_attr, "date_range": rng}

    def get_ai_analytics(
        self,
        ctx: AuthContext,
        client_id: str,
        *,
        number_id: str = "",
        provider: str = "",
        model: str = "",
        preset: str = "last_30_days",
        date_from: str = "",
        date_to: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """AI usage, provider/model breakdown, estimated cost & sanitized failures."""
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Unauthorized tenant access.")
        if ctx.role not in ("admin", "marketing_manager"):
            raise PermissionError("Forbidden")
        self.require_v11_schema()

        cur_now = now or datetime.now(timezone.utc)
        rng = self._parse_analytics_range(preset=preset, date_from=date_from, date_to=date_to, now=cur_now)
        s_utc, e_utc = rng["start_utc"], rng["end_utc"]

        where = "client_id=? AND created_at>=? AND created_at<=?"
        params: list[Any] = [client_id, s_utc, e_utc]
        if ctx.role == "marketing_manager":
            if number_id and number_id not in ctx.assigned_number_ids:
                raise PermissionError("Forbidden")
            nids = sorted(ctx.assigned_number_ids)
            if not nids:
                return {"summary": {"total_requests": 0, "successful_requests": 0, "failed_requests": 0, "fallback_attempts": 0, "recovered_failures": 0, "input_tokens": 0, "output_tokens": 0, "cached_input_tokens": 0, "usage_unknown_count": 0, "usage_coverage_pct": None, "estimated_cost_usd_micros": 0, "cost_unknown_pricing_count": 0, "cost_coverage_pct": None, "avg_latency_ms": None}, "cost_disclaimer": "Estimated provider cost — not an invoice or confirmed billing amount.", "providers": [], "failures": [], "date_range": rng}
            ph = ",".join("?" for _ in nids)
            where += f" AND number_id IN ({ph})"
            params.extend(nids)
        if number_id:
            where += " AND number_id=?"
            params.append(number_id)
        if provider:
            where += " AND LOWER(provider)=LOWER(?)"
            params.append(provider)
        if model:
            where += " AND LOWER(model)=LOWER(?)"
            params.append(model)

        with self._lock:
            rows = [dict(r) for r in self._connection.execute(
                f"SELECT * FROM ai_usage_events WHERE {where} ORDER BY created_at DESC",
                tuple(params),
            ).fetchall()]

        total = len(rows)
        succ = sum(1 for r in rows if r["status"] == "success")
        fail = sum(1 for r in rows if r["status"] == "failed")
        fb_att = sum(1 for r in rows if r["is_fallback"])
        rec_fb = sum(1 for r in rows if r["recovered_by_fallback"])
        in_tok = sum(int(r["input_tokens"] or 0) for r in rows if r["input_tokens"] is not None)
        out_tok = sum(int(r["output_tokens"] or 0) for r in rows if r["output_tokens"] is not None)
        cached_tok = sum(int(r["cached_input_tokens"] or 0) for r in rows if r["cached_input_tokens"] is not None)
        usage_unk = sum(1 for r in rows if r["usage_status"] == "unknown")
        usage_cov = round(((total - usage_unk) / total) * 100, 1) if total else None
        est_cost = sum(int(r["estimated_cost_usd_micros"] or 0) for r in rows if r["cost_status"] == "estimated")
        cost_cov_cnt = sum(1 for r in rows if r["cost_status"] == "estimated")
        cost_unk_price = sum(1 for r in rows if r["cost_status"] == "unknown_pricing")
        cost_cov = round((cost_cov_cnt / total) * 100, 1) if total else None
        lats = [int(r["latency_ms"]) for r in rows if r["latency_ms"] is not None]
        avg_lat = round(sum(lats) / len(lats), 1) if lats else None

        by_pm: dict[tuple[str, str], dict[str, Any]] = {}
        failures: list[dict[str, Any]] = []
        for r in rows:
            k = (r["provider"], r["model"] or "(unspecified)")
            b = by_pm.setdefault(k, {
                "provider": r["provider"], "model": r["model"] or "(unspecified)",
                "requests": 0, "success": 0, "failed": 0, "input_tokens": 0, "output_tokens": 0,
                "estimated_cost_usd_micros": None, "unknown_pricing_count": 0, "unknown_usage_count": 0,
            })
            b["requests"] += 1
            if r["status"] == "success":
                b["success"] += 1
            else:
                b["failed"] += 1
                if len(failures) < 50:
                    failures.append({
                        "event_id": r["event_id"], "provider": r["provider"], "model": r["model"],
                        "number_id": r["number_id"], "error_category": r["error_category"] or "other",
                        "safe_error_summary": r["safe_error_summary"], "created_at": r["created_at"],
                    })
            if r["input_tokens"] is not None:
                b["input_tokens"] += int(r["input_tokens"])
            if r["output_tokens"] is not None:
                b["output_tokens"] += int(r["output_tokens"])
            if r["usage_status"] == "unknown":
                b["unknown_usage_count"] += 1
            if r["cost_status"] == "estimated" and r["estimated_cost_usd_micros"] is not None:
                b["estimated_cost_usd_micros"] = (b["estimated_cost_usd_micros"] or 0) + int(r["estimated_cost_usd_micros"])
            elif r["cost_status"] == "unknown_pricing":
                b["unknown_pricing_count"] += 1

        by_day: dict[str, dict[str, Any]] = {}
        for r in rows:
            day_k = (r["created_at"] or "")[:10]
            if day_k:
                d_b = by_day.setdefault(day_k, {"date": day_k, "requests": 0, "failed": 0, "input_tokens": 0, "output_tokens": 0, "estimated_cost_usd_micros": 0})
                d_b["requests"] += 1
                if r["status"] == "failed":
                    d_b["failed"] += 1
                if r["input_tokens"] is not None:
                    d_b["input_tokens"] += int(r["input_tokens"])
                if r["output_tokens"] is not None:
                    d_b["output_tokens"] += int(r["output_tokens"])
                if r["cost_status"] == "estimated" and r["estimated_cost_usd_micros"] is not None:
                    d_b["estimated_cost_usd_micros"] += int(r["estimated_cost_usd_micros"])

        return {
            "summary": {
                "total_requests": total,
                "successful_requests": succ,
                "failed_requests": fail,
                "fallback_attempts": fb_att,
                "recovered_failures": rec_fb,
                "input_tokens": in_tok,
                "output_tokens": out_tok,
                "cached_input_tokens": cached_tok,
                "usage_unknown_count": usage_unk,
                "usage_coverage_pct": usage_cov,
                "estimated_cost_usd_micros": est_cost if cost_cov_cnt > 0 else None,
                "avg_estimated_cost_per_covered_request_usd_micros": round(est_cost / cost_cov_cnt, 2) if cost_cov_cnt > 0 else None,
                "cost_covered_requests": cost_cov_cnt,
                "cost_unknown_pricing_count": cost_unk_price,
                "cost_coverage_pct": cost_cov,
                "avg_latency_ms": avg_lat,
            },
            "cost_disclaimer": "Estimated provider cost — not an invoice or confirmed billing amount.",
            "currency": "USD",
            "providers": list(by_pm.values()),
            "daily_trend": sorted(by_day.values(), key=lambda x: x["date"]),
            "failures": failures,
            "date_range": rng,
        }

    def evaluate_operational_alerts(
        self,
        client_id: str,
        *,
        now: datetime | None = None,
        overdue_verification_hours: int | None = None,
        unresolved_support_hours: int | None = None,
        ai_failure_threshold: int | None = None,
        ai_failure_window_minutes: int | None = None,
    ) -> dict[str, int]:
        """Evaluate 4 approved alert categories idempotently with durable deduplication.

        Time-based thresholds remain disabled unless explicitly configured; deterministic
        inventory conflicts are evaluated immediately.
        """
        from datetime import timedelta

        if not self.has_v11_schema():
            return {"created": 0, "updated": 0, "resolved": 0}
        cur_now = now or datetime.now(timezone.utc)
        now_iso = cur_now.isoformat()

        detected: dict[str, dict[str, Any]] = {}
        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                # 1. Deterministic inventory conflicts (immediate, no arbitrary time threshold)
                conflicts = self._connection.execute(
                    """SELECT clm.claim_id, clm.vehicle_id, clm.lead_id, clm.sale_id, clm.branch_id, yc.status AS yc_status
                       FROM inventory_sale_claims clm
                       LEFT JOIN yard_cars yc ON yc.client_id=clm.client_id AND yc.car_id=REPLACE(clm.vehicle_id, 'yard:', '')
                       WHERE clm.client_id=? AND clm.claim_status='active'
                         AND yc.car_id IS NOT NULL AND LOWER(yc.status)!='sold'""",
                    (client_id,),
                ).fetchall()
                for c in conflicts:
                    dk = f"inv_conflict:{c['vehicle_id']}"
                    bm = self.get_branch_manager_for_branch(client_id, branch_id=c["branch_id"] or "")
                    detected[dk] = {
                        "category": "inventory_conflict",
                        "severity": "critical",
                        "entity_type": "inventory_sale_claim",
                        "entity_id": c["claim_id"],
                        "branch_id": c["branch_id"] or "",
                        "number_id": "",
                        "recipient_employee_id": bm["employee_id"] if bm else "",
                        "title": "Inventory sale claim conflict",
                        "summary": f"Vehicle {c['vehicle_id']} has active sale claim {c['sale_id']} while yard status is '{c['yc_status']}'.",
                        "deep_link": f"/sales?q={c['sale_id']}",
                    }

                # 2. Overdue sale verification (only when threshold configured)
                if overdue_verification_hours is not None and overdue_verification_hours > 0:
                    cutoff = (cur_now - timedelta(hours=overdue_verification_hours)).isoformat()
                    for s in self._connection.execute(
                        "SELECT sale_id, lead_id, branch_id, vehicle_id, created_at FROM sales_conversions WHERE client_id=? AND status='pending_verification' AND created_at<=?",
                        (client_id, cutoff),
                    ).fetchall():
                        dk = f"overdue_ver:{s['sale_id']}"
                        bm = self.get_branch_manager_for_branch(client_id, branch_id=s["branch_id"] or "")
                        detected[dk] = {
                            "category": "overdue_verification",
                            "severity": "warning",
                            "entity_type": "sales_conversion",
                            "entity_id": s["sale_id"],
                            "branch_id": s["branch_id"] or "",
                            "number_id": "",
                            "recipient_employee_id": bm["employee_id"] if bm else "",
                            "title": "Overdue sale verification",
                            "summary": f"Sale {s['sale_id']} ({s['vehicle_id']}) pending verification since {s['created_at'][:16]}.",
                            "deep_link": f"/sales?q={s['sale_id']}",
                        }

                # 3. Unresolved sales support (only when threshold configured)
                if unresolved_support_hours is not None and unresolved_support_hours > 0:
                    cutoff = (cur_now - timedelta(hours=unresolved_support_hours)).isoformat()
                    for r in self._connection.execute(
                        "SELECT request_id, branch_id, status, created_at FROM sales_support_requests WHERE client_id=? AND status IN ('open','in_progress','awaiting_clarification','escalated') AND created_at<=?",
                        (client_id, cutoff),
                    ).fetchall():
                        dk = f"unresolved_sup:{r['request_id']}"
                        bm = self.get_branch_manager_for_branch(client_id, branch_id=r["branch_id"] or "")
                        detected[dk] = {
                            "category": "unresolved_support",
                            "severity": "warning",
                            "entity_type": "sales_support_request",
                            "entity_id": r["request_id"],
                            "branch_id": r["branch_id"] or "",
                            "number_id": "",
                            "recipient_employee_id": bm["employee_id"] if bm else "",
                            "title": "Unresolved support request",
                            "summary": f"Support request {r['request_id']} ({r['status']}) unresolved since {r['created_at'][:16]}.",
                            "deep_link": "/support",
                        }

                # 4. Repeated AI failures (only when threshold configured)
                if ai_failure_threshold is not None and ai_failure_threshold > 0:
                    win_mins = ai_failure_window_minutes or 60
                    cutoff = (cur_now - timedelta(minutes=win_mins)).isoformat()
                    for ar in self._connection.execute(
                        """SELECT number_id, COUNT(*) AS cnt
                           FROM ai_usage_events
                           WHERE client_id=? AND status='failed' AND created_at>=?
                           GROUP BY number_id HAVING COUNT(*) >= ?""",
                        (client_id, cutoff, ai_failure_threshold),
                    ).fetchall():
                        nid = ar["number_id"] or "__tenant__"
                        dk = f"ai_fail:{nid}"
                        mm_emp = ""
                        if ar["number_id"]:
                            asn = self._connection.execute(
                                "SELECT employee_id FROM whatsapp_number_assignments WHERE client_id=? AND number_id=? AND ended_at IS NULL LIMIT 1",
                                (client_id, ar["number_id"]),
                            ).fetchone()
                            if asn:
                                mm_emp = asn["employee_id"]
                        detected[dk] = {
                            "category": "ai_failure",
                            "severity": "critical",
                            "entity_type": "whatsapp_account",
                            "entity_id": nid,
                            "branch_id": "",
                            "number_id": ar["number_id"] or "",
                            "recipient_employee_id": mm_emp,
                            "title": "Repeated AI failures detected",
                            "summary": f"{ar['cnt']} AI failure(s) in last {win_mins}m for account {nid}.",
                            "deep_link": "/ai-analytics",
                        }

                created = updated = resolved = 0
                existing_active = {
                    r["dedupe_key"]: dict(r)
                    for r in self._connection.execute(
                        "SELECT * FROM operational_alerts WHERE client_id=? AND status IN ('active','acknowledged')",
                        (client_id,),
                    ).fetchall()
                }
                for dk, info in detected.items():
                    if dk in existing_active:
                        self._connection.execute(
                            """UPDATE operational_alerts
                               SET last_detected_at=?, occurrence_count=occurrence_count+1,
                                   summary=?, recipient_employee_id=?
                               WHERE client_id=? AND alert_id=?""",
                            (now_iso, info["summary"], info["recipient_employee_id"], client_id, existing_active[dk]["alert_id"]),
                        )
                        updated += 1
                    else:
                        aid = f"opa_{new_id()}"
                        self._connection.execute(
                            """INSERT INTO operational_alerts (
                                client_id, alert_id, category, severity, dedupe_key,
                                entity_type, entity_id, branch_id, number_id, recipient_employee_id,
                                title, summary, deep_link, status, first_detected_at, last_detected_at,
                                occurrence_count
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, 1)""",
                            (
                                client_id, aid, info["category"], info["severity"], dk,
                                info["entity_type"], info["entity_id"], info["branch_id"], info["number_id"],
                                info["recipient_employee_id"], info["title"], info["summary"], info["deep_link"],
                                now_iso, now_iso,
                            ),
                        )
                        created += 1

                for dk, ex in existing_active.items():
                    if dk not in detected:
                        self._connection.execute(
                            "UPDATE operational_alerts SET status='resolved', resolved_at=? WHERE client_id=? AND alert_id=?",
                            (now_iso, client_id, ex["alert_id"]),
                        )
                        resolved += 1

                self._connection.commit()
                return {"created": created, "updated": updated, "resolved": resolved}
            except Exception:
                self._connection.rollback()
                raise

    def list_operational_alerts_scoped(
        self,
        ctx: AuthContext,
        client_id: str,
        *,
        status: str = "",
        category: str = "",
        page: int = 1,
        page_size: int = 25,
    ) -> dict[str, Any]:
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Unauthorized tenant access.")
        self.require_v11_schema()
        where = "client_id=?"
        params: list[Any] = [client_id]
        if ctx.role == "admin":
            pass
        elif ctx.role == "branch_manager":
            where += " AND branch_id=? AND category IN ('overdue_verification','unresolved_support','inventory_conflict')"
            params.append(ctx.branch_id or "")
        elif ctx.role == "marketing_manager":
            nids = sorted(ctx.assigned_number_ids)
            if not nids:
                return {"items": [], "total": 0, "page": 1, "page_size": page_size, "total_pages": 1}
            ph = ",".join("?" for _ in nids)
            where += f" AND category='ai_failure' AND number_id IN ({ph})"
            params.extend(nids)
        else:
            raise PermissionError("Forbidden")

        if status:
            where += " AND status=?"
            params.append(status)
        if category:
            where += " AND category=?"
            params.append(category)

        with self._lock:
            rows = [
                dict(r) for r in self._connection.execute(
                    f"SELECT * FROM operational_alerts WHERE {where} ORDER BY last_detected_at DESC",
                    tuple(params),
                ).fetchall()
            ]
        total = len(rows)
        psize = max(1, min(page_size, 100))
        total_pages = max(1, -(-total // psize))
        cur_page = min(max(page, 1), total_pages)
        return {
            "items": rows[(cur_page - 1) * psize:cur_page * psize],
            "total": total,
            "page": cur_page,
            "page_size": psize,
            "total_pages": total_pages,
        }

    # ── Phase 11: Session revocation & Role-scoped global search ────────────

    @staticmethod
    def _token_hash(token: str) -> str:
        return hashlib.sha256((token or "").encode("utf-8")).hexdigest()

    def revoke_session_token(
        self,
        client_id: str,
        token: str,
        *,
        username: str = "",
        expires_at: str = "",
    ) -> None:
        """Persistently revoke a session/bearer token hash (safe no-op if v12 table absent)."""
        tok = (token or "").strip()
        if not tok:
            return
        with self._lock:
            if not self._table_exists("revoked_sessions"):
                return
            ts = _iso(datetime.now(timezone.utc)) or ""
            exp = expires_at or (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()
            self._connection.execute(
                """INSERT INTO revoked_sessions (
                    token_hash, client_id, username, revoked_at, expires_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (token_hash) DO NOTHING""",
                (self._token_hash(tok), client_id, username, ts, exp),
            )
            self._connection.commit()

    def is_session_revoked(self, token: str) -> bool:
        tok = (token or "").strip()
        if not tok:
            return False
        with self._lock:
            if not self._table_exists("revoked_sessions"):
                return False
            row = self._connection.execute(
                "SELECT 1 FROM revoked_sessions WHERE token_hash=? LIMIT 1",
                (self._token_hash(tok),),
            ).fetchone()
            return row is not None

    @staticmethod
    def _esc_like(value: str) -> str:
        return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

    def global_search_scoped(
        self,
        ctx: AuthContext,
        client_id: str,
        *,
        q: str,
        limit_per_group: int = 8,
    ) -> dict[str, Any]:
        """Role-scoped, tenant-isolated, parameterized global search across canonical records."""
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Unauthorized tenant access.")
        needle = (q or "").strip()
        lim = max(1, min(int(limit_per_group or 8), 25))
        groups: dict[str, list[dict[str, Any]]] = {
            "opportunities": [],
            "customers": [],
            "qualifications": [],
            "conversations": [],
            "vehicles": [],
            "sales": [],
            "followups": [],
            "appointments": [],
            "support_requests": [],
            "employees": [],
            "branches": [],
            "operational_alerts": [],
        }
        if not needle:
            return {"query": "", "groups": groups, "total": 0}

        needle_low = needle.lower()
        like = f"%{self._esc_like(needle_low)}%"

        def _match_text(*vals: Any) -> bool:
            return any(needle_low in str(v or "").lower() for v in vals)

        def _items(res: Any) -> list[dict[str, Any]]:
            return list(res.get("items") or []) if isinstance(res, dict) else list(res or [])

        # 1. Opportunities (all 4 roles have strict scoping via list_sales_opportunities)
        if self.has_v2_schema():
            cust_name_map: dict[str, str] = {}
            with self._lock:
                if self._table_exists("customers"):
                    for cr in self._connection.execute(
                        "SELECT phone, name FROM customers WHERE client_id=? AND name IS NOT NULL",
                        (client_id,),
                    ).fetchall():
                        cust_name_map[str(cr["phone"])] = str(cr["name"])
            for o in _items(self.list_sales_opportunities(ctx, client_id)):
                cname = o.get("customer_name") or cust_name_map.get(str(o.get("phone") or ""), "")
                if _match_text(
                    o.get("lead_id"),
                    o.get("phone"),
                    cname,
                    o.get("requirements_text"),
                    o.get("conversation_summary"),
                    o.get("vehicle_id"),
                    o.get("status"),
                ):
                    groups["opportunities"].append({
                        "id": o.get("lead_id"),
                        "title": cname or o.get("phone") or o.get("lead_id"),
                        "subtitle": f"{o.get('status', '')} · {o.get('priority', '')} · {o.get('branch_id', '')}",
                        "url": f"/opportunities?lead_id={o.get('lead_id')}",
                        "status": o.get("status", ""),
                        "branch_id": o.get("branch_id", ""),
                    })
                    if len(groups["opportunities"]) >= lim:
                        break

        # 2. Customers (Admin only directly; other roles see customers via scoped opportunities/conversations)
        if ctx.role == "admin":
            with self._lock:
                if self._table_exists("customers"):
                    crows = self._connection.execute(
                        """SELECT phone, name, language, last_inbound_at FROM customers
                           WHERE client_id=? AND (LOWER(COALESCE(name,'')) LIKE ? ESCAPE '\\' OR LOWER(phone) LIKE ? ESCAPE '\\')
                           ORDER BY COALESCE(last_inbound_at, created_at) DESC LIMIT ?""",
                        (client_id, like, like, lim),
                    ).fetchall()
                    for r in crows:
                        d = dict(r)
                        groups["customers"].append({
                            "id": d.get("phone"),
                            "title": d.get("name") or d.get("phone"),
                            "subtitle": f"{d.get('phone')} · {d.get('language') or ''}",
                            "url": f"/opportunities?q={d.get('phone')}",
                        })

        # 3. AI Qualifications (Admin + Marketing Manager only)
        if ctx.role in ("admin", "marketing_manager") and self.has_v6_schema():
            for qrow in self.list_conversation_qualifications_scoped(ctx, client_id):
                if _match_text(
                    qrow.get("phone"),
                    qrow.get("customer_name"),
                    qrow.get("temperature"),
                    qrow.get("requirements_summary"),
                    qrow.get("preferred_vehicles"),
                    qrow.get("conversation_summary"),
                ):
                    groups["qualifications"].append({
                        "id": qrow.get("qualification_id"),
                        "title": qrow.get("customer_name") or qrow.get("phone"),
                        "subtitle": f"{qrow.get('temperature', '')} · {qrow.get('qualification_status', '')}",
                        "url": f"/ai-leads?q={qrow.get('phone')}",
                    })
                    if len(groups["qualifications"]) >= lim:
                        break

        # 4. WhatsApp Conversations (Admin + authorized Marketing Manager ONLY; never BM/Exec)
        if ctx.role in ("admin", "marketing_manager") and self.has_v2_schema():
            with self._lock:
                if self._table_exists("whatsapp_conversations"):
                    conv_rows = self._connection.execute(
                        """SELECT wc.conversation_id, wc.number_id, wc.phone,
                                  COALESCE(c.name, '') AS customer_name,
                                  COALESCE(wa.label, wc.number_id) AS number_label
                           FROM whatsapp_conversations wc
                           LEFT JOIN customers c ON c.client_id = wc.client_id AND c.phone = wc.phone
                           LEFT JOIN whatsapp_accounts wa ON wa.client_id = wc.client_id AND wa.number_id = wc.number_id
                           WHERE wc.client_id = ?
                             AND (
                               LOWER(wc.conversation_id) LIKE ? ESCAPE '\\'
                               OR LOWER(wc.phone) LIKE ? ESCAPE '\\'
                               OR LOWER(COALESCE(c.name, '')) LIKE ? ESCAPE '\\'
                               OR LOWER(COALESCE(wa.label, '')) LIKE ? ESCAPE '\\'
                               OR LOWER(wc.number_id) LIKE ? ESCAPE '\\'
                             )
                           ORDER BY COALESCE(wc.last_inbound_at, wc.updated_at, wc.created_at) DESC""",
                        (client_id, like, like, like, like, like),
                    ).fetchall()
                    ho_cache: dict[str, list[dict[str, Any]]] = {}
                    for r in conv_rows:
                        d = dict(r)
                        nid = str(d.get("number_id") or "")
                        allowed = AuthPolicy.can_access_whatsapp_inbox(ctx, client_id, nid)
                        if not allowed and ctx.role == "marketing_manager" and ctx.employee_id:
                            if nid not in ho_cache:
                                ho_cache[nid] = self.list_historical_handovers(client_id, nid, active_only=True)
                            for ho in ho_cache[nid]:
                                if ho.get("to_employee_id") != ctx.employee_id and ho.get("grantee_employee_id") != ctx.employee_id:
                                    continue
                                st = ho.get("scope_type") or ""
                                if st in ("period", "date_range") or (
                                    st == "conversation"
                                    and (
                                        (ho.get("conversation_id") and ho.get("conversation_id") == d.get("conversation_id"))
                                        or (ho.get("phone") and ho.get("phone") == d.get("phone"))
                                    )
                                ):
                                    allowed = True
                                    break
                        if not allowed:
                            continue
                        groups["conversations"].append({
                            "id": d.get("conversation_id"),
                            "title": d.get("customer_name") or d.get("phone"),
                            "subtitle": f"{d.get('phone')} · {d.get('number_label') or nid}",
                            "url": f"/inbox?conversation_id={d.get('conversation_id')}",
                        })
                        if len(groups["conversations"]) >= lim:
                            break

        # 5. Vehicles (yard_cars — role-scoped)
        with self._lock:
            if self._table_exists("yard_cars"):
                v_sql = (
                    "SELECT car_id, make, model, variant, year, branch, branch_id, status "
                    "FROM yard_cars WHERE client_id=? AND ("
                    "LOWER(COALESCE(make,'')) LIKE ? ESCAPE '\\' OR "
                    "LOWER(COALESCE(model,'')) LIKE ? ESCAPE '\\' OR "
                    "LOWER(COALESCE(variant,'')) LIKE ? ESCAPE '\\' OR "
                    "LOWER(COALESCE(car_id,'')) LIKE ? ESCAPE '\\')"
                )
                v_params: list[Any] = [client_id, like, like, like, like]
                if ctx.role in ("branch_manager", "sales_executive"):
                    v_sql += " AND (branch_id=? OR LOWER(COALESCE(branch,''))=LOWER(?))"
                    v_params.extend([ctx.branch_id or "", ctx.branch_name or ctx.branch_id or ""])
                if ctx.role in ("marketing_manager", "sales_executive"):
                    v_sql += " AND LOWER(COALESCE(status,'available'))='available'"
                v_sql += " ORDER BY COALESCE(updated_at, added_at) DESC LIMIT ?"
                v_params.append(lim)
                for vr in self._connection.execute(v_sql, tuple(v_params)).fetchall():
                    vd = dict(vr)
                    groups["vehicles"].append({
                        "id": vd.get("car_id"),
                        "title": f"{vd.get('year') or ''} {vd.get('make') or ''} {vd.get('model') or ''} {vd.get('variant') or ''}".strip(),
                        "subtitle": f"{vd.get('car_id')} · {vd.get('branch') or vd.get('branch_id') or ''} · {vd.get('status')}",
                        "url": f"/stock?q={vd.get('model') or vd.get('car_id')}",
                    })

        # 6. Sales (scoped via list_sales_scoped)
        if self.has_v9_schema():
            try:
                for s in _items(self.list_sales_scoped(ctx, client_id)):
                    if _match_text(s.get("sale_id"), s.get("lead_id"), s.get("vehicle_id"), s.get("customer_name"), s.get("phone"), s.get("verification_status")):
                        groups["sales"].append({
                            "id": s.get("sale_id"),
                            "title": s.get("customer_name") or s.get("sale_id"),
                            "subtitle": f"{s.get('verification_status', '')} · {s.get('vehicle_id', '')}",
                            "url": f"/sales?sale_id={s.get('sale_id')}",
                        })
                        if len(groups["sales"]) >= lim:
                            break
            except PermissionError:
                pass

        # 7. Follow-ups (scoped via list_followups_scoped)
        if self.has_v7_schema():
            try:
                for fup in _items(self.list_followups_scoped(ctx, client_id)):
                    if _match_text(fup.get("followup_id"), fup.get("lead_id"), fup.get("notes"), fup.get("followup_type"), fup.get("status")):
                        groups["followups"].append({
                            "id": fup.get("followup_id"),
                            "title": f"{fup.get('followup_type', 'Follow-up')} · {fup.get('status', '')}",
                            "subtitle": (fup.get("notes") or fup.get("lead_id") or "")[:80],
                            "url": f"/opportunities?lead_id={fup.get('lead_id')}",
                        })
                        if len(groups["followups"]) >= lim:
                            break
            except PermissionError:
                pass

        # 8. Appointments (scoped via list_appointments_scoped)
        if self.has_v7_schema():
            try:
                for apt in _items(self.list_appointments_scoped(ctx, client_id)):
                    if _match_text(apt.get("appointment_id"), apt.get("lead_id"), apt.get("appointment_type"), apt.get("notes"), apt.get("status")):
                        groups["appointments"].append({
                            "id": apt.get("appointment_id"),
                            "title": f"{apt.get('appointment_type', 'Appointment')} · {apt.get('status', '')}",
                            "subtitle": f"{apt.get('scheduled_at', '')} · {apt.get('lead_id', '')}",
                            "url": f"/opportunities?lead_id={apt.get('lead_id')}",
                        })
                        if len(groups["appointments"]) >= lim:
                            break
            except PermissionError:
                pass

        # 9. Support requests (scoped via list_sales_support_requests_scoped)
        if self.has_v8_schema():
            try:
                for sr in _items(self.list_sales_support_requests_scoped(ctx, client_id)):
                    if _match_text(sr.get("request_id"), sr.get("lead_id"), sr.get("subject"), sr.get("description"), sr.get("status")):
                        groups["support_requests"].append({
                            "id": sr.get("request_id"),
                            "title": sr.get("subject") or sr.get("request_type") or sr.get("request_id"),
                            "subtitle": f"{sr.get('status', '')} · {sr.get('lead_id', '')}",
                            "url": f"/support?request_id={sr.get('request_id')}",
                        })
                        if len(groups["support_requests"]) >= lim:
                            break
            except PermissionError:
                pass

        # 10. Employees (Admin: all; BM: own branch only)
        if ctx.role in ("admin", "branch_manager"):
            with self._lock:
                if self._table_exists("staff_users"):
                    e_sql = (
                        "SELECT employee_id, username, name, role, branch_id, showroom, active "
                        "FROM staff_users WHERE client_id=? AND ("
                        "LOWER(COALESCE(name,'')) LIKE ? ESCAPE '\\' OR "
                        "LOWER(COALESCE(username,'')) LIKE ? ESCAPE '\\' OR "
                        "LOWER(COALESCE(employee_id,'')) LIKE ? ESCAPE '\\')"
                    )
                    e_params: list[Any] = [client_id, like, like, like]
                    if ctx.role == "branch_manager":
                        e_sql += " AND (branch_id=? OR LOWER(COALESCE(showroom,''))=LOWER(?))"
                        e_params.extend([ctx.branch_id or "", ctx.branch_name or ctx.branch_id or ""])
                    e_sql += " ORDER BY name ASC LIMIT ?"
                    e_params.append(lim)
                    for er in self._connection.execute(e_sql, tuple(e_params)).fetchall():
                        ed = dict(er)
                        groups["employees"].append({
                            "id": ed.get("employee_id") or ed.get("username"),
                            "title": ed.get("name") or ed.get("username"),
                            "subtitle": f"{ed.get('role')} · {ed.get('branch_id') or ed.get('showroom') or ''}",
                            "url": "/admin/employees" if ctx.role == "admin" else "/branch",
                        })

        # 11. Branches (Admin only)
        if ctx.role == "admin":
            with self._lock:
                if self._table_exists("branches"):
                    brows = self._connection.execute(
                        """SELECT branch_id, name, active FROM branches
                           WHERE client_id=? AND (LOWER(name) LIKE ? ESCAPE '\\' OR LOWER(branch_id) LIKE ? ESCAPE '\\')
                           ORDER BY name ASC LIMIT ?""",
                        (client_id, like, like, lim),
                    ).fetchall()
                    for br in brows:
                        bd = dict(br)
                        groups["branches"].append({
                            "id": bd.get("branch_id"),
                            "title": bd.get("name"),
                            "subtitle": bd.get("branch_id"),
                            "url": f"/admin/branches?branch_id={bd.get('branch_id')}",
                        })

        # 12. Operational alerts (Admin + BM scoped)
        if ctx.role in ("admin", "branch_manager") and self.has_v11_schema():
            try:
                for al in _items(self.list_operational_alerts_scoped(ctx, client_id)):
                    if _match_text(al.get("alert_id"), al.get("title"), al.get("message"), al.get("alert_type"), al.get("status")):
                        groups["operational_alerts"].append({
                            "id": al.get("alert_id"),
                            "title": al.get("title") or al.get("alert_type"),
                            "subtitle": f"{al.get('severity', '')} · {al.get('status', '')}",
                            "url": "/admin/alerts" if ctx.role == "admin" else "/notifications",
                        })
                        if len(groups["operational_alerts"]) >= lim:
                            break
            except PermissionError:
                pass

        total = sum(len(v) for v in groups.values())
        return {"query": needle, "groups": groups, "total": total}

    def acknowledge_operational_alert(
        self, ctx: AuthContext, client_id: str, alert_id: str, *, now: datetime | None = None
    ) -> dict[str, Any]:
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Unauthorized tenant access.")
        self.require_v11_schema()
        ts = _iso(now) or datetime.now(timezone.utc).isoformat()
        with self._lock:
            row = self._connection.execute(
                "SELECT * FROM operational_alerts WHERE client_id=? AND alert_id=?",
                (client_id, alert_id),
            ).fetchone()
            if not row:
                raise ValueError("Operational alert not found.")
            d = dict(row)
            if ctx.role == "admin":
                pass
            elif ctx.role == "branch_manager" and d.get("branch_id") == ctx.branch_id and d["category"] != "ai_failure":
                pass
            elif ctx.role == "marketing_manager" and d["category"] == "ai_failure" and d.get("number_id") in ctx.assigned_number_ids:
                pass
            else:
                raise PermissionError("Forbidden")
            if d["status"] == "active":
                self._connection.execute(
                    "UPDATE operational_alerts SET status='acknowledged', acknowledged_by_employee_id=?, acknowledged_at=? WHERE client_id=? AND alert_id=?",
                    (ctx.employee_id, ts, client_id, alert_id),
                )
                self._connection.execute(
                    """INSERT INTO audit_logs (
                        client_id, audit_id, actor_employee_id, actor_name, actor_role,
                        action, lead_id, vehicle_id, branch_id, previous_value, updated_value, remarks, created_at
                    ) VALUES (?, ?, ?, ?, ?, 'operational_alert.acknowledge', '', '', ?, 'active', 'acknowledged', ?, ?)""",
                    (client_id, f"aud_{new_id()}", ctx.employee_id, ctx.username, ctx.role, d.get("branch_id") or "", alert_id, ts),
                )
                self._connection.commit()
            return dict(
                self._connection.execute(
                    "SELECT * FROM operational_alerts WHERE client_id=? AND alert_id=?",
                    (client_id, alert_id),
                ).fetchone()
            )

    def list_audit_logs_scoped(
        self,
        ctx: AuthContext,
        client_id: str,
        *,
        actor: str = "",
        action: str = "",
        branch_id: str = "",
        date_from: str = "",
        date_to: str = "",
        q: str = "",
        page: int = 1,
        page_size: int = 50,
    ) -> dict[str, Any]:
        """Read-only Admin audit log viewer with sanitized output and pagination."""
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Unauthorized tenant access.")
        if ctx.role != "admin":
            raise PermissionError("Only Admin may view system audit logs.")
        self.require_v2_schema()

        where = "client_id=?"
        params: list[Any] = [client_id]
        if actor.strip():
            where += " AND (LOWER(actor_name) LIKE ? OR actor_employee_id=?)"
            params.extend([f"%{actor.strip().lower()}%", actor.strip()])
        if action.strip():
            where += " AND LOWER(action) LIKE ?"
            params.append(f"%{action.strip().lower()}%")
        if branch_id.strip():
            where += " AND branch_id=?"
            params.append(branch_id.strip())
        if date_from.strip() or date_to.strip():
            rng = self._parse_analytics_range(preset="custom", date_from=date_from, date_to=date_to)
            where += " AND created_at>=? AND created_at<=?"
            params.extend([rng["start_utc"], rng["end_utc"]])

        with self._lock:
            rows = [
                dict(r) for r in self._connection.execute(
                    f"SELECT * FROM audit_logs WHERE {where} ORDER BY created_at DESC LIMIT 2000",
                    tuple(params),
                ).fetchall()
            ]
        needle = q.strip().lower()
        if needle:
            rows = [
                r for r in rows
                if needle in f"{r.get('action','')} {r.get('actor_name','')} {r.get('lead_id','')} {r.get('vehicle_id','')} {r.get('remarks','')}".lower()
            ]
        total = len(rows)
        psize = max(1, min(page_size, 100))
        total_pages = max(1, -(-total // psize))
        cur_page = min(max(page, 1), total_pages)
        return {
            "items": rows[(cur_page - 1) * psize:cur_page * psize],
            "total": total,
            "page": cur_page,
            "page_size": psize,
            "total_pages": total_pages,
        }

    # ── Phase 11: Session revocation & Role-scoped global search ────────────

    @staticmethod
    def _token_hash(token: str) -> str:
        return hashlib.sha256((token or "").encode("utf-8")).hexdigest()

    def revoke_session_token(
        self,
        client_id: str,
        token: str,
        *,
        username: str = "",
        expires_at: str = "",
    ) -> None:
        """Persistently revoke a session/bearer token hash (safe no-op if v12 table absent)."""
        tok = (token or "").strip()
        if not tok:
            return
        with self._lock:
            if not self._table_exists("revoked_sessions"):
                return
            ts = _iso(datetime.now(timezone.utc)) or ""
            exp = expires_at or (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()
            self._connection.execute(
                """INSERT INTO revoked_sessions (
                    token_hash, client_id, username, revoked_at, expires_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (token_hash) DO NOTHING""",
                (self._token_hash(tok), client_id, username, ts, exp),
            )
            self._connection.commit()

    def is_session_revoked(self, token: str) -> bool:
        tok = (token or "").strip()
        if not tok:
            return False
        with self._lock:
            if not self._table_exists("revoked_sessions"):
                return False
            row = self._connection.execute(
                "SELECT 1 FROM revoked_sessions WHERE token_hash=? LIMIT 1",
                (self._token_hash(tok),),
            ).fetchone()
            return row is not None

    @staticmethod
    def _esc_like(value: str) -> str:
        return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

    def global_search_scoped(
        self,
        ctx: AuthContext,
        client_id: str,
        *,
        q: str,
        limit_per_group: int = 8,
    ) -> dict[str, Any]:
        """Role-scoped, tenant-isolated, parameterized global search across canonical records."""
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            raise PermissionError("Unauthorized tenant access.")
        needle = (q or "").strip()
        lim = max(1, min(int(limit_per_group or 8), 25))
        groups: dict[str, list[dict[str, Any]]] = {
            "opportunities": [],
            "customers": [],
            "qualifications": [],
            "conversations": [],
            "vehicles": [],
            "sales": [],
            "followups": [],
            "appointments": [],
            "support_requests": [],
            "employees": [],
            "branches": [],
            "operational_alerts": [],
        }
        if not needle:
            return {"query": "", "groups": groups, "total": 0}

        needle_low = needle.lower()
        like = f"%{self._esc_like(needle_low)}%"

        def _match_text(*vals: Any) -> bool:
            return any(needle_low in str(v or "").lower() for v in vals)

        def _items(res: Any) -> list[dict[str, Any]]:
            return list(res.get("items") or []) if isinstance(res, dict) else list(res or [])

        # 1. Opportunities (all 4 roles have strict scoping via list_sales_opportunities)
        if self.has_v2_schema():
            cust_name_map: dict[str, str] = {}
            with self._lock:
                if self._table_exists("customers"):
                    for cr in self._connection.execute(
                        "SELECT phone, name FROM customers WHERE client_id=? AND name IS NOT NULL",
                        (client_id,),
                    ).fetchall():
                        cust_name_map[str(cr["phone"])] = str(cr["name"])
            for o in _items(self.list_sales_opportunities(ctx, client_id)):
                cname = o.get("customer_name") or cust_name_map.get(str(o.get("phone") or ""), "")
                if _match_text(
                    o.get("lead_id"),
                    o.get("phone"),
                    cname,
                    o.get("requirements_text"),
                    o.get("conversation_summary"),
                    o.get("vehicle_id"),
                    o.get("status"),
                ):
                    groups["opportunities"].append({
                        "id": o.get("lead_id"),
                        "title": cname or o.get("phone") or o.get("lead_id"),
                        "subtitle": f"{o.get('status', '')} · {o.get('priority', '')} · {o.get('branch_id', '')}",
                        "url": f"/opportunities?lead_id={o.get('lead_id')}",
                        "status": o.get("status", ""),
                        "branch_id": o.get("branch_id", ""),
                    })
                    if len(groups["opportunities"]) >= lim:
                        break

        # 2. Customers (Admin only directly; other roles see customers via scoped opportunities/conversations)
        if ctx.role == "admin":
            with self._lock:
                if self._table_exists("customers"):
                    crows = self._connection.execute(
                        """SELECT phone, name, language, last_inbound_at FROM customers
                           WHERE client_id=? AND (LOWER(COALESCE(name,'')) LIKE ? ESCAPE '\\' OR LOWER(phone) LIKE ? ESCAPE '\\')
                           ORDER BY COALESCE(last_inbound_at, created_at) DESC LIMIT ?""",
                        (client_id, like, like, lim),
                    ).fetchall()
                    for r in crows:
                        d = dict(r)
                        groups["customers"].append({
                            "id": d.get("phone"),
                            "title": d.get("name") or d.get("phone"),
                            "subtitle": f"{d.get('phone')} · {d.get('language') or ''}",
                            "url": f"/opportunities?q={d.get('phone')}",
                        })

        # 3. AI Qualifications (Admin + Marketing Manager only)
        if ctx.role in ("admin", "marketing_manager") and self.has_v6_schema():
            for qrow in self.list_conversation_qualifications_scoped(ctx, client_id):
                if _match_text(
                    qrow.get("phone"),
                    qrow.get("customer_name"),
                    qrow.get("temperature"),
                    qrow.get("requirements_summary"),
                    qrow.get("preferred_vehicles"),
                    qrow.get("conversation_summary"),
                ):
                    groups["qualifications"].append({
                        "id": qrow.get("qualification_id"),
                        "title": qrow.get("customer_name") or qrow.get("phone"),
                        "subtitle": f"{qrow.get('temperature', '')} · {qrow.get('qualification_status', '')}",
                        "url": f"/ai-leads?q={qrow.get('phone')}",
                    })
                    if len(groups["qualifications"]) >= lim:
                        break

        # 4. WhatsApp Conversations (Admin + authorized Marketing Manager ONLY; never BM/Exec)
        if ctx.role in ("admin", "marketing_manager") and self.has_v2_schema():
            with self._lock:
                if self._table_exists("whatsapp_conversations"):
                    conv_rows = self._connection.execute(
                        """SELECT wc.conversation_id, wc.number_id, wc.phone,
                                  COALESCE(c.name, '') AS customer_name,
                                  COALESCE(wa.label, wc.number_id) AS number_label
                           FROM whatsapp_conversations wc
                           LEFT JOIN customers c ON c.client_id = wc.client_id AND c.phone = wc.phone
                           LEFT JOIN whatsapp_accounts wa ON wa.client_id = wc.client_id AND wa.number_id = wc.number_id
                           WHERE wc.client_id = ?
                             AND (
                               LOWER(wc.conversation_id) LIKE ? ESCAPE '\\'
                               OR LOWER(wc.phone) LIKE ? ESCAPE '\\'
                               OR LOWER(COALESCE(c.name, '')) LIKE ? ESCAPE '\\'
                               OR LOWER(COALESCE(wa.label, '')) LIKE ? ESCAPE '\\'
                               OR LOWER(wc.number_id) LIKE ? ESCAPE '\\'
                             )
                           ORDER BY COALESCE(wc.last_inbound_at, wc.updated_at, wc.created_at) DESC""",
                        (client_id, like, like, like, like, like),
                    ).fetchall()
                    ho_cache: dict[str, list[dict[str, Any]]] = {}
                    for r in conv_rows:
                        d = dict(r)
                        nid = str(d.get("number_id") or "")
                        allowed = AuthPolicy.can_access_whatsapp_inbox(ctx, client_id, nid)
                        if not allowed and ctx.role == "marketing_manager" and ctx.employee_id:
                            if nid not in ho_cache:
                                ho_cache[nid] = self.list_historical_handovers(client_id, nid, active_only=True)
                            for ho in ho_cache[nid]:
                                if ho.get("to_employee_id") != ctx.employee_id and ho.get("grantee_employee_id") != ctx.employee_id:
                                    continue
                                st = ho.get("scope_type") or ""
                                if st in ("period", "date_range") or (
                                    st == "conversation"
                                    and (
                                        (ho.get("conversation_id") and ho.get("conversation_id") == d.get("conversation_id"))
                                        or (ho.get("phone") and ho.get("phone") == d.get("phone"))
                                    )
                                ):
                                    allowed = True
                                    break
                        if not allowed:
                            continue
                        groups["conversations"].append({
                            "id": d.get("conversation_id"),
                            "title": d.get("customer_name") or d.get("phone"),
                            "subtitle": f"{d.get('phone')} · {d.get('number_label') or nid}",
                            "url": f"/inbox?conversation_id={d.get('conversation_id')}",
                        })
                        if len(groups["conversations"]) >= lim:
                            break

        # 5. Vehicles (yard_cars — role-scoped)
        with self._lock:
            if self._table_exists("yard_cars"):
                v_sql = (
                    "SELECT car_id, make, model, variant, year, branch, branch_id, status "
                    "FROM yard_cars WHERE client_id=? AND ("
                    "LOWER(COALESCE(make,'')) LIKE ? ESCAPE '\\' OR "
                    "LOWER(COALESCE(model,'')) LIKE ? ESCAPE '\\' OR "
                    "LOWER(COALESCE(variant,'')) LIKE ? ESCAPE '\\' OR "
                    "LOWER(COALESCE(car_id,'')) LIKE ? ESCAPE '\\')"
                )
                v_params: list[Any] = [client_id, like, like, like, like]
                if ctx.role in ("branch_manager", "sales_executive"):
                    v_sql += " AND (branch_id=? OR LOWER(COALESCE(branch,''))=LOWER(?))"
                    v_params.extend([ctx.branch_id or "", ctx.branch_name or ctx.branch_id or ""])
                if ctx.role in ("marketing_manager", "sales_executive"):
                    v_sql += " AND LOWER(COALESCE(status,'available'))='available'"
                v_sql += " ORDER BY COALESCE(updated_at, added_at) DESC LIMIT ?"
                v_params.append(lim)
                for vr in self._connection.execute(v_sql, tuple(v_params)).fetchall():
                    vd = dict(vr)
                    groups["vehicles"].append({
                        "id": vd.get("car_id"),
                        "title": f"{vd.get('year') or ''} {vd.get('make') or ''} {vd.get('model') or ''} {vd.get('variant') or ''}".strip(),
                        "subtitle": f"{vd.get('car_id')} · {vd.get('branch') or vd.get('branch_id') or ''} · {vd.get('status')}",
                        "url": f"/stock?q={vd.get('model') or vd.get('car_id')}",
                    })

        # 6. Sales (scoped via list_sales_scoped)
        if self.has_v9_schema():
            try:
                for s in _items(self.list_sales_scoped(ctx, client_id)):
                    if _match_text(s.get("sale_id"), s.get("lead_id"), s.get("vehicle_id"), s.get("customer_name"), s.get("phone"), s.get("verification_status")):
                        groups["sales"].append({
                            "id": s.get("sale_id"),
                            "title": s.get("customer_name") or s.get("sale_id"),
                            "subtitle": f"{s.get('verification_status', '')} · {s.get('vehicle_id', '')}",
                            "url": f"/sales?sale_id={s.get('sale_id')}",
                        })
                        if len(groups["sales"]) >= lim:
                            break
            except PermissionError:
                pass

        # 7. Follow-ups (scoped via list_followups_scoped)
        if self.has_v7_schema():
            try:
                for fup in _items(self.list_followups_scoped(ctx, client_id)):
                    if _match_text(fup.get("followup_id"), fup.get("lead_id"), fup.get("notes"), fup.get("followup_type"), fup.get("status")):
                        groups["followups"].append({
                            "id": fup.get("followup_id"),
                            "title": f"{fup.get('followup_type', 'Follow-up')} · {fup.get('status', '')}",
                            "subtitle": (fup.get("notes") or fup.get("lead_id") or "")[:80],
                            "url": f"/opportunities?lead_id={fup.get('lead_id')}",
                        })
                        if len(groups["followups"]) >= lim:
                            break
            except PermissionError:
                pass

        # 8. Appointments (scoped via list_appointments_scoped)
        if self.has_v7_schema():
            try:
                for apt in _items(self.list_appointments_scoped(ctx, client_id)):
                    if _match_text(apt.get("appointment_id"), apt.get("lead_id"), apt.get("appointment_type"), apt.get("notes"), apt.get("status")):
                        groups["appointments"].append({
                            "id": apt.get("appointment_id"),
                            "title": f"{apt.get('appointment_type', 'Appointment')} · {apt.get('status', '')}",
                            "subtitle": f"{apt.get('scheduled_at', '')} · {apt.get('lead_id', '')}",
                            "url": f"/opportunities?lead_id={apt.get('lead_id')}",
                        })
                        if len(groups["appointments"]) >= lim:
                            break
            except PermissionError:
                pass

        # 9. Support requests (scoped via list_sales_support_requests_scoped)
        if self.has_v8_schema():
            try:
                for sr in _items(self.list_sales_support_requests_scoped(ctx, client_id)):
                    if _match_text(sr.get("request_id"), sr.get("lead_id"), sr.get("subject"), sr.get("description"), sr.get("status")):
                        groups["support_requests"].append({
                            "id": sr.get("request_id"),
                            "title": sr.get("subject") or sr.get("request_type") or sr.get("request_id"),
                            "subtitle": f"{sr.get('status', '')} · {sr.get('lead_id', '')}",
                            "url": f"/support?request_id={sr.get('request_id')}",
                        })
                        if len(groups["support_requests"]) >= lim:
                            break
            except PermissionError:
                pass

        # 10. Employees (Admin: all; BM: own branch only)
        if ctx.role in ("admin", "branch_manager"):
            with self._lock:
                if self._table_exists("staff_users"):
                    e_sql = (
                        "SELECT employee_id, username, name, role, branch_id, showroom, active "
                        "FROM staff_users WHERE client_id=? AND ("
                        "LOWER(COALESCE(name,'')) LIKE ? ESCAPE '\\' OR "
                        "LOWER(COALESCE(username,'')) LIKE ? ESCAPE '\\' OR "
                        "LOWER(COALESCE(employee_id,'')) LIKE ? ESCAPE '\\')"
                    )
                    e_params: list[Any] = [client_id, like, like, like]
                    if ctx.role == "branch_manager":
                        e_sql += " AND (branch_id=? OR LOWER(COALESCE(showroom,''))=LOWER(?))"
                        e_params.extend([ctx.branch_id or "", ctx.branch_name or ctx.branch_id or ""])
                    e_sql += " ORDER BY name ASC LIMIT ?"
                    e_params.append(lim)
                    for er in self._connection.execute(e_sql, tuple(e_params)).fetchall():
                        ed = dict(er)
                        groups["employees"].append({
                            "id": ed.get("employee_id") or ed.get("username"),
                            "title": ed.get("name") or ed.get("username"),
                            "subtitle": f"{ed.get('role')} · {ed.get('branch_id') or ed.get('showroom') or ''}",
                            "url": "/admin/employees" if ctx.role == "admin" else "/branch",
                        })

        # 11. Branches (Admin only)
        if ctx.role == "admin":
            with self._lock:
                if self._table_exists("branches"):
                    brows = self._connection.execute(
                        """SELECT branch_id, name, active FROM branches
                           WHERE client_id=? AND (LOWER(name) LIKE ? ESCAPE '\\' OR LOWER(branch_id) LIKE ? ESCAPE '\\')
                           ORDER BY name ASC LIMIT ?""",
                        (client_id, like, like, lim),
                    ).fetchall()
                    for br in brows:
                        bd = dict(br)
                        groups["branches"].append({
                            "id": bd.get("branch_id"),
                            "title": bd.get("name"),
                            "subtitle": bd.get("branch_id"),
                            "url": f"/admin/branches?branch_id={bd.get('branch_id')}",
                        })

        # 12. Operational alerts (Admin + BM scoped)
        if ctx.role in ("admin", "branch_manager") and self.has_v11_schema():
            try:
                for al in _items(self.list_operational_alerts_scoped(ctx, client_id)):
                    if _match_text(al.get("alert_id"), al.get("title"), al.get("message"), al.get("alert_type"), al.get("status")):
                        groups["operational_alerts"].append({
                            "id": al.get("alert_id"),
                            "title": al.get("title") or al.get("alert_type"),
                            "subtitle": f"{al.get('severity', '')} · {al.get('status', '')}",
                            "url": "/admin/alerts" if ctx.role == "admin" else "/notifications",
                        })
                        if len(groups["operational_alerts"]) >= lim:
                            break
            except PermissionError:
                pass

        total = sum(len(v) for v in groups.values())
        return {"query": needle, "groups": groups, "total": total}
