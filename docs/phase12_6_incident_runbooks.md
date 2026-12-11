# Stage 12.6 — Incident Runbooks

## 1. Database Unavailable (`503 /health/ready`)
1. Check PostgreSQL container/service health and active connections.
2. Check `/health/metrics` (with `X-Metrics-Token`) for `pool.requests_waiting` and `status: "degraded"`.
3. Restart PostgreSQL or fail over; `inbound_webhook_events` preserves unacknowledged webhooks.

## 2. Backup Failure or Verification Error
1. Inspect CLI output / logs for `DuplicateBackupError`, `InsufficientPrivilege`, or `InvalidTag` / `SHA-256 mismatch`.
2. Confirm `latest_backup.json` still points to the last verified archive (failed backups never overwrite `latest_backup.json`).
3. Re-run `python -m app.tools.pg_backup verify <archive>` or create a fresh backup with `tc_backup_role`.

## 3. Webhook Dead-Letter Backlog
1. Open Admin `/alerts` to inspect `dead_letter` count for the tenant.
2. Query `inbound_webhook_events WHERE status='dead_letter'` to inspect `last_error` (never log raw customer PII unnecessarily).
3. Fix root cause and manually requeue only after verifying external side-effect state.

## 4. Suspected Credential / Key Compromise
1. Rotate `SESSION_SECRET`, `BACKUP_ENCRYPTION_KEY`, and affected Meta/LLM tokens.
2. Take a fresh encrypted backup with the new `BACKUP_ENCRYPTION_KEY`.
3. All existing `Sessions` cookies/tokens signed by the old `SESSION_SECRET` become invalid immediately.
