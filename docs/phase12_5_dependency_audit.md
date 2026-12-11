# Stage 12.5 — Dependency & Image Vulnerability Audit

## 1. Installed Core Runtime Versions
- **Python:** `3.14.6` (`fastapi==0.165.0`, `starlette==1.10.0`, `uvicorn==0.55.0`, `psycopg==3.3.10`, `psycopg-pool==3.3.4`, `pydantic==2.14.4`, `pydantic-settings==2.16.3`, `jinja2==3.1.6`, `httpx==0.29.0`, `openpyxl==3.1.5`, `python-multipart==0.0.34`).
- **PostgreSQL Container Image:** `postgres:17.2-alpine` (`compose.postgres.dev.yml`).
- **Base App Image (`Dockerfile`):** `python:3.12-slim` + system `ffmpeg`.
- **Isolated Test FFmpeg:** `ffmpeg 9.1-essentials_build` (process-local PATH only).
- **Node.js / Frontend (`web/package.json`):** `next: ^15.3.0` (resolved `15.5.29`), `tailwindcss: ^4.1.0`.

## 2. `npm audit --json` Findings (`web/`)
Ran `npm.cmd audit --json` in `web/`: **2 vulnerabilities (`1 moderate`, `1 high`, `0 critical`)**:
| Package | Severity | Affected Range | Installed | Fix Available | Advisories |
|---|---|---|---|---|---|
| `postcss` | **high** | `<=8.5.22` | Bundled via `next@15.5.29` | `next@16.5.1` (`isSemVerMajor: True`) | `GHSA-qx2v-qp2m-jg93`, `GHSA-6g55-p6wh-862q`, `GHSA-fxqj-rqcc-2cmp`, `GHSA-r28c-9q8g-f849` |
| `next` | **moderate** | `9.3.4-canary.0 - 16.3.0-preview.10` | `15.5.29` | `next@16.5.1` (`isSemVerMajor: True`) | `via: ['postcss']` |

### Next.js / PostCSS Blocker Assessment & Upgrade Proposal
- **Exposure:** `postcss` is invoked during Next.js CSS compilation/build (`next build`), not on untrusted user input at runtime, though build-time exposure is **not** treated as automatic risk acceptance.
- **Why not patched automatically:** Upgrading to `next@16.5.1` is a **major version upgrade** (`isSemVerMajor: True`) and requires owner approval. No `npm audit fix --force` or unsupported override was performed.
- **Upgrade Proposal (for Owner Approval):**
  - Target: `next@16.5.1` + compatible `eslint-config-next` / `react` peer alignment.
  - Regression scope: full `tsc --noEmit`, `next build` across all 30 routes, and all 7 Playwright E2E suites.
  - Status: **Retained as Release Blocker `RB-01`** until owner approves major Next.js upgrade.

## 3. PostgreSQL `17.2-alpine` Patch Assessment
- **Current Pinned Image:** `postgres:17.2-alpine` in `compose.postgres.dev.yml`.
- **Assessment:** Schema (`PG V1` + `PG V2`), `psycopg 3.3.10`, `psycopg_pool 3.3.4`, and `pg_dump`/migration utilities are standard PostgreSQL 17 SQL without extensions requiring 17.2-specific behavior. Newer PostgreSQL 17.x minor releases (e.g., `17.4-alpine` / latest 17.x) contain upstream security and stability fixes; any image bump should be tested in isolated rehearsal before cutover rather than silently changing the pinned tag.
