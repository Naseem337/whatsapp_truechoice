"""PostgreSQL repository implementation (Stage 12.4).

Inherits shared query/CRM logic from SQLiteRepository/SQLiteV2Mixin via
PgConnectionAdapter while overriding concurrency-critical paths with native
PostgreSQL transactions, advisory locks, and RETURNING clauses. Never falls
back to SQLite.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from threading import RLock
from typing import Any

from app.dashboard.authz import UNRESOLVED_NUMBER_ID, AuthContext, AuthPolicy, normalize_role
from app.storage.models import Customer, Message, StaffUser, YardCar, new_id
from app.storage.pg_migrations import PG_MIGRATION_V1_VERSION
from app.storage.pg_pool import PgConflictError, PgConnectionAdapter, PgPoolManager
from app.storage.sqlite_repo import EventCallback, SQLiteRepository
from app.storage.sqlite_repo_v2 import DuplicateOpportunityError


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).isoformat() if dt.tzinfo else dt.replace(tzinfo=timezone.utc).isoformat()


def _parse_dt(val: str | None) -> datetime | None:
    if not val:
        return None
    dt = datetime.fromisoformat(val)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _stable_id(prefix: str, *parts: str) -> str:
    return f"{prefix}_{hashlib.sha256(':'.join(parts).encode()).hexdigest()[:16]}"


class PostgresRepository(SQLiteRepository):
    """PostgreSQL-backed repository implementing the full Repository contract."""

    def __init__(
        self,
        dsn: str,
        *,
        on_event: EventCallback | None = None,
        lead_key_secret: str | None = None,
        lead_key_fn: Callable[[str], str] | None = None,
        min_size: int = 1,
        max_size: int = 5,
    ) -> None:
        self._pool = PgPoolManager(dsn, min_size=min_size, max_size=max_size)
        self._connection = PgConnectionAdapter(self._pool)  # type: ignore[assignment]
        self._lock = RLock()
        self._on_event: EventCallback | None = on_event
        if lead_key_fn is not None:
            self._lead_key_fn: Callable[[str], str] | None = lead_key_fn
        elif lead_key_secret is not None:
            self._lead_key_fn = lambda phone: hmac.new(
                lead_key_secret.encode(), phone.encode(), hashlib.sha256
            ).hexdigest()[:16]
        else:
            self._lead_key_fn = None

    def ping(self) -> bool:
        return self._pool.ping()

    def schema_version(self) -> int:
        with self._pool.connection() as conn:
            exists = conn.execute(
                "SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name='pg_schema_migrations' LIMIT 1"
            ).fetchone()
            if not exists:
                return 0
            row = conn.execute("SELECT COALESCE(MAX(version), 0) AS ver FROM pg_schema_migrations").fetchone()
            return int(row["ver"] or 0) if row else 0

    def require_schema(self, expected: int = PG_MIGRATION_V1_VERSION) -> None:
        ver = self.schema_version()
        if ver < expected:
            raise RuntimeError(f"Unsupported PostgreSQL schema version {ver}; expected >= {expected}.")

    def close(self) -> None:
        self._connection.close()
        self._pool.close()

    def backup_to(self, *args: Any, **kwargs: Any) -> Any:
        raise NotImplementedError("SQLite file backup is not supported on PostgreSQL; use pg_dump.")

    def _table_exists(self, table: str) -> bool:
        with self._pool.connection() as conn:
            row = conn.execute(
                "SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name=%s LIMIT 1",
                (table,),
            ).fetchone()
            return row is not None

    def _table_has_col(self, table: str, col: str) -> bool:
        with self._pool.connection() as conn:
            row = conn.execute(
                "SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name=%s AND column_name=%s LIMIT 1",
                (table, col),
            ).fetchone()
            return row is not None

    def has_v2_schema(self) -> bool:
        return self.schema_version() >= PG_MIGRATION_V1_VERSION

    def has_v3_schema(self) -> bool:
        return self.schema_version() >= PG_MIGRATION_V1_VERSION

    def has_v4_schema(self) -> bool:
        return self.schema_version() >= PG_MIGRATION_V1_VERSION

    def has_v5_schema(self) -> bool:
        return self.schema_version() >= PG_MIGRATION_V1_VERSION

    def has_v6_schema(self) -> bool:
        return self.schema_version() >= PG_MIGRATION_V1_VERSION

    def has_v7_schema(self) -> bool:
        return self.schema_version() >= PG_MIGRATION_V1_VERSION

    def has_v8_schema(self) -> bool:
        return self.schema_version() >= PG_MIGRATION_V1_VERSION

    def has_v9_schema(self) -> bool:
        return self.schema_version() >= PG_MIGRATION_V1_VERSION

    def has_v10_schema(self) -> bool:
        return self.schema_version() >= PG_MIGRATION_V1_VERSION

    def has_v11_schema(self) -> bool:
        return self.schema_version() >= PG_MIGRATION_V1_VERSION

    def has_v12_schema(self) -> bool:
        return self.schema_version() >= PG_MIGRATION_V1_VERSION

    def add_message(self, message: Message) -> None:
        ts_str = _iso(message.ts) or ""
        inserted = False
        seq_val: int | None = None
        media_id = message.meta.get("media_id") if message.meta else None
        history_read = 1 if (message.meta and message.meta.get("history_read")) else 0
        eff_nid = message.number_id or (str(message.meta.get("number_id") or "") if message.meta else "")
        conv_id = message.conversation_id or (
            _stable_id("conv", message.client_id, eff_nid, message.phone) if eff_nid else ""
        )
        attr_status = (
            message.number_attribution_status
            if (message.number_attribution_status != "unresolved" or not eff_nid)
            else "resolved"
        )
        with self._lock:
            row = self._connection.execute(
                """INSERT INTO messages (
                    client_id, id, phone, direction, text, ts, source, alert_id, meta,
                    status, wa_id, sender, error, media_id, history_read,
                    number_id, conversation_id, number_attribution_status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (client_id, id) DO NOTHING
                RETURNING (((ctid::text::point)[0])::bigint * 65536 + ((ctid::text::point)[1])::bigint) AS seq""",
                (
                    message.client_id, message.id, message.phone, message.direction, message.text,
                    ts_str, message.source, message.alert_id,
                    json.dumps(message.meta, separators=(",", ":")),
                    message.status, message.wa_id, message.sender, message.error,
                    media_id, history_read,
                    eff_nid, conv_id, attr_status,
                ),
            ).fetchone()
            if row is not None:
                inserted = True
                seq_val = int(row["seq"])
                message.seq = seq_val
                self._connection.execute(
                    """INSERT INTO customers (client_id, phone, created_at, language, consent, bot_paused)
                    VALUES (?, ?, ?, 'en', 0, 0) ON CONFLICT (client_id, phone) DO NOTHING""",
                    (message.client_id, message.phone, ts_str),
                )
                column = "last_inbound_at" if message.direction == "in" else "last_outbound_at"
                self._connection.execute(
                    f"UPDATE customers SET {column}=CASE WHEN {column} IS NULL OR {column}<? "
                    f"THEN ? ELSE {column} END WHERE client_id=? AND phone=?",
                    (ts_str, ts_str, message.client_id, message.phone),
                )
                if message.is_human_staff:
                    self._connection.execute(
                        "UPDATE customers SET last_read_at=CASE WHEN last_read_at IS NULL OR last_read_at<? "
                        "THEN ? ELSE last_read_at END WHERE client_id=? AND phone=?",
                        (ts_str, ts_str, message.client_id, message.phone),
                    )
            self._connection.commit()
        if inserted:
            self._emit(message.client_id, "message.created", {
                "phone": message.phone, "message_id": message.id, "seq": seq_val,
                "direction": message.direction, "origin": message.origin,
            })

    # ── Branches ──────────────────────────────────────────────────────────

    def ensure_branch(self, client_id: str, name: str, *, is_main: bool = False) -> dict[str, Any]:
        branch_name = (name or "").strip()
        if not branch_name:
            raise ValueError("Branch name is required.")
        branch_id = _stable_id("br", client_id, branch_name.lower())
        ts = _iso(datetime.now(timezone.utc)) or ""
        with self._pool.transaction() as conn:
            conn.execute(
                """INSERT INTO branches (client_id, branch_id, name, is_main, active, created_at, updated_at)
                   VALUES (%s, %s, %s, %s, 1, %s, %s)
                   ON CONFLICT (client_id, branch_id) DO UPDATE SET name=EXCLUDED.name, updated_at=EXCLUDED.updated_at""",
                (client_id, branch_id, branch_name, 1 if is_main else 0, ts, ts),
            )
            row = conn.execute(
                "SELECT * FROM branches WHERE client_id=%s AND branch_id=%s",
                (client_id, branch_id),
            ).fetchone()
            return dict(row)

    def list_branches(self, client_id: str, *, active_only: bool = True) -> list[dict[str, Any]]:
        sql = "SELECT * FROM branches WHERE client_id=%s"
        if active_only:
            sql += " AND active=1"
        sql += " ORDER BY is_main DESC, name ASC"
        with self._pool.connection() as conn:
            return [dict(r) for r in conn.execute(sql, (client_id,)).fetchall()]

    # ── Staff & Auth State ────────────────────────────────────────────────

    def save_staff(self, user: StaffUser) -> None:
        emp_id = user.employee_id or _stable_id("emp", user.client_id, user.username)
        branch_id = user.branch_id or (_stable_id("br", user.client_id, user.showroom.lower()) if user.showroom else "")
        ts = _iso(user.created_at) or _iso(datetime.now(timezone.utc)) or ""
        with self._pool.transaction() as conn:
            conn.execute(
                """INSERT INTO staff_users (
                    client_id, username, name, created_at, role, pin_hash, showroom, active,
                    phone, employee_id, branch_id, requires_branch_assignment, auth_version
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (client_id, username) DO UPDATE SET
                    name=EXCLUDED.name, role=EXCLUDED.role, pin_hash=EXCLUDED.pin_hash,
                    showroom=EXCLUDED.showroom, active=EXCLUDED.active, phone=EXCLUDED.phone,
                    employee_id=EXCLUDED.employee_id, branch_id=EXCLUDED.branch_id,
                    requires_branch_assignment=EXCLUDED.requires_branch_assignment""",
                (
                    user.client_id, user.username, user.name, ts, user.role, user.pin_hash,
                    user.showroom, 1 if user.active else 0, user.phone, emp_id, branch_id,
                    1 if user.requires_branch_assignment else 0, int(user.auth_version or 1),
                ),
            )

    def _staff_from_row(self, r: dict[str, Any]) -> StaffUser:
        return StaffUser(
            client_id=r["client_id"],
            username=r["username"],
            name=r["name"],
            created_at=_parse_dt(r["created_at"]) or datetime.now(timezone.utc),
            role=r["role"],
            pin_hash=r["pin_hash"],
            showroom=r["showroom"],
            active=bool(r["active"]),
            phone=r["phone"],
            employee_id=r["employee_id"],
            branch_id=r["branch_id"],
            requires_branch_assignment=bool(r["requires_branch_assignment"]),
            auth_version=int(r["auth_version"] or 1),
        )

    def get_staff(self, client_id: str, username: str) -> StaffUser | None:
        with self._pool.connection() as conn:
            row = conn.execute(
                "SELECT * FROM staff_users WHERE client_id=%s AND username=%s",
                (client_id, username),
            ).fetchone()
            return self._staff_from_row(dict(row)) if row else None

    def get_auth_version(self, client_id: str, username: str) -> int:
        with self._pool.connection() as conn:
            row = conn.execute(
                "SELECT auth_version FROM staff_users WHERE client_id=%s AND username=%s",
                (client_id, username),
            ).fetchone()
            return int(row["auth_version"] or 1) if row else 1

    def bump_auth_version(self, client_id: str, username: str) -> int:
        with self._pool.transaction() as conn:
            row = conn.execute(
                """UPDATE staff_users SET auth_version = COALESCE(auth_version, 1) + 1
                   WHERE client_id=%s AND username=%s RETURNING auth_version""",
                (client_id, username),
            ).fetchone()
            return int(row["auth_version"]) if row else 1

    # ── Session Revocation ────────────────────────────────────────────────

    @staticmethod
    def _token_hash(token: str) -> str:
        return hashlib.sha256((token or "").encode("utf-8")).hexdigest()

    def revoke_session_token(
        self, client_id: str, token: str, *, username: str = "", expires_at: str = ""
    ) -> None:
        tok = (token or "").strip()
        if not tok:
            return
        ts = _iso(datetime.now(timezone.utc)) or ""
        exp = expires_at or _iso(datetime.now(timezone.utc) + timedelta(days=7)) or ""
        with self._pool.transaction() as conn:
            conn.execute(
                """INSERT INTO revoked_sessions (token_hash, client_id, username, revoked_at, expires_at)
                   VALUES (%s, %s, %s, %s, %s) ON CONFLICT (token_hash) DO NOTHING""",
                (self._token_hash(tok), client_id, username, ts, exp),
            )

    def is_session_revoked(self, token: str) -> bool:
        tok = (token or "").strip()
        if not tok:
            return False
        with self._pool.connection() as conn:
            row = conn.execute(
                "SELECT 1 FROM revoked_sessions WHERE token_hash=%s LIMIT 1",
                (self._token_hash(tok),),
            ).fetchone()
            return row is not None

    # ── WhatsApp Accounts & Assignment Periods ────────────────────────────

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
        ts = _iso(datetime.now(timezone.utc)) or ""
        with self._pool.transaction() as conn:
            conn.execute(
                """INSERT INTO whatsapp_accounts (
                    client_id, number_id, phone_number_id, display_phone, label, branch_id, status, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (client_id, number_id) DO UPDATE SET
                    phone_number_id=EXCLUDED.phone_number_id, display_phone=EXCLUDED.display_phone,
                    label=EXCLUDED.label, branch_id=EXCLUDED.branch_id, status=EXCLUDED.status, updated_at=EXCLUDED.updated_at""",
                (client_id, number_id, phone_number_id or number_id, display_phone, label, branch_id, status, ts, ts),
            )
            row = conn.execute(
                "SELECT * FROM whatsapp_accounts WHERE client_id=%s AND number_id=%s",
                (client_id, number_id),
            ).fetchone()
            return dict(row)

    def assign_whatsapp_number_strict(
        self,
        ctx: AuthContext,
        client_id: str,
        number_id: str,
        target_username: str,
        *,
        allow_historical_handover: bool = False,
        at: datetime | None = None,
    ) -> dict[str, Any]:
        if not AuthPolicy.can_access_tenant(ctx, client_id) or ctx.role != "admin":
            raise PermissionError("Only Admin may assign WhatsApp numbers.")
        ts = _iso(at or datetime.now(timezone.utc)) or ""
        with self._pool.transaction() as conn:
            # Lock the WhatsApp account row to serialize concurrent assignments on the same number
            wa = conn.execute(
                "SELECT * FROM whatsapp_accounts WHERE client_id=%s AND number_id=%s FOR UPDATE",
                (client_id, number_id),
            ).fetchone()
            if not wa:
                raise ValueError(f"WhatsApp account {number_id!r} not found.")
            staff = conn.execute(
                "SELECT * FROM staff_users WHERE client_id=%s AND username=%s FOR UPDATE",
                (client_id, target_username),
            ).fetchone()
            if not staff or not staff["active"] or normalize_role(staff["role"]) != "marketing_manager":
                raise ValueError("Target user must be an active marketing_manager.")
            emp_id = staff["employee_id"]
            conn.execute(
                "UPDATE whatsapp_number_assignments SET ended_at=%s WHERE client_id=%s AND number_id=%s AND ended_at IS NULL",
                (ts, client_id, number_id),
            )
            assign_id = f"waa_{new_id()}"
            conn.execute(
                """INSERT INTO whatsapp_number_assignments (
                    client_id, assignment_id, number_id, employee_id, username,
                    authorized_by_employee_id, started_at, ended_at, allow_historical_handover
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, NULL, %s)""",
                (
                    client_id, assign_id, number_id, emp_id, target_username,
                    ctx.employee_id, ts, 1 if allow_historical_handover else 0,
                ),
            )
            conn.execute(
                "UPDATE staff_users SET auth_version = COALESCE(auth_version, 1) + 1 WHERE client_id=%s AND username=%s",
                (client_id, target_username),
            )
            row = conn.execute(
                "SELECT * FROM whatsapp_number_assignments WHERE client_id=%s AND assignment_id=%s",
                (client_id, assign_id),
            ).fetchone()
            return dict(row)

    def list_whatsapp_assignment_periods(self, client_id: str, number_id: str | None = None) -> list[dict[str, Any]]:
        with self._pool.connection() as conn:
            if number_id:
                rows = conn.execute(
                    "SELECT * FROM whatsapp_number_assignments WHERE client_id=%s AND number_id=%s ORDER BY started_at DESC",
                    (client_id, number_id),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM whatsapp_number_assignments WHERE client_id=%s ORDER BY started_at DESC",
                    (client_id,),
                ).fetchall()
            return [dict(r) for r in rows]

    # ── Customers, Conversations & Messages ───────────────────────────────

    def save_customer(self, customer: Customer) -> None:
        cust_id = _stable_id("cust", customer.client_id, customer.phone)
        with self._pool.transaction() as conn:
            conn.execute(
                """INSERT INTO customers (
                    client_id, phone, created_at, name, language, consent, consent_at, consent_source,
                    consent_recorded_by, opted_out_at, bot_paused, paused_at, paused_reason,
                    last_inbound_at, last_outbound_at, number_id, customer_id
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (client_id, phone) DO UPDATE SET
                    name=EXCLUDED.name, language=EXCLUDED.language, consent=EXCLUDED.consent,
                    last_inbound_at=EXCLUDED.last_inbound_at, last_outbound_at=EXCLUDED.last_outbound_at,
                    number_id=EXCLUDED.number_id""",
                (
                    customer.client_id, customer.phone, _iso(customer.created_at), customer.name,
                    customer.language, 1 if customer.consent else 0, _iso(customer.consent_at),
                    customer.consent_source, customer.consent_recorded_by, _iso(customer.opted_out_at),
                    1 if customer.bot_paused else 0, _iso(customer.paused_at), customer.paused_reason,
                    _iso(customer.last_inbound_at), _iso(customer.last_outbound_at),
                    customer.number_id, cust_id,
                ),
            )

    def get_customer(self, client_id: str, phone: str) -> Customer | None:
        with self._pool.connection() as conn:
            r = conn.execute(
                "SELECT * FROM customers WHERE client_id=%s AND phone=%s",
                (client_id, phone),
            ).fetchone()
            if not r:
                return None
            return Customer(
                client_id=r["client_id"],
                phone=r["phone"],
                created_at=_parse_dt(r["created_at"]) or datetime.now(timezone.utc),
                name=r["name"],
                language=r["language"],
                consent=bool(r["consent"]),
                consent_at=_parse_dt(r["consent_at"]),
                consent_source=r["consent_source"],
                consent_recorded_by=r["consent_recorded_by"],
                opted_out_at=_parse_dt(r["opted_out_at"]),
                bot_paused=bool(r["bot_paused"]),
                paused_at=_parse_dt(r["paused_at"]),
                paused_reason=r["paused_reason"],
                last_inbound_at=_parse_dt(r["last_inbound_at"]),
                last_outbound_at=_parse_dt(r["last_outbound_at"]),
                number_id=r["number_id"],
            )

    def get_or_create_conversation(
        self, client_id: str, number_id: str, phone: str, now: datetime
    ) -> dict[str, Any]:
        if not number_id or number_id == UNRESOLVED_NUMBER_ID:
            raise ValueError(f"Invalid number_id for conversation: {number_id!r}")
        ts = _iso(now) or ""
        conv_id = _stable_id("conv", client_id, number_id, phone)
        cust_id = _stable_id("cust", client_id, phone)
        with self._pool.transaction() as conn:
            conn.execute(
                """INSERT INTO whatsapp_conversations (
                    client_id, conversation_id, number_id, customer_id, phone,
                    attribution_status, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, 'resolved', %s, %s)
                ON CONFLICT (client_id, number_id, phone) DO NOTHING""",
                (client_id, conv_id, number_id, cust_id, phone, ts, ts),
            )
            row = conn.execute(
                "SELECT * FROM whatsapp_conversations WHERE client_id=%s AND number_id=%s AND phone=%s",
                (client_id, number_id, phone),
            ).fetchone()
            return dict(row)

    # ── Opportunities & Duplicate Prevention ──────────────────────────────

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
        priority: str = "cold",
        status: str = "new_enquiry",
        requirements_text: str = "",
        conversation_summary: str = "",
        notes: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        lead_id = f"opp_{new_id()}"
        ts = _iso(now or datetime.now(timezone.utc)) or ""
        cust_id = _stable_id("cust", client_id, phone)
        with self._pool.transaction() as conn:
            resolved_branch_id = branch_id
            if branch_id:
                brow = conn.execute(
                    "SELECT branch_id FROM branches WHERE client_id=%s AND (branch_id=%s OR LOWER(name)=LOWER(%s)) LIMIT 1",
                    (client_id, branch_id, branch_id),
                ).fetchone()
                if brow:
                    resolved_branch_id = brow["branch_id"]
            if vehicle_id:
                # Serialize concurrent opportunity creations for the same (client, customer, vehicle)
                lock_key = int(hashlib.sha256(f"{client_id}:{cust_id}:{vehicle_id}".encode()).hexdigest()[:15], 16)
                conn.execute("SELECT pg_advisory_xact_lock(%s)", (lock_key,))
                dup = conn.execute(
                    """SELECT lead_id FROM sales_opportunities
                       WHERE client_id=%s AND customer_id=%s AND vehicle_id=%s
                         AND status NOT IN ('closed_lost', 'closed_won', 'cancelled')
                       LIMIT 1""",
                    (client_id, cust_id, vehicle_id),
                ).fetchone()
                if dup:
                    raise DuplicateOpportunityError(
                        "An active sales opportunity for this customer and vehicle already exists."
                    )
            try:
                conn.execute(
                    """INSERT INTO sales_opportunities (
                        client_id, lead_id, customer_id, phone, conversation_id, source_number_id,
                        vehicle_id, original_branch_id, branch_id, original_mm_employee_id,
                        priority, status, requirements_text, conversation_summary, notes, created_at, updated_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    (
                        client_id, lead_id, cust_id, phone, conversation_id, source_number_id,
                        vehicle_id, resolved_branch_id, resolved_branch_id, original_mm_employee_id,
                        priority, status, requirements_text, conversation_summary, notes, ts, ts,
                    ),
                )
            except PgConflictError as exc:
                raise DuplicateOpportunityError(
                    "An active sales opportunity for this customer and vehicle already exists."
                ) from exc
            row = conn.execute(
                "SELECT * FROM sales_opportunities WHERE client_id=%s AND lead_id=%s",
                (client_id, lead_id),
            ).fetchone()
            return dict(row)

    def get_sales_opportunity(self, client_id: str, lead_id: str, *, ctx: AuthContext | None = None) -> dict[str, Any] | None:
        with self._pool.connection() as conn:
            row = conn.execute(
                "SELECT * FROM sales_opportunities WHERE client_id=%s AND lead_id=%s",
                (client_id, lead_id),
            ).fetchone()
        if not row:
            return None
        d = dict(row)
        if ctx is not None and not AuthPolicy.can_view_lead(ctx, d):
            raise PermissionError("Not authorized to view this opportunity.")
        return d

    def list_sales_opportunities(self, ctx: AuthContext, client_id: str) -> list[dict[str, Any]]:
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            return []
        with self._pool.connection() as conn:
            rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM sales_opportunities WHERE client_id=%s ORDER BY created_at DESC",
                    (client_id,),
                ).fetchall()
            ]
        return [r for r in rows if AuthPolicy.can_view_lead(ctx, r)]

    # ── Inventory & Canonical Sale Claims ─────────────────────────────────

    def save_yard_car(self, car: YardCar) -> None:
        """Full upsert, like SQLiteRepository.save_yard_car (sale, reservation and plate fields included),
        plus the stable branch_id that Postgres queries use."""
        br_id = _stable_id("br", car.client_id, car.branch.lower()) if car.branch else ""
        with self._pool.transaction() as conn:
            conn.execute(
                """INSERT INTO yard_cars (
                    client_id, car_id, branch, branch_id, make, model, variant, year, fuel,
                    transmission, km_driven, color, owners, body_type, price, status, added_by, added_at, updated_at,
                    sold_to_lead_key, sold_price, sold_at, sold_by,
                    reserved_for_lead_key, reserved_at, reserved_until, reserved_by,
                    reservation_extensions, reg_no
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                          %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (client_id, car_id) DO UPDATE SET
                    branch=EXCLUDED.branch, branch_id=EXCLUDED.branch_id, make=EXCLUDED.make, model=EXCLUDED.model,
                    variant=EXCLUDED.variant, year=EXCLUDED.year, fuel=EXCLUDED.fuel,
                    transmission=EXCLUDED.transmission, km_driven=EXCLUDED.km_driven, color=EXCLUDED.color,
                    owners=EXCLUDED.owners, body_type=EXCLUDED.body_type, price=EXCLUDED.price,
                    status=EXCLUDED.status, updated_at=EXCLUDED.updated_at,
                    sold_to_lead_key=EXCLUDED.sold_to_lead_key, sold_price=EXCLUDED.sold_price,
                    sold_at=EXCLUDED.sold_at, sold_by=EXCLUDED.sold_by,
                    reserved_for_lead_key=EXCLUDED.reserved_for_lead_key, reserved_at=EXCLUDED.reserved_at,
                    reserved_until=EXCLUDED.reserved_until, reserved_by=EXCLUDED.reserved_by,
                    reservation_extensions=EXCLUDED.reservation_extensions, reg_no=EXCLUDED.reg_no""",
                (
                    car.client_id, car.car_id, car.branch, br_id, car.make, car.model, car.variant,
                    car.year, car.fuel, car.transmission, car.km_driven, car.color, car.owners,
                    car.body_type, car.price, car.status, car.added_by,
                    _iso(car.added_at), _iso(car.updated_at or car.added_at),
                    car.sold_to_lead_key, car.sold_price, _iso(car.sold_at), car.sold_by,
                    car.reserved_for_lead_key, _iso(car.reserved_at), _iso(car.reserved_until), car.reserved_by,
                    car.reservation_extensions, car.reg_no,
                ),
            )

    def get_yard_car(self, client_id: str, car_id: str) -> YardCar | None:
        with self._pool.connection() as conn:
            row = conn.execute(
                "SELECT * FROM yard_cars WHERE client_id=%s AND car_id=%s",
                (client_id, car_id),
            ).fetchone()
            return self._yard_car(row) if row else None

    def submit_canonical_sale(
        self,
        ctx: AuthContext,
        client_id: str,
        lead_id: str,
        *,
        vehicle_id: str = "",
        sale_date: str = "",
        actual_sale_amount_paise: int | None = None,
        external_reference: str = "",
        notes: str = "",
        replacement_reason: str = "",
        idempotency_key: str = "",
        runtime_inventory: Any = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        eff_now = now or datetime.now(timezone.utc)
        eff_date = sale_date or (_iso(eff_now) or "")[:10]
        eff_vid = vehicle_id
        if not eff_vid:
            opp = self.get_sales_opportunity(ctx, client_id, lead_id)
            eff_vid = (opp or {}).get("vehicle_id") or ""
        try:
            return super().submit_canonical_sale(
                ctx,
                client_id,
                lead_id,
                vehicle_id=eff_vid,
                sale_date=eff_date,
                actual_sale_amount_paise=actual_sale_amount_paise,
                external_reference=external_reference,
                notes=notes,
                replacement_reason=replacement_reason,
                idempotency_key=idempotency_key,
                runtime_inventory=runtime_inventory,
                now=eff_now,
            )
        except ValueError as exc:
            msg = str(exc).lower()
            if "available" in msg or "sold" in msg or "claimed" in msg or "concurrent" in msg:
                raise PgConflictError(str(exc)) from exc
            raise

    # ── Notifications & Deduplication ─────────────────────────────────────

    def create_notification(
        self,
        client_id: str,
        *,
        recipient_employee_id: str,
        kind: str,
        title: str,
        body: str,
        entity_type: str = "",
        entity_id: str = "",
        dedupe_key: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any] | None:
        ts = _iso(now or datetime.now(timezone.utc)) or ""
        nid = f"ntf_{new_id()}"
        with self._pool.transaction() as conn:
            if dedupe_key:
                lock_key = int(hashlib.sha256(f"{client_id}:{recipient_employee_id}:{kind}:{dedupe_key}".encode()).hexdigest()[:15], 16)
                conn.execute("SELECT pg_advisory_xact_lock(%s)", (lock_key,))
                existing = conn.execute(
                    """SELECT * FROM notifications
                       WHERE client_id=%s AND recipient_employee_id=%s AND kind=%s AND entity_type=%s AND entity_id=%s
                       LIMIT 1""",
                    (client_id, recipient_employee_id, kind, entity_type, entity_id),
                ).fetchone()
                if existing:
                    return dict(existing)
            conn.execute(
                """INSERT INTO notifications (
                    client_id, notification_id, recipient_employee_id, kind, title, body,
                    entity_type, entity_id, is_read, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 0, %s)""",
                (client_id, nid, recipient_employee_id, kind, title, body, entity_type, entity_id, ts),
            )
            row = conn.execute(
                "SELECT * FROM notifications WHERE client_id=%s AND notification_id=%s",
                (client_id, nid),
            ).fetchone()
            return dict(row)

    def list_notifications_scoped(self, ctx: AuthContext, client_id: str) -> list[dict[str, Any]]:
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            return []
        with self._pool.connection() as conn:
            if ctx.role == "admin":
                rows = conn.execute(
                    "SELECT * FROM notifications WHERE client_id=%s ORDER BY created_at DESC",
                    (client_id,),
                ).fetchall()
            elif ctx.employee_id:
                rows = conn.execute(
                    "SELECT * FROM notifications WHERE client_id=%s AND recipient_employee_id=%s ORDER BY created_at DESC",
                    (client_id, ctx.employee_id),
                ).fetchall()
            else:
                return []
            return [dict(r) for r in rows]

    def mark_notification_read(self, ctx: AuthContext, client_id: str, notification_id: str) -> bool:
        if not AuthPolicy.can_access_tenant(ctx, client_id):
            return False
        with self._pool.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM notifications WHERE client_id=%s AND notification_id=%s",
                (client_id, notification_id),
            ).fetchone()
            if not row or not AuthPolicy.can_view_notification(ctx, dict(row)):
                raise PermissionError("Not authorized to update this notification.")
            conn.execute(
                "UPDATE notifications SET is_read=1 WHERE client_id=%s AND notification_id=%s",
                (client_id, notification_id),
            )
            return True
