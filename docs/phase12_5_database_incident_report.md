# Stage 12.5 — Original Database Incident Investigation Report (Read-Only)

## 1. Incident Summary
- **File:** `data/app.sqlite3`
- **Previous Expected SHA-256:** `C444FD8AB04FC716B308EEE5A012D3B202BE053721C8E3ABA996C73F04698F51`
- **Current SHA-256:** `F6F55B4EE1FBAB9525C974FC16088463B381D54C91D93BFF90D9560FB63716EB`
- **Current Size & Timestamps:** `282,624` bytes (`app.sqlite3` mtime `11-12-2026 08:38:26`), `app.sqlite3-wal` (`0` bytes, `11-12-2026 11:49:24`), `app.sqlite3-shm` (`32,768` bytes, `11-12-2026 11:58:11`).

## 2. Read-Only Forensic Findings (`file:data/app.sqlite3?mode=ro`)
- **`PRAGMA integrity_check`:** `ok`
- **Table Count:** `20` tables (`alerts`, `cached_media`, `client_settings`, `counters`, `customers`, `enquiries`, `export_audit_logs`, `inbound_webhook_events`, `lead_activity`, `leads`, `login_attempts`, `messages`, `pending_actions`, `processed_events`, `ratings`, `requirements`, `seen_cars`, `sold_registrations`, `staff_users`, `yard_cars`).
- **Index Count:** `44` indexes.
- **Row Counts:** Only `client_settings` has rows (`2` rows: `('truechoice', 'lead_key_sig')` and `('truechoice', 'role_cleanup_v1')`, SHA-256 fingerprint `cd1ee8f8ef3b8bde`). All `19` other tables including all customer, lead, message, staff, and vehicle tables have **`0` rows**.
- **Exact Schema Difference:** Only the empty `inbound_webhook_events` table (+ `inbound_webhook_events_poll_idx`) was added when `SQLiteRepository.__init__` executed `_SCHEMA` at `08:38:26`.

## 3. Root Cause & Prevention Controls Implemented
- **Root Cause:** Module-level `app = create_app()` in `app/main.py` executed during `pytest` collection / script import before `DATA_DIR` or `DATABASE_BACKEND` was configured, causing `Runtime.from_settings()` -> `build_repository()` -> `SQLiteRepository("data/app.sqlite3")` to open the default file. Additionally, `app/scheduler.py` triggered `run_daily_backup()` against `data/app.sqlite3` (`data/backups/app-2026-12-11.sqlite3` created at `11:45:36`).
- **Safeguards Added:**
  1. `SQLiteRepository.__init__` (`app/storage/sqlite_repo.py`) now raises `RuntimeError` if `PYTEST_CURRENT_TEST` is set and the path resolves to default `data/app.sqlite3`.
  2. `app/main.py` guards module-level `app = create_app()` with `if "pytest" not in sys.modules:`.
  3. `app/scheduler.py` skips `run_daily_backup()` when `PYTEST_CURRENT_TEST` is set or `database_backend != "sqlite"`.
  4. `inbound_webhook_events` was moved out of `SQLiteRepository._SCHEMA` into explicit `app/storage/migrations_v13.py`, with `app/whatsapp/webhook.py` checking `has_durable_webhook_table()` instead of creating tables during requests.
  5. Isolated `tests/unit/test_app_health.py` and `tests/unit/test_storage_hardening.py` onto `tmp_path` (`657 passed, 0 failed, 0 skipped`).

## 4. Pre-Change Backups Comparison
| File | Size | Timestamp | SHA-256 | Logical Contents |
|---|---:|---|---|---|
| `data/backups/app-2026-12-10.sqlite3` | `266,240` | `12/10/2026 10:32:11` | `0E44167651F34F27BDA3C43C0E6470061544FDE641B63F375F8AD87DD8A097C2` | `19` tables, `client_settings: 2` (`cd1ee8f8ef3b8bde`), `0` business rows |
| `data/backups/app-2026-12-11.sqlite3` | `282,624` | `12/11/2026 11:45:36` | `3C558B943ACB118B664FD02DF614A0F7E3E339BA8E26705F722C02C24352D793` | `20` tables, `client_settings: 2` (`cd1ee8f8ef3b8bde`), `0` business rows |

- **No byte-identical pre-change file matching `C444FD8A...` exists** (because `sqlite3.Connection.backup()` produces a compacted non-WAL copy), **but `data/backups/app-2026-12-10.sqlite3` is a verified 100% logically identical pre-change backup** (`19` tables, identical `client_settings` SHA `cd1ee8f8ef3b8bde`, `0` business rows).
