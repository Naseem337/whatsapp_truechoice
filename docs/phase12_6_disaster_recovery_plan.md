# Stage 12.6 — Disaster Recovery Plan

## 1. Failure Scenarios Covered
| Scenario | Detection | Recovery Procedure | Key/Data Controls |
|---|---|---|---|
| **Application Process Crash** | `/health`, `/health/ready` `503` | Restart process; `inbound_webhook_events` resumes leased/pending work | Durable DB queue |
| **Database Failure / Corruption** | `/health/ready` `503`, `collect_system_health()` `degraded` | Provision clean PG instance, verify latest `TCBG` archive, run `restore`, validate `pg_schema_migrations` | `validate_restore_target()`, `verify_encrypted_pg_backup()` |
| **Host / Storage Loss** | Host unreachable | Provision new host, retrieve `.dump.enc` + `.meta.json` from off-host backup storage and `BACKUP_ENCRYPTION_KEY` from secrets vault | Key/archive separation |
| **Accidental Deletion** | Audit logs / Admin alert | Restore to isolated staging DB first, extract/reconcile affected rows or cut over with `SESSION_SECRET` rotation | Non-destructive verification first |
| **Failed Deployment** | `/health/ready` / CI gate | Roll back container/release; `pg_schema_migrations` V2 backward-compatible schema | Tested rollback |
| **Credential / Key Compromise** | Audit / security alert | Rotate `SESSION_SECRET`, `WHATSAPP_TOKEN`, `BACKUP_ENCRYPTION_KEY`; revoke active sessions; take fresh backup | No secrets in manifests |
| **External Provider Outage (Meta/LLM)** | Webhook retries / AI fallback | Durable `inbound_webhook_events` retries with backoff; dead-letter inspection on `/alerts` | Graceful degradation |

## 2. Asset Classification
- **Required for Recovery:** PostgreSQL database (`pg-backup-*.dump.enc`), `clients/*/client.yaml`, persistent media in `DATA_DIR/media/`, `BACKUP_ENCRYPTION_KEY`, `SESSION_SECRET`.
- **Regenerable:** `.next` build output, `__pycache__`, `.sha256` (recomputable from archive).
- **Temporary:** `*.tmp`, `tc_pgdump_*`, `tc_pgrestore_*`, lock files.
- **Externally Managed:** Meta WhatsApp Cloud API tokens, LLM provider keys, DNS/TLS.
