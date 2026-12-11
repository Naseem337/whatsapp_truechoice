# Stage 12.3 — SQLite-to-PostgreSQL Migration Runbook

**Scope:** Isolated local/staging rehearsal only. Do NOT run against production without explicit owner approval.

## 1. Prerequisites & Environment
1. Start isolated PostgreSQL (`postgres:17.2-alpine` on `127.0.0.1:5439`):
   ```powershell
   docker compose -f compose.postgres.dev.yml --env-file .env.postgres.dev up -d --wait
   ```
2. Activate `.venv` Python (`.\.venv\Scripts\python.exe`).

## 2. Source Inspection & WAL-Consistent Snapshot
1. Inspect source strictly read-only (`mode=ro`, no write PRAGMAs):
   ```powershell
   .\.venv\Scripts\python.exe -m app.storage.migration inspect-source --source data/app.sqlite3
   ```
2. Acquire WAL-consistent snapshot into ignored temp path:
   ```powershell
   .\.venv\Scripts\python.exe -m app.storage.migration snapshot --source data/app.sqlite3 --snapshot data/mig_snap.sqlite3
   ```
3. Upgrade isolated snapshot V1 -> V12:
   ```powershell
   .\.venv\Scripts\python.exe -m app.storage.migration upgrade-snapshot --snapshot data/mig_snap.sqlite3
   ```

## 3. Target Preparation, Preflight & Dry Run
1. Validate upgraded snapshot:
   ```powershell
   .\.venv\Scripts\python.exe -m app.storage.migration validate --source data/mig_snap.sqlite3
   ```
   - Exit `0`: valid; Exit `2`: blocking validation errors (do NOT silently repair).
2. Initialize PostgreSQL target schema & `pg_migration_runs`:
   ```powershell
   .\.venv\Scripts\python.exe -m app.storage.migration prepare-target --target "<POSTGRES_TEST_DSN>"
   ```
3. Dry run (preflight + schema drift + dependency plan, zero writes):
   ```powershell
   .\.venv\Scripts\python.exe -m app.storage.migration dry-run --source data/mig_snap.sqlite3 --target "<POSTGRES_TEST_DSN>"
   ```

## 4. Migration Execution, Resume & Reconciliation
1. Execute migration:
   ```powershell
   .\.venv\Scripts\python.exe -m app.storage.migration migrate --source data/mig_snap.sqlite3 --target "<POSTGRES_TEST_DSN>" --batch-size 500 --run-id run_001
   ```
2. Inspect status or resume after a failed batch:
   ```powershell
   .\.venv\Scripts\python.exe -m app.storage.migration status --target "<POSTGRES_TEST_DSN>"
   .\.venv\Scripts\python.exe -m app.storage.migration resume --source data/mig_snap.sqlite3 --target "<POSTGRES_TEST_DSN>" --run-id run_001
   ```
3. Reconcile row counts, SHA-256 canonical row fingerprints, and business invariants:
   ```powershell
   .\.venv\Scripts\python.exe -m app.storage.migration reconcile --source data/mig_snap.sqlite3 --target "<POSTGRES_TEST_DSN>"
   ```
   - Exit `0`: 100% matched; Exit `3`: mismatch detected.

## 5. Backup, Restore & Cleanup
1. Create custom-format backup and restore to separate disposable database:
   ```powershell
   docker exec truechoice-postgres-dev pg_dump -U tc_migrator -Fc <MIG_DB> > backup.dump
   docker exec -i truechoice-postgres-dev pg_restore -U tc_migrator -d <RESTORE_DB> --no-owner < backup.dump
   ```
2. Stop container cleanly when done:
   ```powershell
   docker compose -f compose.postgres.dev.yml --env-file .env.postgres.dev stop
   ```
