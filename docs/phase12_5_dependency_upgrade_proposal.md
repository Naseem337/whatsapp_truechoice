# Stage 12.5 — Next.js Major Upgrade Proposal (`RB-01` Remediation)

## 1. Advisory Details (`npm audit --json` in `web/`)
- **Installed:** `next@15.5.29` (`package.json`: `"next": "^15.3.0"`), bundling `postcss <=8.5.22`.
- **Advisories:**
  1. `GHSA-qx2v-qp2m-jg93` — *PostCSS has XSS via Unescaped `</style>` in its CSS Stringify Output* (moderate, `<8.5.10`)
  2. `GHSA-6g55-p6wh-862q` — *PostCSS: Arbitrary file read and information disclosure via attacker-controlled `sourceMappingURL` in CSS comments* (high, `<=8.5.11`)
  3. `GHSA-fxqj-rqcc-2cmp` — *PostCSS: incomplete fix of GHSA-6g55-p6wh-862q* (moderate, `<=8.5.22`)
  4. `GHSA-r28c-9q8g-f849` — *PostCSS: Path Traversal in Previous Source Map Auto-Loading (`sourceMappingURL`)* (high, `<=8.5.17`)
- **Remediation:** `npm audit` reports `fixAvailable: {'name': 'next', 'version': '16.5.1', 'isSemVerMajor': True}`. No Next.js 15.x patch updates the bundled `postcss` past `8.5.22`.

## 2. Upgrade Proposal (`next@15.5.29 -> next@16.5.1`)
- **Exact Target:** `next@16.5.1` (and matching `eslint-config-next@16.5.1`).
- **Scope & Compatibility Checks Required:**
  - Node.js >= 20.9+, React 19 compatibility, TypeScript 5.x, `web/next.config.ts` (`images`/`headers`/rewrites), async dynamic route params in `/lead/[key]` and all 30 routes in `web/src/app/`, `Bearer` + `localStorage` auth flow, SSE `/notifications/stream` proxy/fetch behavior, Tailwind v4 PostCSS integration.
- **Regression Scope:** `npx tsc --noEmit`, `npx next build` (30 routes), all 7 PostgreSQL Playwright E2E suites + all 7 SQLite Playwright E2E suites.
- **Rollback:** Revert `web/package.json` and `web/package-lock.json` to `15.5.29` and re-run `npm ci`.
- **Estimated Effort:** 0.5–1 engineering day (pending owner approval).
