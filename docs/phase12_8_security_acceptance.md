# Stage 12.8 — Security & Dependency Acceptance

## 1. Application Security Controls Verified
- **Authentication:** `scrypt` PIN hashing, per-IP and per-account `LoginThrottle` (proxy-aware via `TRUSTED_PROXY_HOPS`), `Sessions` HMAC signing, `revoked_sessions` table, `auth_version` invalidation on role/PIN/deactivation, and `SESSION_SECRET` rotation on historical restore.
- **Authorization & Isolation:** 4 canonical roles (`admin`, `marketing_manager`, `branch_manager`, `sales_executive`) enforced on backend APIs and legacy Jinja2 routes before pagination/LIMIT; two-tenant overlapping-phone isolation verified.
- **Transport & API Hardening:** `x-hub-signature-256` HMAC webhook verification, `X-Request-ID` regex validation (`^[A-Za-z0-9._-]{1,64}$`), CSV formula-injection escaping (`= + - @`), path-traversal rejection on media/backup paths, `UnsafeTargetError` on restore targets, and `tc_app_runtime`/`tc_backup_role` least-privilege separation.
- **Backup Security:** `cryptography==51.0.1` `AES-256-GCM-CHUNKED-V2` (`TCBG` v2) with `HKDF-SHA256`, per-chunk nonce uniqueness, header/chunk-order/final-chunk AAD, `manifest_hmac`, and explicit rejection of legacy `TCB1`.

## 2. Dependency Security Summary
- **Node (`web/`):** `next@16.5.1`, `npm audit --json` = `0` vulnerabilities (`RB-01` cleared).
- **Python (`.venv`):** `pip check` = `No broken requirements found.`; `cryptography==51.0.1`, `psycopg[binary]==3.3.10`, `psycopg-pool==3.3.4`. *(Note: `pip-audit` was not installed in `.venv`; offline CVE scanning of Python packages remains a P1/ops recommendation.)*
- **PostgreSQL:** Upgraded target from `17.2-alpine` to `postgres:17.12-alpine@sha256:69bacad2d537e24ac7f3e54cf875c3f0c2e8a985a40db3f63d27ab777748cd67` (resolving CVE-2025-1094, CVE-2025-4207, and 17.3–17.12 fixes).

*Scope Limitation: Automated unit, integration, and E2E security regression tests were executed; no formal third-party penetration test was performed.*
