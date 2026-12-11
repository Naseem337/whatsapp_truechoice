# Stage 12.5 — Original Database Preservation & Restoration Options

| Option | Action | Pros | Cons / Risks | Recommendation |
|---|---|---|---|---|
| **Option 1: Retain current `data/app.sqlite3` as-is** | Keep `20`-table file (`F6F55B...`) untouched | Zero data loss (`0` business rows existed; `client_settings` `cd1ee8f8ef3b8bde` intact); `inbound_webhook_events` is empty | Differs from V1 `19`-table baseline (`C444FD...`) | Acceptable if owner prefers no file replacement |
| **Option 2: Restore from `data/backups/app-2026-12-10.sqlite3`** | Replace `data/app.sqlite3` from `2026-12-10` backup (with owner approval) | Restores exact `19`-table V1 logical schema (`cd1ee8f8ef3b8bde`) | Byte-level SHA-256 will be `0E441676...` (not `C444FD8A...`) because `sqlite3.backup()` compacts pages | **Recommended** if strict `19`-table V1 baseline is desired before Stage 12.6/12.7 |
| **Option 3: Rebuild V1 cleanly from scratch** | Re-initialize fresh V1 DB | Clean baseline | Loses `client_settings` (`lead_key_sig`, `role_cleanup_v1`) | Not recommended over Option 2 |
