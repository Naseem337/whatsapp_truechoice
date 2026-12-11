# Stage 12.8 — Production Environment Variable Inventory

| Variable | Component | Required | Purpose | Secret | Startup Behavior / Notes |
|---|---|---|---|---|---|
| `ENV` | Settings / App | Yes (`production`) | Enables production security & data-dir checks | No | Defaults to `development` |
| `DATABASE_BACKEND` | Storage Factory | Yes (`postgresql`) | Selects `PostgresRepository` | No | No silent SQLite fallback when set to `postgresql` |
| `DATABASE_URL` | `PostgresRepository` | Yes | PostgreSQL connection URI (`tc_app_runtime`) | Yes | Fail closed if missing when `DATABASE_BACKEND=postgresql` |
| `SESSION_SECRET` | `Sessions` / Lead Keys | Yes | Signs session cookies & HMAC lead keys | Yes | Must be high-entropy random secret |
| `DATA_DIR` | Storage / Media / Backups | Yes (`/app/data`) | Persistent media & backup metadata root | No | Must be explicit & writable in production |
| `BACKUP_ENCRYPTION_KEY` | `pg_backup` / CLI | Yes | Encrypts/authenticates `TCBG` v2 backups | Yes | CLI refuses `SESSION_SECRET` fallback in `ENV=production` |
| `METRICS_TOKEN` | `/health/metrics` | Recommended | Protects global `/health/metrics` endpoint | Yes | Returns `401` without token or Admin session |
| `TRUSTED_PROXY_HOPS` | Auth `_client_ip` | Recommended (`1`) | Extracts real client IP from `X-Forwarded-For` | No | Prevents IP lockout spoofing |
| `ALLOWED_ORIGINS` | FastAPI CORS | Yes | Restricts browser CORS origins to Next.js URL | No | Comma-separated origins |
| `NEXT_PUBLIC_API_BASE_URL` | Next.js `web/` | Yes | Backend API URL for browser client | No | Configured on Vercel / frontend host |
| `TRUECHOICE_DASHBOARD_PASSWORD` | Auth | Yes | Admin bootstrap password | Yes | Stored in secrets manager |
| `TRUECHOICE_WHATSAPP_TOKEN` | Meta WA Client | Yes | WhatsApp Cloud API bearer token | Yes | Owner-provisioned |
| `TRUECHOICE_WHATSAPP_APP_SECRET` | Webhook HMAC | Yes | Verifies `x-hub-signature-256` | Yes | Rejects invalid signatures (`403`) |
| `TRUECHOICE_WHATSAPP_VERIFY_TOKEN` | Webhook GET | Yes | Meta webhook verification challenge | Yes | Owner-provisioned |
| `DEEPSEEK_API_KEY` / `ANTHROPIC_API_KEY` | LLM Providers | Yes (at least 1) | AI qualification & chat | Yes | Owner-provisioned |
| `SARVAM_API_KEY` / `GEMINI_API_KEY` | STT / TTS | Optional | Voice note transcription & TTS | Yes | Graceful text fallback if disabled |
