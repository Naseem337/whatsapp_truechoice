# Stage 12.6 — RPO / RTO Assessment

## 1. Measured Baseline vs. Proposed Production Targets
- **Measured Synthetic Dev Recovery (`2026-12-11`):**
  - Backup: `1.69 s` | Verify: `2.64 s` | Restore: `0.85 s` (`5.17 s` total for `138,038` raw bytes, `56` tables).
- **Proposed Production RPO (Not Yet Activated):**
  - `<= 24 hours` with daily automated encrypted `pg_dump -Fc` backups.
  - **15-minute RPO is NOT claimed:** Continuous WAL archiving / Point-in-Time Recovery (PITR) is not provisioned in Stage 12.6 and requires managed PostgreSQL PITR or WAL shipping in Stage 12.7 / production ops.
- **Proposed Production RTO (Not Yet Activated):**
  - Target `<= 30 minutes` for medium databases once off-host object storage and automated restore playbooks are provisioned; actual production RTO must be measured against full production-sized datasets during Stage 12.7 staging rehearsal.
