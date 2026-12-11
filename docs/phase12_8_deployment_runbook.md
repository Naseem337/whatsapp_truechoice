# Stage 12.8 — Production Deployment Runbook

> **Notice:** Production commands below are documented for future execution only upon explicit owner authorization. Do NOT run against production during Stage 12.8.

## Pre-Deployment Checklist
1. Confirm explicit owner go-live authorization and pilot branch/staff list.
2. Verify release candidate manifest (`60b9d85e...`, `next@16.5.1`, `cryptography==51.0.1`, `postgres:17.12-alpine@sha256:69bacad...`).
3. Provision PostgreSQL 17.12 target, `tc_migrator`, `tc_app_runtime`, and `tc_backup_role`.
4. Configure all required environment variables in hosting secrets store (`DATABASE_URL`, `SESSION_SECRET`, `BACKUP_ENCRYPTION_KEY`, `METRICS_TOKEN`, Meta WA & LLM keys).
5. Confirm off-host backup storage and take a pre-cutover snapshot of any existing source database.

## Cutover & Startup Sequence
1. Enable maintenance mode / pause inbound mutations on legacy source.
2. Snapshot & validate source SQLite DB (`python -m app.storage.migration.preflight`).
3. Apply PostgreSQL V1 schema (`run_pg_migrations`), migrate data (`migrate_sqlite_to_postgres`), reconcile (`reconcile_sqlite_to_postgres`), and apply PostgreSQL V2 (`run_pg_v2_migrations`).
4. Start single authoritative FastAPI backend (`uvicorn app.main:app --host 0.0.0.0 --port $PORT --proxy-headers`).
5. Verify `GET /health` (`200 {"status": "ok"}`), `GET /health/ready` (`200 {"status": "ok"}`), and authenticated `GET /health/metrics`.
6. Deploy Next.js 16.5.1 production frontend (`npm ci && npm run build`).
7. Execute limited pilot smoke tests (login for all 4 roles, webhook HMAC check, AI qualification, assignment, sale verification, backup CLI test).
8. Enable controlled pilot traffic and monitor `/alerts` + `/health/metrics`.
