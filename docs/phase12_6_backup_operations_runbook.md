# Stage 12.6 — Backup Operations Runbook

## 1. Independent Backup Execution (No App/Scheduler Required)
Run directly from the host/container with `DATABASE_URL` (using `tc_backup_role`) and `BACKUP_ENCRYPTION_KEY`:

```powershell
.\.venv\Scripts\python.exe -m app.tools.pg_backup backup --dir data\pg_backups --keep-days 14
```

- Uses PostgreSQL advisory lock `7264201` (`pg_try_advisory_lock`) so concurrent cron/scheduler invocations cannot collide (`DuplicateBackupError`).
- `pg_dump -Fc --no-owner --no-privileges` runs in a single `REPEATABLE READ` read-only snapshot without holding application write locks.

## 2. Verification & Dry-Run Retention
```powershell
.\.venv\Scripts\python.exe -m app.tools.pg_backup verify data\pg_backups\pg-backup-YYYYMMDD-HHMMSS.dump.enc
.\.venv\Scripts\python.exe -m app.tools.pg_backup prune --dir data\pg_backups --keep-days 14 --dry-run
```

- `latest_backup.json` is updated atomically **only after** `verify_encrypted_pg_backup()` passes.
- `prune_pg_backups()` protects `latest_backup.json`'s target, rejects symlinks and path traversal outside `backup_dir`, and ignores `app.sqlite3` and unrelated files.

## 3. Proposed External Scheduling Template (Not Activated in Production)
```cron
# Example external cron (not activated; requires BACKUP_ENCRYPTION_KEY in secret store)
0 2 * * * /app/.venv/bin/python -m app.tools.pg_backup backup --dir /var/backups/truechoice-pg --keep-days 14 >> /var/log/tc-pg-backup.log 2>&1
```

## 4. Provider-Neutral Storage Independence
- **Local Dev:** `DATA_DIR/pg_backups/`.
- **Production Target Design:** Ship `.dump.enc`, `.sha256`, and `.meta.json` off-host to encrypted object storage (S3/R2/GCS with object lock) separately from `BACKUP_ENCRYPTION_KEY` (stored in secrets manager / offline break-glass vault). External storage and PITR are **not** provisioned in Stage 12.6.
