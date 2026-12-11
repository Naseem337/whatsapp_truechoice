# Stage 12.5 — Final Closure Report

## 1. Closure Summary
All Stage 12.5 closure items are complete:
- **Database Incident Investigated (Read-Only) & Prevented:** Identified root cause (`app = create_app()` at import time in `app/main.py` + `scheduler.py` daily backup when `PYTEST_CURRENT_TEST` / `DATA_DIR` was unset). Added `PYTEST_CURRENT_TEST` default-path refusal in `SQLiteRepository.__init__`, guarded `app/main.py` import-time app construction, skipped test-time backup in `scheduler.py`, moved SQLite `inbound_webhook_events` to explicit `app/storage/migrations_v13.py`, and isolated `test_app_health.py` & `test_storage_hardening.py` onto `tmp_path`.
- **PostgreSQL V2, Durable Webhooks, Search Handover & Scheduler Locks Verified:** Verified `PG_V1_STATEMENTS` & `pg_v1_checksum()` unchanged, `PG V2` idempotency & `tc_app_runtime` `InsufficientPrivilege` on `pg_schema_migrations`, real subprocess crash recovery (`os._exit(0)`), dead-lettering, historical handover access in `global_search_scoped` before `LIMIT` (`<= 45` O(1) SQL queries), and `pg_try_advisory_lock` session PID + failure release.
- **Sustained Endurance (`300.93s`):** `2,724` mixed ops across `8` workers, `0` errors, `538/538` webhooks processed, `1,076` messages reconciled, zero pool waits or latency drift.
- **Final Regression Gate:**
  - **Python Regression (`pytest` with PG + FFmpeg `9.1`):** **657 passed, 0 failed, 0 skipped** (`134.12s`).
  - **Media Regression:** **49 passed, 0 failed, 0 skipped** (`6.14s`).
  - **Playwright Chromium E2E:** **7/7 PASSED** on PostgreSQL (`tc_app_runtime`) and **7/7 PASSED** on SQLite.
  - **Python AST & Next.js Build:** `AST_OK: 197 files`; `tsc --noEmit` + `next build` passed (`30/30` routes, Next.js `15.5.29`).
  - **`data/app.sqlite3` Hash:** Unchanged since the `08:38:26` incident (`F6F55B4EE1FBAB9525C974FC16088463B381D54C91D93BFF90D9560FB63716EB`).

## 2. Owner Decisions Required (`A`–`F`)
- **A. Retain modified `data/app.sqlite3`?** It has `0` business rows and intact `client_settings` (`cd1ee8f8ef3b8bde`), differing only by the empty `inbound_webhook_events` table; safe to retain functionally, though not identical to V1 `19`-table baseline.
- **B. Exact pre-change backup available?** No byte-identical `C444FD8A...` file exists, **but** `data/backups/app-2026-12-10.sqlite3` (`266,240` bytes, `0E441676...`) is a verified **logically identical** pre-change V1 backup (`19` tables, `client_settings` SHA `cd1ee8f8ef3b8bde`).
- **C. Restoration recommended?** **Yes (Option 2)** if you want `data/app.sqlite3` restored to the clean `19`-table V1 baseline before Stage 12.6/12.7. Awaiting your approval.
- **D. Next.js major upgrade necessary?** **Yes** to clear `RB-01` (`GHSA-qx2v-qp2m-jg93`, `GHSA-6g55-p6wh-862q`, `GHSA-fxqj-rqcc-2cmp`, `GHSA-r28c-9q8g-f849` in `postcss <=8.5.22`), as `npm audit` has no non-major fix (`next@16.5.1`). See `docs/phase12_5_dependency_upgrade_proposal.md`.
- **E. PostgreSQL 17 minor-version upgrade recommended?** **Recommended in staging rehearsal** (keep `17.2-alpine` in dev until tested, then upgrade to latest 17.x minor for upstream security/bug fixes).
- **F. Measured capacity sufficient for initial deployment?** **Yes for small/initial single-instance deployment** (`5–10` concurrent active CRM users, `p95 = 431.55ms` at `c=1` and `1.52s` at `c=5` on `100k` messages, `0` errors in `5`-min endurance), subject to external LLM/STT/TTS/Meta provider quota verification.
