# Future Production Cutover Design (Stage 12.3 Deliverable — Design Only)

**Status:** Design document only. Live migration and production cutover require explicit owner approval and Stage 12.4–12.7 completion.

## 1. Pre-Cutover & Maintenance Window
1. Announce maintenance window and suspend background scheduler (`ALERTS_EVERY_MINUTES=0`).
2. Quiesce incoming WhatsApp webhook writes (return `503` or pause inbound processing cleanly; never acknowledge events that cannot be durably persisted).
3. Drain in-flight FastAPI background tasks.

## 2. Consistent Snapshot & Migration
1. Acquire WAL-consistent SQLite snapshot via `sqlite3.Connection.backup()` and record SHA-256.
2. Upgrade isolated snapshot to V12 (if production is on an earlier version) and run `validate` preflight.
3. Initialize target PostgreSQL schema (`pg_migrations.py`) and run `dry-run`.
4. Execute `migrate` with explicit `--run-id`, then run `reconcile` (must exit `0` with 0 table mismatches and 0 invariant diffs).
5. Take immediate post-migration `pg_dump` baseline backup.

## 3. Cutover & Post-Cutover Validation
1. Switch backend configuration to `DATABASE_BACKEND=postgresql` with `DATABASE_URL` (TLS `sslmode=require`, least-privilege `tc_app_runtime` role), single authoritative backend instance.
2. Verify `/health`, readiness, and smoke tests across all 4 roles.
3. Re-enable webhook traffic and scheduler.

## 4. Rollback Policy
- **Before PostgreSQL accepts live writes:** Revert `DATABASE_BACKEND=sqlite` pointing to preserved original SQLite file.
- **After PostgreSQL accepts live writes:** Do **NOT** revert to the old SQLite file (would lose new conversations, assignments, and sales). Use application forward-fix or schema-compatible rollback while preserving PostgreSQL data.
