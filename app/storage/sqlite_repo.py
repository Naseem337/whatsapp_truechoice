"""SQLite implementation of the storage Repository protocol."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import sqlite3
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import RLock
from typing import Any, Literal

from app.storage.models import (
    HUMAN_OUTBOUND_SOURCES,
    MESSAGE_STATUS_RANK,
    AlertLog,
    AlertStatus,
    ConsentSource,
    Customer,
    DeletionReport,
    Enquiry,
    EnquiryStatus,
    Lead,
    LeadActivity,
    LeadRequirement,
    LeadStatus,
    Message,
    MessageStatus,
    PendingAction,
    Rating,
    Requirement,
    RequirementStatus,
    StaffUser,
    YardCar,
    new_id,
)
from app.storage.repository import NotFound
from app.storage.sqlite_repo_v2 import SQLiteV2Mixin

log = logging.getLogger(__name__)
EventCallback = Callable[[str, str, dict[str, Any]], None]


_SCHEMA = """
CREATE TABLE IF NOT EXISTS customers (
    client_id TEXT NOT NULL,
    phone TEXT NOT NULL,
    created_at TEXT NOT NULL,
    name TEXT,
    language TEXT NOT NULL,
    consent INTEGER NOT NULL,
    consent_at TEXT,
    consent_source TEXT,
    consent_recorded_by TEXT,
    opted_out_at TEXT,
    bot_paused INTEGER NOT NULL,
    paused_at TEXT,
    paused_reason TEXT,
    last_inbound_at TEXT,
    last_outbound_at TEXT,
    last_read_at TEXT,
    number_id TEXT,
    PRIMARY KEY (client_id, phone)
);
CREATE TABLE IF NOT EXISTS messages (
    client_id TEXT NOT NULL,
    id TEXT NOT NULL,
    phone TEXT NOT NULL,
    direction TEXT NOT NULL,
    text TEXT NOT NULL,
    ts TEXT NOT NULL,
    source TEXT NOT NULL,
    alert_id TEXT,
    meta TEXT NOT NULL,
    status TEXT,
    wa_id TEXT,
    sender TEXT,
    error TEXT,
    media_id TEXT,
    history_read INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (client_id, id)
);
CREATE INDEX IF NOT EXISTS messages_by_customer
    ON messages (client_id, phone, ts DESC);
CREATE TABLE IF NOT EXISTS pending_actions (
    client_id TEXT NOT NULL,
    phone TEXT NOT NULL,
    tool TEXT NOT NULL,
    args TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (client_id, phone)
);
CREATE TABLE IF NOT EXISTS enquiries (
    client_id TEXT NOT NULL,
    id TEXT NOT NULL,
    phone TEXT NOT NULL,
    created_at TEXT NOT NULL,
    name TEXT,
    interest TEXT,
    budget INTEGER,
    notes TEXT,
    status TEXT NOT NULL,
    source TEXT NOT NULL,
    updated_at TEXT,
    PRIMARY KEY (client_id, id)
);
CREATE INDEX IF NOT EXISTS enquiries_by_client_date ON enquiries (client_id, created_at DESC);
CREATE TABLE IF NOT EXISTS ratings (
    client_id TEXT NOT NULL,
    phone TEXT NOT NULL,
    temp TEXT NOT NULL,
    reason TEXT NOT NULL,
    source TEXT NOT NULL,
    showroom TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT,
    updated_by TEXT,
    assigned_to TEXT,
    stage TEXT NOT NULL DEFAULT 'new',
    follow_up_at TEXT,
    last_call_at TEXT,
    PRIMARY KEY (client_id, phone)
);
CREATE TABLE IF NOT EXISTS staff_users (
    client_id TEXT NOT NULL,
    username TEXT NOT NULL,
    name TEXT NOT NULL,
    role TEXT NOT NULL,
    pin_hash TEXT NOT NULL,
    showroom TEXT,
    active INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (client_id, username)
);
CREATE TABLE IF NOT EXISTS lead_activity (
    client_id TEXT NOT NULL,
    id TEXT NOT NULL,
    phone TEXT NOT NULL,
    kind TEXT NOT NULL,
    by TEXT NOT NULL,
    text TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT,
    PRIMARY KEY (client_id, id)
);
CREATE INDEX IF NOT EXISTS lead_activity_by_phone ON lead_activity (client_id, phone, created_at DESC);
CREATE TABLE IF NOT EXISTS leads (
    client_id TEXT NOT NULL,
    id TEXT NOT NULL,
    phone TEXT NOT NULL,
    name TEXT,
    source TEXT NOT NULL,
    created_by TEXT NOT NULL,
    consent_at TEXT,
    status TEXT NOT NULL,
    stage TEXT NOT NULL,
    requirement TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT,
    PRIMARY KEY (client_id, id)
);
CREATE INDEX IF NOT EXISTS leads_by_phone ON leads (client_id, phone, created_at DESC);
CREATE TABLE IF NOT EXISTS requirements (
    client_id TEXT NOT NULL,
    id TEXT NOT NULL,
    phone TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    budget_max INTEGER,
    min_year INTEGER,
    make TEXT,
    model TEXT,
    fuel TEXT,
    max_km INTEGER,
    notes TEXT,
    status TEXT NOT NULL,
    source TEXT NOT NULL,
    unanswered_alerts INTEGER NOT NULL,
    still_looking_sent_at TEXT,
    last_near_match_at TEXT,
    updated_at TEXT,
    PRIMARY KEY (client_id, id)
);
CREATE INDEX IF NOT EXISTS requirements_by_client_date
    ON requirements (client_id, created_at DESC);
CREATE TABLE IF NOT EXISTS seen_cars (
    client_id TEXT NOT NULL,
    car_id TEXT NOT NULL,
    first_seen_at TEXT NOT NULL,
    PRIMARY KEY (client_id, car_id)
);
CREATE TABLE IF NOT EXISTS sold_registrations (
    client_id TEXT NOT NULL,
    registration TEXT NOT NULL,
    sale_id TEXT NOT NULL,
    sold_to_lead_key TEXT NOT NULL DEFAULT '',
    sold_at TEXT NOT NULL,
    PRIMARY KEY (client_id, registration)
);
CREATE TABLE IF NOT EXISTS export_audit_logs (
    client_id TEXT NOT NULL,
    id TEXT NOT NULL,
    username TEXT NOT NULL,
    role TEXT NOT NULL,
    what TEXT NOT NULL,
    fmt TEXT NOT NULL,
    filters TEXT NOT NULL,
    row_count INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (client_id, id)
);
CREATE TABLE IF NOT EXISTS alerts (
    client_id TEXT NOT NULL,
    phone TEXT NOT NULL,
    car_id TEXT NOT NULL,
    requirement_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    created_at TEXT NOT NULL,
    status TEXT NOT NULL,
    batch_id TEXT,
    wa_message_id TEXT,
    reason TEXT,
    updated_at TEXT,
    PRIMARY KEY (client_id, phone, car_id)
);
CREATE INDEX IF NOT EXISTS alerts_by_client_date ON alerts (client_id, created_at DESC);
CREATE TABLE IF NOT EXISTS counters (
    client_id TEXT NOT NULL,
    name TEXT NOT NULL,
    day TEXT NOT NULL,
    value INTEGER NOT NULL,
    PRIMARY KEY (client_id, name, day)
);
CREATE TABLE IF NOT EXISTS cached_media (
    client_id TEXT NOT NULL,
    key TEXT NOT NULL,
    media_id TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    PRIMARY KEY (client_id, key)
);
CREATE TABLE IF NOT EXISTS processed_events (
    client_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    processed_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    PRIMARY KEY (client_id, event_id)
);
CREATE TABLE IF NOT EXISTS client_settings (
    client_id TEXT NOT NULL,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (client_id, key)
);
CREATE TABLE IF NOT EXISTS yard_cars (
    client_id TEXT NOT NULL,
    car_id TEXT NOT NULL,
    branch TEXT NOT NULL,
    make TEXT NOT NULL,
    model TEXT NOT NULL,
    variant TEXT NOT NULL DEFAULT '',
    year INTEGER NOT NULL,
    fuel TEXT NOT NULL,
    transmission TEXT NOT NULL DEFAULT '',
    km_driven INTEGER NOT NULL DEFAULT 0,
    color TEXT NOT NULL DEFAULT '',
    owners INTEGER NOT NULL DEFAULT 1,
    price INTEGER NOT NULL,
    body_type TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'available',
    added_by TEXT NOT NULL,
    added_at TEXT NOT NULL,
    updated_at TEXT,
    PRIMARY KEY (client_id, car_id)
);
CREATE TABLE IF NOT EXISTS sold_registrations (
    client_id TEXT NOT NULL,
    registration TEXT NOT NULL,
    sale_id TEXT NOT NULL,
    sold_to_lead_key TEXT NOT NULL DEFAULT '',
    sold_at TEXT NOT NULL,
    PRIMARY KEY (client_id, registration)
);
CREATE TABLE IF NOT EXISTS export_audit_logs (
    client_id TEXT NOT NULL,
    id TEXT NOT NULL,
    username TEXT NOT NULL,
    role TEXT NOT NULL,
    what TEXT NOT NULL,
    fmt TEXT NOT NULL,
    filters TEXT NOT NULL,
    row_count INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (client_id, id)
);
CREATE TABLE IF NOT EXISTS login_attempts (
    username TEXT NOT NULL,
    ip TEXT NOT NULL,
    failed_count INTEGER NOT NULL DEFAULT 0,
    locked_until REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (username, ip)
);
"""


def _dt(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Repository datetimes must be timezone-aware")
    return value.astimezone(timezone.utc).isoformat()


def _read_dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value is not None else None


class SQLiteRepository(SQLiteV2Mixin):
    """Tenant-scoped SQLite storage with atomic alert, counter and dedupe writes."""

    def __init__(
        self,
        database: str | Path,
        *,
        on_event: EventCallback | None = None,
        lead_key_secret: str | None = None,
        lead_key_fn: Callable[[str], str] | None = None,
    ) -> None:
        self._database = str(database)
        if (
            os.environ.get("PYTEST_CURRENT_TEST")
            and os.environ.get("ALLOW_DEFAULT_SQLITE_IN_TESTS") != "1"
            and self._database != ":memory:"
            and "mode=memory" not in self._database
        ):
            default_db = (Path(__file__).resolve().parents[2] / "data" / "app.sqlite3").resolve()
            try:
                if Path(self._database).resolve() == default_db:
                    raise RuntimeError(
                        "Refusing to open default data/app.sqlite3 inside pytest; use an isolated tmp_path database."
                    )
            except OSError:
                pass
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
        self._connection = sqlite3.connect(self._database, check_same_thread=False)
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA busy_timeout = 5000")
        self._connection.execute("PRAGMA foreign_keys = ON")
        self._connection.execute("PRAGMA temp_store = MEMORY")
        if self._database != ":memory:" and "mode=memory" not in self._database:
            self._connection.execute("PRAGMA journal_mode = WAL")
            self._connection.execute("PRAGMA synchronous = NORMAL")
        self._migrate_old_leads_table()
        self._connection.executescript(_SCHEMA)
        self._migrate_ratings_table()
        self._migrate_inbox_columns()
        self._connection.commit()

    def set_event_listener(self, listener: EventCallback | None) -> None:
        self._on_event = listener

    def set_lead_key_fn(self, key_fn: Callable[[str], str] | None) -> None:
        self._lead_key_fn = key_fn

    def _emit(self, client_id: str, event: str, payload: dict[str, Any]) -> None:
        listener = self._on_event
        if listener is None:
            return
        try:
            listener(client_id, event, payload)
        except Exception:
            log.exception("Event listener failed on %s for %s", event, client_id)

    def _migrate_old_leads_table(self) -> None:
        """Before 2026-10-20 the chat visit/test-drive requests lived in a `leads` table. They are
        enquiries now, and `leads` holds yard-visitor alert leads (staff LEAD command)."""
        columns = {row[1] for row in self._connection.execute("PRAGMA table_info(leads)")}
        exists = self._connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='enquiries'").fetchone()
        if "interest" in columns and not exists:
            self._connection.execute("ALTER TABLE leads RENAME TO enquiries")
            self._connection.execute("DROP INDEX IF EXISTS leads_by_client_date")
            self._connection.commit()

    def _migrate_ratings_table(self) -> None:
        """Ratings made before the dashboard (2026-10-31) lack the sales-work and forwarding columns."""
        columns = {row[1] for row in self._connection.execute("PRAGMA table_info(ratings)")}
        for name, ddl in (("assigned_to", "TEXT"), ("stage", "TEXT NOT NULL DEFAULT 'new'"),
                          ("follow_up_at", "TEXT"), ("last_call_at", "TEXT"),
                          ("forwarded_at", "TEXT"), ("forwarded_by", "TEXT"),
                          ("forward_note", "TEXT NOT NULL DEFAULT ''"),
                          ("forward_type", "TEXT NOT NULL DEFAULT ''"),
                          ("accepted_by", "TEXT"), ("accepted_at", "TEXT"),
                          ("lead_key", "TEXT NOT NULL DEFAULT ''"),
                          ("call_attempts", "INTEGER NOT NULL DEFAULT 0"),
                          ("next_retry_at", "TEXT"),
                          ("tried_calling_sent_at", "TEXT"),
                          ("sold_car_id", "TEXT NOT NULL DEFAULT ''"),
                          ("sold_reg", "TEXT NOT NULL DEFAULT ''"),
                          ("sale_id", "TEXT NOT NULL DEFAULT ''")):
            if name not in columns:
                self._connection.execute(f"ALTER TABLE ratings ADD COLUMN {name} {ddl}")
        req_cols = {row[1] for row in self._connection.execute("PRAGMA table_info(requirements)")}
        if "closed_by_sale_id" not in req_cols:
            self._connection.execute("ALTER TABLE requirements ADD COLUMN closed_by_sale_id TEXT NOT NULL DEFAULT ''")
        yard_cols = {row[1] for row in self._connection.execute("PRAGMA table_info(yard_cars)")}
        for name, ddl in (
            ("sold_to_lead_key", "TEXT NOT NULL DEFAULT ''"),
            ("sold_price", "INTEGER"),
            ("sold_at", "TEXT"),
            ("sold_by", "TEXT"),
            ("reserved_for_lead_key", "TEXT NOT NULL DEFAULT ''"),
            ("reserved_at", "TEXT"),
            ("reserved_until", "TEXT"),
            ("reserved_by", "TEXT"),
            ("reservation_extensions", "INTEGER NOT NULL DEFAULT 0"),
            ("reg_no", "TEXT NOT NULL DEFAULT ''"),
        ):
            if name not in yard_cols:
                self._connection.execute(f"ALTER TABLE yard_cars ADD COLUMN {name} {ddl}")
        for idx_sql in (
            "CREATE INDEX IF NOT EXISTS ratings_by_lead_key ON ratings (client_id, lead_key)",
            "CREATE INDEX IF NOT EXISTS ratings_by_stage_temp ON ratings (client_id, stage, temp)",
            "CREATE INDEX IF NOT EXISTS ratings_by_assigned ON ratings (client_id, assigned_to)",
            "CREATE INDEX IF NOT EXISTS ratings_by_showroom ON ratings (client_id, showroom)",
            "CREATE INDEX IF NOT EXISTS ratings_by_created ON ratings (client_id, created_at)",
        ):
            self._connection.execute(idx_sql)
        self._connection.commit()

    def _migrate_inbox_columns(self) -> None:
        """Add Coexistence inbox columns and performance indexes to older SQLite databases without losing data."""
        cust_cols = {row[1] for row in self._connection.execute("PRAGMA table_info(customers)")}
        for name, ddl in (("last_read_at", "TEXT"), ("number_id", "TEXT")):
            if name not in cust_cols:
                self._connection.execute(f"ALTER TABLE customers ADD COLUMN {name} {ddl}")
        msg_cols = {row[1] for row in self._connection.execute("PRAGMA table_info(messages)")}
        added_media_id = False
        added_history_read = False
        for name, ddl in (
            ("status", "TEXT"),
            ("wa_id", "TEXT"),
            ("sender", "TEXT"),
            ("error", "TEXT"),
            ("media_id", "TEXT"),
            ("history_read", "INTEGER NOT NULL DEFAULT 0"),
        ):
            if name not in msg_cols:
                self._connection.execute(f"ALTER TABLE messages ADD COLUMN {name} {ddl}")
                if name == "media_id":
                    added_media_id = True
                elif name == "history_read":
                    added_history_read = True
        if added_media_id:
            self._connection.execute(
                "UPDATE messages SET media_id = json_extract(meta, '$.media_id') "
                "WHERE media_id IS NULL AND meta IS NOT NULL AND json_valid(meta) "
                "AND json_extract(meta, '$.media_id') IS NOT NULL "
                "AND json_extract(meta, '$.media_id') != ''"
            )
        if added_history_read:
            self._connection.execute(
                "UPDATE messages SET history_read = 1 "
                "WHERE history_read = 0 AND meta IS NOT NULL AND json_valid(meta) "
                "AND COALESCE(json_extract(meta, '$.history_read'), 0) != 0"
            )
        act_cols = {row[1] for row in self._connection.execute("PRAGMA table_info(lead_activity)")}
        if "updated_at" not in act_cols:
            self._connection.execute("ALTER TABLE lead_activity ADD COLUMN updated_at TEXT")

        staff_cols = {row[1] for row in self._connection.execute("PRAGMA table_info(staff_users)")}
        for name, ddl in (
            ("phone", "TEXT"),
            ("department", "TEXT NOT NULL DEFAULT ''"),
            ("reports_to", "TEXT"),
            ("assigned_branches", "TEXT NOT NULL DEFAULT '[]'"),
            ("role_label", "TEXT NOT NULL DEFAULT ''"),
            ("allowed_sections", "TEXT NOT NULL DEFAULT '[]'"),
            ("capabilities", "TEXT NOT NULL DEFAULT '[]'"),
        ):
            if name not in staff_cols:
                self._connection.execute(f"ALTER TABLE staff_users ADD COLUMN {name} {ddl}")

        self._connection.executescript("""
            CREATE INDEX IF NOT EXISTS messages_by_wa_id ON messages (client_id, wa_id);
            CREATE INDEX IF NOT EXISTS messages_by_client_ts ON messages (client_id, ts DESC);
            CREATE INDEX IF NOT EXISTS messages_by_media_id ON messages (client_id, media_id) WHERE media_id IS NOT NULL;
            CREATE INDEX IF NOT EXISTS messages_by_cust_dir_ts ON messages (client_id, phone, direction, history_read, ts DESC);
            CREATE INDEX IF NOT EXISTS customers_by_paused ON customers (client_id, bot_paused, paused_at DESC);
            CREATE INDEX IF NOT EXISTS ratings_by_client_updated ON ratings (client_id, COALESCE(updated_at, created_at) DESC);
            CREATE INDEX IF NOT EXISTS leads_by_client_status ON leads (client_id, status, created_at DESC);
            CREATE INDEX IF NOT EXISTS enquiries_by_phone ON enquiries (client_id, phone, created_at DESC);
            CREATE INDEX IF NOT EXISTS requirements_by_phone_status ON requirements (client_id, phone, status, created_at DESC);
            CREATE INDEX IF NOT EXISTS alerts_by_phone_date ON alerts (client_id, phone, created_at DESC);
            CREATE INDEX IF NOT EXISTS lead_activity_by_kind ON lead_activity (client_id, kind, created_at DESC);
            CREATE INDEX IF NOT EXISTS processed_events_by_expiry ON processed_events (client_id, expires_at);
        """)

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    def backup_to(self, destination: str | Path) -> Path:
        """Create a transactionally consistent online backup (including committed WAL frames)."""
        import os
        import tempfile

        dest = Path(destination)
        dest.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".tmp", dir=str(dest.parent))
        os.close(fd)
        tmp_path = Path(tmp_name)
        dst_conn: sqlite3.Connection | None = None
        try:
            dst_conn = sqlite3.connect(tmp_path)
            with self._lock:
                self._connection.backup(dst_conn)
            dst_conn.close()
            dst_conn = None
            os.replace(tmp_path, dest)
            return dest
        except Exception:
            if dst_conn is not None:
                try:
                    dst_conn.close()
                except Exception:
                    pass
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise

    def _execute(self, sql: str, values: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cursor = self._connection.execute(sql, values)
            self._connection.commit()
            return cursor

    def _one(self, sql: str, values: tuple = ()) -> sqlite3.Row | None:
        with self._lock:
            return self._connection.execute(sql, values).fetchone()

    @staticmethod
    def _customer(row: sqlite3.Row) -> Customer:
        keys = row.keys()
        return Customer(
            client_id=row["client_id"], phone=row["phone"], created_at=_read_dt(row["created_at"]),
            name=row["name"], language=row["language"], consent=bool(row["consent"]),
            consent_at=_read_dt(row["consent_at"]), consent_source=row["consent_source"],
            consent_recorded_by=row["consent_recorded_by"], opted_out_at=_read_dt(row["opted_out_at"]),
            bot_paused=bool(row["bot_paused"]), paused_at=_read_dt(row["paused_at"]),
            paused_reason=row["paused_reason"], last_inbound_at=_read_dt(row["last_inbound_at"]),
            last_outbound_at=_read_dt(row["last_outbound_at"]),
            last_read_at=_read_dt(row["last_read_at"]) if "last_read_at" in keys else None,
            number_id=row["number_id"] if "number_id" in keys else None,
        )

    @staticmethod
    def _message(row: sqlite3.Row) -> Message:
        keys = row.keys()
        return Message(
            client_id=row["client_id"], phone=row["phone"], direction=row["direction"],
            text=row["text"], ts=_read_dt(row["ts"]), source=row["source"], id=row["id"],
            alert_id=row["alert_id"], meta=json.loads(row["meta"]),
            status=row["status"] if "status" in keys else None,
            wa_id=row["wa_id"] if "wa_id" in keys else None,
            sender=row["sender"] if "sender" in keys else None,
            error=row["error"] if "error" in keys else None,
            seq=int(row["seq"]) if "seq" in keys and row["seq"] is not None else None,
            number_id=row["number_id"] if "number_id" in keys and row["number_id"] else "",
            conversation_id=row["conversation_id"] if "conversation_id" in keys and row["conversation_id"] else "",
            number_attribution_status=row["number_attribution_status"] if "number_attribution_status" in keys and row["number_attribution_status"] else "resolved",
        )

    @staticmethod
    def _enquiry(row: sqlite3.Row) -> Enquiry:
        keys = row.keys()
        return Enquiry(
            client_id=row["client_id"], phone=row["phone"], created_at=_read_dt(row["created_at"]),
            id=row["id"], name=row["name"], interest=row["interest"], budget=row["budget"],
            notes=row["notes"], status=row["status"], source=row["source"],
            updated_at=_read_dt(row["updated_at"]),
            number_id=row["number_id"] if "number_id" in keys and row["number_id"] else "",
            conversation_id=row["conversation_id"] if "conversation_id" in keys and row["conversation_id"] else "",
        )

    @staticmethod
    def _requirement(row: sqlite3.Row) -> Requirement:
        keys = row.keys()
        return Requirement(
            client_id=row["client_id"], phone=row["phone"], created_at=_read_dt(row["created_at"]),
            expires_at=_read_dt(row["expires_at"]), id=row["id"], budget_max=row["budget_max"],
            min_year=row["min_year"], make=row["make"], model=row["model"], fuel=row["fuel"],
            max_km=row["max_km"], notes=row["notes"], status=row["status"], source=row["source"],
            unanswered_alerts=row["unanswered_alerts"],
            still_looking_sent_at=_read_dt(row["still_looking_sent_at"]),
            last_near_match_at=_read_dt(row["last_near_match_at"]),
            updated_at=_read_dt(row["updated_at"]),
            number_id=row["number_id"] if "number_id" in keys and row["number_id"] else "",
            conversation_id=row["conversation_id"] if "conversation_id" in keys and row["conversation_id"] else "",
        )

    @staticmethod
    def _alert(row: sqlite3.Row) -> AlertLog:
        keys = row.keys()
        return AlertLog(
            client_id=row["client_id"], phone=row["phone"], car_id=row["car_id"],
            requirement_id=row["requirement_id"], kind=row["kind"],
            created_at=_read_dt(row["created_at"]), status=row["status"], batch_id=row["batch_id"],
            wa_message_id=row["wa_message_id"], reason=row["reason"],
            updated_at=_read_dt(row["updated_at"]),
            number_id=row["number_id"] if "number_id" in keys and row["number_id"] else "",
            conversation_id=row["conversation_id"] if "conversation_id" in keys and row["conversation_id"] else "",
        )

    def get_customer(self, client_id: str, phone: str) -> Customer | None:
        row = self._one("SELECT * FROM customers WHERE client_id=? AND phone=?", (client_id, phone))
        return self._customer(row) if row else None

    def get_or_create_customer(self, client_id: str, phone: str, now: datetime) -> Customer:
        self._execute(
            "INSERT INTO customers (client_id, phone, created_at, language, consent, bot_paused) "
            "VALUES (?, ?, ?, 'en', 0, 0) ON CONFLICT (client_id, phone) DO NOTHING",
            (client_id, phone, _dt(now)),
        )
        return self.get_customer(client_id, phone)

    def save_customer(self, customer: Customer) -> None:
        self._execute(
            """INSERT INTO customers (
                client_id, phone, created_at, name, language, consent, consent_at, consent_source,
                consent_recorded_by, opted_out_at, bot_paused, paused_at, paused_reason,
                last_inbound_at, last_outbound_at, last_read_at, number_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (client_id, phone) DO UPDATE SET
              created_at=excluded.created_at, name=excluded.name, language=excluded.language,
              consent=excluded.consent, consent_at=excluded.consent_at,
              consent_source=excluded.consent_source, consent_recorded_by=excluded.consent_recorded_by,
              opted_out_at=excluded.opted_out_at, bot_paused=excluded.bot_paused,
              paused_at=excluded.paused_at, paused_reason=excluded.paused_reason,
              last_inbound_at=excluded.last_inbound_at, last_outbound_at=excluded.last_outbound_at,
              last_read_at=excluded.last_read_at, number_id=excluded.number_id""",
            (customer.client_id, customer.phone, _dt(customer.created_at), customer.name,
             customer.language, int(customer.consent), _dt(customer.consent_at), customer.consent_source,
             customer.consent_recorded_by, _dt(customer.opted_out_at), int(customer.bot_paused),
             _dt(customer.paused_at), customer.paused_reason, _dt(customer.last_inbound_at),
             _dt(customer.last_outbound_at), _dt(customer.last_read_at), customer.number_id),
        )
        self._emit(customer.client_id, "conversation.updated", {"phone": customer.phone})

    def list_customers(self, client_id: str, limit: int = 100) -> list[Customer]:
        with self._lock:
            rows = self._connection.execute(
                """SELECT * FROM customers WHERE client_id=?
                ORDER BY MAX(COALESCE(last_inbound_at, created_at),
                             COALESCE(last_outbound_at, created_at)) DESC LIMIT ?""",
                (client_id, limit),
            ).fetchall()
        return [self._customer(row) for row in rows]

    def list_paused_customers(self, client_id: str) -> list[Customer]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM customers WHERE client_id=? AND bot_paused=1 ORDER BY paused_at DESC",
                (client_id,),
            ).fetchall()
        return [self._customer(row) for row in rows]

    def set_consent(self, client_id: str, phone: str, *, source: ConsentSource,
                    recorded_by: str, at: datetime) -> None:
        self.get_or_create_customer(client_id, phone, at)
        self._execute(
            """UPDATE customers SET consent=1, consent_at=?, consent_source=?,
            consent_recorded_by=?, opted_out_at=NULL WHERE client_id=? AND phone=?""",
            (_dt(at), source, recorded_by, client_id, phone),
        )

    def set_opted_out(self, client_id: str, phone: str, at: datetime | None) -> None:
        self._execute(
            "UPDATE customers SET opted_out_at=? WHERE client_id=? AND phone=?",
            (_dt(at), client_id, phone),
        )

    def set_bot_paused(self, client_id: str, phone: str, paused: bool, *,
                       at: datetime, reason: str | None = None) -> None:
        self.get_or_create_customer(client_id, phone, at)
        self._execute(
            "UPDATE customers SET bot_paused=?, paused_at=?, paused_reason=? "
            "WHERE client_id=? AND phone=?",
            (int(paused), _dt(at) if paused else None, reason if paused else None, client_id, phone),
        )
        self._emit(client_id, "conversation.updated", {"phone": phone, "bot_paused": paused, "reason": reason})

    def set_customer_number(self, client_id: str, phone: str, number_id: str, now: datetime) -> None:
        if not number_id:
            return
        self.get_or_create_customer(client_id, phone, now)
        self._execute(
            "UPDATE customers SET number_id=? WHERE client_id=? AND phone=?",
            (number_id, client_id, phone),
        )

    def count_unread(self, client_id: str, phone: str) -> int:
        row = self._one(
            """SELECT COUNT(*) AS n FROM messages m
            LEFT JOIN customers c ON c.client_id=m.client_id AND c.phone=m.phone
            WHERE m.client_id=? AND m.phone=? AND m.direction='in' AND m.history_read=0
              AND (c.last_read_at IS NULL OR m.ts > c.last_read_at)""",
            (client_id, phone),
        )
        return int(row["n"]) if row else 0

    def count_unread_conversations(self, client_id: str) -> int:
        row = self._one(
            """WITH all_phones AS (
                SELECT phone FROM customers WHERE client_id=?
                UNION
                SELECT phone FROM ratings WHERE client_id=?
            )
            SELECT COUNT(*) AS n FROM all_phones ap
            LEFT JOIN customers c ON c.client_id=? AND c.phone=ap.phone
            WHERE EXISTS (
                SELECT 1 FROM messages m
                WHERE m.client_id=? AND m.phone=ap.phone AND m.direction='in' AND m.history_read=0
                  AND (c.last_read_at IS NULL OR m.ts > c.last_read_at)
            )""",
            (client_id, client_id, client_id, client_id),
        )
        return int(row["n"]) if row else 0

    def mark_conversation_read(self, client_id: str, phone: str, at: datetime) -> int:
        self.get_or_create_customer(client_id, phone, at)
        with self._lock:
            before = self.count_unread(client_id, phone)
            cust = self._connection.execute(
                "SELECT last_inbound_at, last_read_at FROM customers WHERE client_id=? AND phone=?",
                (client_id, phone),
            ).fetchone()
            target = _dt(at)
            if cust and cust["last_inbound_at"] and cust["last_inbound_at"] > target:
                target = cust["last_inbound_at"]
            if cust and cust["last_read_at"] and cust["last_read_at"] > target:
                target = cust["last_read_at"]
            self._connection.execute(
                "UPDATE customers SET last_read_at=? WHERE client_id=? AND phone=?",
                (target, client_id, phone),
            )
            self._connection.commit()
        if before:
            self._emit(client_id, "conversation.updated", {"phone": phone, "unread_count": 0})
        return before

    def add_message(self, message: Message) -> None:
        ts_str = _dt(message.ts)
        inserted = False
        seq_val: int | None = None
        media_id = message.meta.get("media_id") if message.meta else None
        history_read = 1 if (message.meta and message.meta.get("history_read")) else 0
        eff_nid = message.number_id or (str(message.meta.get("number_id") or "") if message.meta else "")
        with self._lock:
            has_v2_cols = self._table_has_col("messages", "number_id")
            if has_v2_cols:
                cursor = self._connection.execute(
                    """INSERT INTO messages (
                        client_id, id, phone, direction, text, ts, source, alert_id, meta,
                        status, wa_id, sender, error, media_id, history_read,
                        number_id, conversation_id, number_attribution_status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (client_id, id) DO NOTHING""",
                    (message.client_id, message.id, message.phone, message.direction, message.text,
                     ts_str, message.source, message.alert_id,
                     json.dumps(message.meta, separators=(",", ":")),
                     message.status, message.wa_id, message.sender, message.error,
                     media_id, history_read,
                     eff_nid, message.conversation_id, message.number_attribution_status),
                )
            else:
                cursor = self._connection.execute(
                    """INSERT INTO messages (
                        client_id, id, phone, direction, text, ts, source, alert_id, meta,
                        status, wa_id, sender, error, media_id, history_read
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (client_id, id) DO NOTHING""",
                    (message.client_id, message.id, message.phone, message.direction, message.text,
                     ts_str, message.source, message.alert_id,
                     json.dumps(message.meta, separators=(",", ":")),
                     message.status, message.wa_id, message.sender, message.error,
                     media_id, history_read),
                )
            if cursor.rowcount:
                inserted = True
                seq_val = cursor.lastrowid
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

    def get_message(self, client_id: str, message_id: str) -> Message | None:
        row = self._one(
            "SELECT rowid AS seq, * FROM messages WHERE client_id=? AND (id=? OR wa_id=?) LIMIT 1",
            (client_id, message_id, message_id),
        )
        return self._message(row) if row else None

    def find_message_by_media(self, client_id: str, media_id: str) -> Message | None:
        row = self._one(
            "SELECT rowid AS seq, * FROM messages WHERE client_id=? AND media_id=? LIMIT 1",
            (client_id, media_id),
        )
        return self._message(row) if row else None

    def list_messages(self, client_id: str, phone: str, limit: int = 50, *, number_id: str | None = None) -> list[Message]:
        with self._lock:
            if number_id:
                if self._table_has_col("messages", "number_id"):
                    rows = self._connection.execute(
                        """SELECT * FROM (SELECT rowid AS seq, * FROM messages
                           WHERE client_id=? AND phone=?
                             AND COALESCE(number_attribution_status, 'resolved') NOT IN ('unresolved', 'conflicting')
                             AND (number_id=? OR (number_id='' AND json_extract(meta, '$.number_id')=?))
                           ORDER BY ts DESC, seq DESC LIMIT ?) AS sub ORDER BY ts ASC, seq ASC""",
                        (client_id, phone, number_id, number_id, limit),
                    ).fetchall()
                else:
                    rows = self._connection.execute(
                        """SELECT * FROM (SELECT rowid AS seq, * FROM messages
                           WHERE client_id=? AND phone=? AND json_extract(meta, '$.number_id')=?
                           ORDER BY ts DESC, seq DESC LIMIT ?) AS sub ORDER BY ts ASC, seq ASC""",
                        (client_id, phone, number_id, limit),
                    ).fetchall()
            else:
                rows = self._connection.execute(
                    """SELECT * FROM (SELECT rowid AS seq, * FROM messages WHERE client_id=? AND phone=?
                    ORDER BY ts DESC, seq DESC LIMIT ?) AS sub ORDER BY ts ASC, seq ASC""",
                    (client_id, phone, limit),
                ).fetchall()
        return [self._message(row) for row in rows]

    def list_messages_page(self, client_id: str, phone: str, *, limit: int = 50,
                           before_seq: int | None = None,
                           after_seq: int | None = None) -> tuple[list[Message], bool]:
        limit = max(1, min(limit, 200))
        with self._lock:
            if after_seq is not None:
                rows = self._connection.execute(
                    """SELECT rowid AS seq, * FROM messages
                    WHERE client_id=? AND phone=? AND rowid>?
                    ORDER BY ts ASC, seq ASC LIMIT ?""",
                    (client_id, phone, after_seq, limit + 1),
                ).fetchall()
                has_more = len(rows) > limit
                return [self._message(r) for r in rows[:limit]], has_more

            if before_seq is not None:
                anchor = self._connection.execute(
                    "SELECT ts FROM messages WHERE client_id=? AND phone=? AND rowid=?",
                    (client_id, phone, before_seq),
                ).fetchone()
                if anchor is None:
                    return [], False
                anchor_ts = anchor["ts"]
                rows = self._connection.execute(
                    """SELECT rowid AS seq, * FROM messages
                    WHERE client_id=? AND phone=? AND (ts < ? OR (ts = ? AND rowid < ?))
                    ORDER BY ts DESC, seq DESC LIMIT ?""",
                    (client_id, phone, anchor_ts, anchor_ts, before_seq, limit + 1),
                ).fetchall()
            else:
                rows = self._connection.execute(
                    """SELECT rowid AS seq, * FROM messages
                    WHERE client_id=? AND phone=?
                    ORDER BY ts DESC, seq DESC LIMIT ?""",
                    (client_id, phone, limit + 1),
                ).fetchall()
            has_more = len(rows) > limit
            sliced = list(reversed(rows[:limit]))
        return [self._message(r) for r in sliced], has_more

    def update_message_delivery(self, client_id: str, message_id: str, *, status: MessageStatus,
                                wa_id: str | None = None, error: str | None = None) -> Message | None:
        updated_msg: Message | None = None
        with self._lock:
            row = self._connection.execute(
                "SELECT rowid AS seq, * FROM messages WHERE client_id=? AND (id=? OR wa_id=?) LIMIT 1",
                (client_id, message_id, message_id),
            ).fetchone()
            if row is None:
                return None
            current_status = row["status"]
            next_status = current_status
            next_error = row["error"]
            if status == "failed":
                if current_status not in ("delivered", "read"):
                    next_status = "failed"
                    next_error = error
            else:
                cur_rank = MESSAGE_STATUS_RANK.get(current_status or "", -1)
                new_rank = MESSAGE_STATUS_RANK.get(status, -1)
                if current_status == "failed" or new_rank >= cur_rank:
                    next_status = status
                    if status in ("sent", "delivered", "read"):
                        next_error = None
            next_wa_id = wa_id or row["wa_id"]
            if (next_status, next_wa_id, next_error) == (current_status, row["wa_id"], row["error"]):
                return self._message(row)
            self._connection.execute(
                "UPDATE messages SET status=?, wa_id=?, error=? WHERE client_id=? AND id=?",
                (next_status, next_wa_id, next_error, client_id, row["id"]),
            )
            self._connection.commit()
            fresh = self._connection.execute(
                "SELECT rowid AS seq, * FROM messages WHERE client_id=? AND id=?",
                (client_id, row["id"]),
            ).fetchone()
            updated_msg = self._message(fresh) if fresh else None
        if updated_msg is not None:
            self._emit(client_id, "message.updated", {
                "phone": updated_msg.phone, "message_id": updated_msg.id,
                "wa_id": updated_msg.wa_id, "status": updated_msg.status, "error": updated_msg.error,
            })
        return updated_msg

    def apply_echo_mutation(self, client_id: str, original_wa_id: str, *,
                            action: Literal["edit", "revoke"], new_text: str | None = None,
                            at: datetime | None = None) -> Message | None:
        updated_msg: Message | None = None
        with self._lock:
            row = self._connection.execute(
                "SELECT rowid AS seq, * FROM messages WHERE client_id=? AND (id=? OR wa_id=?) LIMIT 1",
                (client_id, original_wa_id, original_wa_id),
            ).fetchone()
            if row is None:
                return None
            meta = json.loads(row["meta"] or "{}")
            text = row["text"]
            if action == "revoke":
                meta["revoked"] = True
                if at:
                    meta["revoked_at"] = _dt(at)
                text = "[Message deleted on WhatsApp]"
            elif action == "edit" and new_text is not None:
                meta["edited"] = True
                if at:
                    meta["edited_at"] = _dt(at)
                text = new_text
            self._connection.execute(
                "UPDATE messages SET text=?, meta=? WHERE client_id=? AND id=?",
                (text, json.dumps(meta, separators=(",", ":")), client_id, row["id"]),
            )
            self._connection.commit()
            fresh = self._connection.execute(
                "SELECT rowid AS seq, * FROM messages WHERE client_id=? AND id=?",
                (client_id, row["id"]),
            ).fetchone()
            updated_msg = self._message(fresh) if fresh else None
        if updated_msg is not None:
            self._emit(client_id, "message.updated", {
                "phone": updated_msg.phone, "message_id": updated_msg.id,
                "wa_id": updated_msg.wa_id, "action": action,
            })
        return updated_msg

    def latest_human_outbound_at(self, client_id: str, phone: str) -> datetime | None:
        marks = ", ".join("?" for _ in HUMAN_OUTBOUND_SOURCES)
        row = self._one(
            f"SELECT MAX(ts) AS last_ts FROM messages WHERE client_id=? AND phone=? "
            f"AND direction='out' AND source IN ({marks})",
            (client_id, phone, *sorted(HUMAN_OUTBOUND_SOURCES)),
        )
        return _read_dt(row["last_ts"]) if row and row["last_ts"] else None

    def list_conversation_phones(self, client_id: str) -> list[str]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT phone FROM customers WHERE client_id=? UNION SELECT phone FROM ratings WHERE client_id=?",
                (client_id, client_id),
            ).fetchall()
        return [r["phone"] for r in rows]

    def inbox_filter_counts(
        self,
        client_id: str,
        *,
        auto_resume_cutoff: datetime,
        manual_reasons: frozenset[str],
    ) -> dict[str, int]:
        cutoff_str = _dt(auto_resume_cutoff)
        reason_list = sorted(manual_reasons)
        marks = ", ".join("?" for _ in reason_list)
        sql = f"""
        WITH all_phones AS (
            SELECT DISTINCT phone FROM messages WHERE client_id=?
            UNION
            SELECT phone FROM customers
            WHERE client_id=? AND (last_inbound_at IS NOT NULL OR last_outbound_at IS NOT NULL)
        ),
        chat_flags AS (
            SELECT
                c.bot_paused,
                c.paused_at,
                c.paused_reason,
                EXISTS (
                    SELECT 1 FROM messages m
                    WHERE m.client_id=? AND m.phone=ap.phone
                      AND m.direction='in' AND m.history_read=0
                      AND (c.last_read_at IS NULL OR m.ts > c.last_read_at)
                ) AS is_unread
            FROM all_phones ap
            LEFT JOIN customers c ON c.client_id=? AND c.phone=ap.phone
        )
        SELECT
            COUNT(*) AS total_all,
            SUM(is_unread) AS total_unread,
            SUM(1 - is_unread) AS total_read,
            SUM(CASE WHEN COALESCE(bot_paused, 0)=0 OR (paused_at IS NOT NULL AND paused_at<=?) THEN 1 ELSE 0 END) AS total_ai_active,
            SUM(CASE WHEN COALESCE(bot_paused, 0)=1 AND (paused_at IS NULL OR paused_at>?) THEN 1 ELSE 0 END) AS total_ai_paused,
            SUM(CASE WHEN COALESCE(bot_paused, 0)=1 AND (paused_at IS NULL OR paused_at>?)
                      AND COALESCE(paused_reason, '') NOT IN ({marks}) THEN 1 ELSE 0 END) AS total_handoff
        FROM chat_flags
        """
        params = [client_id, client_id, client_id, client_id, cutoff_str, cutoff_str, cutoff_str, *reason_list]
        row = self._one(sql, tuple(params))
        if not row:
            return {"all": 0, "unread": 0, "read": 0, "ai_active": 0, "ai_paused": 0, "handoff": 0}
        return {
            "all": int(row["total_all"] or 0),
            "unread": int(row["total_unread"] or 0),
            "read": int(row["total_read"] or 0),
            "ai_active": int(row["total_ai_active"] or 0),
            "ai_paused": int(row["total_ai_paused"] or 0),
            "handoff": int(row["total_handoff"] or 0),
        }

    def list_inbox_conversations(
        self,
        client_id: str,
        *,
        filter_name: str = "all",
        search: str = "",
        limit: int = 80,
        offset: int = 0,
        auto_resume_cutoff: datetime,
        manual_reasons: frozenset[str],
    ) -> tuple[list[dict[str, Any]], int]:
        limit = max(1, min(limit, 200))
        offset = max(0, offset)
        cutoff_str = _dt(auto_resume_cutoff)
        reason_list = sorted(manual_reasons)
        marks = ", ".join("?" for _ in reason_list)

        where_parts: list[str] = []
        where_params: list[Any] = []
        unread_exists = (
            "EXISTS (SELECT 1 FROM messages m WHERE m.client_id=? AND m.phone=ap.phone "
            "AND m.direction='in' AND m.history_read=0 AND (c.last_read_at IS NULL OR m.ts > c.last_read_at))"
        )

        if filter_name == "unread":
            where_parts.append(unread_exists)
            where_params.append(client_id)
        elif filter_name == "read":
            where_parts.append(f"NOT {unread_exists}")
            where_params.append(client_id)
        elif filter_name == "ai_active":
            where_parts.append("(COALESCE(c.bot_paused, 0)=0 OR (c.paused_at IS NOT NULL AND c.paused_at<=?))")
            where_params.append(cutoff_str)
        elif filter_name == "ai_paused":
            where_parts.append("(COALESCE(c.bot_paused, 0)=1 AND (c.paused_at IS NULL OR c.paused_at>?))")
            where_params.append(cutoff_str)
        elif filter_name == "handoff":
            where_parts.append(
                f"(COALESCE(c.bot_paused, 0)=1 AND (c.paused_at IS NULL OR c.paused_at>?) "
                f"AND COALESCE(c.paused_reason, '') NOT IN ({marks}))"
            )
            where_params.extend([cutoff_str, *reason_list])

        needle = search.strip().lower()
        digits = re.sub(r"\D", "", needle)
        if needle:
            like = f"%{needle}%"
            clauses = [
                "LOWER(COALESCE(c.name, '')) LIKE ?",
                "LOWER(ap.phone) LIKE ?",
                "EXISTS (SELECT 1 FROM enquiries e WHERE e.client_id=? AND e.phone=ap.phone AND LOWER(COALESCE(e.name, '')) LIKE ?)",
                "EXISTS (SELECT 1 FROM leads l WHERE l.client_id=? AND l.phone=ap.phone AND LOWER(COALESCE(l.name, '')) LIKE ?)",
                "EXISTS (SELECT 1 FROM messages ms WHERE ms.client_id=? AND ms.phone=ap.phone AND LOWER(ms.text) LIKE ?)",
            ]
            where_params.extend([like, like, client_id, like, client_id, like, client_id, like])
            if len(digits) >= 3:
                clauses.append("REPLACE(ap.phone, '+', '') LIKE ?")
                where_params.append(f"%{digits}%")
            where_parts.append(f"({' OR '.join(clauses)})")

        where_sql = ("WHERE " + " AND ".join(where_parts)) if where_parts else ""

        base_sql = f"""
        WITH all_phones AS (
            SELECT DISTINCT phone FROM messages WHERE client_id=?
            UNION
            SELECT phone FROM customers
            WHERE client_id=? AND (last_inbound_at IS NOT NULL OR last_outbound_at IS NOT NULL)
        )
        SELECT
            ap.phone AS p_phone,
            c.client_id, c.phone, c.created_at, c.name, c.language, c.consent, c.consent_at,
            c.consent_source, c.consent_recorded_by, c.opted_out_at, c.bot_paused, c.paused_at,
            c.paused_reason, c.last_inbound_at, c.last_outbound_at, c.last_read_at, c.number_id,
            r.temp AS rating_temp, r.reason AS rating_reason, r.stage AS rating_stage,
            r.showroom AS rating_showroom, r.updated_at AS rating_updated_at, r.created_at AS rating_created_at,
            COUNT(*) OVER() AS total_matched
        FROM all_phones ap
        LEFT JOIN customers c ON c.client_id=? AND c.phone=ap.phone
        LEFT JOIN ratings r ON r.client_id=? AND r.phone=ap.phone
        {where_sql}
        ORDER BY MAX(
            COALESCE(c.last_inbound_at, ''),
            COALESCE(c.last_outbound_at, ''),
            COALESCE(r.updated_at, ''),
            COALESCE(c.created_at, ''),
            COALESCE(r.created_at, '')
        ) DESC, ap.phone ASC
        LIMIT ? OFFSET ?
        """
        params: list[Any] = [client_id, client_id, client_id, client_id, *where_params, limit, offset]

        with self._lock:
            rows = self._connection.execute(base_sql, tuple(params)).fetchall()
            if not rows:
                return [], 0
            total_matched = int(rows[0]["total_matched"])
            phones = [row["p_phone"] for row in rows]
            latest_msgs = self.list_latest_messages_by_phones(client_id, phones)

            # Batch unread counts for ONLY the <= limit phones on this page
            p_marks = ", ".join("?" for _ in phones)
            unread_rows = self._connection.execute(
                f"""SELECT m.phone, COUNT(*) AS unread
                FROM messages m
                LEFT JOIN customers cu ON cu.client_id=m.client_id AND cu.phone=m.phone
                WHERE m.client_id=? AND m.phone IN ({p_marks})
                  AND m.direction='in' AND m.history_read=0
                  AND (cu.last_read_at IS NULL OR m.ts > cu.last_read_at)
                GROUP BY m.phone""",
                (client_id, *phones),
            ).fetchall()
            unread_map = {r["phone"]: int(r["unread"]) for r in unread_rows}

            # Batch fallback names ONLY for paged rows missing customer.name
            unnamed = [r["p_phone"] for r in rows if not r["name"]]
            fallback_names: dict[str, str] = {}
            if unnamed:
                u_marks = ", ".join("?" for _ in unnamed)
                for lr in self._connection.execute(
                    f"""SELECT phone, name FROM leads
                    WHERE client_id=? AND phone IN ({u_marks}) AND name IS NOT NULL AND name<>''
                    ORDER BY created_at DESC, rowid DESC""",
                    (client_id, *unnamed),
                ).fetchall():
                    fallback_names.setdefault(lr["phone"], lr["name"])
                for er in self._connection.execute(
                    f"""SELECT phone, name FROM enquiries
                    WHERE client_id=? AND phone IN ({u_marks}) AND name IS NOT NULL AND name<>''
                    ORDER BY created_at DESC, id DESC""",
                    (client_id, *unnamed),
                ).fetchall():
                    fallback_names.setdefault(er["phone"], er["name"])

        results: list[dict[str, Any]] = []
        for row in rows:
            phone = row["p_phone"]
            customer = self._customer(row) if row["created_at"] is not None else None
            results.append({
                "phone": phone,
                "customer": customer,
                "last_message": latest_msgs.get(phone),
                "unread_count": unread_map.get(phone, 0),
                "fallback_name": fallback_names.get(phone),
                "rating_temp": row["rating_temp"],
                "rating_reason": row["rating_reason"] or "",
                "rating_stage": row["rating_stage"] or "new",
                "rating_showroom": row["rating_showroom"],
                "rating_at": _read_dt(row["rating_updated_at"] or row["rating_created_at"]),
            })
        return results, total_matched

    def latest_staff_outbound_message(self, client_id: str, phone: str) -> Message | None:
        sources = sorted((*HUMAN_OUTBOUND_SOURCES, "template"))
        marks = ", ".join("?" for _ in sources)
        row = self._one(
            f"SELECT rowid AS seq, * FROM messages WHERE client_id=? AND phone=? "
            f"AND direction='out' AND source IN ({marks}) ORDER BY ts DESC, rowid DESC LIMIT 1",
            (client_id, phone, *sources),
        )
        return self._message(row) if row else None

    def latest_handoff_summary_message(self, client_id: str, phone: str) -> str | None:
        row = self._one(
            "SELECT json_extract(meta, '$.handoff_summary') AS summary "
            "FROM messages WHERE client_id=? AND phone=? AND direction='out' "
            "AND json_extract(meta, '$.handoff_summary') IS NOT NULL "
            "ORDER BY ts DESC, rowid DESC LIMIT 1",
            (client_id, phone),
        )
        return str(row["summary"]) if (row and row["summary"]) else None

    def list_customers_by_phones(self, client_id: str, phones: list[str]) -> dict[str, Customer]:
        if not phones:
            return {}
        marks = ", ".join("?" for _ in phones)
        with self._lock:
            rows = self._connection.execute(
                f"SELECT * FROM customers WHERE client_id=? AND phone IN ({marks})",
                (client_id, *phones),
            ).fetchall()
        return {r["phone"]: self._customer(r) for r in rows}

    def list_latest_messages_by_phones(self, client_id: str, phones: list[str]) -> dict[str, Message]:
        if not phones:
            return {}
        unique = list(dict.fromkeys(phones))
        values_sql = ", ".join("(?)" for _ in unique)
        sql = f"""
        WITH target(phone) AS (VALUES {values_sql}),
        picked AS (
            SELECT (
                SELECT m2.id FROM messages m2
                WHERE m2.client_id=? AND m2.phone=t.phone
                ORDER BY m2.ts DESC, m2.rowid DESC LIMIT 1
            ) AS msg_id
            FROM target t
        )
        SELECT m.rowid AS seq, m.*
        FROM picked p
        JOIN messages m ON m.client_id=? AND m.id=p.msg_id
        WHERE p.msg_id IS NOT NULL
        """
        with self._lock:
            rows = self._connection.execute(sql, (*unique, client_id, client_id)).fetchall()
        return {row["phone"]: self._message(row) for row in rows}

    def list_open_leads_by_phones(self, client_id: str, phones: list[str]) -> dict[str, Lead]:
        if not phones:
            return {}
        marks = ", ".join("?" for _ in phones)
        with self._lock:
            rows = self._connection.execute(
                f"""SELECT * FROM leads WHERE client_id=? AND phone IN ({marks})
                AND status IN ('pending_consent', 'active')
                ORDER BY created_at DESC, rowid DESC""",
                (client_id, *phones),
            ).fetchall()
        out: dict[str, Lead] = {}
        for r in rows:
            if r["phone"] not in out:
                out[r["phone"]] = self._yard_lead(r)
        return out

    def list_active_requirements_by_phones(self, client_id: str, phones: list[str]) -> dict[str, list[Requirement]]:
        if not phones:
            return {}
        marks = ", ".join("?" for _ in phones)
        with self._lock:
            rows = self._connection.execute(
                f"""SELECT * FROM requirements WHERE client_id=? AND phone IN ({marks})
                AND status='active' ORDER BY created_at DESC, id DESC""",
                (client_id, *phones),
            ).fetchall()
        out: dict[str, list[Requirement]] = {}
        for r in rows:
            out.setdefault(r["phone"], []).append(self._requirement(r))
        return out

    def has_sulaimani_since_restart(self, client_id: str, phone: str, limit: int = 300) -> bool:
        with self._lock:
            rows = self._connection.execute(
                "SELECT direction, text, json_extract(meta, '$.restart') AS is_restart "
                "FROM messages WHERE client_id=? AND phone=? ORDER BY ts DESC, rowid DESC LIMIT ?",
                (client_id, phone, limit),
            ).fetchall()
        for row in rows:
            if row["is_restart"]:
                return False
            if row["direction"] == "out":
                low = (row["text"] or "").lower()
                if "sulaimani" in low or "sulaimaani" in low or "സുലൈമാനി" in (row["text"] or ""):
                    return True
        return False

    def conversation_summaries(self, client_id: str, search: str = "") -> list[dict[str, Any]]:
        needle = search.strip().lower()
        digits = re.sub(r"\D", "", needle)
        where_extra = ""
        extra_params: list[Any] = []
        if needle:
            like = f"%{needle}%"
            clauses = [
                "LOWER(COALESCE(c.name, '')) LIKE ?",
                "LOWER(c.phone) LIKE ?",
                "EXISTS (SELECT 1 FROM enquiries e WHERE e.client_id=c.client_id AND e.phone=c.phone AND LOWER(COALESCE(e.name, '')) LIKE ?)",
                "EXISTS (SELECT 1 FROM leads l WHERE l.client_id=c.client_id AND l.phone=c.phone AND LOWER(COALESCE(l.name, '')) LIKE ?)",
                "EXISTS (SELECT 1 FROM messages ms WHERE ms.client_id=c.client_id AND ms.phone=c.phone AND LOWER(ms.text) LIKE ?)",
            ]
            extra_params.extend([like, like, like, like, like])
            if len(digits) >= 3:
                clauses.append("REPLACE(c.phone, '+', '') LIKE ?")
                extra_params.append(f"%{digits}%")
            where_extra = f" AND ({' OR '.join(clauses)})"

        sql = f"""
        WITH all_phones AS (
            SELECT phone FROM customers WHERE client_id=?
            UNION
            SELECT phone FROM ratings WHERE client_id=?
        ),
        latest_msg AS (
            SELECT m.*, m.rowid AS seq,
                   ROW_NUMBER() OVER (PARTITION BY m.phone ORDER BY m.ts DESC, m.rowid DESC) AS rn
            FROM messages m
            WHERE m.client_id=?
        ),
        unread_counts AS (
            SELECT m.phone, COUNT(*) AS unread
            FROM messages m
            LEFT JOIN customers cu ON cu.client_id=m.client_id AND cu.phone=m.phone
            WHERE m.client_id=?
              AND m.direction='in' AND m.history_read=0
              AND (cu.last_read_at IS NULL OR m.ts > cu.last_read_at)
            GROUP BY m.phone
        )
        SELECT
            ap.phone AS p_phone,
            c.client_id, c.phone, c.created_at, c.name, c.language, c.consent, c.consent_at,
            c.consent_source, c.consent_recorded_by, c.opted_out_at, c.bot_paused, c.paused_at,
            c.paused_reason, c.last_inbound_at, c.last_outbound_at, c.last_read_at, c.number_id,
            lm.id AS msg_id, lm.direction AS msg_direction, lm.text AS msg_text, lm.ts AS msg_ts,
            lm.source AS msg_source, lm.alert_id AS msg_alert_id, lm.meta AS msg_meta,
            lm.status AS msg_status, lm.wa_id AS msg_wa_id, lm.sender AS msg_sender,
            lm.error AS msg_error, lm.seq AS msg_seq,
            COALESCE(uc.unread, 0) AS unread_count,
            r.temp AS rating_temp, r.reason AS rating_reason, r.stage AS rating_stage,
            r.showroom AS rating_showroom, r.updated_at AS rating_updated_at, r.created_at AS rating_created_at
        FROM all_phones ap
        LEFT JOIN customers c ON c.client_id=? AND c.phone=ap.phone
        LEFT JOIN latest_msg lm ON lm.phone=ap.phone AND lm.rn=1
        LEFT JOIN unread_counts uc ON uc.phone=ap.phone
        LEFT JOIN ratings r ON r.client_id=? AND r.phone=ap.phone
        WHERE 1=1 {where_extra}
        ORDER BY COALESCE(
            lm.ts,
            c.last_inbound_at,
            c.last_outbound_at,
            r.updated_at,
            c.created_at,
            r.created_at
        ) DESC, COALESCE(lm.seq, 0) DESC
        """
        params = [client_id, client_id, client_id, client_id, client_id, client_id, *extra_params]
        with self._lock:
            rows = self._connection.execute(sql, params).fetchall()

        results: list[dict[str, Any]] = []
        for row in rows:
            customer = None
            if row["created_at"] is not None:
                customer = self._customer(row)
            last_msg = None
            if row["msg_id"] is not None:
                last_msg = Message(
                    client_id=client_id, phone=row["p_phone"], direction=row["msg_direction"],
                    text=row["msg_text"], ts=_read_dt(row["msg_ts"]), source=row["msg_source"],
                    id=row["msg_id"], alert_id=row["msg_alert_id"],
                    meta=json.loads(row["msg_meta"] or "{}"),
                    status=row["msg_status"], wa_id=row["msg_wa_id"],
                    sender=row["msg_sender"], error=row["msg_error"],
                    seq=int(row["msg_seq"]) if row["msg_seq"] is not None else None,
                )
            results.append({
                "phone": row["p_phone"],
                "customer": customer,
                "last_message": last_msg,
                "unread_count": int(row["unread_count"] or 0),
                "rating_temp": row["rating_temp"],
                "rating_reason": row["rating_reason"] or "",
                "rating_stage": row["rating_stage"] or "new",
                "rating_showroom": row["rating_showroom"],
                "rating_at": _read_dt(row["rating_updated_at"] or row["rating_created_at"]),
            })
        return results

    def set_pending_action(self, action: PendingAction, *, number_id: str | None = None) -> None:
        with self._lock:
            if number_id and self._table_exists("conversation_pending_actions"):
                self._connection.execute(
                    """INSERT INTO conversation_pending_actions VALUES (?, ?, ?, ?, ?, ?)
                       ON CONFLICT (client_id, number_id, phone) DO UPDATE SET
                         tool=excluded.tool, args=excluded.args, created_at=excluded.created_at""",
                    (action.client_id, number_id, action.phone, action.tool,
                     json.dumps(action.args, separators=(",", ":")), _dt(action.created_at)),
                )
                self._connection.commit()
                return
        self._execute(
            """INSERT INTO pending_actions VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (client_id, phone) DO UPDATE SET
              tool=excluded.tool, args=excluded.args, created_at=excluded.created_at""",
            (action.client_id, action.phone, action.tool,
             json.dumps(action.args, separators=(",", ":")), _dt(action.created_at)),
        )

    def get_pending_action(self, client_id: str, phone: str, *, number_id: str | None = None) -> PendingAction | None:
        with self._lock:
            if number_id and self._table_exists("conversation_pending_actions"):
                row = self._connection.execute(
                    "SELECT * FROM conversation_pending_actions WHERE client_id=? AND number_id=? AND phone=?",
                    (client_id, number_id, phone),
                ).fetchone()
                return PendingAction(client_id=row["client_id"], phone=row["phone"], tool=row["tool"],
                                     args=json.loads(row["args"]), created_at=_read_dt(row["created_at"])) if row else None
        row = self._one(
            "SELECT * FROM pending_actions WHERE client_id=? AND phone=?", (client_id, phone)
        )
        return PendingAction(client_id=row["client_id"], phone=row["phone"], tool=row["tool"],
                             args=json.loads(row["args"]), created_at=_read_dt(row["created_at"])) if row else None

    def clear_pending_action(self, client_id: str, phone: str, *, number_id: str | None = None) -> None:
        with self._lock:
            if number_id and self._table_exists("conversation_pending_actions"):
                self._connection.execute(
                    "DELETE FROM conversation_pending_actions WHERE client_id=? AND number_id=? AND phone=?",
                    (client_id, number_id, phone),
                )
                self._connection.commit()
                return
        self._execute("DELETE FROM pending_actions WHERE client_id=? AND phone=?", (client_id, phone))

    def create_enquiry(self, enquiry: Enquiry) -> None:
        with self._lock:
            if self._table_has_col("enquiries", "number_id"):
                self._connection.execute(
                    """INSERT INTO enquiries (
                        client_id, id, phone, created_at, name, interest, budget, notes,
                        status, source, updated_at, number_id, conversation_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (enquiry.client_id, enquiry.id, enquiry.phone, _dt(enquiry.created_at), enquiry.name, enquiry.interest,
                     enquiry.budget, enquiry.notes, enquiry.status, enquiry.source, _dt(enquiry.updated_at),
                     enquiry.number_id, enquiry.conversation_id),
                )
                self._connection.commit()
                return
        self._execute(
            "INSERT INTO enquiries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (enquiry.client_id, enquiry.id, enquiry.phone, _dt(enquiry.created_at), enquiry.name, enquiry.interest,
             enquiry.budget, enquiry.notes, enquiry.status, enquiry.source, _dt(enquiry.updated_at)),
        )

    def get_enquiry(self, client_id: str, enquiry_id: str) -> Enquiry | None:
        row = self._one("SELECT * FROM enquiries WHERE client_id=? AND id=?", (client_id, enquiry_id))
        return self._enquiry(row) if row else None

    def update_enquiry_status(self, client_id: str, enquiry_id: str, status: EnquiryStatus,
                           at: datetime) -> None:
        cursor = self._execute(
            "UPDATE enquiries SET status=?, updated_at=? WHERE client_id=? AND id=?",
            (status, _dt(at), client_id, enquiry_id),
        )
        if cursor.rowcount == 0:
            raise NotFound(enquiry_id)

    def list_enquiries(self, client_id: str, status: EnquiryStatus | None = None,
                   limit: int = 200, phone: str | None = None, *, number_id: str | None = None) -> list[Enquiry]:
        sql = "SELECT * FROM enquiries WHERE client_id=?"
        values: tuple = (client_id,)
        if status is not None:
            sql += " AND status=?"
            values += (status,)
        if phone is not None:
            sql += " AND phone=?"
            values += (phone,)
        if number_id and self._table_has_col("enquiries", "number_id"):
            sql += " AND number_id=?"
            values += (number_id,)
        sql += " ORDER BY created_at DESC, id DESC LIMIT ?"
        with self._lock:
            rows = self._connection.execute(sql, values + (limit,)).fetchall()
        return [self._enquiry(row) for row in rows]

    # ------------------------------------------------------------------ yard-visitor leads

    @staticmethod
    def _yard_lead(row: sqlite3.Row) -> Lead:
        return Lead(
            client_id=row["client_id"], phone=row["phone"], created_at=_read_dt(row["created_at"]),
            expires_at=_read_dt(row["expires_at"]), created_by=row["created_by"],
            requirement=LeadRequirement.from_dict(json.loads(row["requirement"])), id=row["id"],
            name=row["name"], source=row["source"], consent_at=_read_dt(row["consent_at"]),
            status=row["status"], stage=row["stage"], updated_at=_read_dt(row["updated_at"]),
        )

    @staticmethod
    def _lead_values(lead: Lead) -> tuple:
        return (lead.client_id, lead.id, lead.phone, lead.name, lead.source, lead.created_by,
                _dt(lead.consent_at), lead.status, lead.stage,
                json.dumps(lead.requirement.to_dict(), ensure_ascii=False),
                _dt(lead.expires_at), _dt(lead.created_at), _dt(lead.updated_at))

    def create_lead(self, lead: Lead) -> None:
        self._execute("INSERT INTO leads VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", self._lead_values(lead))

    def get_lead(self, client_id: str, lead_id: str) -> Lead | None:
        row = self._one("SELECT * FROM leads WHERE client_id=? AND id=?", (client_id, lead_id))
        return self._yard_lead(row) if row else None

    def update_lead(self, lead: Lead) -> None:
        values = self._lead_values(lead)
        cursor = self._execute(
            """UPDATE leads SET phone=?, name=?, source=?, created_by=?, consent_at=?, status=?, stage=?,
            requirement=?, expires_at=?, created_at=?, updated_at=? WHERE client_id=? AND id=?""",
            values[2:] + values[:2],
        )
        if cursor.rowcount == 0:
            raise NotFound(lead.id)

    def list_leads(self, client_id: str, status: LeadStatus | None = None, phone: str | None = None,
                   limit: int = 200) -> list[Lead]:
        sql, values = "SELECT * FROM leads WHERE client_id=?", [client_id]
        if status is not None:
            sql += " AND status=?"
            values.append(status)
        if phone is not None:
            sql += " AND phone=?"
            values.append(phone)
        sql += " ORDER BY created_at DESC, rowid DESC LIMIT ?"
        with self._lock:
            rows = self._connection.execute(sql, (*values, limit)).fetchall()
        return [self._yard_lead(row) for row in rows]

    def find_open_lead(self, client_id: str, phone: str) -> Lead | None:
        row = self._one(
            """SELECT * FROM leads WHERE client_id=? AND phone=? AND status IN ('pending_consent', 'active')
            ORDER BY created_at DESC, rowid DESC LIMIT 1""", (client_id, phone))
        return self._yard_lead(row) if row else None

    def set_leads_status(self, client_id: str, phone: str, from_statuses: tuple[LeadStatus, ...],
                         to_status: LeadStatus, at: datetime, consent_at: datetime | None = None) -> int:
        if not from_statuses:
            return 0
        marks = ", ".join("?" for _ in from_statuses)
        sql = f"UPDATE leads SET status=?, updated_at=?{', consent_at=?' if consent_at else ''} " \
              f"WHERE client_id=? AND phone=? AND status IN ({marks})"
        values = (to_status, _dt(at), *((_dt(consent_at),) if consent_at else ()), client_id, phone, *from_statuses)
        return self._execute(sql, values).rowcount

    def expire_leads(self, client_id: str, now: datetime) -> int:
        return self._execute(
            """UPDATE leads SET status='expired', updated_at=? WHERE client_id=? AND expires_at<=?
            AND status IN ('pending_consent', 'active')""", (_dt(now), client_id, _dt(now))).rowcount

    def create_requirement(self, req: Requirement) -> None:
        with self._lock:
            if self._table_has_col("requirements", "number_id"):
                self._connection.execute(
                    """INSERT INTO requirements (
                        client_id, id, phone, created_at, expires_at, budget_max, min_year,
                        make, model, fuel, max_km, notes, status, source, unanswered_alerts,
                        still_looking_sent_at, last_near_match_at, updated_at, number_id, conversation_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (req.client_id, req.id, req.phone, _dt(req.created_at), _dt(req.expires_at),
                     req.budget_max, req.min_year, req.make, req.model, req.fuel, req.max_km, req.notes,
                     req.status, req.source, req.unanswered_alerts, _dt(req.still_looking_sent_at),
                     _dt(req.last_near_match_at), _dt(req.updated_at), req.number_id, req.conversation_id),
                )
                self._connection.commit()
                return
        self._execute(
            """INSERT INTO requirements (
                client_id, id, phone, created_at, expires_at, budget_max, min_year,
                make, model, fuel, max_km, notes, status, source, unanswered_alerts,
                still_looking_sent_at, last_near_match_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (req.client_id, req.id, req.phone, _dt(req.created_at), _dt(req.expires_at),
             req.budget_max, req.min_year, req.make, req.model, req.fuel, req.max_km, req.notes,
             req.status, req.source, req.unanswered_alerts, _dt(req.still_looking_sent_at),
             _dt(req.last_near_match_at), _dt(req.updated_at)),
        )

    def get_requirement(self, client_id: str, req_id: str) -> Requirement | None:
        row = self._one("SELECT * FROM requirements WHERE client_id=? AND id=?", (client_id, req_id))
        return self._requirement(row) if row else None

    def save_requirement(self, req: Requirement) -> None:
        cursor = self._execute(
            """UPDATE requirements SET phone=?, created_at=?, expires_at=?, budget_max=?, min_year=?,
            make=?, model=?, fuel=?, max_km=?, notes=?, status=?, source=?, unanswered_alerts=?,
            still_looking_sent_at=?, last_near_match_at=?, updated_at=? WHERE client_id=? AND id=?""",
            (req.phone, _dt(req.created_at), _dt(req.expires_at), req.budget_max, req.min_year,
             req.make, req.model, req.fuel, req.max_km, req.notes, req.status, req.source,
             req.unanswered_alerts, _dt(req.still_looking_sent_at), _dt(req.last_near_match_at),
             _dt(req.updated_at), req.client_id, req.id),
        )
        if cursor.rowcount == 0:
            raise NotFound(req.id)

    def list_requirements(self, client_id: str, status: RequirementStatus | None = None,
                          phone: str | None = None, *, number_id: str | None = None) -> list[Requirement]:
        sql = "SELECT * FROM requirements WHERE client_id=?"
        values: tuple = (client_id,)
        if status is not None:
            sql += " AND status=?"
            values += (status,)
        if phone is not None:
            sql += " AND phone=?"
            values += (phone,)
        if number_id and self._table_has_col("requirements", "number_id"):
            sql += " AND number_id=?"
            values += (number_id,)
        sql += " ORDER BY created_at DESC, id DESC"
        with self._lock:
            rows = self._connection.execute(sql, values).fetchall()
        return [self._requirement(row) for row in rows]

    def list_requirements_page(
        self,
        client_id: str,
        *,
        status: RequirementStatus | None = "active",
        model: str = "",
        budget_max: int | None = None,
        showroom: str = "",
        limit: int = 25,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        conds = ["req.client_id=?"]
        vals: list[Any] = [client_id]
        if status is not None:
            conds.append("req.status=?")
            vals.append(status)
        if model.strip():
            escaped = model.strip().lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            like = f"%{escaped}%"
            conds.append("(LOWER(COALESCE(req.model,'')) LIKE ? ESCAPE '\\' OR LOWER(COALESCE(req.make,'')) LIKE ? ESCAPE '\\')")
            vals.extend([like, like])
        if budget_max is not None:
            conds.append("req.budget_max IS NOT NULL AND req.budget_max<=?")
            vals.append(budget_max)
        if showroom.strip():
            conds.append("COALESCE(rat.showroom, '')=?")
            vals.append(showroom.strip())
        where = " AND ".join(conds)
        base_from = (
            "FROM requirements req "
            "LEFT JOIN customers c ON c.client_id=req.client_id AND c.phone=req.phone "
            "LEFT JOIN ratings rat ON rat.client_id=req.client_id AND rat.phone=req.phone "
            f"WHERE {where}"
        )
        with self._lock:
            total = self._connection.execute(f"SELECT COUNT(*) {base_from}", vals).fetchone()[0]
            rows = self._connection.execute(
                f"""SELECT req.*, c.name AS customer_name, rat.showroom AS showroom,
                           rat.lead_key AS lead_key, rat.stage AS rating_stage, rat.temp AS rating_temp
                    {base_from}
                    ORDER BY req.created_at ASC, req.id ASC LIMIT ? OFFSET ?""",
                [*vals, limit, offset],
            ).fetchall()
        return [
            {
                "req": self._requirement(row),
                "customer_name": row["customer_name"] or "Customer",
                "showroom": row["showroom"] or "",
                "lead_key": row["lead_key"] or "",
                "rating_stage": row["rating_stage"] or "",
                "rating_temp": row["rating_temp"] or "",
            }
            for row in rows
        ], total

    def reset_unanswered(self, client_id: str, phone: str, at: datetime) -> int:
        return self._execute(
            "UPDATE requirements SET unanswered_alerts=0, updated_at=? "
            "WHERE client_id=? AND phone=? AND status='active' AND unanswered_alerts<>0",
            (_dt(at), client_id, phone),
        ).rowcount

    def get_seen_car_ids(self, client_id: str) -> set[str]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT car_id FROM seen_cars WHERE client_id=?", (client_id,)
            ).fetchall()
        return {row["car_id"] for row in rows}

    def get_seen_cars(self, client_id: str) -> dict[str, datetime]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT car_id, first_seen_at FROM seen_cars WHERE client_id=?", (client_id,)
            ).fetchall()
        return {row["car_id"]: _read_dt(row["first_seen_at"]) for row in rows}

    def mark_cars_seen(self, client_id: str, car_ids: list[str], at: datetime) -> None:
        with self._lock:
            self._connection.executemany(
                "INSERT INTO seen_cars VALUES (?, ?, ?) ON CONFLICT (client_id, car_id) DO NOTHING",
                [(client_id, car_id, _dt(at)) for car_id in car_ids],
            )
            self._connection.commit()

    def claim_alert(self, alert: AlertLog) -> bool:
        with self._lock:
            if self._table_has_col("alerts", "number_id"):
                cursor = self._connection.execute(
                    """INSERT INTO alerts (
                        client_id, phone, car_id, requirement_id, kind, created_at, status,
                        batch_id, wa_message_id, reason, updated_at, number_id, conversation_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (client_id, phone, car_id) DO UPDATE SET
                      requirement_id=excluded.requirement_id, kind=excluded.kind,
                      created_at=excluded.created_at, status='pending', batch_id=excluded.batch_id,
                      wa_message_id=NULL, reason=NULL, updated_at=excluded.updated_at,
                      number_id=excluded.number_id, conversation_id=excluded.conversation_id
                    WHERE alerts.status IN ('failed', 'dry_run')""",
                    (alert.client_id, alert.phone, alert.car_id, alert.requirement_id, alert.kind,
                     _dt(alert.created_at), "pending", alert.batch_id, alert.wa_message_id,
                     alert.reason, _dt(alert.updated_at), alert.number_id, alert.conversation_id),
                )
                self._connection.commit()
                return cursor.rowcount == 1
        cursor = self._execute(
            """INSERT INTO alerts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (client_id, phone, car_id) DO UPDATE SET
              requirement_id=excluded.requirement_id, kind=excluded.kind,
              created_at=excluded.created_at, status='pending', batch_id=excluded.batch_id,
              wa_message_id=NULL, reason=NULL, updated_at=excluded.updated_at
            WHERE alerts.status IN ('failed', 'dry_run')""",
            (alert.client_id, alert.phone, alert.car_id, alert.requirement_id, alert.kind,
             _dt(alert.created_at), "pending", alert.batch_id, alert.wa_message_id,
             alert.reason, _dt(alert.updated_at)),
        )
        return cursor.rowcount == 1

    def mark_alert(self, client_id: str, phone: str, car_id: str, status: AlertStatus, *,
                   at: datetime, wa_message_id: str | None = None,
                   reason: str | None = None) -> None:
        cursor = self._execute(
            "UPDATE alerts SET status=?, updated_at=?, wa_message_id=?, reason=? "
            "WHERE client_id=? AND phone=? AND car_id=?",
            (status, _dt(at), wa_message_id, reason, client_id, phone, car_id),
        )
        if cursor.rowcount == 0:
            raise NotFound(car_id)

    def alerted_car_ids(self, client_id: str, phone: str) -> set[str]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT car_id FROM alerts WHERE client_id=? AND phone=? "
                "AND status IN ('pending', 'sent')", (client_id, phone),
            ).fetchall()
        return {row["car_id"] for row in rows}

    def list_alerts(self, client_id: str, *, phone: str | None = None,
                    since: datetime | None = None, limit: int = 200) -> list[AlertLog]:
        sql = "SELECT * FROM alerts WHERE client_id=?"
        values: tuple = (client_id,)
        if phone is not None:
            sql += " AND phone=?"
            values += (phone,)
        if since is not None:
            sql += " AND created_at>=?"
            values += (_dt(since),)
        sql += " ORDER BY created_at DESC, car_id DESC LIMIT ?"
        with self._lock:
            rows = self._connection.execute(sql, values + (limit,)).fetchall()
        return [self._alert(row) for row in rows]

    def list_alerts_page(
        self,
        client_id: str,
        *,
        date_str: str = "",
        status: str = "",
        showroom: str = "",
        limit: int = 25,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        conds = ["a.client_id=?"]
        vals: list[Any] = [client_id]
        if date_str.strip():
            conds.append("substr(a.created_at, 1, 10)=?")
            vals.append(date_str.strip())
        if showroom.strip():
            conds.append("COALESCE(rat.showroom, '')=?")
            vals.append(showroom.strip())
        st = status.strip().lower()
        msg_join = (
            "LEFT JOIN messages m ON m.id = ("
            "SELECT m2.id FROM messages m2 "
            "WHERE m2.client_id=a.client_id AND a.wa_message_id IS NOT NULL "
            "AND (m2.wa_id=a.wa_message_id OR m2.id=a.wa_message_id) LIMIT 1)"
        )
        if st in ("sent", "failed", "dry_run", "pending", "skipped"):
            conds.append("a.status=?")
            vals.append(st)
        elif st in ("delivered", "read"):
            conds.append("m.status=?")
            vals.append(st)
        elif st == "replied":
            conds.append("c.last_inbound_at IS NOT NULL AND c.last_inbound_at>=a.created_at")
        elif st == "opted_out":
            conds.append("c.opted_out_at IS NOT NULL")
        elif st == "hot":
            conds.append("rat.temp='hot'")
        where = " AND ".join(conds)
        base_from = (
            "FROM alerts a "
            "LEFT JOIN customers c ON c.client_id=a.client_id AND c.phone=a.phone "
            "LEFT JOIN ratings rat ON rat.client_id=a.client_id AND rat.phone=a.phone "
            f"{msg_join} "
            f"WHERE {where}"
        )
        with self._lock:
            total = self._connection.execute(f"SELECT COUNT(*) {base_from}", vals).fetchone()[0]
            rows = self._connection.execute(
                f"""SELECT a.*, c.name AS customer_name, c.opted_out_at AS opted_out_at,
                           c.last_inbound_at AS last_inbound_at,
                           rat.showroom AS showroom, rat.lead_key AS lead_key,
                           rat.temp AS rating_temp, m.status AS msg_status,
                           EXISTS (
                               SELECT 1 FROM yard_cars yc
                               WHERE yc.client_id=a.client_id AND yc.status='sold'
                                 AND (a.car_id=yc.car_id OR a.car_id=('yard:' || yc.car_id))
                           ) AS car_sold
                    {base_from}
                    ORDER BY a.created_at DESC, a.car_id DESC LIMIT ? OFFSET ?""",
                [*vals, limit, offset],
            ).fetchall()
        out = []
        for row in rows:
            alert = self._alert(row)
            last_in = _read_dt(row["last_inbound_at"])
            replied = bool(last_in and last_in >= alert.created_at)
            msg_st = row["msg_status"] or ""
            out.append({
                "alert": alert,
                "customer_name": row["customer_name"] or "Customer",
                "showroom": row["showroom"] or "",
                "lead_key": row["lead_key"] or "",
                "msg_status": msg_st,
                "delivered": msg_st in ("delivered", "read"),
                "read": msg_st == "read",
                "replied": replied,
                "reopened_hot": (row["rating_temp"] or "") == "hot",
                "opted_out": bool(row["opted_out_at"]),
                "car_sold": bool(row["car_sold"]),
            })
        return out, total

    def get_counter(self, client_id: str, name: str, day: str) -> int:
        row = self._one(
            "SELECT value FROM counters WHERE client_id=? AND name=? AND day=?",
            (client_id, name, day),
        )
        return row["value"] if row else 0

    def increment_counter(self, client_id: str, name: str, day: str, by: int = 1,
                          cap: int | None = None) -> bool:
        if cap is None:
            sql = """INSERT INTO counters VALUES (?, ?, ?, ?) ON CONFLICT (client_id, name, day)
            DO UPDATE SET value=counters.value+excluded.value"""
        else:
            sql = """INSERT INTO counters VALUES (?, ?, ?, ?) ON CONFLICT (client_id, name, day)
            DO UPDATE SET value=counters.value+excluded.value WHERE counters.value+excluded.value<=?"""
        values = (client_id, name, day, by) if cap is None else (client_id, name, day, by, cap)
        return self._execute(sql, values).rowcount == 1

    def get_cached_media(self, client_id: str, key: str, now: datetime) -> str | None:
        row = self._one(
            "SELECT media_id FROM cached_media WHERE client_id=? AND key=? AND expires_at>?",
            (client_id, key, _dt(now)),
        )
        return row["media_id"] if row else None

    def put_cached_media(self, client_id: str, key: str, media_id: str,
                         expires_at: datetime) -> None:
        self._execute(
            """INSERT INTO cached_media VALUES (?, ?, ?, ?) ON CONFLICT (client_id, key)
            DO UPDATE SET media_id=excluded.media_id, expires_at=excluded.expires_at""",
            (client_id, key, media_id, _dt(expires_at)),
        )

    def mark_event_processed(self, client_id: str, event_id: str, now: datetime,
                             ttl_days: int = 7) -> bool:
        expiry = _dt(now + timedelta(days=ttl_days))
        cursor = self._execute(
            """INSERT INTO processed_events VALUES (?, ?, ?, ?)
            ON CONFLICT (client_id, event_id) DO UPDATE SET
              processed_at=excluded.processed_at, expires_at=excluded.expires_at
            WHERE processed_events.expires_at<=excluded.processed_at""",
            (client_id, event_id, _dt(now), expiry),
        )
        return cursor.rowcount == 1

    @staticmethod
    def _rating(row: sqlite3.Row) -> Rating:
        keys = row.keys()
        return Rating(
            client_id=row["client_id"], phone=row["phone"], created_at=_read_dt(row["created_at"]),
            temp=row["temp"], reason=row["reason"], source=row["source"], showroom=row["showroom"],
            updated_at=_read_dt(row["updated_at"]), updated_by=row["updated_by"],
            assigned_to=row["assigned_to"], stage=row["stage"], follow_up_at=_read_dt(row["follow_up_at"]),
            last_call_at=_read_dt(row["last_call_at"]),
            forwarded_at=_read_dt(row["forwarded_at"]) if "forwarded_at" in keys else None,
            forwarded_by=row["forwarded_by"] if "forwarded_by" in keys else None,
            forward_note=row["forward_note"] if "forward_note" in keys and row["forward_note"] else "",
            forward_type=row["forward_type"] if "forward_type" in keys and row["forward_type"] else "",
            accepted_by=row["accepted_by"] if "accepted_by" in keys else None,
            accepted_at=_read_dt(row["accepted_at"]) if "accepted_at" in keys else None,
            lead_key=row["lead_key"] if "lead_key" in keys and row["lead_key"] else "",
            call_attempts=int(row["call_attempts"]) if "call_attempts" in keys and row["call_attempts"] is not None else 0,
            next_retry_at=_read_dt(row["next_retry_at"]) if "next_retry_at" in keys else None,
            tried_calling_sent_at=_read_dt(row["tried_calling_sent_at"]) if "tried_calling_sent_at" in keys else None,
            sold_car_id=row["sold_car_id"] if "sold_car_id" in keys and row["sold_car_id"] else "",
            sold_reg=row["sold_reg"] if "sold_reg" in keys and row["sold_reg"] else "",
            sale_id=row["sale_id"] if "sale_id" in keys and row["sale_id"] else "",
        )

    def get_rating(self, client_id: str, phone: str) -> Rating | None:
        row = self._one("SELECT * FROM ratings WHERE client_id=? AND phone=?", (client_id, phone))
        return self._rating(row) if row else None

    def get_rating_by_key(self, client_id: str, lead_key: str) -> Rating | None:
        row = self._one("SELECT * FROM ratings WHERE client_id=? AND lead_key=?", (client_id, lead_key))
        return self._rating(row) if row else None

    def backfill_rating_keys(
        self,
        client_id: str,
        key_fn: Callable[[str], str],
        *,
        recompute: bool = False,
        batch_size: int = 500,
    ) -> int:
        """Idempotently populate (or recompute) lead_key in bounded batches, retrying if locked."""
        import time

        sql = (
            "SELECT phone FROM ratings WHERE client_id=?"
            if recompute
            else "SELECT phone FROM ratings WHERE client_id=? AND (lead_key IS NULL OR lead_key='')"
        )
        with self._lock:
            rows = self._connection.execute(sql, (client_id,)).fetchall()
        if not rows:
            return 0
        updated = 0
        for start in range(0, len(rows), batch_size):
            batch = [(key_fn(r["phone"]), client_id, r["phone"]) for r in rows[start:start + batch_size]]
            for attempt in range(5):
                try:
                    with self._lock:
                        self._connection.executemany(
                            "UPDATE ratings SET lead_key=? WHERE client_id=? AND phone=?",
                            batch,
                        )
                        self._connection.commit()
                    updated += len(batch)
                    break
                except sqlite3.OperationalError as exc:
                    if "locked" not in str(exc).lower() or attempt == 4:
                        raise
                    time.sleep(0.05 * (attempt + 1))
        return updated

    def save_rating(self, rating: Rating) -> None:
        if not rating.lead_key:
            if self._lead_key_fn is not None:
                rating.lead_key = self._lead_key_fn(rating.phone)
            else:
                from app.settings import get_settings

                secret = get_settings().session_secret
                rating.lead_key = hmac.new(
                    secret.encode(), rating.phone.encode(), hashlib.sha256
                ).hexdigest()[:16]
        self._execute(
            """INSERT INTO ratings (client_id, phone, temp, reason, source, showroom, created_at, updated_at,
                                    updated_by, assigned_to, stage, follow_up_at, last_call_at,
                                    forwarded_at, forwarded_by, forward_note, forward_type,
                                    accepted_by, accepted_at, lead_key,
                                    call_attempts, next_retry_at, tried_calling_sent_at,
                                    sold_car_id, sold_reg, sale_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (client_id, phone) DO UPDATE SET
              temp=excluded.temp, reason=excluded.reason, source=excluded.source,
              showroom=excluded.showroom, updated_at=excluded.updated_at, updated_by=excluded.updated_by,
              assigned_to=excluded.assigned_to, stage=excluded.stage, follow_up_at=excluded.follow_up_at,
              last_call_at=excluded.last_call_at, forwarded_at=excluded.forwarded_at,
              forwarded_by=excluded.forwarded_by, forward_note=excluded.forward_note,
              forward_type=excluded.forward_type, accepted_by=excluded.accepted_by,
              accepted_at=excluded.accepted_at,
              lead_key=CASE WHEN excluded.lead_key != '' THEN excluded.lead_key ELSE ratings.lead_key END,
              call_attempts=excluded.call_attempts,
              next_retry_at=excluded.next_retry_at,
              tried_calling_sent_at=excluded.tried_calling_sent_at,
              sold_car_id=excluded.sold_car_id,
              sold_reg=excluded.sold_reg,
              sale_id=excluded.sale_id""",
            (rating.client_id, rating.phone, rating.temp, rating.reason, rating.source, rating.showroom,
             _dt(rating.created_at), _dt(rating.updated_at), rating.updated_by, rating.assigned_to,
             rating.stage, _dt(rating.follow_up_at), _dt(rating.last_call_at),
             _dt(rating.forwarded_at), rating.forwarded_by, rating.forward_note, rating.forward_type,
             rating.accepted_by, _dt(rating.accepted_at), rating.lead_key,
             rating.call_attempts, _dt(rating.next_retry_at), _dt(rating.tried_calling_sent_at),
             rating.sold_car_id, rating.sold_reg, rating.sale_id),
        )

    @staticmethod
    def _visibility_sql(
        visible_assigned: str | None = None,
        visible_branches: tuple[str, ...] | None = None,
        visible_user: str | None = None,
    ) -> tuple[str, list[Any]]:
        if visible_assigned:
            return " AND assigned_to=?", [visible_assigned]
        if visible_branches is not None:
            if visible_branches:
                ph = ",".join("?" for _ in visible_branches)
                return f" AND showroom IN ({ph})", list(visible_branches)
            return " AND 1=0", []
        return "", []

    def rating_board_counts(
        self,
        client_id: str,
        *,
        today_start_utc_iso: str,
        tomorrow_start_utc_iso: str,
        manager_usernames: tuple[str, ...] = (),
        visible_assigned: str | None = None,
        visible_branches: tuple[str, ...] | None = None,
        visible_user: str | None = None,
    ) -> dict[str, int]:
        vis_sql, vis_vals = self._visibility_sql(visible_assigned, visible_branches, visible_user)
        if manager_usernames:
            mph = ",".join("?" for _ in manager_usernames)
            fwd_cond = f"(forwarded_at IS NOT NULL AND (assigned_to IS NULL OR assigned_to IN ({mph}))) OR assigned_to IN ({mph})"
            fwd_vals: list[Any] = [*manager_usernames, *manager_usernames]
        else:
            fwd_cond = "(forwarded_at IS NOT NULL AND assigned_to IS NULL)"
            fwd_vals = []
        sql = f"""
        SELECT
          SUM(CASE WHEN stage NOT IN ('sold','lost','nurture') AND temp='hot' THEN 1 ELSE 0 END),
          SUM(CASE WHEN stage NOT IN ('sold','lost','nurture') AND temp='warm' THEN 1 ELSE 0 END),
          SUM(CASE WHEN stage NOT IN ('sold','lost','nurture') AND temp='cold' THEN 1 ELSE 0 END),
          SUM(CASE WHEN stage NOT IN ('sold','lost','nurture') AND ({fwd_cond}) THEN 1 ELSE 0 END),
          SUM(CASE WHEN stage NOT IN ('sold','lost','nurture') AND follow_up_at IS NOT NULL AND follow_up_at < ? THEN 1 ELSE 0 END),
          SUM(CASE WHEN stage NOT IN ('sold','lost','nurture') AND follow_up_at IS NOT NULL AND follow_up_at < ? THEN 1 ELSE 0 END),
          SUM(CASE WHEN stage IN ('sold','lost') THEN 1 ELSE 0 END)
        FROM ratings WHERE client_id=?{vis_sql}
        """
        vals: list[Any] = [*fwd_vals, tomorrow_start_utc_iso, today_start_utc_iso, client_id, *vis_vals]
        with self._lock:
            row = self._connection.execute(sql, tuple(vals)).fetchone()
        keys = ("hot", "warm", "cold", "forwarded", "followups", "overdue", "closed")
        return {k: int(row[i] or 0) if row else 0 for i, k in enumerate(keys)}

    def list_rating_showrooms(self, client_id: str) -> list[str]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT DISTINCT showroom FROM ratings WHERE client_id=? AND showroom IS NOT NULL AND showroom!=''",
                (client_id,),
            ).fetchall()
        return [r[0] for r in rows]

    def rating_overview_stats(
        self,
        client_id: str,
        *,
        today_start_utc_iso: str,
        month_start_utc_iso: str,
        hot_15m_iso: str,
        warm_2h_iso: str,
        cold_24h_iso: str,
        fwd_4h_iso: str,
        visible_assigned: str | None = None,
        visible_branches: tuple[str, ...] | None = None,
        visible_user: str | None = None,
    ) -> dict[str, Any]:
        vis_sql, vis_vals = self._visibility_sql(visible_assigned, visible_branches, visible_user)
        with self._lock:
            agg = self._connection.execute(
                f"""SELECT
                  SUM(CASE WHEN created_at >= ? THEN 1 ELSE 0 END),
                  SUM(CASE WHEN temp='hot' AND created_at >= ? THEN 1 ELSE 0 END),
                  SUM(CASE WHEN last_call_at IS NOT NULL AND last_call_at >= ? THEN 1 ELSE 0 END),
                  SUM(CASE WHEN stage='sold' AND updated_at IS NOT NULL AND updated_at >= ? THEN 1 ELSE 0 END)
                FROM ratings WHERE client_id=?{vis_sql}""",
                (today_start_utc_iso, today_start_utc_iso, today_start_utc_iso, month_start_utc_iso, client_id, *vis_vals),
            ).fetchone()
            stage_rows = self._connection.execute(
                f"SELECT stage, COUNT(*) FROM ratings WHERE client_id=?{vis_sql} GROUP BY stage",
                (client_id, *vis_vals),
            ).fetchall()
            room_rows = self._connection.execute(
                f"SELECT COALESCE(NULLIF(showroom,''), 'No showroom'), COUNT(*) FROM ratings WHERE client_id=? AND stage NOT IN ('sold','lost'){vis_sql} GROUP BY 1",
                (client_id, *vis_vals),
            ).fetchall()
            sla_cond = (
                "(forwarded_at IS NOT NULL AND assigned_to IS NULL AND forwarded_at < ?) OR "
                "(last_call_at IS NULL AND ((temp='hot' AND created_at < ?) OR (temp='warm' AND created_at < ?) OR (temp='cold' AND created_at < ?)))"
            )
            sla_vals = (client_id, fwd_4h_iso, hot_15m_iso, warm_2h_iso, cold_24h_iso, *vis_vals)
            sla_count = int(self._connection.execute(
                f"SELECT COUNT(*) FROM ratings WHERE client_id=? AND stage NOT IN ('sold','lost') AND ({sla_cond}){vis_sql}",
                sla_vals,
            ).fetchone()[0])
            sla_rows = self._connection.execute(
                f"SELECT * FROM ratings WHERE client_id=? AND stage NOT IN ('sold','lost') AND ({sla_cond}){vis_sql} ORDER BY created_at ASC LIMIT 10",
                sla_vals,
            ).fetchall()
        return {
            "new_today": int(agg[0] or 0) if agg else 0,
            "hot_today": int(agg[1] or 0) if agg else 0,
            "called_today": int(agg[2] or 0) if agg else 0,
            "sold_month": int(agg[3] or 0) if agg else 0,
            "stages": {r[0]: int(r[1]) for r in stage_rows},
            "showrooms": sorted(((r[0], int(r[1])) for r in room_rows), key=lambda kv: -kv[1]),
            "sla_count": sla_count,
            "sla_ratings": [self._rating(r) for r in sla_rows],
        }

    def list_ratings_page(
        self,
        client_id: str,
        *,
        tab: str,
        showroom: str = "",
        assigned_to: str = "",
        forward_type: str = "",
        q: str = "",
        limit: int = 12,
        offset: int = 0,
        tomorrow_start_utc_iso: str = "",
        manager_usernames: tuple[str, ...] = (),
        visible_assigned: str | None = None,
        visible_branches: tuple[str, ...] | None = None,
        visible_user: str | None = None,
        now_iso: str = "",
    ) -> tuple[list[Rating], int, list[str]]:
        vis_sql, vis_vals = self._visibility_sql(visible_assigned, visible_branches, visible_user)
        conds = ["client_id=?"]
        vals: list[Any] = [client_id]
        if tab == "closed":
            conds.append("stage IN ('sold','lost')")
        else:
            conds.append("stage NOT IN ('sold','lost','nurture')")
            if tab in ("hot", "warm", "cold"):
                conds.append("temp=?")
                vals.append(tab)
            elif tab == "followups":
                conds.append("follow_up_at IS NOT NULL AND follow_up_at < ?")
                vals.append(tomorrow_start_utc_iso)
            elif tab == "forwarded":
                if manager_usernames:
                    mph = ",".join("?" for _ in manager_usernames)
                    conds.append(f"((forwarded_at IS NOT NULL AND (assigned_to IS NULL OR assigned_to IN ({mph}))) OR assigned_to IN ({mph}))")
                    vals.extend([*manager_usernames, *manager_usernames])
                else:
                    conds.append("(forwarded_at IS NOT NULL AND assigned_to IS NULL)")
        if showroom:
            conds.append("showroom=?")
            vals.append(showroom)
        if assigned_to:
            conds.append("assigned_to=?")
            vals.append(assigned_to)
        if forward_type:
            conds.append("forward_type=?")
            vals.append(forward_type)
        needle = q.strip().lower()
        if needle:
            escaped = needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            like = f"%{escaped}%"
            conds.append(
                "(LOWER(phone) LIKE ? ESCAPE '\\' OR LOWER(reason) LIKE ? ESCAPE '\\' "
                "OR LOWER(COALESCE(showroom,'')) LIKE ? ESCAPE '\\' OR LOWER(forward_note) LIKE ? ESCAPE '\\' "
                "OR EXISTS (SELECT 1 FROM customers c WHERE c.client_id=ratings.client_id AND c.phone=ratings.phone AND LOWER(COALESCE(c.name,'')) LIKE ? ESCAPE '\\') "
                "OR EXISTS (SELECT 1 FROM enquiries e WHERE e.client_id=ratings.client_id AND e.phone=ratings.phone AND (LOWER(COALESCE(e.name,'')) LIKE ? ESCAPE '\\' OR LOWER(COALESCE(e.interest,'')) LIKE ? ESCAPE '\\')))"
            )
            vals.extend([like, like, like, like, like, like, like])
        where = " AND ".join(conds) + vis_sql
        all_vals = tuple([*vals, *vis_vals])
        order_vals: list[Any] = []
        if tab == "followups":
            order = "follow_up_at ASC"
        elif tab != "closed" and now_iso:
            order = (
                "CASE WHEN temp='hot' THEN 0 ELSE 1 END ASC, "
                "CASE WHEN next_retry_at IS NOT NULL AND next_retry_at <= ? THEN 0 ELSE 1 END ASC, "
                "CASE WHEN next_retry_at IS NOT NULL AND next_retry_at <= ? THEN next_retry_at END ASC, "
                "COALESCE(updated_at, created_at) DESC"
            )
            order_vals = [now_iso, now_iso]
        else:
            order = "COALESCE(updated_at, created_at) DESC"
        with self._lock:
            total = int(self._connection.execute(f"SELECT COUNT(*) FROM ratings WHERE {where}", all_vals).fetchone()[0])
            rows = self._connection.execute(
                f"SELECT * FROM ratings WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?",
                (*all_vals, *order_vals, limit, offset),
            ).fetchall()
            room_rows = self._connection.execute(
                f"SELECT DISTINCT showroom FROM ratings WHERE client_id=? AND showroom IS NOT NULL AND showroom!=''{vis_sql}",
                (client_id, *vis_vals),
            ).fetchall()
        rooms = [r[0] for r in room_rows]
        return [self._rating(r) for r in rows], total, rooms

    def save_yard_car(self, car: YardCar) -> None:
        self._execute(
            """INSERT INTO yard_cars (
                client_id, car_id, branch, make, model, variant, year, fuel,
                transmission, km_driven, color, owners, price, body_type, status,
                added_by, added_at, updated_at,
                sold_to_lead_key, sold_price, sold_at, sold_by,
                reserved_for_lead_key, reserved_at, reserved_until, reserved_by,
                reservation_extensions, reg_no
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (client_id, car_id) DO UPDATE SET
              branch=excluded.branch, make=excluded.make, model=excluded.model,
              variant=excluded.variant, year=excluded.year, fuel=excluded.fuel,
              transmission=excluded.transmission, km_driven=excluded.km_driven,
              color=excluded.color, owners=excluded.owners, price=excluded.price,
              body_type=excluded.body_type, status=excluded.status, updated_at=excluded.updated_at,
              sold_to_lead_key=excluded.sold_to_lead_key, sold_price=excluded.sold_price,
              sold_at=excluded.sold_at, sold_by=excluded.sold_by,
              reserved_for_lead_key=excluded.reserved_for_lead_key, reserved_at=excluded.reserved_at,
              reserved_until=excluded.reserved_until, reserved_by=excluded.reserved_by,
              reservation_extensions=excluded.reservation_extensions, reg_no=excluded.reg_no""",
            (car.client_id, car.car_id, car.branch, car.make, car.model, car.variant,
             car.year, car.fuel, car.transmission, car.km_driven, car.color, car.owners,
             car.price, car.body_type, car.status, car.added_by, _dt(car.added_at), _dt(car.updated_at),
             car.sold_to_lead_key, car.sold_price, _dt(car.sold_at), car.sold_by,
             car.reserved_for_lead_key, _dt(car.reserved_at), _dt(car.reserved_until), car.reserved_by,
             car.reservation_extensions, car.reg_no),
        )

    @staticmethod
    def _yard_car(row: sqlite3.Row) -> YardCar:
        keys = row.keys()
        return YardCar(
            client_id=row["client_id"], car_id=row["car_id"], branch=row["branch"],
            make=row["make"], model=row["model"], variant=row["variant"],
            year=row["year"], fuel=row["fuel"], transmission=row["transmission"],
            km_driven=row["km_driven"], color=row["color"], owners=row["owners"],
            price=row["price"], body_type=row["body_type"], status=row["status"],
            added_by=row["added_by"], added_at=_read_dt(row["added_at"]),
            updated_at=_read_dt(row["updated_at"]),
            sold_to_lead_key=row["sold_to_lead_key"] if "sold_to_lead_key" in keys and row["sold_to_lead_key"] else "",
            sold_price=row["sold_price"] if "sold_price" in keys else None,
            sold_at=_read_dt(row["sold_at"]) if "sold_at" in keys else None,
            sold_by=row["sold_by"] if "sold_by" in keys else None,
            reserved_for_lead_key=row["reserved_for_lead_key"] if "reserved_for_lead_key" in keys and row["reserved_for_lead_key"] else "",
            reserved_at=_read_dt(row["reserved_at"]) if "reserved_at" in keys else None,
            reserved_until=_read_dt(row["reserved_until"]) if "reserved_until" in keys else None,
            reserved_by=row["reserved_by"] if "reserved_by" in keys else None,
            reservation_extensions=int(row["reservation_extensions"]) if "reservation_extensions" in keys and row["reservation_extensions"] is not None else 0,
            reg_no=row["reg_no"] if "reg_no" in keys and row["reg_no"] else "",
        )

    def delete_yard_car(self, client_id: str, car_id: str) -> bool:
        cur = self._execute("DELETE FROM yard_cars WHERE client_id=? AND car_id=?", (client_id, car_id))
        return cur.rowcount > 0

    def remove_yard_cars_listed_elsewhere(self, client_id: str, plates: set[str]) -> list[YardCar]:
        """Delete the AVAILABLE yard cars whose plate is now in the dealer's app (the app's record takes over).
        Reserved and sold ones stay: they are not offered to customers anyway, and they carry lead history."""
        if not plates:
            return []
        gone = [yc for yc in self.list_yard_cars(client_id)
                if yc.reg_no and yc.reg_no in plates and (yc.status or "").strip().lower() == "available"]
        for yc in gone:
            self.delete_yard_car(client_id, yc.car_id)
        return gone

    def get_yard_car(self, client_id: str, car_id: str) -> YardCar | None:
        row = self._one("SELECT * FROM yard_cars WHERE client_id=? AND car_id=?", (client_id, car_id))
        return self._yard_car(row) if row else None

    def list_yard_cars(self, client_id: str, branch: str | None = None) -> list[YardCar]:
        sql, vals = "SELECT * FROM yard_cars WHERE client_id=?", [client_id]
        if branch:
            sql, vals = sql + " AND branch=?", vals + [branch]
        with self._lock:
            rows = self._connection.execute(sql + " ORDER BY added_at DESC", tuple(vals)).fetchall()
        return [self._yard_car(r) for r in rows]

    def sell_lead_and_yard_car(
        self,
        client_id: str,
        phone: str,
        lead_key: str,
        *,
        car_id: str,
        sold_reg: str = "",
        sale_id: str = "",
        allow_override: bool = False,
        sold_price: int,
        sold_at: datetime,
        sold_by: str,
        now: datetime,
        activity_text: str,
    ) -> dict[str, Any]:
        eff_sale_id = sale_id or new_id()
        norm_reg = "".join((sold_reg or "").upper().split())
        override_info: dict[str, Any] = {"overridden_lead_key": "", "overridden_by": ""}
        with self._lock, self._connection:
            if car_id:
                row = self._connection.execute(
                    "SELECT status, reserved_for_lead_key, reserved_by FROM yard_cars WHERE client_id=? AND car_id=?",
                    (client_id, car_id),
                ).fetchone()
                if not row or row["status"] == "sold":
                    raise ValueError("This car was already sold or is no longer available.")
                if row["status"] == "reserved" and row["reserved_for_lead_key"] and row["reserved_for_lead_key"] != lead_key:
                    if not allow_override:
                        raise ValueError("This car is reserved for another lead.")
                    prev_key = row["reserved_for_lead_key"]
                    prev_by = row["reserved_by"] or ""
                    override_info = {"overridden_lead_key": prev_key, "overridden_by": prev_by}
                    prev_r = self._connection.execute(
                        "SELECT phone FROM ratings WHERE client_id=? AND lead_key=?",
                        (client_id, prev_key),
                    ).fetchone()
                    if prev_r:
                        self._connection.execute(
                            "INSERT INTO lead_activity (client_id, id, phone, kind, by, text, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                            (
                                client_id, new_id(), prev_r["phone"], "note", sold_by,
                                f"Reservation override: {car_id} sold to another lead by {sold_by} (was reserved by {prev_by or 'staff'})",
                                _dt(now), None,
                            ),
                        )
                cur = self._connection.execute(
                    """UPDATE yard_cars
                       SET status='sold', sold_to_lead_key=?, sold_price=?, sold_at=?, sold_by=?,
                           reserved_for_lead_key='', reserved_at=NULL, reserved_until=NULL,
                           reserved_by=NULL, reservation_extensions=0, updated_at=?
                       WHERE client_id=? AND car_id=? AND status IN ('available', 'reserved')""",
                    (lead_key, sold_price, _dt(sold_at), sold_by, _dt(now), client_id, car_id),
                )
                if cur.rowcount == 0:
                    raise ValueError("This car was already sold or is no longer available.")
            if norm_reg:
                self._connection.execute(
                    """INSERT INTO sold_registrations (client_id, registration, sale_id, sold_to_lead_key, sold_at)
                       VALUES (?, ?, ?, ?, ?)
                       ON CONFLICT (client_id, registration) DO UPDATE SET
                         sale_id=excluded.sale_id, sold_to_lead_key=excluded.sold_to_lead_key, sold_at=excluded.sold_at""",
                    (client_id, norm_reg, eff_sale_id, lead_key, _dt(sold_at)),
                )
            self._connection.execute(
                """UPDATE ratings
                   SET stage='sold', follow_up_at=NULL, next_retry_at=NULL,
                       sold_car_id=?, sold_reg=?, sale_id=?, updated_at=?
                   WHERE client_id=? AND phone=?""",
                (car_id, norm_reg, eff_sale_id, _dt(now), client_id, phone),
            )
            self._connection.execute(
                "UPDATE requirements SET status='fulfilled', closed_by_sale_id=?, updated_at=? WHERE client_id=? AND phone=? AND status='active'",
                (eff_sale_id, _dt(now), client_id, phone),
            )
            self._connection.execute(
                "UPDATE leads SET status='expired', updated_at=? WHERE client_id=? AND phone=? AND status IN ('pending_consent', 'active', 'notified')",
                (_dt(now), client_id, phone),
            )
            self._connection.execute(
                "INSERT INTO lead_activity (client_id, id, phone, kind, by, text, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (client_id, new_id(), phone, "stage", sold_by, activity_text, _dt(now), None),
            )
        return override_info

    def undo_sale(
        self,
        client_id: str,
        phone: str,
        *,
        car_id: str,
        sold_reg: str = "",
        sale_id: str = "",
        actor: str,
        now: datetime,
        activity_text: str,
    ) -> None:
        norm_reg = "".join((sold_reg or "").upper().split())
        with self._lock, self._connection:
            if car_id:
                self._connection.execute(
                    """UPDATE yard_cars
                       SET status='available', sold_to_lead_key='', sold_price=NULL,
                           sold_at=NULL, sold_by=NULL, reservation_extensions=0, updated_at=?
                       WHERE client_id=? AND car_id=? AND status='sold'""",
                    (_dt(now), client_id, car_id),
                )
            if sale_id:
                self._connection.execute(
                    """UPDATE requirements
                       SET status='active', closed_by_sale_id='', updated_at=?
                       WHERE client_id=? AND closed_by_sale_id=? AND status='fulfilled'""",
                    (_dt(now), client_id, sale_id),
                )
            if sale_id or norm_reg:
                self._connection.execute(
                    "DELETE FROM sold_registrations WHERE client_id=? AND (sale_id=? OR registration=?)",
                    (client_id, sale_id, norm_reg),
                )
            self._connection.execute(
                "UPDATE ratings SET stage='negotiation', sold_car_id='', sold_reg='', sale_id='', updated_at=? WHERE client_id=? AND phone=?",
                (_dt(now), client_id, phone),
            )
            self._connection.execute(
                "INSERT INTO lead_activity (client_id, id, phone, kind, by, text, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (client_id, new_id(), phone, "stage", actor, activity_text, _dt(now), None),
            )

    def reserve_yard_car(
        self,
        client_id: str,
        phone: str,
        lead_key: str,
        *,
        car_id: str,
        reserved_by: str,
        reserved_at: datetime,
        reserved_until: datetime,
        allow_override: bool = False,
        activity_text: str,
    ) -> dict[str, Any]:
        info: dict[str, Any] = {"overridden_lead_key": "", "extended": False}
        with self._lock, self._connection:
            row = self._connection.execute(
                "SELECT status, reserved_for_lead_key, reserved_by, reserved_at, reserved_until, reservation_extensions FROM yard_cars WHERE client_id=? AND car_id=?",
                (client_id, car_id),
            ).fetchone()
            if not row or row["status"] == "sold":
                raise ValueError("This car is not available to reserve.")
            eff_reserved_at = reserved_at
            eff_reserved_until = reserved_until
            eff_ext = 0
            if row["status"] == "reserved":
                prev_key = row["reserved_for_lead_key"] or ""
                if prev_key == lead_key:
                    cur_ext = int(row["reservation_extensions"] or 0)
                    if cur_ext >= 1:
                        raise ValueError("Reservation can only be extended once (max 6 days total).")
                    base_start = _read_dt(row["reserved_at"]) or reserved_at
                    cur_until = _read_dt(row["reserved_until"]) or reserved_at
                    eff_reserved_at = base_start
                    eff_reserved_until = min(base_start + timedelta(days=6), cur_until + timedelta(days=3))
                    eff_ext = cur_ext + 1
                    info["extended"] = True
                else:
                    if not allow_override:
                        raise ValueError("This car is reserved for another lead.")
                    prev_by = row["reserved_by"] or ""
                    info["overridden_lead_key"] = prev_key
                    prev_r = self._connection.execute(
                        "SELECT phone FROM ratings WHERE client_id=? AND lead_key=?",
                        (client_id, prev_key),
                    ).fetchone()
                    if prev_r:
                        self._connection.execute(
                            "INSERT INTO lead_activity (client_id, id, phone, kind, by, text, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                            (
                                client_id, new_id(), prev_r["phone"], "note", reserved_by,
                                f"Reservation override: {car_id} reserved for another lead by {reserved_by} (was reserved by {prev_by or 'staff'})",
                                _dt(reserved_at), None,
                            ),
                        )
            self._connection.execute(
                """UPDATE yard_cars
                   SET status='reserved', reserved_for_lead_key=?, reserved_at=?, reserved_until=?,
                       reserved_by=?, reservation_extensions=?, updated_at=?
                   WHERE client_id=? AND car_id=?""",
                (lead_key, _dt(eff_reserved_at), _dt(eff_reserved_until), reserved_by, eff_ext,
                 _dt(reserved_at), client_id, car_id),
            )
            self._connection.execute(
                "INSERT INTO lead_activity (client_id, id, phone, kind, by, text, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (client_id, new_id(), phone, "note", reserved_by, activity_text, _dt(reserved_at), None),
            )
        return info

    def expire_reserved_yard_cars(self, client_id: str, now: datetime) -> int:
        with self._lock, self._connection:
            cur = self._connection.execute(
                """UPDATE yard_cars
                   SET status='available', reserved_for_lead_key='', reserved_at=NULL,
                       reserved_until=NULL, reserved_by=NULL, reservation_extensions=0, updated_at=?
                   WHERE client_id=? AND status='reserved'
                     AND reserved_until IS NOT NULL AND reserved_until<=?""",
                (_dt(now), client_id, _dt(now)),
            )
        return cur.rowcount

    def list_sold_registrations(self, client_id: str) -> set[str]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT registration FROM sold_registrations WHERE client_id=?",
                (client_id,),
            ).fetchall()
        return {r[0] for r in rows}

    def log_export(
        self,
        client_id: str,
        *,
        username: str,
        role: str,
        what: str,
        fmt: str,
        filters: str,
        row_count: int,
        at: datetime,
    ) -> None:
        self._execute(
            "INSERT INTO export_audit_logs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (client_id, new_id(), username, role, what, fmt, filters, row_count, _dt(at)),
        )

    def list_export_audit_logs(self, client_id: str, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM export_audit_logs WHERE client_id=? ORDER BY created_at DESC LIMIT ?",
                (client_id, limit),
            ).fetchall()
        return [
            {
                "id": r["id"],
                "username": r["username"],
                "role": r["role"],
                "what": r["what"],
                "fmt": r["fmt"],
                "filters": r["filters"],
                "row_count": int(r["row_count"]),
                "created_at": _read_dt(r["created_at"]),
            }
            for r in rows
        ]

    def get_login_attempt(self, username: str, ip: str) -> tuple[int, float]:
        row = self._one(
            "SELECT failed_count, locked_until FROM login_attempts WHERE username=? AND ip=?",
            (username, ip),
        )
        return (int(row["failed_count"]), float(row["locked_until"])) if row else (0, 0.0)

    def record_login_failure(
        self, username: str, ip: str, now_ts: float, max_failures: int, lock_seconds: int
    ) -> None:
        with self._lock:
            row = self._connection.execute(
                "SELECT failed_count, locked_until FROM login_attempts WHERE username=? AND ip=?",
                (username, ip),
            ).fetchone()
            prev_count = int(row["failed_count"]) if row else 0
            prev_lock = float(row["locked_until"]) if row else 0.0
            if prev_count >= max_failures and prev_lock <= now_ts:
                prev_count = 0
            new_count = prev_count + 1
            locked_until = (now_ts + lock_seconds) if new_count >= max_failures else 0.0
            self._connection.execute(
                """INSERT INTO login_attempts (username, ip, failed_count, locked_until)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (username, ip) DO UPDATE SET
                  failed_count=excluded.failed_count,
                  locked_until=excluded.locked_until""",
                (username, ip, new_count, locked_until),
            )
            self._connection.commit()

    def clear_login_attempts(self, username: str, ip: str | None = None) -> None:
        if ip is None:
            self._execute("DELETE FROM login_attempts WHERE username=?", (username,))
        else:
            self._execute("DELETE FROM login_attempts WHERE username=? AND ip=?", (username, ip))

    def migrate_removed_roles(
        self,
        client_id: str,
        removed_roles: frozenset[str],
        *,
        target_role: str = "marketing_manager",
    ) -> dict[str, Any]:
        """Deactivate staff with removed roles (never delete) and reassign CRM-held leads to marketing_manager."""
        if not removed_roles:
            return {"deactivated_users": [], "reassigned_leads": 0, "reassigned_to": target_role}
        ph = ",".join("?" for _ in removed_roles)
        with self._lock:
            removed_rows = self._connection.execute(
                f"SELECT username, name, role, active FROM staff_users WHERE client_id=? AND role IN ({ph}) ORDER BY name",
                (client_id, *removed_roles),
            ).fetchall()
            target_row = self._connection.execute(
                "SELECT username FROM staff_users WHERE client_id=? AND role=? AND active=1 ORDER BY created_at ASC LIMIT 1",
                (client_id, target_role),
            ).fetchone()
            target_username = target_row["username"] if target_row else target_role

            crm_usernames = [r["username"] for r in removed_rows if r["role"] == "crm"]
            reassigned = 0
            if crm_usernames:
                cph = ",".join("?" for _ in crm_usernames)
                cur = self._connection.execute(
                    f"UPDATE ratings SET assigned_to=? WHERE client_id=? AND assigned_to IN ({cph})",
                    (target_username, client_id, *crm_usernames),
                )
                reassigned = cur.rowcount

            self._connection.execute(
                f"UPDATE staff_users SET active=0 WHERE client_id=? AND role IN ({ph}) AND active=1",
                (client_id, *removed_roles),
            )
            self._connection.commit()

        deactivated = [
            {"username": r["username"], "name": r["name"], "role": r["role"]}
            for r in removed_rows
        ]
        return {
            "deactivated_users": deactivated,
            "reassigned_leads": reassigned,
            "reassigned_to": target_username,
        }

    def list_ratings(self, client_id: str, temp: str | None = None, showroom: str | None = None) -> list[Rating]:
        sql, values = "SELECT * FROM ratings WHERE client_id=?", [client_id]
        if temp:
            sql, values = sql + " AND temp=?", values + [temp]
        if showroom:
            sql, values = sql + " AND showroom=?", values + [showroom]
        with self._lock:
            rows = self._connection.execute(
                sql + " ORDER BY COALESCE(updated_at, created_at) DESC", values).fetchall()
        return [self._rating(row) for row in rows]

    # ---- dashboard logins and lead history

    @staticmethod
    def _json_tuple(raw: str | None) -> tuple[str, ...]:
        try:
            data = json.loads(raw or "[]")
            return tuple(str(x) for x in data) if isinstance(data, list) else ()
        except (ValueError, TypeError):
            return ()

    @staticmethod
    def _staff(row: sqlite3.Row) -> StaffUser:
        keys = row.keys()
        return StaffUser(
            client_id=row["client_id"], username=row["username"], name=row["name"],
            created_at=_read_dt(row["created_at"]), role=row["role"], pin_hash=row["pin_hash"],
            showroom=row["showroom"], active=bool(row["active"]),
            phone=row["phone"] if "phone" in keys else None,
            department=row["department"] if "department" in keys and row["department"] else "",
            reports_to=row["reports_to"] if "reports_to" in keys else None,
            assigned_branches=SQLiteRepository._json_tuple(row["assigned_branches"]) if "assigned_branches" in keys else (),
            role_label=row["role_label"] if "role_label" in keys and row["role_label"] else "",
            allowed_sections=SQLiteRepository._json_tuple(row["allowed_sections"]) if "allowed_sections" in keys else (),
            capabilities=SQLiteRepository._json_tuple(row["capabilities"]) if "capabilities" in keys else (),
            employee_id=row["employee_id"] if "employee_id" in keys and row["employee_id"] else "",
            branch_id=row["branch_id"] if "branch_id" in keys and row["branch_id"] else "",
            requires_branch_assignment=bool(row["requires_branch_assignment"]) if "requires_branch_assignment" in keys else False,
            auth_version=int(row["auth_version"]) if "auth_version" in keys and row["auth_version"] is not None else 1,
        )

    def get_staff(self, client_id: str, username: str) -> StaffUser | None:
        row = self._one("SELECT * FROM staff_users WHERE client_id=? AND username=?", (client_id, username))
        return self._staff(row) if row else None

    def save_staff(self, user: StaffUser) -> None:
        self._execute(
            """INSERT INTO staff_users (
                client_id, username, name, role, pin_hash, showroom, active, created_at,
                phone, department, reports_to, assigned_branches, role_label, allowed_sections, capabilities
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (client_id, username) DO UPDATE SET
              name=excluded.name, role=excluded.role, pin_hash=excluded.pin_hash,
              showroom=excluded.showroom, active=excluded.active,
              phone=excluded.phone, department=excluded.department,
              reports_to=excluded.reports_to, assigned_branches=excluded.assigned_branches,
              role_label=excluded.role_label, allowed_sections=excluded.allowed_sections,
              capabilities=excluded.capabilities""",
            (user.client_id, user.username, user.name, user.role, user.pin_hash, user.showroom,
             int(user.active), _dt(user.created_at), user.phone, user.department, user.reports_to,
             json.dumps(list(user.assigned_branches)), user.role_label,
             json.dumps(list(user.allowed_sections)), json.dumps(list(user.capabilities))),
        )

    def list_staff(self, client_id: str, active_only: bool = True) -> list[StaffUser]:
        sql = "SELECT * FROM staff_users WHERE client_id=?" + (" AND active=1" if active_only else "")
        with self._lock:
            rows = self._connection.execute(sql + " ORDER BY name", (client_id,)).fetchall()
        return [self._staff(row) for row in rows]

    @staticmethod
    def _activity(row: sqlite3.Row) -> LeadActivity:
        keys = row.keys()
        return LeadActivity(
            client_id=row["client_id"], phone=row["phone"], kind=row["kind"], by=row["by"],
            created_at=_read_dt(row["created_at"]), text=row["text"], id=row["id"],
            updated_at=_read_dt(row["updated_at"]) if "updated_at" in keys else None,
        )

    def add_activity(self, activity: LeadActivity) -> None:
        self._execute(
            """INSERT INTO lead_activity (client_id, id, phone, kind, by, text, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (activity.client_id, activity.id, activity.phone, activity.kind, activity.by, activity.text,
             _dt(activity.created_at), _dt(activity.updated_at)),
        )
        self._emit(activity.client_id, "conversation.updated", {"phone": activity.phone, "activity": activity.kind})

    def list_activity(self, client_id: str, phone: str, limit: int = 50,
                      kind: str | None = None) -> list[LeadActivity]:
        sql = "SELECT * FROM lead_activity WHERE client_id=? AND phone=?"
        params: list[Any] = [client_id, phone]
        if kind is not None:
            sql += " AND kind=?"
            params.append(kind)
        sql += " ORDER BY created_at DESC, rowid DESC LIMIT ?"
        params.append(limit)
        with self._lock:
            rows = self._connection.execute(sql, tuple(params)).fetchall()
        return [self._activity(r) for r in rows]

    def list_activity_by_kind(self, client_id: str, kind: str, since: datetime,
                              limit: int = 500) -> list[LeadActivity]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM lead_activity WHERE client_id=? AND kind=? AND created_at>=? "
                "ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (client_id, kind, _dt(since), limit),
            ).fetchall()
        return [self._activity(r) for r in rows]

    def get_activity(self, client_id: str, activity_id: str) -> LeadActivity | None:
        row = self._one("SELECT * FROM lead_activity WHERE client_id=? AND id=?", (client_id, activity_id))
        return self._activity(row) if row else None

    def update_activity(self, client_id: str, activity_id: str, text: str, at: datetime) -> LeadActivity:
        cursor = self._execute(
            "UPDATE lead_activity SET text=?, updated_at=? WHERE client_id=? AND id=?",
            (text, _dt(at), client_id, activity_id),
        )
        if cursor.rowcount == 0:
            raise NotFound(activity_id)
        updated = self.get_activity(client_id, activity_id)
        if updated:
            self._emit(client_id, "conversation.updated", {"phone": updated.phone, "activity": updated.kind})
            return updated
        raise NotFound(activity_id)

    def delete_activity(self, client_id: str, activity_id: str) -> bool:
        existing = self.get_activity(client_id, activity_id)
        cursor = self._execute("DELETE FROM lead_activity WHERE client_id=? AND id=?", (client_id, activity_id))
        if cursor.rowcount and existing:
            self._emit(client_id, "conversation.updated", {"phone": existing.phone, "activity": existing.kind})
            return True
        return False

    def get_setting(self, client_id: str, key: str) -> str | None:
        row = self._one("SELECT value FROM client_settings WHERE client_id=? AND key=?", (client_id, key))
        return str(row["value"]) if row else None

    def set_setting(self, client_id: str, key: str, value: str, at: datetime) -> None:
        self._execute(
            """INSERT INTO client_settings (client_id, key, value, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT (client_id, key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at""",
            (client_id, key, value, _dt(at)),
        )

    def delete_customer_data(self, client_id: str, phone: str) -> DeletionReport:
        tables = ("messages", "pending_actions", "enquiries", "leads", "requirements", "alerts", "ratings",
                  "lead_activity", "customers")
        counts: dict[str, int] = {}
        with self._lock:
            for table in tables:
                cursor = self._connection.execute(
                    f"DELETE FROM {table} WHERE client_id=? AND phone=?", (client_id, phone)
                )
                if cursor.rowcount:
                    counts[table] = cursor.rowcount
            self._connection.commit()
        self._emit(client_id, "customer.deleted", {"phone": phone})
        return DeletionReport(counts)

    def purge_old_data(self, client_id: str, cutoff: datetime) -> DeletionReport:
        cutoff_text = _dt(cutoff)
        predicates = {
            "messages": "ts < ?",
            "pending_actions": "created_at < ?",
            "cached_media": "expires_at < ?",
            "processed_events": "expires_at < ?",
        }
        counts: dict[str, int] = {}
        with self._lock:
            for table, predicate in predicates.items():
                cursor = self._connection.execute(
                    f"DELETE FROM {table} WHERE client_id=? AND {predicate}",
                    (client_id, cutoff_text),
                )
                if cursor.rowcount:
                    counts[table] = cursor.rowcount
            self._connection.commit()
        return DeletionReport(counts)

    # ── Durable Inbound Webhook Queue (Stage 12.5) ────────────────────────

    def has_durable_webhook_table(self) -> bool:
        with self._lock:
            return self._table_exists("inbound_webhook_events")

    def enqueue_inbound_webhook_event(
        self,
        client_id: str,
        *,
        event_id: str,
        event_kind: str,
        number_id: str = "",
        phone: str = "",
        payload_json: str,
        now: datetime,
        max_attempts: int = 5,
    ) -> bool:
        """Persist an inbound webhook event durably before HTTP 200 acknowledgement."""
        ts = _dt(now) or ""
        with self._lock, self._connection:
            cur = self._connection.execute(
                """INSERT INTO inbound_webhook_events (
                    client_id, event_id, event_kind, number_id, phone, payload_json,
                    status, attempt_count, max_attempts, next_retry_at,
                    lease_owner, lease_expires_at, last_error, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'pending', 0, ?, ?, '', '', '', ?, ?)
                ON CONFLICT (client_id, event_id) DO NOTHING""",
                (client_id, event_id, event_kind, number_id, phone, payload_json, max_attempts, ts, ts, ts),
            )
            return bool(cur.rowcount)

    def claim_inbound_webhook_event(
        self,
        client_id: str,
        *,
        event_id: str,
        lease_owner: str,
        lease_seconds: int = 60,
        now: datetime,
    ) -> dict[str, Any] | None:
        """Atomically claim a pending or lease-expired inbound webhook event."""
        ts = _dt(now) or ""
        lease_exp = _dt(now + timedelta(seconds=max(5, int(lease_seconds)))) or ""
        with self._lock, self._connection:
            row = self._connection.execute(
                """SELECT * FROM inbound_webhook_events
                   WHERE client_id=? AND event_id=?
                     AND ((status='pending' AND next_retry_at <= ?)
                       OR (status='processing' AND lease_expires_at <= ?))""",
                (client_id, event_id, ts, ts),
            ).fetchone()
            if not row:
                return None
            cur = self._connection.execute(
                """UPDATE inbound_webhook_events
                   SET status='processing',
                       attempt_count=attempt_count + 1,
                       lease_owner=?,
                       lease_expires_at=?,
                       updated_at=?
                   WHERE client_id=? AND event_id=? AND status=?""",
                (lease_owner, lease_exp, ts, client_id, event_id, row["status"]),
            )
            if not cur.rowcount:
                return None
            updated = self._connection.execute(
                "SELECT * FROM inbound_webhook_events WHERE client_id=? AND event_id=?",
                (client_id, event_id),
            ).fetchone()
            return dict(updated) if updated else None

    def complete_inbound_webhook_event(self, client_id: str, *, event_id: str, now: datetime) -> None:
        ts = _dt(now) or ""
        with self._lock, self._connection:
            self._connection.execute(
                """UPDATE inbound_webhook_events
                   SET status='processed', lease_owner='', lease_expires_at='',
                       processed_at=?, updated_at=?
                   WHERE client_id=? AND event_id=?""",
                (ts, ts, client_id, event_id),
            )

    def fail_inbound_webhook_event(
        self,
        client_id: str,
        *,
        event_id: str,
        error: str,
        now: datetime,
        backoff_seconds: int = 30,
    ) -> str:
        ts = _dt(now) or ""
        next_at = _dt(now + timedelta(seconds=max(1, int(backoff_seconds)))) or ""
        clean_err = (error or "")[:500]
        with self._lock, self._connection:
            row = self._connection.execute(
                "SELECT attempt_count, max_attempts FROM inbound_webhook_events WHERE client_id=? AND event_id=?",
                (client_id, event_id),
            ).fetchone()
            if not row:
                return "missing"
            new_status = "dead_letter" if int(row["attempt_count"]) >= int(row["max_attempts"]) else "pending"
            self._connection.execute(
                """UPDATE inbound_webhook_events
                   SET status=?, next_retry_at=?, lease_owner='', lease_expires_at='',
                       last_error=?, updated_at=?
                   WHERE client_id=? AND event_id=?""",
                (new_status, next_at, clean_err, ts, client_id, event_id),
            )
            return new_status

    def list_due_inbound_webhook_events(
        self, client_id: str, *, now: datetime, limit: int = 25
    ) -> list[dict[str, Any]]:
        ts = _dt(now) or ""
        with self._lock:
            rows = self._connection.execute(
                """SELECT * FROM inbound_webhook_events
                   WHERE client_id=?
                     AND ((status='pending' AND next_retry_at <= ?)
                       OR (status='processing' AND lease_expires_at <= ?))
                   ORDER BY created_at ASC LIMIT ?""",
                (client_id, ts, ts, max(1, min(limit, 200))),
            ).fetchall()
            return [dict(r) for r in rows]