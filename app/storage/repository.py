"""The storage interface. Business code depends only on this Protocol.

Implementations: SQLiteRepository (local, tests) and DynamoRepository (AWS, Day 2 evening).
Both must pass tests/storage/test_repository_contract.py.

Atomic operations (the ones that protect against double-sends) are called out
below. Implementations must make them atomic, not read-then-write.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any, Literal, Protocol

from app.storage.models import (
    AlertLog,
    AlertStatus,
    ConsentSource,
    Customer,
    DeletionReport,
    Enquiry,
    EnquiryStatus,
    Lead,
    LeadActivity,
    LeadStatus,
    Message,
    MessageStatus,
    PendingAction,
    Rating,
    Requirement,
    RequirementStatus,
    StaffUser,
    YardCar,
)


class NotFound(KeyError):
    """The requested record does not exist (for this client)."""


class Repository(Protocol):
    # ------------------------------------------------------------------ customers
    def get_customer(self, client_id: str, phone: str) -> Customer | None: ...

    def get_or_create_customer(self, client_id: str, phone: str, now: datetime) -> Customer: ...

    def save_customer(self, customer: Customer) -> None:
        """Insert or fully replace."""
        ...

    def list_customers(self, client_id: str, limit: int = 100) -> list[Customer]:
        """Most recently active first (by last inbound/outbound message)."""
        ...

    def list_paused_customers(self, client_id: str) -> list[Customer]: ...

    # ------------------------------------------------------------------ hot / warm / cold ratings
    def get_rating(self, client_id: str, phone: str) -> Rating | None: ...

    def save_rating(self, rating: Rating) -> None:
        """Insert or replace (one rating per customer)."""
        ...

    def list_ratings(self, client_id: str, temp: str | None = None, showroom: str | None = None) -> list[Rating]:
        """Most recently changed first; optionally only one temperature and/or showroom."""
        ...

    def get_rating_by_key(self, client_id: str, lead_key: str) -> Rating | None: ...

    def backfill_rating_keys(
        self,
        client_id: str,
        key_fn: Callable[[str], str],
        *,
        recompute: bool = False,
        batch_size: int = 500,
    ) -> int: ...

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
    ) -> dict[str, int]: ...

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
    ) -> tuple[list[Rating], int, list[str]]: ...

    def list_rating_showrooms(self, client_id: str) -> list[str]: ...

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
    ) -> dict[str, Any]: ...

    # ------------------------------------------------------------------ yard inventory & login throttling
    def save_yard_car(self, car: YardCar) -> None: ...

    def get_yard_car(self, client_id: str, car_id: str) -> YardCar | None: ...

    def list_yard_cars(self, client_id: str, branch: str | None = None) -> list[YardCar]: ...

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
    ) -> dict[str, Any]: ...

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
    ) -> None: ...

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
    ) -> dict[str, Any]: ...

    def expire_reserved_yard_cars(self, client_id: str, now: datetime) -> int: ...

    def list_sold_registrations(self, client_id: str) -> set[str]: ...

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
    ) -> None: ...

    def list_export_audit_logs(self, client_id: str, limit: int = 100) -> list[dict[str, Any]]: ...

    def get_login_attempt(self, username: str, ip: str) -> tuple[int, float]: ...

    def record_login_failure(
        self, username: str, ip: str, now_ts: float, max_failures: int, lock_seconds: int
    ) -> None: ...

    def clear_login_attempts(self, username: str, ip: str | None = None) -> None: ...

    def migrate_removed_roles(
        self,
        client_id: str,
        removed_roles: frozenset[str],
        *,
        target_role: str = "marketing_manager",
    ) -> dict[str, Any]: ...

    # ------------------------------------------------------------------ dashboard logins and lead history
    def get_staff(self, client_id: str, username: str) -> StaffUser | None: ...

    def save_staff(self, user: StaffUser) -> None:
        """Insert or update (the username is the key)."""
        ...

    def list_staff(self, client_id: str, active_only: bool = True) -> list[StaffUser]: ...

    def add_activity(self, activity: LeadActivity) -> None: ...

    def list_activity(self, client_id: str, phone: str, limit: int = 50,
                      kind: str | None = None) -> list[LeadActivity]:
        """Newest first."""
        ...

    def list_activity_by_kind(self, client_id: str, kind: str, since: datetime,
                              limit: int = 500) -> list[LeadActivity]:
        """Newest first across all customers of a client."""
        ...

    def get_activity(self, client_id: str, activity_id: str) -> LeadActivity | None: ...

    def update_activity(self, client_id: str, activity_id: str, text: str, at: datetime) -> LeadActivity:
        """Raises NotFound."""
        ...

    def delete_activity(self, client_id: str, activity_id: str) -> bool: ...

    def set_consent(self, client_id: str, phone: str, *, source: ConsentSource,
                    recorded_by: str, at: datetime) -> None:
        """Record consent and clear any earlier opt-out. Creates the customer if needed."""
        ...

    def set_opted_out(self, client_id: str, phone: str, at: datetime | None) -> None:
        """at=None means opted back in (START)."""
        ...

    def set_bot_paused(self, client_id: str, phone: str, paused: bool, *,
                       at: datetime, reason: str | None = None) -> None: ...

    def set_customer_number(self, client_id: str, phone: str, number_id: str, now: datetime) -> None: ...

    def mark_conversation_read(self, client_id: str, phone: str, at: datetime) -> int: ...

    def count_unread(self, client_id: str, phone: str) -> int: ...

    # ------------------------------------------------------------------ messages
    def add_message(self, message: Message) -> None:
        """Also updates the customer's last_inbound_at / last_outbound_at."""
        ...

    def get_message(self, client_id: str, message_id: str) -> Message | None: ...

    def find_message_by_media(self, client_id: str, media_id: str) -> Message | None: ...

    def list_messages(self, client_id: str, phone: str, limit: int = 50) -> list[Message]:
        """The newest `limit` messages, returned oldest-first (ready for an LLM prompt).

        Messages with the same timestamp keep the order they were added in.
        """
        ...

    def list_messages_page(self, client_id: str, phone: str, *, limit: int = 50,
                           before_seq: int | None = None,
                           after_seq: int | None = None) -> tuple[list[Message], bool]: ...

    def update_message_delivery(self, client_id: str, message_id: str, *, status: MessageStatus,
                                wa_id: str | None = None, error: str | None = None) -> Message | None: ...

    def apply_echo_mutation(self, client_id: str, original_wa_id: str, *,
                            action: Literal["edit", "revoke"], new_text: str | None = None,
                            at: datetime | None = None) -> Message | None: ...

    def latest_human_outbound_at(self, client_id: str, phone: str) -> datetime | None: ...

    def list_conversation_phones(self, client_id: str) -> list[str]: ...

    def count_unread_conversations(self, client_id: str) -> int: ...

    def inbox_filter_counts(
        self,
        client_id: str,
        *,
        auto_resume_cutoff: datetime,
        manual_reasons: frozenset[str],
    ) -> dict[str, int]: ...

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
    ) -> tuple[list[dict[str, Any]], int]: ...

    def latest_staff_outbound_message(self, client_id: str, phone: str) -> Message | None: ...

    def latest_handoff_summary_message(self, client_id: str, phone: str) -> str | None: ...

    def list_customers_by_phones(self, client_id: str, phones: list[str]) -> dict[str, Customer]: ...

    def list_latest_messages_by_phones(self, client_id: str, phones: list[str]) -> dict[str, Message]: ...

    def list_open_leads_by_phones(self, client_id: str, phones: list[str]) -> dict[str, Lead]: ...

    def list_active_requirements_by_phones(self, client_id: str, phones: list[str]) -> dict[str, list[Requirement]]: ...

    def has_sulaimani_since_restart(self, client_id: str, phone: str, limit: int = 300) -> bool: ...

    def conversation_summaries(self, client_id: str, search: str = "") -> list[dict[str, Any]]: ...

    # ------------------------------------------------------------------ pending (voice confirm)
    def set_pending_action(self, action: PendingAction) -> None:
        """At most one per customer; replaces any previous one."""
        ...

    def get_pending_action(self, client_id: str, phone: str) -> PendingAction | None: ...

    def clear_pending_action(self, client_id: str, phone: str) -> None: ...

    # ------------------------------------------------------------------ enquiries
    def create_enquiry(self, enquiry: Enquiry) -> None: ...

    def get_enquiry(self, client_id: str, enquiry_id: str) -> Enquiry | None: ...

    def update_enquiry_status(self, client_id: str, enquiry_id: str, status: EnquiryStatus,
                           at: datetime) -> None:
        """Raises NotFound."""
        ...

    def list_enquiries(self, client_id: str, status: EnquiryStatus | None = None,
                   limit: int = 200, phone: str | None = None) -> list[Enquiry]:
        """Newest first."""
        ...

    # ------------------------------------------------------------------ yard-visitor leads (staff LEAD)
    def create_lead(self, lead: Lead) -> None: ...

    def get_lead(self, client_id: str, lead_id: str) -> Lead | None: ...

    def update_lead(self, lead: Lead) -> None:
        """Fully replace an existing lead. Raises NotFound."""
        ...

    def list_leads(self, client_id: str, status: LeadStatus | None = None, phone: str | None = None,
                   limit: int = 200) -> list[Lead]:
        """Newest first."""
        ...

    def find_open_lead(self, client_id: str, phone: str) -> Lead | None:
        """The newest `pending_consent` or `active` lead for this phone, if any."""
        ...

    def set_leads_status(self, client_id: str, phone: str, from_statuses: tuple[LeadStatus, ...],
                         to_status: LeadStatus, at: datetime, consent_at: datetime | None = None) -> int:
        """Move all of a customer's leads in `from_statuses` to `to_status` (consent YES,
        opt-out, START). Sets consent_at too when given. Returns how many changed."""
        ...

    def expire_leads(self, client_id: str, now: datetime) -> int:
        """Mark open leads past expires_at as `expired`. Returns how many changed."""
        ...

    # ------------------------------------------------------------------ requirements
    def create_requirement(self, req: Requirement) -> None: ...

    def get_requirement(self, client_id: str, req_id: str) -> Requirement | None: ...

    def save_requirement(self, req: Requirement) -> None:
        """Fully replace an existing requirement. Raises NotFound."""
        ...

    def list_requirements(self, client_id: str, status: RequirementStatus | None = None,
                          phone: str | None = None) -> list[Requirement]:
        """Newest first."""
        ...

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
    ) -> tuple[list[dict[str, Any]], int]: ...

    def list_alerts_page(
        self,
        client_id: str,
        *,
        date_str: str = "",
        status: str = "",
        showroom: str = "",
        limit: int = 25,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]: ...

    def reset_unanswered(self, client_id: str, phone: str, at: datetime) -> int:
        """A customer replied: zero unanswered_alerts on their active requirements.

        Returns how many requirements changed.
        """
        ...

    # ------------------------------------------------------------------ seen cars
    def get_seen_car_ids(self, client_id: str) -> set[str]: ...

    def get_seen_cars(self, client_id: str) -> dict[str, datetime]:
        """car_id -> when the alert engine first saw it in stock."""
        ...

    def mark_cars_seen(self, client_id: str, car_ids: list[str], at: datetime) -> None:
        """Idempotent; keeps the original first-seen time."""
        ...

    # ------------------------------------------------------------------ alerts log
    def claim_alert(self, alert: AlertLog) -> bool:
        """ATOMIC. Insert the row as 'pending' before sending.

        Returns False (and changes nothing) if a row for (client_id, phone, car_id)
        already exists, unless that row is 'failed' or 'dry_run', in which case it is
        replaced. A 'pending' row left by a crash is never reclaimed, so we would rather
        miss one alert than send it twice.
        """
        ...

    def mark_alert(self, client_id: str, phone: str, car_id: str, status: AlertStatus, *,
                   at: datetime, wa_message_id: str | None = None,
                   reason: str | None = None) -> None:
        """Raises NotFound."""
        ...

    def alerted_car_ids(self, client_id: str, phone: str) -> set[str]:
        """Cars already sent (or in flight) to this customer, so they are never repeated."""
        ...

    def list_alerts(self, client_id: str, *, phone: str | None = None,
                    since: datetime | None = None, limit: int = 200) -> list[AlertLog]:
        """Newest first."""
        ...

    # ------------------------------------------------------------------ counters / caches
    def get_counter(self, client_id: str, name: str, day: str) -> int: ...

    def increment_counter(self, client_id: str, name: str, day: str, by: int = 1,
                          cap: int | None = None) -> bool:
        """ATOMIC. Add `by` unless that would push the counter above `cap`.

        Returns True if incremented. Used for the daily send cap and TTS character cap.
        `day` is an IST date string ("2026-10-16").
        """
        ...

    def get_cached_media(self, client_id: str, key: str, now: datetime) -> str | None:
        """WhatsApp media id for a cached TTS phrase, if not expired."""
        ...

    def put_cached_media(self, client_id: str, key: str, media_id: str,
                         expires_at: datetime) -> None: ...

    def mark_event_processed(self, client_id: str, event_id: str, now: datetime,
                             ttl_days: int = 7) -> bool:
        """ATOMIC. Webhook dedupe: True the first time an event id is seen, False after."""
        ...

    def get_setting(self, client_id: str, key: str) -> str | None:
        """Read a per-client configuration toggle/value."""
        ...

    def set_setting(self, client_id: str, key: str, value: str, at: datetime) -> None:
        """Persist a per-client configuration toggle/value."""
        ...

    # ------------------------------------------------------------------ privacy / retention
    def delete_customer_data(self, client_id: str, phone: str) -> DeletionReport:
        """Erase everything we hold about one customer (right-to-erasure request).

        Alert rows are erased too, so if the same person later consents again, old
        cars might be alerted again. That is acceptable after an erasure request.
        """
        ...

    def purge_old_data(self, client_id: str, cutoff: datetime) -> DeletionReport:
        """Retention job: delete messages, pending actions, expired cache entries and
        dedupe events older than `cutoff`. Leads, requirements and the alert log are
        kept, because they are business records, and the alert log is what stops
        repeat alerts.
        """
        ...
