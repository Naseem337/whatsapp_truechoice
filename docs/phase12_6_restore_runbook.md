# Stage 12.6 — Restore Runbook

## 1. Pre-Restore Target Safeguards
`validate_restore_target()` refuses restoration unless:
- `allow_destructive=True` (`--confirm-destructive` on CLI) is explicitly supplied.
- Target database name contains `_test` or `_dev` and does **not** contain `prod`, `production`, or `live`.
- Target host is an allowlisted isolated host (`127.0.0.1`, `localhost`, `::1` by default).
- Target `(host, port, dbname)` is **not** equal to `current_app_dsn`.

## 2. Isolated Restore Procedure
```powershell
.\.venv\Scripts\python.exe -m app.tools.pg_backup verify <archive.dump.enc>
.\.venv\Scripts\python.exe -m app.tools.pg_backup restore <archive.dump.enc> --target-dsn postgresql://<user>:<pw>@127.0.0.1:55432/tc_restore_test --confirm-destructive
```

## 3. Post-Restore Safety Procedures
1. **Authentication Safety:**
   - Pre-restore revoked tokens remain blocked via `revoked_sessions`.
   - For historical point-in-time recovery, rotate `SESSION_SECRET` (or bump `auth_version` per staff user) to invalidate all sessions issued before/after the recovery point.
2. **Webhook Queue Recovery Mode:**
   - Inspect `inbound_webhook_events` statuses (`pending`, `processing`, `processed`, `dead_letter`).
   - Do **not** replay `processed` events. Reclaim expired `processing` leases only after checking external WhatsApp delivery logs to avoid duplicate customer messages (at-least-once delivery semantics; exactly-once external delivery is not claimed).
3. **Media & Config Assets:**
   - Verify persistent `DATA_DIR` media and client `clients/<id>/client.yaml` configs before resuming traffic.
