# Phase 13 — Go-Live Handover

## 1. Release Recommendation: **CONDITIONAL GO**
The TrueChoice CRM release candidate passes all local & isolated-staging technical gates on both SQLite V13 and PostgreSQL `17.12` (`postgres:17.12-alpine@sha256:69bacad2d537e24ac7f3e54cf875c3f0c2e8a985a40db3f63d27ab777748cd67`) with `next@16.5.1` (`0` npm audit vulnerabilities) and `cryptography==51.0.1` (`TCBG` v2 AES-256-GCM backups).

Production deployment is **CONDITIONAL** on the owner completing the P0 prerequisites in `docs/phase12_8_release_blocker_register.md`:
1. Provisioning production PostgreSQL `17.12` (`tc_app_runtime`, `tc_backup_role`, `tc_migrator`) and `DATA_DIR` persistent volume.
2. Configuring production environment variables & secrets (`DATABASE_URL`, `SESSION_SECRET`, `BACKUP_ENCRYPTION_KEY`, `METRICS_TOKEN`, `ALLOWED_ORIGINS`, `NEXT_PUBLIC_API_BASE_URL`).
3. Confirming Meta WhatsApp, LLM/STT/TTS, and Inventory provider credentials & quotas.
4. Provisioning off-host encrypted backup destination for `app.tools.pg_backup`.
5. Selecting the pilot branch and authorized pilot employees (`5–10` concurrent CRM users) and issuing explicit Phase 13 go-live authorization.
