# Stage 12.8 — Production Rollback & Incident Response Runbook

## 1. Decision Boundary: Pre-Write vs. Post-Write Rollback

```mermaid
flowchart TD
  Fail["Deployment or Cutover Failure"] --> Check{"Has PostgreSQL 17.12 accepted authoritative business writes?"}
  Check -->|No| Pre["Pre-Write Rollback: Stop PG backend, restore traffic to preserved pre-cutover source/previous release"]
  Check -->|Yes| Post["Post-Write Forward Recovery: Do NOT restart old SQLite DB!"]
  Post --> Steps["1. Pause traffic 2. Verify latest TCBG backup 3. Reconcile webhook queue & side effects 4. Restore/repair forward with owner approval"]
```

## 2. Scenario-Specific Procedures
- **Frontend Failure:** Revert Vercel/frontend deployment to previous immutable build; backend remains unaffected.
- **Backend Failure:** Roll back container image to previous release tag; if schema V2 is backward-compatible, no DB downgrade needed.
- **Migration Failure (Pre-Cutover):** Abort migration, inspect `pg_schema_migrations` / migration checkpoint, keep source database untouched.
- **PostgreSQL Startup / Corruption Failure:** Verify `/health/ready` `503`, provision clean PG `17.12` target, verify `TCBG` v2 archive (`python -m app.tools.pg_backup verify`), restore (`restore`), reconcile `inbound_webhook_events` and `revoked_sessions`, rotate `SESSION_SECRET` if historical point-in-time recovery occurred.
- **Auth / Security Incident:** Rotate `SESSION_SECRET`, `BACKUP_ENCRYPTION_KEY`, and Meta/LLM tokens immediately; all old session cookies become invalid.
- **AI / Inventory Outage:** Durable `inbound_webhook_events` queues inbound messages with retry/backoff; dead-letter events surface on Admin `/alerts`.
