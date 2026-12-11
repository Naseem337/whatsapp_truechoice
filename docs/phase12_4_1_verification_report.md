# Phase 12 — Stage 12.4.1 Verification & Stabilization Report
**PostgreSQL Architectural Verification, Runtime Parity and Regression Closure**

## 1. Executive Summary
Stage 12.4.1 closed all outstanding PostgreSQL runtime parity, SQL translation, least-privilege role, media/FFmpeg, and dual-backend Playwright E2E verification gaps:
- **Full Python Regression (PostgreSQL + SQLite + isolated FFmpeg):** **651 passed, 0 failed, 0 skipped** (`143.59s`).
- **Media Regression (`test_photos.py`, `test_voice_in.py`, `test_voice_out.py`):** **49 passed, 0 failed, 0 skipped** (`7.17s`) using isolated FFmpeg `9.1-essentials_build`.
- **Playwright Chromium E2E (14 distinct suite runs):**
  - **7 PostgreSQL suites** (`tc_app_runtime` least-privilege role): **7/7 PASSED** (`run_phase5_1`..`run_phase11`).
  - **7 SQLite V12 suites** (isolated temp DBs): **7/7 PASSED** (`run_phase5_1`..`run_phase11`).
- **Python AST:** `193` files validated.
- **Next.js (`web/`):** `npx.cmd tsc --noEmit` and `npx.cmd next build` passed (`30/30` routes, Next.js `15.5.29`).
- **Original Database Integrity:** `data/app.sqlite3` untouched; SHA-256 `C444FD8AB04FC716B308EEE5A012D3B202BE053721C8E3ABA996C73F04698F51`.

## 2. Initial Baseline & Files Modified
- Initial Stage 12.4 baseline had 12 Stage 12 PostgreSQL tests passing, 3 FFmpeg-skipped tests, and SQLite-only E2E verification.
- Files modified/added in Stage 12.4 & 12.4.1:
  - `app/storage/pg_pool.py` — `translate_sqlite_sql_to_pg()`, `_DualRow` (positional + named access via `tuple_row`), `PgConnectionAdapter` (thread-local tx pinning, immediate read-only pool release, `__enter__`/`__exit__`).
  - `app/storage/pg_repo.py` — `PostgresRepository(SQLiteRepository)` with 45 explicit overrides/helpers, `schema_version()` unmigrated safety, `add_message()` `RETURNING ... AS seq`, `submit_canonical_sale()` delegating to full Phase 9A logic with `PgConflictError` mapping, and `backup_to()` raising `NotImplementedError`.
  - `app/storage/sqlite_repo.py` — `AS sub` aliases on `list_messages()` subqueries.
  - `app/storage/sqlite_repo_v2.py` — replaced 3 `INSERT OR IGNORE` with `ON CONFLICT DO NOTHING`; added `list_opportunity_exec_ids_for_phone()`.
  - `app/dashboard/service.py` — removed direct `self.repo._connection` access in `_owned()`.
  - `app/runtime.py` — `build_repository()` PostgreSQL fail-closed startup (`ping()` + `require_schema()`), zero SQLite fallback; stored `self.repo` on `Runtime`.
  - `app/main.py` — `GET /health/ready` returning `backend` and `repository_type`; `lifespan` closes `runtime.repo` when `create_app()` owns `Runtime`.
  - `tests/e2e/isolated_e2e_backend.py` — `E2E_BACKEND=postgresql|sqlite` support, `tc_app_runtime` role provisioning, and `E2E_BACKEND_IDENTITY` emission.
  - `tests/e2e/run_phase6_playwright_e2e.py`, `tests/e2e/run_phase11_playwright_e2e.py` — deterministic row/result locators.
  - `tests/unit/test_phase12_2_postgres_foundation.py`, `tests/unit/test_phase12_4_postgres_runtime.py`, `tests/unit/test_phase12_4_1_verification.py`.

## 3. SQL Translation & Architecture Assessment
- **Assessment:** **Controlled compatibility architecture** (NOT unsafe mechanical translation).
- All 243 public and 33 private methods of `SQLiteRepository` (`276` total) were audited. `PostgresRepository` explicitly overrides `45` methods/helpers (`ping`, `schema_version`, `require_schema`, `close`, `backup_to`, `_table_exists`, `_table_has_col`, `has_v2_schema`..`has_v12_schema`, `add_message`, `assign_whatsapp_number_strict`, `create_sales_opportunity`, `submit_canonical_sale`, `create_notification`, `list_notifications_scoped`, `mark_notification_read`, `ensure_branch`, `list_branches`, `save_staff`, `get_staff`, `save_customer`, `get_customer`, `upsert_whatsapp_account`, `list_whatsapp_assignment_periods`, `get_or_create_conversation`, `get_sales_opportunity`, `list_sales_opportunities`, `save_yard_car`, `get_yard_car`, `bump_auth_version`, `get_auth_version`, `revoke_session_token`, `is_session_revoked`, `_staff_from_row`, `_token_hash`) and inherits `231` methods using bound parameters through `PgConnectionAdapter`.
- `translate_sqlite_sql_to_pg()` scans outside single-quoted literals, double-quoted identifiers, `--` line comments, and `/* ... */` block comments:
  - `?` -> `%s` (only outside quotes/comments); `%` -> `%%` when `has_params=True`.
  - `BEGIN IMMEDIATE` -> `BEGIN`.
  - `json_extract(col, '$.key')` -> `(NULLIF(col, '')::jsonb ->> 'key')`.
  - `rowid` -> `(((ctid::text::point)[0])::bigint * 65536 + ((ctid::text::point)[1])::bigint)`.
- SQL dialect scan across `sqlite_repo.py` and `sqlite_repo_v2.py` confirmed **zero** SQL `date()`, `datetime()`, `GLOB`, `REGEXP`, `AUTOINCREMENT`, `COLLATE NOCASE`, `REPLACE INTO`, `INSERT OR ...`, or `LIMIT a,b` incompatibilities remain.
- `backup_to()` is an administrative-only SQLite operation (raises `NotImplementedError` on PostgreSQL) and has zero runtime callers in `app/`.

## 4. Confirmed & Corrected Defects During Stage 12.4 / 12.4.1
1. **`_DualRow` multi-aggregate column indexing:** `dict_row` collapsed unnamed duplicate `SUM(...)` columns in `rating_board_counts()`. Fixed by backing `_DualRow` with `psycopg.rows.tuple_row` and storing `_values` separately.
2. **`json_extract` quote-splitting:** `translate_sqlite_sql_to_pg()` initially missed `'$.key'` because it split on `'`. Fixed by normalizing `json_extract(col, '$.key')` before quote splitting.
3. **Subquery aliases:** `SQLiteRepository.list_messages()` lacked `AS sub` on `FROM (SELECT ...)`, which PostgreSQL rejects. Added `AS sub` (compatible with both SQLite and PG).
4. **Shadowed `add_message` / `list_messages` stubs:** Removed Stage 12.2 stubs in `pg_repo.py` that shadowed `add_message` (`RETURNING ... AS seq`) and `list_messages`.
5. **Context manager protocol on `PgConnectionAdapter`:** Added `__enter__`/`__exit__` so `with self._connection:` commits/rolls back and unpins the pool connection cleanly.
6. **`schema_version()` on unmigrated PG DB:** Updated to check `information_schema.tables` for `pg_schema_migrations` first and return `0` cleanly instead of `UndefinedTable`.
7. **`PostgresRepository.submit_canonical_sale` Phase 9A parity:** Caught during PG Phase 9A E2E (`Vehicle Unavailable` missing on competing opportunities). Fixed by delegating to `super().submit_canonical_sale()` (preserving `PgConflictError` mapping) and removing the incomplete `verify_canonical_sale` stub.
8. **`lifespan` DB closing caller-owned `Runtime`:** Scoped `runtime.repo.close()` in `app/main.py` to `owns_runtime` (`runtime is None`).

## 5. Transaction Ownership, Concurrency, Privileges & Runtime Parity
- **Transaction ownership & SSE pool safety:** `PgConnectionAdapter` pins a pool connection per thread only during `BEGIN` / `__enter__` / write transactions and releases it on `commit()`, `rollback()`, or `__exit__`. Read-only `SELECT`/`WITH` queries immediately release the connection (`with self._pool_mgr.connection():`). Verified in `test_tc_app_runtime_privileges_connection_ownership_and_sse_pool` that exceptions roll back and unpin, and idle SSE streams leave pool connections available (`pool_available >= 1`).
- **Least-privilege `tc_app_runtime`:** Verified `SELECT current_user` == `tc_app_runtime` across runtime unit tests, migrated-DB tests, and all 7 PostgreSQL Playwright E2E suites.
- **Concurrency & atomicity:** Verified across two independent `PostgresRepository` pools (`test_pg_concurrency_smoke_and_atomicity_independent_pools`) for duplicate opportunity prevention (`DuplicateOpportunityError`/`PgConflictError`), concurrent sale claims (`PgConflictError`), concurrent message deduplication (`wamid_dup_1` -> 1 row), and notification deduplication.
- **Migrated V12 -> PostgreSQL runtime, AI WhatsApp, Scheduler & Exports:** Verified in `test_pg_ai_whatsapp_pipeline_multi_tenant_and_migrated_v12_parity` (synthetic V12 SQLite DB -> `migrate_sqlite_to_postgres` -> `reconcile_sqlite_to_postgres` -> `PostgresRepository(tc_app_runtime)` -> `router.handle` -> `run_jobs_once` -> `get_analytics_overview` key/sales parity -> CSV export -> SQLi search safety).

## 6. Verification Results Summary
| Check | Scope / Backend | Result |
|---|---|---|
| Full Python Regression (`pytest`) | PostgreSQL + SQLite + isolated FFmpeg `9.1` | **651 passed, 0 failed, 0 skipped** (`143.59s`) |
| Media Regression (`test_photos.py`, `test_voice_in.py`, `test_voice_out.py`) | Isolated FFmpeg `9.1-essentials_build` | **49 passed, 0 failed, 0 skipped** (`7.17s`) |
| Python AST Validation | All `.py` files (excluding `.venv`, `node_modules`, `.next`) | **AST_OK: 193 files** |
| TypeScript & Next.js Production Build (`web/`) | `npx.cmd tsc --noEmit` + `npx.cmd next build` | **Passed (30/30 routes, Next.js 15.5.29)** |
| PostgreSQL Playwright E2E (7 suites) | `E2E_BACKEND=postgresql` (`tc_app_runtime`) | **7/7 PASSED** (5.1, 6, 7, 8, 9A, 10, 11) |
| SQLite Playwright E2E (7 suites) | `E2E_BACKEND=sqlite` (isolated temp V12 DB) | **7/7 PASSED** (5.1, 6, 7, 8, 9A, 10, 11) |
| Original `data/app.sqlite3` | SHA-256 integrity check | **Unchanged** (`C444FD8AB04FC716B308EEE5A012D3B202BE053721C8E3ABA996C73F04698F51`) |

## 7. Remaining Security Blockers & Stage 12.5 Recommendation
- **Carry-forward frontend advisory blocker:** `web/package.json` pins `"next": "^15.3.0"` (resolved `15.5.29` in build) and `"tailwindcss": "^4.1.0"` (PostCSS transitive chain). Major Next.js upgrade remains deferred pending owner authorization; resolve/re-audit in Stage 12.5 security hardening.
- **Stage 12.5 Recommendation:** Proceed to **Stage 12.5** (load/capacity testing, security penetration/audit closure, deployment & cutover rehearsal) upon owner approval. Production deployment and live database migration remain unauthorized.
