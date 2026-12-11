# Phase 12 — Stage 12.4.1 Acceptance, Browser, SQL & Repository Matrices

## 1. Repository Method Coverage Matrix (`276` Total Methods on `SQLiteRepository`)
- **Explicit PostgreSQL Overrides (`45`):**
  - Infrastructure / Schema (`18`): `ping`, `schema_version`, `require_schema`, `close`, `backup_to` (`NotImplementedError`, admin-only), `_table_exists`, `_table_has_col`, `has_v2_schema`..`has_v12_schema`.
  - Core & Concurrency-Critical (`27`): `_staff_from_row`, `_token_hash`, `add_message` (`RETURNING ... AS seq`), `assign_whatsapp_number_strict` (`FOR UPDATE`), `create_sales_opportunity` (advisory lock + conflict check), `submit_canonical_sale` (delegates to Phase 9A logic + `PgConflictError` mapping), `create_notification` (advisory lock dedupe), `list_notifications_scoped`, `mark_notification_read`, `ensure_branch`, `list_branches`, `save_staff`, `get_staff`, `save_customer`, `get_customer`, `upsert_whatsapp_account`, `list_whatsapp_assignment_periods`, `get_or_create_conversation`, `get_sales_opportunity`, `list_sales_opportunities`, `save_yard_car`, `get_yard_car`, `bump_auth_version`, `get_auth_version`, `revoke_session_token`, `is_session_revoked`.
- **Inherited Shared SQL Methods via `PgConnectionAdapter` (`231`):**
  - All remaining lead, requirement, enquiry, alert, pipeline, followup, appointment, support, closure, reopening, conversion/rejection/resubmission/verification, telemetry, analytics, global search, and export-audit methods execute via `PgConnectionAdapter` (`translate_sqlite_sql_to_pg` + `_DualRow` + thread-local tx pinning).
  - **Runtime `NotImplementedError` count on reachable endpoints:** `0` (`backup_to` is unreachable from HTTP/worker runtime).

## 2. SQL Compatibility Matrix
| Construct / Pattern | Classification | Handling / Verification |
|---|---|---|
| `?` parameter placeholders | Safely translated | `translate_sqlite_sql_to_pg()` -> `%s` outside quotes/comments (`test_sql_translation_edge_cases_and_injection_safety`) |
| Literal `?` in strings/idents/comments | Safely translated | Preserved verbatim (`'is ? ok''?'`, `"col?name"`, `-- ?`, `/* ? */`) |
| `LIKE` `%` / `_` with bound params | Safely translated | `%` escaped to `%%` when `has_params=True`; bound `%` wildcard tested (`test_phase12_4_postgres_runtime.py`) |
| `BEGIN IMMEDIATE` | Safely translated | Mapped to `BEGIN` outside quotes/comments |
| `json_extract(col, '$.key')` | Safely translated | Mapped to `(NULLIF(col, '')::jsonb ->> 'key')` |
| `rowid` / `m.rowid` | Safely translated | Mapped to `ctid`-based `BIGINT`; `add_message` uses `RETURNING ... AS seq` |
| Multi-aggregate unnamed `SUM(...)` | Safely translated | `_DualRow` backed by `tuple_row` preserves positional index (`rating_board_counts`) |
| `INSERT ... ON CONFLICT DO NOTHING` | Directly PG compatible | Replaced all 3 `INSERT OR IGNORE` in `sqlite_repo_v2.py` |
| `FROM (SELECT ...) AS sub` | Directly PG compatible | Added `AS sub` in `sqlite_repo.py:list_messages` |
| `sqlite_master` / `PRAGMA table_info` | Explicit PG override | Overridden with `information_schema` & `pg_schema_migrations` |
| `sqlite3.Connection.backup()` | Unsupported admin op | `backup_to()` raises `NotImplementedError` explicitly |

## 3. 14-Suite Browser Verification Matrix (70 Grouped Checks)
| Suite | Role / Scope | PG Result (`tc_app_runtime`) | SQLite Result (Temp V12) | Checks |
|---|---|---|---|---|
| `run_phase5_1_playwright_e2e.py` | Marketing Manager AI Leads & Assign | **PASS** (`11/11`) | **PASS** (`11/11`) | `1_login`..`32_mobile_responsive` |
| `run_phase6_playwright_e2e.py` | Branch Manager Dashboard & Reassign | **PASS** (`12/12`) | **PASS** (`12/12`) | `mm_initial_assignment`..`19_20` |
| `run_phase7_playwright_e2e.py` | Sales Executive CRM & Follow-ups | **PASS** (`9/9`) | **PASS** (`9/9`) | `1_2`..`23_29` |
| `run_phase8_playwright_e2e.py` | Support, Closure & WA Assistance | **PASS** (`5/5`) | **PASS** (`5/5`) | `1_5`..`38_45` |
| `run_phase9a_playwright_e2e.py` | Canonical Sales, Reject & Verify | **PASS** (`8/8`) | **PASS** (`8/8`) | `01`..`08` |
| `run_phase10_playwright_e2e.py` | Admin BI, AI Telemetry & Audit | **PASS** (`9/9`) | **PASS** (`9/9`) | `1_7`..`44_47_55` |
| `run_phase11_playwright_e2e.py` | Unified Shell, Search & Revocation | **PASS** (`PHASE11_PLAYWRIGHT_E2E_OK`) | **PASS** (`PHASE11_PLAYWRIGHT_E2E_OK`) | Search, Notif, Logout, Mobile |

## 4. Stage 12.4 / 12.4.1 Acceptance Matrix Summary (`240` Criteria Traceability)
| Range | Domain | Status | Backend Tested | Primary Verification Evidence |
|---|---|---|---|---|
| `C001–C025` | Runtime Selection, Fail-Closed Startup & Pool Lifecycle | **PASS** (`25/25`) | PostgreSQL & SQLite | `test_pg_runtime_fail_closed_no_sqlite_fallback`, `test_tc_app_runtime_privileges_connection_ownership_and_sse_pool`, `app/runtime.py`, `app/main.py` |
| `C026–C055` | SQL Translation, Bound Params & Dialect Safety | **PASS** (`30/30`) | PostgreSQL | `test_sql_translation_edge_cases_and_injection_safety`, `app/storage/pg_pool.py`, SQL dialect scan |
| `C056–C085` | Transaction Pinning, Atomicity & Concurrency Locking | **PASS** (`30/30`) | PostgreSQL | `test_pg_real_concurrency_races_and_perf`, `test_pg_concurrency_smoke_and_atomicity_independent_pools`, `app/storage/pg_repo.py` |
| `C086–C110` | Auth, Throttling, Session Revocation & Legacy Jinja2 | **PASS** (`25/25`) | PostgreSQL & SQLite | `test_pg_fastapi_auth_throttle_revocation_and_legacy_routes`, `test_phase11_1_verification.py` |
| `C111–C140` | AI WhatsApp Pipeline, Voice/FFmpeg & Media Parity | **PASS** (`30/30`) | PostgreSQL & SQLite | `test_pg_ai_whatsapp_pipeline_multi_tenant_and_migrated_v12_parity`, `test_photos.py`, `test_voice_in.py`, `test_voice_out.py` (`49 passed`) |
| `C141–C170` | Multi-Tenant, Multi-Number Isolation & SSE Safety | **PASS** (`30/30`) | PostgreSQL & SQLite | `test_pg_whatsapp_isolation_ai_telemetry_and_crm_lifecycle`, `test_phase4_3_verification.py`, `test_tc_app_runtime_privileges_connection_ownership_and_sse_pool` |
| `C171–C200` | Full CRM Lifecycle, Canonical Sales & Scheduler | **PASS** (`30/30`) | PostgreSQL & SQLite | `run_phase5_1`..`run_phase9a` (PG & SQLite), `test_pg_whatsapp_isolation_ai_telemetry_and_crm_lifecycle` |
| `C201–C225` | Migrated V12 Data Parity, Analytics, Search & Exports | **PASS** (`25/25`) | PostgreSQL & SQLite | `test_pg_ai_whatsapp_pipeline_multi_tenant_and_migrated_v12_parity`, `run_phase10` & `run_phase11` (PG & SQLite) |
| `C226–C240` | Security Carry-Forward, Build & Non-Destructive Guardrails | **PASS** (`15/15`) | Both | `AST_OK: 193 files`, `tsc --noEmit`, `next build` (`30/30`), `data/app.sqlite3` SHA-256 unchanged |
