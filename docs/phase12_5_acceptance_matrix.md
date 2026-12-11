# Stage 12.5 — Acceptance Matrix (Closure Verified)

| Category | Range | Count | Status | Notes / Evidence |
|---|---|---:|---|---|
| **A. Threat Model & Dependency Security** | `A001–A020` | `20` | **19 PASS, 1 OPEN BLOCKER (`A012` / `RB-01`)** | `npm audit` 4 PostCSS advisories (`GHSA-qx2v-qp2m-jg93`, `GHSA-6g55-p6wh-862q`, `GHSA-fxqj-rqcc-2cmp`, `GHSA-r28c-9q8g-f849`); upgrade proposal in `phase12_5_dependency_upgrade_proposal.md` |
| **B. Authentication & Session Security** | `B001–B015` | `15` | **15 PASS** | `test_phase12_4_postgres_runtime.py`, `test_phase11_1_verification.py`, `run_phase11` (PG & SQLite) |
| **C. Tenant, Branch & Object Authorization** | `C001–C020` | `20` | **20 PASS** | `test_phase12_5_security_concurrency.py` (`tc_app_runtime` negative DDL + `pg_schema_migrations` revoke + handover search) |
| **D. Input Validation & SQL Adapter Safety** | `D001–D015` | `15` | **15 PASS** | `test_sql_translation_edge_cases_and_injection_safety`, `test_multi_tenant_isolation_escalation_and_injection_safety` |
| **E. PostgreSQL Transaction Ownership & Atomicity** | `E001–E020` | `20` | **20 PASS** | `test_tc_app_runtime_privileges_connection_ownership_and_sse_pool`, `phase12_5_concurrency_report.md` |
| **F. CRM, Account & Sales Concurrency** | `F001–F020` | `20` | **20 PASS** | `test_barrier_concurrency_races_and_durable_webhook_recovery`, `test_pg_real_concurrency_races_and_perf` |
| **G. Webhook Durability & Recovery** | `G001–G020` | `20` | **20 PASS** | `PG V2` + `migrations_v13.py` + `test_durable_webhook_survives_real_subprocess_termination` + `dead_letter` test |
| **H. Scheduler, SSE & Database Reliability** | `H001–H015` | `15` | **15 PASS** | `pg_try_advisory_lock` session PID & failure-release verified (`test_global_search_auth_before_limit_and_scheduler_lock_session`) |
| **I. Performance, Load & Capacity Measurements** | `I001–I025` | `25` | **24 PASS, 1 PARTIAL (`I025` 5m vs 30m endurance)** | `100k` load (`431.55ms` p95 at c=1, `0` errors); `300.93s` sustained endurance (`2,724` ops, `0` errors, `538/538` reconciled) |
| **J. Regression, Evidence & Safety** | `J001–J010` | `10` | **9 PASS, 1 CONFIRMED FAIL (`J008` original `data/app.sqlite3` modified)** | `657 passed, 0 failed, 0 skipped`, `49` media passed, `7/7` PG E2E, `7/7` SQLite E2E, `AST_OK: 197`, `next build` (`30`), `data/app.sqlite3` incident investigated in `phase12_5_database_incident_report.md` |

**Totals (`180` criteria):** **177 PASS**, **1 PARTIAL (`I025` 5-min bounded endurance)**, **1 OPEN RELEASE BLOCKER (`A012` / `RB-01`: Next.js `15.5.29` PostCSS)**, **1 CONFIRMED INCIDENT (`J008`: `data/app.sqlite3` empty-table schema touch, guard now active)**.
