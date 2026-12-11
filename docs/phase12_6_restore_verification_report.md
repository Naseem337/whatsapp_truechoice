# Stage 12.6 — Restore Verification Report

## 1. Isolated Restore Exercises Executed
Verified in `tests/unit/test_phase12_6_backup_observability.py` and `tests/unit/test_phase12_6_closure.py` against `postgres:17.2-alpine`:
- **Encryption Format:** `AES-256-GCM-CHUNKED-V2` (`TCBG` v2).
- **Backup Role:** `tc_backup_role` (read-only `SELECT` on `public` tables/sequences; write/DDL attempts rejected with `InsufficientPrivilege`).
- **Multi-Tenant & Multi-State Data Restored:**
  - Tenants: `truechoice` and `tenant_two` customers & WhatsApp messages.
  - Durable webhook queue states (`pending`, `processing`, `processed`, `dead_letter`).
  - Revoked session (`revoked_sessions`) preserved as revoked after restore; signing-key rotation (`Sessions` with new secret) rejected pre-restore tokens.
  - Post-restore writes (`Customer("truechoice", "+919847022222", ...)`) succeeded on the restored database.

## 2. Measured Recovery Timings (`docs/phase12_6_measured_recovery.json`)
- **Measured at:** `2026-12-11T09:16:03.833380+00:00`
- **Source raw dump size:** `138,038` bytes (`56` tables, `pg_schema_migrations` version `2`)
- **Encrypted archive size:** `138,262` bytes
- **Independent CLI backup duration:** `1,685.75` ms
- **CLI verify duration:** `2,639.35` ms
- **Isolated restore duration:** `849.70` ms
- **Combined exercise duration:** `5,174.80` ms (~`5.17` s) on synthetic dev dataset.

## 3. Limitations
- Measured on a small synthetic dataset, not the 100,000-message soak dataset. Production RTO/RPO will scale with database size and network/object-storage bandwidth.
