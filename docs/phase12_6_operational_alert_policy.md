# Stage 12.6 — Operational Alert Policy

## 1. Alert Lifecycle & Isolation
- Operational alerts are stored per-tenant (`client_id`) in `operational_alerts` with deduplication (`occurrence_count`, `first_detected_at`, `last_detected_at`), `open` -> `acknowledged` -> `resolved` states, and recurrence tracking.
- Access is restricted to authorized staff (`admin` for tenant-wide system alerts; `branch_manager` scoped to branch alerts where applicable).
- **Customer Isolation:** Operational alerts are strictly internal staff/admin records and never trigger customer-facing WhatsApp messages.

## 2. Proposed Alert Thresholds (Disabled in Stage 12.6)
| Alert Type | Proposed Condition | Severity | Stage 12.6 Status |
|---|---|---|---|
| Backup Missing / Overdue | `backup_age_hours > 26` or `backup_status != "verified"` | High | Policy documented; live alerting disabled |
| Webhook Dead-Letter | `webhook_queue.dead_letter > 0` | High | Visible in Admin UI; auto-paging disabled |
| Webhook Backlog | `webhook_queue.oldest_pending_seconds > 300` | Medium | Policy documented; live alerting disabled |
| DB Readiness Failure | `/health/ready` returns `503` | Critical | Health probe active; paging disabled |
