# Stage 12.8 — Production Configuration & Infrastructure Architecture

## 1. Deployment Topology (Single Authoritative Backend)
```mermaid
flowchart LR
  User["Staff Browser (CRM)"] -->|HTTPS| Next["Next.js 16.5.1 Frontend (Vercel / Node)"]
  Next -->|HTTPS + Bearer/Cookie| API["FastAPI Backend (Single Authoritative Instance, Railway/Render)"]
  Meta["Meta WhatsApp Cloud API"] -->|HTTPS Webhook + HMAC| API
  API -->|tc_app_runtime + psycopg_pool| PG["PostgreSQL 17.12 (Managed / Volume)"]
  API -->|Read/Write| Media["Persistent DATA_DIR Volume (/app/data)"]
  Cron["Independent Backup Job (tc_backup_role)"] -->|pg_dump -Fc + TCBG AES-256-GCM| Obj["Off-Host Encrypted Backup Storage"]
```

## 2. Fail-Closed Production Configuration Rules
- `ENV=production` + `DATABASE_BACKEND=postgresql` + `DATABASE_URL` required (no silent SQLite fallback).
- `DATA_DIR` must be explicitly set and writable (`validate_data_dir()`).
- `SESSION_SECRET` and `BACKUP_ENCRYPTION_KEY` must be distinct, high-entropy secrets.
- `METRICS_TOKEN` protects `/health/metrics`; public `/health` and `/health/ready` disclose only `{"status": "ok"}`.
- `tc_app_runtime` has DML only (`SELECT, INSERT, UPDATE, DELETE` on `public` tables, `USAGE, SELECT` on sequences; DDL and `pg_schema_migrations` mutations blocked).
- `tc_backup_role` has `SELECT`-only privileges.
