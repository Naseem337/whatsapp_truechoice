"""PostgreSQL schema migration lifecycle (V1 baseline derived from SQLite V12 schema)."""

from __future__ import annotations

import hashlib
from typing import Any

import psycopg
from psycopg.rows import dict_row

PG_MIGRATION_V1_VERSION = 1
PG_MIGRATION_V1_NAME = "pg_v1_baseline_from_sqlite_v12"
PG_MIGRATION_ADVISORY_LOCK_KEY = 74839201

PG_V1_STATEMENTS: tuple[str, ...] = (
    """CREATE TABLE IF NOT EXISTS pg_schema_migrations (
    version INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    checksum TEXT NOT NULL,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);""",
    """CREATE TABLE ai_pricing_rates (
                rate_id TEXT NOT NULL PRIMARY KEY,
                provider TEXT NOT NULL,
                model TEXT NOT NULL,
                billing_unit TEXT NOT NULL DEFAULT 'per_1m_tokens',
                currency TEXT NOT NULL DEFAULT 'USD',
                input_rate_micros BIGINT NOT NULL,
                output_rate_micros BIGINT NOT NULL DEFAULT 0,
                cached_input_rate_micros BIGINT NOT NULL DEFAULT 0,
                effective_from TEXT NOT NULL,
                pricing_version TEXT NOT NULL,
                source_ref TEXT NOT NULL DEFAULT '',
                active BIGINT NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                UNIQUE (provider, model, pricing_version, effective_from)
            );""",
    """CREATE TABLE ai_usage_events (
                client_id TEXT NOT NULL,
                event_id TEXT NOT NULL,
                number_id TEXT NOT NULL DEFAULT '',
                conversation_id TEXT NOT NULL DEFAULT '',
                provider TEXT NOT NULL,
                model TEXT NOT NULL DEFAULT '',
                request_type TEXT NOT NULL DEFAULT 'llm',
                request_id TEXT NOT NULL DEFAULT '',
                attempt_number BIGINT NOT NULL DEFAULT 1,
                is_fallback BIGINT NOT NULL DEFAULT 0,
                recovered_by_fallback BIGINT NOT NULL DEFAULT 0,
                status TEXT NOT NULL,
                error_category TEXT NOT NULL DEFAULT '',
                safe_error_summary TEXT NOT NULL DEFAULT '',
                input_tokens BIGINT,
                output_tokens BIGINT,
                cached_input_tokens BIGINT,
                cache_write_tokens BIGINT,
                reasoning_tokens BIGINT,
                billable_units BIGINT,
                billable_unit_type TEXT NOT NULL DEFAULT 'tokens',
                usage_status TEXT NOT NULL DEFAULT 'recorded',
                latency_ms BIGINT,
                pricing_version TEXT NOT NULL DEFAULT '',
                estimated_cost_usd_micros BIGINT,
                cost_status TEXT NOT NULL DEFAULT 'unknown_pricing',
                created_at TEXT NOT NULL,
                PRIMARY KEY (client_id, event_id)
            );""",
    """CREATE TABLE alerts (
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
    updated_at TEXT, number_id TEXT NOT NULL DEFAULT '', conversation_id TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (client_id, phone, car_id)
);""",
    """CREATE TABLE audit_logs (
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
);""",
    """CREATE TABLE branches (
    client_id TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    name TEXT NOT NULL,
    is_main BIGINT NOT NULL DEFAULT 0,
    active BIGINT NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT,
    PRIMARY KEY (client_id, branch_id),
    UNIQUE (client_id, name)
);""",
    """CREATE TABLE cached_media (
    client_id TEXT NOT NULL,
    key TEXT NOT NULL,
    media_id TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    PRIMARY KEY (client_id, key)
);""",
    """CREATE TABLE client_settings (
    client_id TEXT NOT NULL,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (client_id, key)
);""",
    """CREATE TABLE conversation_alerts (
    client_id TEXT NOT NULL,
    number_id TEXT NOT NULL,
    phone TEXT NOT NULL,
    car_id TEXT NOT NULL,
    requirement_id TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'match',
    status TEXT NOT NULL DEFAULT 'pending',
    batch_id TEXT NOT NULL DEFAULT '',
    wa_message_id TEXT,
    reason TEXT,
    conversation_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (client_id, number_id, phone, car_id)
);""",
    """CREATE TABLE conversation_pending_actions (
    client_id TEXT NOT NULL,
    number_id TEXT NOT NULL,
    phone TEXT NOT NULL,
    tool TEXT NOT NULL,
    args TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (client_id, number_id, phone)
);""",
    """CREATE TABLE counters (
    client_id TEXT NOT NULL,
    name TEXT NOT NULL,
    day TEXT NOT NULL,
    value BIGINT NOT NULL,
    PRIMARY KEY (client_id, name, day)
);""",
    """CREATE TABLE customers (
    client_id TEXT NOT NULL,
    phone TEXT NOT NULL,
    created_at TEXT NOT NULL,
    name TEXT,
    language TEXT NOT NULL,
    consent BIGINT NOT NULL,
    consent_at TEXT,
    consent_source TEXT,
    consent_recorded_by TEXT,
    opted_out_at TEXT,
    bot_paused BIGINT NOT NULL,
    paused_at TEXT,
    paused_reason TEXT,
    last_inbound_at TEXT,
    last_outbound_at TEXT,
    last_read_at TEXT,
    number_id TEXT, customer_id TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (client_id, phone)
);""",
    """CREATE TABLE enquiries (
    client_id TEXT NOT NULL,
    id TEXT NOT NULL,
    phone TEXT NOT NULL,
    created_at TEXT NOT NULL,
    name TEXT,
    interest TEXT,
    budget BIGINT,
    notes TEXT,
    status TEXT NOT NULL,
    source TEXT NOT NULL,
    updated_at TEXT, number_id TEXT NOT NULL DEFAULT '', conversation_id TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (client_id, id)
);""",
    """CREATE TABLE export_audit_logs (
    client_id TEXT NOT NULL,
    id TEXT NOT NULL,
    username TEXT NOT NULL,
    role TEXT NOT NULL,
    what TEXT NOT NULL,
    fmt TEXT NOT NULL,
    filters TEXT NOT NULL,
    row_count BIGINT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (client_id, id)
);""",
    """CREATE TABLE handoff_events (
    client_id TEXT NOT NULL,
    handoff_id TEXT NOT NULL,
    conversation_id TEXT NOT NULL DEFAULT '',
    number_id TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL,
    reason TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    routing_status TEXT NOT NULL,
    recipient_employee_ids TEXT NOT NULL DEFAULT '[]',
    opportunity_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    PRIMARY KEY (client_id, handoff_id)
);""",
    """CREATE TABLE incentive_rules (
    client_id TEXT NOT NULL,
    rule_id TEXT NOT NULL,
    name TEXT NOT NULL,
    beneficiary_role TEXT NOT NULL,
    rule_type TEXT NOT NULL,
    fixed_amount_paise BIGINT NOT NULL DEFAULT 0,
    percentage_bps BIGINT NOT NULL DEFAULT 0,
    vehicle_id TEXT NOT NULL DEFAULT '',
    employee_id TEXT NOT NULL DEFAULT '',
    branch_manager_incentives_enabled BIGINT NOT NULL DEFAULT 0,
    branch_manager_can_view_amounts BIGINT NOT NULL DEFAULT 0,
    effective_from TEXT NOT NULL,
    effective_to TEXT,
    active BIGINT NOT NULL DEFAULT 1,
    created_by_employee_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    PRIMARY KEY (client_id, rule_id)
);""",
    """CREATE TABLE lead_activity (
    client_id TEXT NOT NULL,
    id TEXT NOT NULL,
    phone TEXT NOT NULL,
    kind TEXT NOT NULL,
    by TEXT NOT NULL,
    text TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT,
    PRIMARY KEY (client_id, id)
);""",
    """CREATE TABLE leads (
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
);""",
    """CREATE TABLE login_attempts (
    username TEXT NOT NULL,
    ip TEXT NOT NULL,
    failed_count BIGINT NOT NULL DEFAULT 0,
    locked_until DOUBLE PRECISION NOT NULL DEFAULT 0,
    PRIMARY KEY (username, ip)
);""",
    """CREATE TABLE messages (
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
    history_read BIGINT NOT NULL DEFAULT 0, number_id TEXT NOT NULL DEFAULT '', conversation_id TEXT NOT NULL DEFAULT '', number_attribution_status TEXT NOT NULL DEFAULT 'unresolved', assignment_period_id TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (client_id, id)
);""",
    """CREATE TABLE notifications (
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
    is_read BIGINT NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    PRIMARY KEY (client_id, notification_id)
);""",
    """CREATE TABLE operational_alerts (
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
                occurrence_count BIGINT NOT NULL DEFAULT 1,
                PRIMARY KEY (client_id, alert_id)
            );""",
    """CREATE TABLE pending_actions (
    client_id TEXT NOT NULL,
    phone TEXT NOT NULL,
    tool TEXT NOT NULL,
    args TEXT NOT NULL,
    created_at TEXT NOT NULL, number_id TEXT NOT NULL DEFAULT '', conversation_id TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (client_id, phone)
);""",
    """CREATE TABLE processed_events (
    client_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    processed_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    PRIMARY KEY (client_id, event_id)
);""",
    """CREATE TABLE ratings (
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
    last_call_at TEXT, forwarded_at TEXT, forwarded_by TEXT, forward_note TEXT NOT NULL DEFAULT '', forward_type TEXT NOT NULL DEFAULT '', accepted_by TEXT, accepted_at TEXT, lead_key TEXT NOT NULL DEFAULT '', call_attempts BIGINT NOT NULL DEFAULT 0, next_retry_at TEXT, tried_calling_sent_at TEXT, sold_car_id TEXT NOT NULL DEFAULT '', sold_reg TEXT NOT NULL DEFAULT '', sale_id TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (client_id, phone)
);""",
    """CREATE TABLE requirements (
    client_id TEXT NOT NULL,
    id TEXT NOT NULL,
    phone TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    budget_max BIGINT,
    min_year BIGINT,
    make TEXT,
    model TEXT,
    fuel TEXT,
    max_km BIGINT,
    notes TEXT,
    status TEXT NOT NULL,
    source TEXT NOT NULL,
    unanswered_alerts BIGINT NOT NULL,
    still_looking_sent_at TEXT,
    last_near_match_at TEXT,
    updated_at TEXT, closed_by_sale_id TEXT NOT NULL DEFAULT '', number_id TEXT NOT NULL DEFAULT '', conversation_id TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (client_id, id)
);""",
    """CREATE TABLE revoked_sessions (
                token_hash TEXT NOT NULL PRIMARY KEY,
                client_id TEXT NOT NULL,
                username TEXT NOT NULL DEFAULT '',
                revoked_at TEXT NOT NULL,
                expires_at TEXT NOT NULL
            );""",
    """CREATE TABLE sales_opportunities (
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
    final_sale_value_paise BIGINT,
    discount_paise BIGINT NOT NULL DEFAULT 0,
    discount_approved_by_employee_id TEXT NOT NULL DEFAULT '',
    legacy_rating_phone TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    assigned_at TEXT,
    updated_at TEXT, original_mm_username TEXT NOT NULL DEFAULT '', source_whatsapp_number TEXT NOT NULL DEFAULT '', vehicle_title TEXT NOT NULL DEFAULT '', vehicle_price BIGINT, customer_name TEXT NOT NULL DEFAULT '', idempotency_key TEXT NOT NULL DEFAULT '', qualification_assignment_id TEXT NOT NULL DEFAULT '', qualified_mm_employee_id TEXT NOT NULL DEFAULT '', qualified_mm_username TEXT NOT NULL DEFAULT '', original_vehicle_id TEXT NOT NULL DEFAULT '', vehicle_unavailable BIGINT NOT NULL DEFAULT 0, vehicle_unavailable_at TEXT,
    PRIMARY KEY (client_id, lead_id)
);""",
    """CREATE TABLE seen_cars (
    client_id TEXT NOT NULL,
    car_id TEXT NOT NULL,
    first_seen_at TEXT NOT NULL,
    PRIMARY KEY (client_id, car_id)
);""",
    """CREATE TABLE sold_registrations (
    client_id TEXT NOT NULL,
    registration TEXT NOT NULL,
    sale_id TEXT NOT NULL,
    sold_to_lead_key TEXT NOT NULL DEFAULT '',
    sold_at TEXT NOT NULL,
    PRIMARY KEY (client_id, registration)
);""",
    """CREATE TABLE staff_users (
    client_id TEXT NOT NULL,
    username TEXT NOT NULL,
    name TEXT NOT NULL,
    role TEXT NOT NULL,
    pin_hash TEXT NOT NULL,
    showroom TEXT,
    active BIGINT NOT NULL,
    created_at TEXT NOT NULL, phone TEXT, department TEXT NOT NULL DEFAULT '', reports_to TEXT, assigned_branches TEXT NOT NULL DEFAULT '[]', role_label TEXT NOT NULL DEFAULT '', allowed_sections TEXT NOT NULL DEFAULT '[]', capabilities TEXT NOT NULL DEFAULT '[]', employee_id TEXT NOT NULL DEFAULT '', branch_id TEXT NOT NULL DEFAULT '', requires_branch_assignment BIGINT NOT NULL DEFAULT 0, auth_version BIGINT NOT NULL DEFAULT 1,
    PRIMARY KEY (client_id, username)
);""",
    """CREATE TABLE whatsapp_accounts (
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
);""",
    """CREATE TABLE whatsapp_conversations (
    client_id TEXT NOT NULL,
    conversation_id TEXT NOT NULL,
    number_id TEXT NOT NULL,
    customer_id TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL,
    bot_paused BIGINT NOT NULL DEFAULT 0,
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
);""",
    """CREATE TABLE yard_cars (
    client_id TEXT NOT NULL,
    car_id TEXT NOT NULL,
    branch TEXT NOT NULL,
    make TEXT NOT NULL,
    model TEXT NOT NULL,
    variant TEXT NOT NULL DEFAULT '',
    year BIGINT NOT NULL,
    fuel TEXT NOT NULL,
    transmission TEXT NOT NULL DEFAULT '',
    km_driven BIGINT NOT NULL DEFAULT 0,
    color TEXT NOT NULL DEFAULT '',
    owners BIGINT NOT NULL DEFAULT 1,
    price BIGINT NOT NULL,
    body_type TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'available',
    added_by TEXT NOT NULL,
    added_at TEXT NOT NULL,
    updated_at TEXT, sold_to_lead_key TEXT NOT NULL DEFAULT '', sold_price BIGINT, sold_at TEXT, sold_by TEXT, reserved_for_lead_key TEXT NOT NULL DEFAULT '', reserved_at TEXT, reserved_until TEXT, reserved_by TEXT, reservation_extensions BIGINT NOT NULL DEFAULT 0, branch_id TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (client_id, car_id)
);""",
    """CREATE TABLE appointment_responsibility_history (
                client_id TEXT NOT NULL,
                history_id TEXT NOT NULL,
                appointment_id TEXT NOT NULL,
                lead_id TEXT NOT NULL,
                previous_exec_employee_id TEXT NOT NULL DEFAULT '',
                new_exec_employee_id TEXT NOT NULL,
                confirmed_by_employee_id TEXT NOT NULL,
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                PRIMARY KEY (client_id, history_id),
                FOREIGN KEY (client_id, lead_id) REFERENCES sales_opportunities (client_id, lead_id) ON DELETE CASCADE
            );""",
    """CREATE TABLE bookings (
    client_id TEXT NOT NULL,
    booking_id TEXT NOT NULL,
    lead_id TEXT NOT NULL,
    customer_id TEXT NOT NULL DEFAULT '',
    vehicle_id TEXT NOT NULL DEFAULT '',
    branch_id TEXT NOT NULL DEFAULT '',
    executive_employee_id TEXT NOT NULL DEFAULT '',
    booking_amount_paise BIGINT NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'confirmed',
    notes TEXT NOT NULL DEFAULT '',
    booked_at TEXT NOT NULL,
    cancelled_at TEXT,
    updated_at TEXT,
    PRIMARY KEY (client_id, booking_id),
    FOREIGN KEY (client_id, lead_id) REFERENCES sales_opportunities(client_id, lead_id)
);""",
    """CREATE TABLE conversation_qualifications (
    client_id TEXT NOT NULL,
    qualification_id TEXT NOT NULL,
    conversation_id TEXT NOT NULL,
    number_id TEXT NOT NULL,
    phone TEXT NOT NULL,
    assignment_id TEXT NOT NULL DEFAULT '',
    responsible_mm_employee_id TEXT NOT NULL DEFAULT '',
    responsible_mm_username TEXT NOT NULL DEFAULT '',
    temperature TEXT NOT NULL DEFAULT 'cold',
    reason TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'auto',
    supporting_event_id TEXT NOT NULL DEFAULT '',
    interested_vehicle_id TEXT NOT NULL DEFAULT '',
    recommended_vehicle_ids TEXT NOT NULL DEFAULT '[]',
    vehicle_interests TEXT NOT NULL DEFAULT '[]',
    manual_override_by_employee_id TEXT NOT NULL DEFAULT '',
    manual_override_at TEXT,
    qualified_at TEXT NOT NULL,
    updated_at TEXT NOT NULL, review_state TEXT NOT NULL DEFAULT 'new', reviewed_by_employee_id TEXT NOT NULL DEFAULT '', reviewed_by_username TEXT NOT NULL DEFAULT '', reviewed_at TEXT, forwarded_opportunity_count BIGINT NOT NULL DEFAULT 0,
    PRIMARY KEY (client_id, qualification_id),
    FOREIGN KEY (client_id, conversation_id) REFERENCES whatsapp_conversations(client_id, conversation_id)
);""",
    """CREATE TABLE followup_transfer_history (
                client_id TEXT NOT NULL,
                transfer_id TEXT NOT NULL,
                followup_id TEXT NOT NULL,
                lead_id TEXT NOT NULL,
                assignment_id TEXT NOT NULL DEFAULT '',
                from_exec_employee_id TEXT NOT NULL DEFAULT '',
                to_exec_employee_id TEXT NOT NULL,
                transferred_by_employee_id TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                PRIMARY KEY (client_id, transfer_id),
                FOREIGN KEY (client_id, lead_id) REFERENCES sales_opportunities (client_id, lead_id) ON DELETE CASCADE
            );""",
    """CREATE TABLE lead_assignments (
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
);""",
    """CREATE TABLE lead_status_history (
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
);""",
    """CREATE TABLE opportunity_activities (
                client_id TEXT NOT NULL,
                activity_id TEXT NOT NULL,
                lead_id TEXT NOT NULL,
                branch_id TEXT NOT NULL DEFAULT '',
                actor_employee_id TEXT NOT NULL DEFAULT '',
                actor_username TEXT NOT NULL DEFAULT '',
                actor_name TEXT NOT NULL DEFAULT '',
                actor_role TEXT NOT NULL DEFAULT '',
                actor_source TEXT NOT NULL DEFAULT 'human',
                activity_type TEXT NOT NULL,
                contact_method TEXT NOT NULL DEFAULT '',
                contact_outcome TEXT NOT NULL DEFAULT '',
                summary TEXT NOT NULL DEFAULT '',
                details_json TEXT NOT NULL DEFAULT '{}',
                related_followup_id TEXT NOT NULL DEFAULT '',
                related_appointment_id TEXT NOT NULL DEFAULT '',
                idempotency_key TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                PRIMARY KEY (client_id, activity_id),
                FOREIGN KEY (client_id, lead_id) REFERENCES sales_opportunities (client_id, lead_id) ON DELETE CASCADE
            );""",
    """CREATE TABLE opportunity_appointments (
                client_id TEXT NOT NULL,
                appointment_id TEXT NOT NULL,
                lead_id TEXT NOT NULL,
                branch_id TEXT NOT NULL DEFAULT '',
                vehicle_id TEXT NOT NULL DEFAULT '',
                owner_employee_id TEXT NOT NULL DEFAULT '',
                created_by_employee_id TEXT NOT NULL DEFAULT '',
                appointment_type TEXT NOT NULL,
                scheduled_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'scheduled',
                outcome_notes TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                rescheduled_from_id TEXT NOT NULL DEFAULT '',
                needs_bm_review BIGINT NOT NULL DEFAULT 0,
                reminder_sent_at TEXT,
                idempotency_key TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (client_id, appointment_id),
                FOREIGN KEY (client_id, lead_id) REFERENCES sales_opportunities (client_id, lead_id) ON DELETE CASCADE
            );""",
    """CREATE TABLE opportunity_closure_requests (
                client_id TEXT NOT NULL,
                closure_id TEXT NOT NULL,
                lead_id TEXT NOT NULL,
                branch_id TEXT NOT NULL DEFAULT '',
                requested_by_employee_id TEXT NOT NULL,
                requested_outcome TEXT NOT NULL,
                reason TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                decided_by_employee_id TEXT NOT NULL DEFAULT '',
                decision_reason TEXT NOT NULL DEFAULT '',
                decided_at TEXT,
                previous_opp_status TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (client_id, closure_id),
                FOREIGN KEY (client_id, lead_id) REFERENCES sales_opportunities (client_id, lead_id) ON DELETE CASCADE
            );""",
    """CREATE TABLE opportunity_followups (
                client_id TEXT NOT NULL,
                followup_id TEXT NOT NULL,
                lead_id TEXT NOT NULL,
                branch_id TEXT NOT NULL DEFAULT '',
                owner_employee_id TEXT NOT NULL DEFAULT '',
                created_by_employee_id TEXT NOT NULL DEFAULT '',
                followup_type TEXT NOT NULL DEFAULT 'call',
                purpose TEXT NOT NULL,
                notes TEXT NOT NULL DEFAULT '',
                due_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                completed_at TEXT,
                completed_by_employee_id TEXT NOT NULL DEFAULT '',
                cancel_reason TEXT NOT NULL DEFAULT '',
                rescheduled_from_id TEXT NOT NULL DEFAULT '',
                needs_bm_review BIGINT NOT NULL DEFAULT 0,
                reminder_sent_at TEXT,
                overdue_reminder_sent_at TEXT,
                idempotency_key TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (client_id, followup_id),
                FOREIGN KEY (client_id, lead_id) REFERENCES sales_opportunities (client_id, lead_id) ON DELETE CASCADE
            );""",
    """CREATE TABLE opportunity_reopenings (
                client_id TEXT NOT NULL,
                reopen_id TEXT NOT NULL,
                lead_id TEXT NOT NULL,
                branch_id TEXT NOT NULL DEFAULT '',
                reopened_by_employee_id TEXT NOT NULL,
                previous_status TEXT NOT NULL,
                new_status TEXT NOT NULL,
                reason TEXT NOT NULL,
                closure_id TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                PRIMARY KEY (client_id, reopen_id),
                FOREIGN KEY (client_id, lead_id) REFERENCES sales_opportunities (client_id, lead_id) ON DELETE CASCADE
            );""",
    """CREATE TABLE opportunity_vehicle_changes (
                client_id TEXT NOT NULL,
                change_id TEXT NOT NULL,
                lead_id TEXT NOT NULL,
                sale_id TEXT NOT NULL DEFAULT '',
                previous_vehicle_id TEXT NOT NULL,
                new_vehicle_id TEXT NOT NULL,
                changed_by_employee_id TEXT NOT NULL,
                reason TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                PRIMARY KEY (client_id, change_id),
                FOREIGN KEY (client_id, lead_id) REFERENCES sales_opportunities (client_id, lead_id) ON DELETE CASCADE
            );""",
    """CREATE TABLE sales_conversions (
    client_id TEXT NOT NULL,
    sale_id TEXT NOT NULL,
    lead_id TEXT NOT NULL,
    vehicle_id TEXT NOT NULL DEFAULT '',
    branch_id TEXT NOT NULL DEFAULT '',
    converting_exec_employee_id TEXT NOT NULL DEFAULT '',
    submitted_by_employee_id TEXT NOT NULL DEFAULT '',
    verified_by_employee_id TEXT NOT NULL DEFAULT '',
    verified_at TEXT,
    final_sale_value_paise BIGINT NOT NULL DEFAULT 0,
    discount_paise BIGINT NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending_verification',
    created_at TEXT NOT NULL, inventory_sale_ref TEXT NOT NULL DEFAULT '', original_vehicle_id TEXT NOT NULL DEFAULT '', sale_date TEXT NOT NULL DEFAULT '', actual_sale_amount_paise BIGINT, external_reference TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '', original_mm_employee_id TEXT NOT NULL DEFAULT '', original_mm_name TEXT NOT NULL DEFAULT '', original_mm_phone TEXT NOT NULL DEFAULT '', initial_exec_employee_id TEXT NOT NULL DEFAULT '', current_version BIGINT NOT NULL DEFAULT 1, verified_version BIGINT, verified_by_name TEXT NOT NULL DEFAULT '', rejected_by_employee_id TEXT NOT NULL DEFAULT '', rejection_reason TEXT NOT NULL DEFAULT '', rejected_at TEXT, external_sync_status TEXT NOT NULL DEFAULT 'local_only', idempotency_key TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (client_id, sale_id),
    FOREIGN KEY (client_id, lead_id) REFERENCES sales_opportunities(client_id, lead_id)
);""",
    """CREATE TABLE sales_support_requests (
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
    resolved_at TEXT, current_exec_employee_id TEXT NOT NULL DEFAULT '', subject TEXT NOT NULL DEFAULT '', escalated_by_employee_id TEXT NOT NULL DEFAULT '', escalation_reason TEXT NOT NULL DEFAULT '', escalated_at TEXT, resolved_by_employee_id TEXT NOT NULL DEFAULT '', idempotency_key TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (client_id, request_id),
    FOREIGN KEY (client_id, lead_id) REFERENCES sales_opportunities(client_id, lead_id),
    FOREIGN KEY (client_id, branch_id) REFERENCES branches(client_id, branch_id)
);""",
    """CREATE TABLE whatsapp_assistance_requests (
                client_id TEXT NOT NULL,
                assistance_id TEXT NOT NULL,
                lead_id TEXT NOT NULL,
                branch_id TEXT NOT NULL DEFAULT '',
                source_number_id TEXT NOT NULL DEFAULT '',
                requested_by_employee_id TEXT NOT NULL,
                assigned_mm_employee_id TEXT NOT NULL DEFAULT '',
                reason TEXT NOT NULL,
                requested_action TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'requested',
                resolution_notes TEXT NOT NULL DEFAULT '',
                resolved_by_employee_id TEXT NOT NULL DEFAULT '',
                idempotency_key TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (client_id, assistance_id),
                FOREIGN KEY (client_id, lead_id) REFERENCES sales_opportunities (client_id, lead_id) ON DELETE CASCADE
            );""",
    """CREATE TABLE whatsapp_historical_handovers (
    client_id TEXT NOT NULL,
    handover_id TEXT NOT NULL,
    number_id TEXT NOT NULL,
    from_employee_id TEXT NOT NULL DEFAULT '',
    to_employee_id TEXT NOT NULL DEFAULT '',
    previous_assignment_id TEXT NOT NULL DEFAULT '',
    new_assignment_id TEXT NOT NULL DEFAULT '',
    scope_type TEXT NOT NULL DEFAULT 'period',
    phone TEXT NOT NULL DEFAULT '',
    conversation_id TEXT NOT NULL DEFAULT '',
    date_from TEXT,
    date_to TEXT,
    authorized_by_employee_id TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL,
    revoked_at TEXT,
    revoked_by_employee_id TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (client_id, handover_id),
    FOREIGN KEY (client_id, number_id) REFERENCES whatsapp_accounts(client_id, number_id)
);""",
    """CREATE TABLE whatsapp_number_assignments (
    client_id TEXT NOT NULL,
    assignment_id TEXT NOT NULL,
    number_id TEXT NOT NULL,
    employee_id TEXT NOT NULL,
    username TEXT NOT NULL,
    authorized_by_employee_id TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL,
    ended_at TEXT,
    allow_historical_handover BIGINT NOT NULL DEFAULT 0,
    PRIMARY KEY (client_id, assignment_id),
    FOREIGN KEY (client_id, number_id) REFERENCES whatsapp_accounts(client_id, number_id)
);""",
    """CREATE TABLE incentive_transactions (
    client_id TEXT NOT NULL,
    txn_id TEXT NOT NULL,
    sale_id TEXT NOT NULL,
    lead_id TEXT NOT NULL,
    entitlement_type TEXT NOT NULL,
    beneficiary_employee_id TEXT NOT NULL,
    beneficiary_role TEXT NOT NULL,
    rule_id TEXT NOT NULL DEFAULT '',
    rule_snapshot_json TEXT NOT NULL DEFAULT '{}',
    verified_sale_value_paise BIGINT NOT NULL DEFAULT 0,
    amount_paise BIGINT NOT NULL DEFAULT 0,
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
);""",
    """CREATE TABLE inventory_sale_claims (
                client_id TEXT NOT NULL,
                claim_id TEXT NOT NULL,
                vehicle_id TEXT NOT NULL,
                source_type TEXT NOT NULL DEFAULT 'yard',
                sale_id TEXT NOT NULL,
                lead_id TEXT NOT NULL,
                branch_id TEXT NOT NULL DEFAULT '',
                claim_status TEXT NOT NULL DEFAULT 'active',
                claimed_by_employee_id TEXT NOT NULL,
                claimed_at TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (client_id, claim_id),
                FOREIGN KEY (client_id, sale_id) REFERENCES sales_conversions (client_id, sale_id) ON DELETE CASCADE,
                FOREIGN KEY (client_id, lead_id) REFERENCES sales_opportunities (client_id, lead_id) ON DELETE CASCADE
            );""",
    """CREATE TABLE sale_submission_versions (
                client_id TEXT NOT NULL,
                version_id TEXT NOT NULL,
                sale_id TEXT NOT NULL,
                lead_id TEXT NOT NULL,
                version_number BIGINT NOT NULL,
                vehicle_id TEXT NOT NULL,
                sale_date TEXT NOT NULL,
                actual_sale_amount_paise BIGINT,
                external_reference TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                submitted_by_employee_id TEXT NOT NULL,
                status TEXT NOT NULL,
                rejection_reason TEXT NOT NULL DEFAULT '',
                rejected_by_employee_id TEXT NOT NULL DEFAULT '',
                rejected_at TEXT,
                idempotency_key TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                PRIMARY KEY (client_id, version_id),
                UNIQUE (client_id, sale_id, version_number),
                FOREIGN KEY (client_id, sale_id) REFERENCES sales_conversions (client_id, sale_id) ON DELETE CASCADE,
                FOREIGN KEY (client_id, lead_id) REFERENCES sales_opportunities (client_id, lead_id) ON DELETE CASCADE
            );""",
    """CREATE TABLE sales_support_responses (
    client_id TEXT NOT NULL,
    response_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    actor_employee_id TEXT NOT NULL,
    actor_role TEXT NOT NULL,
    message TEXT NOT NULL,
    created_at TEXT NOT NULL, response_type TEXT NOT NULL DEFAULT 'response', resulting_status TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (client_id, response_id),
    FOREIGN KEY (client_id, request_id) REFERENCES sales_support_requests(client_id, request_id)
);""",
    """CREATE INDEX ai_usage_client_dt_idx ON ai_usage_events (client_id, created_at);""",
    """CREATE INDEX ai_usage_num_idx ON ai_usage_events (client_id, number_id, created_at);""",
    """CREATE INDEX ai_usage_prov_model_idx ON ai_usage_events (client_id, provider, model, created_at);""",
    """CREATE INDEX ai_usage_status_idx ON ai_usage_events (client_id, status, created_at);""",
    """CREATE INDEX alert_by_num_phone
    ON alerts (client_id, number_id, phone, created_at DESC);""",
    """CREATE INDEX alerts_by_client_date ON alerts (client_id, created_at DESC);""",
    """CREATE INDEX alerts_by_phone_date ON alerts (client_id, phone, created_at DESC);""",
    """CREATE INDEX appt_resp_hist_idx
               ON appointment_responsibility_history (client_id, appointment_id, created_at DESC);""",
    """CREATE INDEX audit_by_branch
    ON audit_logs (client_id, branch_id, created_at DESC);""",
    """CREATE INDEX audit_by_client_ts
    ON audit_logs (client_id, created_at DESC);""",
    """CREATE INDEX audit_client_dt_idx ON audit_logs (client_id, created_at, action);""",
    """CREATE INDEX bookings_by_lead ON bookings (client_id, lead_id);""",
    """CREATE INDEX conv_alerts_lookup
    ON conversation_alerts (client_id, number_id, phone, created_at DESC);""",
    """CREATE INDEX conv_qual_by_number_temp
    ON conversation_qualifications (client_id, number_id, temperature, updated_at DESC);""",
    """CREATE INDEX conv_qual_review_state
               ON conversation_qualifications (client_id, number_id, review_state, updated_at DESC);""",
    """CREATE UNIQUE INDEX conv_qual_unique_period
    ON conversation_qualifications (client_id, conversation_id, assignment_id);""",
    """CREATE UNIQUE INDEX cust_id_unique
            ON customers (client_id, customer_id) WHERE customer_id != '';""",
    """CREATE INDEX customers_by_paused ON customers (client_id, bot_paused, paused_at DESC);""",
    """CREATE INDEX customers_name_idx ON customers (client_id, name);""",
    """CREATE INDEX enq_by_num_phone
    ON enquiries (client_id, number_id, phone, created_at DESC);""",
    """CREATE INDEX enquiries_by_client_date ON enquiries (client_id, created_at DESC);""",
    """CREATE INDEX enquiries_by_phone ON enquiries (client_id, phone, created_at DESC);""",
    """CREATE INDEX fu_transfer_lead_idx
               ON followup_transfer_history (client_id, lead_id, created_at DESC);""",
    """CREATE INDEX handoff_events_review
    ON handoff_events (client_id, routing_status, created_at DESC);""",
    """CREATE INDEX inc_by_beneficiary
    ON incentive_transactions (client_id, beneficiary_employee_id, status);""",
    """CREATE UNIQUE INDEX inv_claim_active_vehicle_idx
               ON inventory_sale_claims (client_id, vehicle_id)
               WHERE claim_status = 'active';""",
    """CREATE INDEX lead_activity_by_kind ON lead_activity (client_id, kind, created_at DESC);""",
    """CREATE INDEX lead_activity_by_phone ON lead_activity (client_id, phone, created_at DESC);""",
    """CREATE INDEX lead_assign_by_lead
    ON lead_assignments (client_id, lead_id, created_at DESC);""",
    """CREATE INDEX lead_hist_by_lead
    ON lead_status_history (client_id, lead_id, created_at DESC);""",
    """CREATE INDEX leads_by_client_status ON leads (client_id, status, created_at DESC);""",
    """CREATE INDEX leads_by_phone ON leads (client_id, phone, created_at DESC);""",
    """CREATE INDEX messages_by_client_ts ON messages (client_id, ts DESC);""",
    """CREATE INDEX messages_by_cust_dir_ts ON messages (client_id, phone, direction, history_read, ts DESC);""",
    """CREATE INDEX messages_by_customer
    ON messages (client_id, phone, ts DESC);""",
    """CREATE INDEX messages_by_media_id ON messages (client_id, media_id) WHERE media_id IS NOT NULL;""",
    """CREATE INDEX messages_by_wa_id ON messages (client_id, wa_id);""",
    """CREATE INDEX msg_by_conv_ts
            ON messages (client_id, conversation_id, ts DESC);""",
    """CREATE INDEX msg_by_num_phone_ts
            ON messages (client_id, number_id, phone, ts DESC);""",
    """CREATE INDEX notif_by_recipient
    ON notifications (client_id, recipient_employee_id, is_read, created_at DESC);""",
    """CREATE UNIQUE INDEX op_alerts_active_dedupe_idx
               ON operational_alerts (client_id, dedupe_key)
               WHERE status IN ('active', 'acknowledged');""",
    """CREATE INDEX op_alerts_client_status_idx ON operational_alerts (client_id, status, category);""",
    """CREATE INDEX act_actor_dt_idx ON opportunity_activities (client_id, actor_employee_id, activity_type, created_at);""",
    """CREATE UNIQUE INDEX opp_act_idem_idx
               ON opportunity_activities (client_id, lead_id, idempotency_key)
               WHERE idempotency_key != '';""",
    """CREATE INDEX opp_act_lead_idx
               ON opportunity_activities (client_id, lead_id, created_at DESC);""",
    """CREATE INDEX opp_appt_branch_idx
               ON opportunity_appointments (client_id, branch_id, status, scheduled_at);""",
    """CREATE UNIQUE INDEX opp_appt_idem_idx
               ON opportunity_appointments (client_id, lead_id, idempotency_key)
               WHERE idempotency_key != '';""",
    """CREATE INDEX opp_appt_lead_idx
               ON opportunity_appointments (client_id, lead_id, status, scheduled_at);""",
    """CREATE INDEX opp_appt_owner_idx
               ON opportunity_appointments (client_id, owner_employee_id, status, scheduled_at);""",
    """CREATE INDEX opp_closure_branch_idx
               ON opportunity_closure_requests (client_id, branch_id, status, created_at DESC);""",
    """CREATE UNIQUE INDEX opp_closure_one_pending_idx
               ON opportunity_closure_requests (client_id, lead_id)
               WHERE status = 'pending';""",
    """CREATE INDEX opp_fu_branch_idx
               ON opportunity_followups (client_id, branch_id, status, due_at);""",
    """CREATE UNIQUE INDEX opp_fu_idem_idx
               ON opportunity_followups (client_id, lead_id, idempotency_key)
               WHERE idempotency_key != '';""",
    """CREATE INDEX opp_fu_lead_idx
               ON opportunity_followups (client_id, lead_id, status, due_at);""",
    """CREATE INDEX opp_fu_owner_idx
               ON opportunity_followups (client_id, owner_employee_id, status, due_at);""",
    """CREATE INDEX opp_reopen_lead_idx
               ON opportunity_reopenings (client_id, lead_id, created_at DESC);""",
    """CREATE INDEX processed_events_by_expiry ON processed_events (client_id, expires_at);""",
    """CREATE INDEX ratings_by_assigned ON ratings (client_id, assigned_to);""",
    """CREATE INDEX ratings_by_client_updated ON ratings (client_id, COALESCE(updated_at, created_at) DESC);""",
    """CREATE INDEX ratings_by_created ON ratings (client_id, created_at);""",
    """CREATE INDEX ratings_by_lead_key ON ratings (client_id, lead_key);""",
    """CREATE INDEX ratings_by_showroom ON ratings (client_id, showroom);""",
    """CREATE INDEX ratings_by_stage_temp ON ratings (client_id, stage, temp);""",
    """CREATE INDEX req_by_num_phone
    ON requirements (client_id, number_id, phone, status);""",
    """CREATE INDEX requirements_by_client_date
    ON requirements (client_id, created_at DESC);""",
    """CREATE INDEX requirements_by_phone_status ON requirements (client_id, phone, status, created_at DESC);""",
    """CREATE INDEX revoked_sessions_exp_idx ON revoked_sessions (client_id, expires_at);""",
    """CREATE INDEX conv_branch_status_idx ON sales_conversions (client_id, branch_id, status, sale_date);""",
    """CREATE UNIQUE INDEX sales_conv_idem_idx
               ON sales_conversions (client_id, lead_id, idempotency_key)
               WHERE idempotency_key != '';""",
    """CREATE UNIQUE INDEX sales_conv_unique_active_lead
    ON sales_conversions (client_id, lead_id)
    WHERE status IN ('pending_verification', 'verified');""",
    """CREATE UNIQUE INDEX sales_conv_unique_inventory_tx
               ON sales_conversions (client_id, inventory_sale_ref)
               WHERE inventory_sale_ref != '' AND status IN ('pending_verification', 'verified');""",
    """CREATE INDEX opp_branch_status_idx ON sales_opportunities (client_id, branch_id, status, created_at);""",
    """CREATE INDEX opp_by_branch
    ON sales_opportunities (client_id, branch_id, status);""",
    """CREATE INDEX opp_by_exec
    ON sales_opportunities (client_id, current_exec_employee_id, status);""",
    """CREATE INDEX opp_by_mm
    ON sales_opportunities (client_id, original_mm_employee_id, created_at DESC);""",
    """CREATE INDEX opp_by_phone
    ON sales_opportunities (client_id, phone, created_at DESC);""",
    """CREATE UNIQUE INDEX opp_unique_active_customer_vehicle
               ON sales_opportunities (client_id, phone, vehicle_id)
               WHERE vehicle_id != '' AND status NOT IN ('sold', 'converted_sold', 'lost', 'cancelled');""",
    """CREATE UNIQUE INDEX opp_unique_idempotency
               ON sales_opportunities (client_id, idempotency_key)
               WHERE idempotency_key != '';""",
    """CREATE INDEX support_by_branch
    ON sales_support_requests (client_id, branch_id, status, created_at DESC);""",
    """CREATE UNIQUE INDEX support_req_idem_idx
               ON sales_support_requests (client_id, lead_id, idempotency_key)
               WHERE idempotency_key != '';""",
    """CREATE UNIQUE INDEX staff_emp_id_unique
            ON staff_users (client_id, employee_id) WHERE employee_id != '';""",
    """CREATE UNIQUE INDEX wa_assist_idem_idx
               ON whatsapp_assistance_requests (client_id, lead_id, idempotency_key)
               WHERE idempotency_key != '';""",
    """CREATE INDEX wa_assist_mm_idx
               ON whatsapp_assistance_requests (client_id, assigned_mm_employee_id, status, created_at DESC);""",
    """CREATE INDEX wa_conv_by_number
    ON whatsapp_conversations (client_id, number_id, last_inbound_at DESC);""",
    """CREATE INDEX wa_conv_by_phone
    ON whatsapp_conversations (client_id, phone);""",
    """CREATE INDEX wa_handover_lookup
    ON whatsapp_historical_handovers (client_id, number_id, to_employee_id, status);""",
    """CREATE INDEX wa_assign_by_emp
    ON whatsapp_number_assignments (client_id, employee_id, ended_at);""",
    """CREATE INDEX wa_assign_by_number
    ON whatsapp_number_assignments (client_id, number_id, started_at DESC);""",
    """CREATE UNIQUE INDEX wa_assign_one_active_per_emp
    ON whatsapp_number_assignments (client_id, employee_id)
    WHERE ended_at IS NULL AND employee_id != '';""",
    """CREATE UNIQUE INDEX wa_assign_one_active_per_number
    ON whatsapp_number_assignments (client_id, number_id)
    WHERE ended_at IS NULL;""",
)


def pg_v1_checksum() -> str:
    payload = "\n".join(PG_V1_STATEMENTS).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:16]


def get_pg_schema_version(dsn: str) -> int:
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        exists = conn.execute(
            "SELECT to_regclass('public.pg_schema_migrations') AS reg"
        ).fetchone()
        if not exists or not exists["reg"]:
            return 0
        row = conn.execute(
            "SELECT COALESCE(MAX(version), 0) AS ver FROM pg_schema_migrations"
        ).fetchone()
        return int(row["ver"] or 0) if row else 0


def require_pg_schema_version(dsn: str, expected_version: int = PG_MIGRATION_V1_VERSION) -> int:
    """At least expected_version (later versions only add to it; column drift is checked separately)."""
    ver = get_pg_schema_version(dsn)
    if ver < expected_version:
        raise RuntimeError(f"Unsupported PostgreSQL schema version {ver}; expected >= {expected_version}.")
    return ver


def run_pg_migrations(dsn: str, *, inject_failure_at_stmt: int | None = None) -> bool:
    """Bring the schema up to date: v1 baseline, v2 (durable webhook queue), v3 (columns SQLite gained
    later). Each version is transactional with advisory lock, checksum check and rollback. True when
    anything was applied now. v2 is required: on Postgres the webhook always writes to
    inbound_webhook_events, and without the table every inbound message got a 503."""
    applied_v1 = _run_pg_v1_migration(dsn, inject_failure_at_stmt=inject_failure_at_stmt)
    applied_v2 = _run_pg_v2_migration(dsn)
    applied_v3 = _run_pg_v3_migration(dsn)
    return applied_v1 or applied_v2 or applied_v3


def _run_pg_v1_migration(dsn: str, *, inject_failure_at_stmt: int | None = None) -> bool:
    """Apply the v1 baseline transactionally with advisory lock, checksum check, and rollback."""
    checksum = pg_v1_checksum()
    with psycopg.connect(dsn, row_factory=dict_row, autocommit=False) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (PG_MIGRATION_ADVISORY_LOCK_KEY,))
        conn.execute(PG_V1_STATEMENTS[0])
        row = conn.execute(
            "SELECT version, checksum FROM pg_schema_migrations WHERE version=%s",
            (PG_MIGRATION_V1_VERSION,),
        ).fetchone()
        if row:
            if row["checksum"] != checksum:
                conn.rollback()
                raise RuntimeError(
                    f"PostgreSQL migration v{PG_MIGRATION_V1_VERSION} checksum mismatch: "
                    f"expected {checksum}, found {row['checksum']}."
                )
            conn.commit()
            return False

        try:
            for idx, stmt in enumerate(PG_V1_STATEMENTS[1:], start=1):
                if inject_failure_at_stmt is not None and idx == inject_failure_at_stmt:
                    raise RuntimeError("Injected PostgreSQL migration failure.")
                conn.execute(stmt)
            conn.execute(
                "INSERT INTO pg_schema_migrations (version, name, checksum) VALUES (%s, %s, %s)",
                (PG_MIGRATION_V1_VERSION, PG_MIGRATION_V1_NAME, checksum),
            )
            conn.commit()
            return True
        except Exception:
            conn.rollback()
            raise


PG_MIGRATION_V2_VERSION = 2
PG_MIGRATION_V2_NAME = "stage12_5_durable_webhooks_and_perf_indexes"

PG_V2_STATEMENTS: tuple[str, ...] = (
    """CREATE TABLE IF NOT EXISTS inbound_webhook_events (
    client_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    event_kind TEXT NOT NULL,
    number_id TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    attempt_count BIGINT NOT NULL DEFAULT 0,
    max_attempts BIGINT NOT NULL DEFAULT 5,
    next_retry_at TEXT NOT NULL,
    lease_owner TEXT NOT NULL DEFAULT '',
    lease_expires_at TEXT NOT NULL DEFAULT '',
    last_error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    processed_at TEXT,
    PRIMARY KEY (client_id, event_id)
);""",
    "CREATE INDEX IF NOT EXISTS inbound_webhook_events_poll_idx ON inbound_webhook_events (client_id, status, next_retry_at, created_at);",
    "CREATE INDEX IF NOT EXISTS messages_by_client_conv_ts ON messages (client_id, conversation_id, ts DESC);",
    "CREATE INDEX IF NOT EXISTS sales_opp_by_client_branch_status ON sales_opportunities (client_id, branch_id, status, updated_at DESC);",
    "CREATE INDEX IF NOT EXISTS notifications_by_recip_read ON notifications (client_id, recipient_employee_id, is_read, created_at DESC);",
)


def pg_v2_checksum() -> str:
    payload = "\n".join(PG_V2_STATEMENTS).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:16]


def run_pg_v2_migrations(dsn: str) -> bool:
    """Apply every migration (v2 is part of run_pg_migrations now). True when anything was applied now."""
    return run_pg_migrations(dsn)


def _run_pg_v2_migration(dsn: str) -> bool:
    """v2 alone (v1 must exist): durable webhook queue and indexes, one transaction."""
    checksum = pg_v2_checksum()
    with psycopg.connect(dsn, row_factory=dict_row, autocommit=False) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (PG_MIGRATION_ADVISORY_LOCK_KEY,))
        row = conn.execute(
            "SELECT version, checksum FROM pg_schema_migrations WHERE version=%s",
            (PG_MIGRATION_V2_VERSION,),
        ).fetchone()
        if row:
            if row["checksum"] != checksum:
                conn.rollback()
                raise RuntimeError(
                    f"PostgreSQL migration v{PG_MIGRATION_V2_VERSION} checksum mismatch: "
                    f"expected {checksum}, found {row['checksum']}."
                )
            conn.commit()
            return False
        try:
            for stmt in PG_V2_STATEMENTS:
                conn.execute(stmt)
            conn.execute(
                "INSERT INTO pg_schema_migrations (version, name, checksum) VALUES (%s, %s, %s)",
                (PG_MIGRATION_V2_VERSION, PG_MIGRATION_V2_NAME, checksum),
            )
            conn.commit()
            return True
        except Exception:
            conn.rollback()
            raise


PG_MIGRATION_V3_VERSION = 3
PG_MIGRATION_V3_NAME = "yard_car_number_plates"

# SQLite gained yard_cars.reg_no for the number-plate feature (2026-12-25) after the v1 baseline was frozen.
PG_V3_STATEMENTS: tuple[str, ...] = (
    "ALTER TABLE yard_cars ADD COLUMN IF NOT EXISTS reg_no TEXT NOT NULL DEFAULT '';",
)


def pg_v3_checksum() -> str:
    return hashlib.sha256("\n".join(PG_V3_STATEMENTS).encode("utf-8")).hexdigest()[:16]


def run_pg_v3_migrations(dsn: str) -> bool:
    """Apply v1 if needed, then v3 (yard car number plates). True when anything was applied now."""
    return run_pg_migrations(dsn)


def _run_pg_v3_migration(dsn: str) -> bool:
    """v3 alone (v1 must exist): advisory lock, checksum check, one transaction."""
    checksum = pg_v3_checksum()
    with psycopg.connect(dsn, row_factory=dict_row, autocommit=False) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (PG_MIGRATION_ADVISORY_LOCK_KEY,))
        row = conn.execute(
            "SELECT version, checksum FROM pg_schema_migrations WHERE version=%s",
            (PG_MIGRATION_V3_VERSION,),
        ).fetchone()
        if row:
            if row["checksum"] != checksum:
                conn.rollback()
                raise RuntimeError(
                    f"PostgreSQL migration v{PG_MIGRATION_V3_VERSION} checksum mismatch: "
                    f"expected {checksum}, found {row['checksum']}."
                )
            conn.commit()
            return False
        try:
            for stmt in PG_V3_STATEMENTS:
                conn.execute(stmt)
            conn.execute(
                "INSERT INTO pg_schema_migrations (version, name, checksum) VALUES (%s, %s, %s)",
                (PG_MIGRATION_V3_VERSION, PG_MIGRATION_V3_NAME, checksum),
            )
            conn.commit()
            return True
        except Exception:
            conn.rollback()
            raise


# Highest version a fully migrated database reports (v2 is optional and lower).
PG_LATEST_SCHEMA_VERSION = PG_MIGRATION_V3_VERSION
