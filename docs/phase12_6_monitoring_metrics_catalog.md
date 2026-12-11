# Stage 12.6 — Monitoring Metrics Catalog

| Metric / Field | Source | Scope | Missing-Data Representation |
|---|---|---|---|
| `status` | `collect_system_health()` (`repo.ping()`) | Global / Tenant | `"degraded"` on DB failure |
| `backend` / `repository_type` | `PostgresRepository` / `SQLiteRepository` | Global / Tenant | Never exposed on public `/health*` |
| `schema_version` | `repo.schema_version()` | Global / Tenant | `0` if unavailable |
| `pool` (`pool_min`, `pool_max`, `pool_size`, `pool_available`, `requests_waiting`) | `psycopg_pool.get_stats()` | Global (`/health/metrics` only) | `{}` when `include_global=False` |
| `webhook_queue` (`pending`, `processing`, `processed`, `dead_letter`, `oldest_pending_seconds`) | `inbound_webhook_events` | Tenant-scoped on `/admin/system-health`; Global on `/health/metrics` | `0` / `null` if unavailable |
| `backup_status` / `backup_age_hours` / `last_backup` | `DATA_DIR/pg_backups/latest_backup.json` | Global / Tenant | `"unknown"` / `null` (or `"error"` if malformed) |
| `last_backup.restore_verification_status` | Backup manifest | Global / Tenant | `"not_run"` / `"unknown"` |

*Note: Dedicated HTTP request latency histograms, AI provider failure rate counters, and scheduler last-run timestamps are logged/recorded in operational tables and remain candidates for Prometheus/OpenTelemetry export in Stage 12.7.*
