# Stage 12.5 — Threat Model (STRIDE)

## 1. System Actors & Assets
- **External Actors:** WhatsApp Customers, Meta Cloud API Webhooks, External LLM/STT/TTS Providers, Google Sheets / Carlet Inventory Adapters.
- **Internal Actors:** `admin` (Boss), `marketing_manager`, `branch_manager`, `sales_executive`, Background Scheduler, Database Migration (`tc_migrator`) vs Runtime (`tc_app_runtime`) roles.
- **Critical Assets:** Customer PII (phones, names, chat history, voice notes), Employee credentials (`pin_hash`, session tokens), WhatsApp App Secret & access tokens, Canonical Sales & Inventory Sale Claims, Audit Logs, AI Usage Telemetry.

## 2. Trust Boundaries Diagram
```mermaid
flowchart LR
  Customer["WhatsApp Customer / Meta Webhook"] -->|HTTPS + HMAC-SHA256| FastAPI["FastAPI Backend (Single Instance)"]
  Browser["Next.js Web / Jinja2 Client"] -->|HTTPS + Bearer / HttpOnly Cookie + CSRF| FastAPI
  FastAPI -->|tc_app_runtime Least-Privilege Pool| PG["PostgreSQL 17.2"]
  FastAPI -->|HTTPS Outbound| External["Meta Graph API / LLM / STT / TTS"]
  Migrator["tc_migrator CLI (Explicit Only)"] -->|Schema DDL & Migration| PG
```

## 3. STRIDE Threat & Control Matrix
| Category | Threat / Abuse Case | Existing / Hardened Controls | Remaining Risk |
|---|---|---|---|
| **Spoofing** | Forged Meta webhook POST; stolen/replayed JWT/cookie | `X-Hub-Signature-256` HMAC verification before parse/enqueue; `revoked_sessions` + `auth_version` + `LoginThrottle` lockout | Dev `SESSION_SECRET` must be strong in prod (`validate_data_dir`/env) |
| **Tampering** | SQL injection via search/filters; CSV formula injection; stale sale resubmission | Bound `%s` parameters + `ESCAPE '\'` in `LIKE`; `= + - @` prefix escaping in CSV/XLSX; `FOR UPDATE` + `sale_submission_versions` | None confirmed in SQL adapter (`test_sql_translation_edge_cases_and_injection_safety`) |
| **Repudiation** | Unattributed lead reassignment, sale verification, or data exports | Immutable `original_mm_employee_id`, `lead_assignments`, `lead_status_history`, `audit_logs`, `export_audit_logs` | None within CRM scope |
| **Information Disclosure** | Cross-tenant leakage; BM/Exec reading private WA inbox; path traversal on media; phone leaks in exports | `AuthPolicy.can_access_tenant`, `can_access_whatsapp_inbox`, `can_view_lead`; media path canonicalization; phone masking (`98XXXXX463`) for non-managers | Next.js `15.5.29` / PostCSS transitive advisory (see `phase12_5_dependency_audit.md`) |
| **Denial of Service** | Acknowledged webhook lost on crash; N+1 search exhaustion; pool exhaustion; overlapping schedulers | Durable `inbound_webhook_events` queue before HTTP 200; direct SQL search fix (`33.8s -> 431ms` p95); `statement_timeout=15s`, `lock_timeout=5s`; `pg_try_advisory_lock` | Single-instance vertical ceiling (see `phase12_5_capacity_recommendations.md`) |
| **Elevation of Privilege** | `sales_executive` calling admin analytics; `admin` verifying sales; `tc_app_runtime` running DDL | Route & repository `AuthPolicy` checks; `tc_app_runtime` denied `DROP`/`ALTER`/`CREATE ROLE` (`InsufficientPrivilege` verified) | None confirmed |
