# Stage 12.6 — Observability Architecture

## 1. Request Correlation & Security Headers
- `_security_headers_middleware` in `app/main.py` validates incoming `X-Request-ID` against `^[A-Za-z0-9._-]{1,64}$`. Invalid or log-injection inputs (e.g., `\r\n`) are discarded and replaced with a 16-char UUID4 hex token.
- Security headers enforced on responses: `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, and `Cache-Control: no-store` on `/api/`.

## 2. Endpoint Access Control
| Endpoint | Auth Requirement | Information Disclosed |
|---|---|---|
| `GET /health` | Public liveness | Minimal `{"status": "ok"}` |
| `GET /health/ready` | Public readiness | Minimal `{"status": "ok"}` or `503 {"status": "unavailable"}` |
| `GET /health/metrics` | `X-Metrics-Token` or Admin session (`401`/`403` otherwise) | Global pool, schema version, webhook queue, backup status (`include_global=True`) |
| `GET /api/v1/{client_id}/admin/system-health` | Admin role only (`403` for MM/BM/Exec) | Tenant-scoped webhook queue + backup status (`include_global=False`, `pool: {}`) |

## 3. Admin Command Center UI
- `web/src/app/alerts/page.tsx` fetches `/api/v1/{client_id}/admin/system-health` for Admin users only, displaying DB status, schema version, webhook queue (`pending`, `processing`, `dead_letter`), and latest backup status (`unknown` when manifest missing).
