# Phase 12 — Stage 12.7 Completion Report

## 1. Summary
Stage 12.7 completed isolated staging validation, PostgreSQL `17.2` -> `17.12` minor-version upgrade and rollback rehearsal, SQLite-to-PostgreSQL migration and cutover rehearsal, concurrency/security/DR verification, 30-minute continuous endurance (`15,360` ops, `0` errors), and full dual-backend regression.

## 2. PostgreSQL `17.2` -> `17.12` Minor Upgrade & Rollback (`docs/phase12_7_pg_upgrade_metrics.json`)
- **Source:** `postgres:17.2-alpine` (`sha256:7e5df973a74872482e320dcbdeb055e178d6f42de0558b083892c50cda833c96`)
- **Target:** `postgres:17.12-alpine@sha256:69bacad2d537e24ac7f3e54cf875c3f0c2e8a985a40db3f63d27ab777748cd67` (`PostgreSQL 17.12`)
- **Parity Verified:** `56` tables, `155` indexes, `745` constraints, `migration_checksums_match: true`, `tc_app_runtime` DDL blocked (`runtime_role_ddl_blocked: true`).
- **Measured Timings:** Pre-upgrade backup `564.55 ms`, logical upgrade restore `1,314.47 ms`, post-write rollback restore `1,212.77 ms`.

## 3. Migration, Cutover & DR Rehearsal (`docs/phase12_7_dr_metrics.json`)
- **Cutover (`V12` -> PG `V1` -> PG `V2` on `17.12`):** `1,363.79 ms` (`migrate_sqlite_to_postgres` + `reconcile_sqlite_to_postgres` + `run_pg_v2_migrations`).
- **DR Exercise (`141,147` raw bytes -> `141,369` `TCBG` bytes):** Backup `473.22 ms`, Verify `2.23 ms`, Restore `953.42 ms`, Total `1,485.87 ms`.
- **Concurrency & Durability:** Independent-connection vehicle claim race yielded `['conflict', 'won']`; expired webhook lease reclaimed cleanly without replaying `processed` events.

## 4. Endurance & Regression Gate
- **30-Minute Endurance:** `1,800.94 s`, `15,360` ops, `0` errors, `3,122/3,122` webhooks reconciled, mid-load encrypted backup `526.31 ms` (`verified`).
- **Full Python Regression:** `664 passed, 0 failed, 0 skipped` (`151.00s`).
- **Media Regression:** `49 passed` (exact), `71 passed` (extended).
- **Playwright E2E:** `7/7` suites passed on PostgreSQL `17.12`; SQLite `7/7` suites executing in final gate.
- **Preserved SQLite Files:** Both `data/app.sqlite3` and `data/backups/app-2026-12-10.sqlite3` remain completely unmodified.
