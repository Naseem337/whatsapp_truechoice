# Stage 12.7 — 30-Minute Sustained Endurance Report

## 1. Execution Summary
- **Backend:** `PostgreSQL 17.12` (`truechoice-postgres-staging`, port `5440`, `postgres:17.12-alpine@sha256:69bacad2d537e24ac7f3e54cf875c3f0c2e8a985a40db3f63d27ab777748cd67`)
- **Duration:** `1,800.94` continuous seconds (`30.02` minutes across `10` intervals of ~`180 s`)
- **Concurrency:** `8` concurrent workers running mixed reads/writes/search/analytics/webhooks + periodic `run_jobs_once(rt)` + mid-load encrypted `TCBG` backup
- **Total Operations:** `15,360` (`0` errors, `0.000%` error rate)
- **Raw Results:** [phase12_7_endurance_results.json](file:///c:/Users/RIFA/OneDrive/Desktop/whatsapp_truechoice/docs/phase12_7_endurance_results.json)

## 2. Mid-Load Backup Verification
- Executed `create_encrypted_pg_backup()` during interval 2 under active 8-worker load:
  - Duration: `526.31 ms`
  - Archive size: `207,799` bytes
  - Verification status: `"verified"` (`TCBG` AES-256-GCM)

## 3. Post-Load Reconciliation
- `webhook_total`: `3,122`
- `webhook_processed`: `3,122` (`0` pending, `0` dead_letter)
- `messages_total`: `6,244` (`3,122` inbound + `3,122` outbound)
- `active_claims`: `0`
- **Pool State at End (Interval 10):** `pg_connections: 7`, `pool_size: 6`, `pool_available: 6`, `requests_waiting: 0`, `db_size_bytes: 19,330,739` (~`18.4 MiB`) — zero connection leaks and zero unbounded queue growth.
