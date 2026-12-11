# Stage 12.6 — Handover to Stage 12.7

## 1. Completed & Verified in Stage 12.6
- Next.js `16.5.1` upgrade (`0` npm audit vulnerabilities, `30` routes, `14/14` Playwright suites passing).
- Custom `TCB1` replaced with `cryptography==51.0.1` `AES-256-GCM` chunked streaming (`TCBG` v2) + explicit `TCB1` rejection.
- Least-privilege `tc_backup_role`, advisory-locked independent CLI (`app.tools.pg_backup`), manifest HMAC, dry-run retention, and `validate_restore_target()` safeguards.
- Hardened `/health`, `/health/ready`, authenticated `/health/metrics`, tenant-scoped `/admin/system-health`, and validated `X-Request-ID`.
- Preserved `data/app.sqlite3` (`F6F55B4EE1FBAB9525C974FC16088463B381D54C91D93BFF90D9560FB63716EB`) and `data/backups/app-2026-12-10.sqlite3` (`0E44167651F34F27BDA3C43C0E6470061544FDE641B63F375F8AD87DD8A097C2`).

## 2. Items Reserved for Stage 12.7 / Production Go-Live
1. **PostgreSQL Minor-Version Upgrade:** Upgrade `postgres:17.2-alpine` to latest `17.x` in Stage 12.7.
2. **External Object Storage & PITR:** Provision off-host backup bucket + WAL archiving if 15-minute RPO is required.
3. **Full-Scale 100,000-Message Backup/Restore Soak & Multi-Hour Endurance:** Measure production RTO on full-scale dataset.
4. **Production Alert Threshold Activation & Live Migration Approval:** Activate cron/monitoring thresholds and execute controlled SQLite-to-PostgreSQL cutover only upon explicit owner approval.
