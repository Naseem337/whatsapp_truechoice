# Stage 12.8 — Production Release Blocker Register

## P0 — Release Blockers (Must Be Satisfied Before Production Go-Live)
| ID | Category | Description | Current Status | Owner Action Required |
|---|---|---|---|---|
| **P0-01** | Hosting & Secrets | Production PostgreSQL 17.12 instance, `DATABASE_URL`, `SESSION_SECRET`, `BACKUP_ENCRYPTION_KEY`, `METRICS_TOKEN`, `ALLOWED_ORIGINS` not yet provisioned in production | Open (Pre-Go-Live) | Provision in Railway/Render & Vercel secrets |
| **P0-02** | External Providers | Production Meta WhatsApp credentials (`WHATSAPP_TOKEN`, `APP_SECRET`, `VERIFY_TOKEN`, webhook URL) and LLM/STT/TTS API keys/quotas unverified in live env | Open (Pre-Go-Live) | Provide & verify live tokens/quotas |
| **P0-03** | Backup Storage | Off-host encrypted backup storage (S3/R2/GCS) & break-glass key recovery vault not yet provisioned (Stage 12.6/12.7 used local disk) | Open (Pre-Go-Live) | Provision off-host backup bucket & cron |
| **P0-04** | Cutover Execution | Live SQLite-to-PostgreSQL cutover (`data/app.sqlite3` or production DB) not yet executed (prohibited until explicit go-live approval) | Open (Pre-Go-Live) | Authorize Phase 13 cutover window |

*Note: `RB-01` (Next.js/PostCSS npm audit advisories) is **RESOLVED** (`next@16.5.1`, `0` vulnerabilities). Zero code-level P0 security, auth, tenant-isolation, or data-integrity blockers remain.*

## P1 — Required Before Wider Rollout (Post-Pilot)
- **P1-01:** Provision PostgreSQL WAL archiving / PITR if a 15-minute RPO SLA is required (currently 24h RPO via daily `pg_dump -Fc`).
- **P1-02:** Run Python vulnerability scanner (`pip-audit`) in CI and OS container image scan (`trivy`/`grype`) on `Dockerfile` base image.
- **P1-03:** Re-run 100,000-message migration + `global_search_scoped` + backup/restore soak on production-sized staging hardware.
- **P1-04:** Activate live Prometheus/OpenTelemetry metrics export and operational alert thresholds.

## P2 — Post-Launch Improvements
- **P2-01:** Retire secured legacy Jinja2 dashboard routes after verified production stability.
- **P2-02:** Optional financial incentive calculation engine (Phase 9B, currently deferred by owner decision).
