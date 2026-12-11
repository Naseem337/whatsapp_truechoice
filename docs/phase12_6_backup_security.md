# Stage 12.6 — Backup Security Design

## 1. Encryption Standard & Dependency
- **Cipher:** `AES-256-GCM` (`cryptography.hazmat.primitives.ciphers.aead.AESGCM`) via `cryptography==51.0.1` (pinned in `requirements.txt` and `pyproject.toml`).
- **Key Derivation:** `HKDF-SHA256` (`cryptography.hazmat.primitives.kdf.hkdf.HKDF`) with a per-archive 16-byte random salt (`secrets.token_bytes(16)`) and domain separation info `b"truechoice-pg-backup-aes256gcm-v2"`.
- **Archive Format (`TCBG` v2 — `AES-256-GCM-CHUNKED-V2`):**
  - Header (`TCBG` magic + version `2` + `uint32` chunk size [default 1 MiB] + 16-byte salt + 12-byte base nonce + `key_id` + canonical AAD metadata JSON).
  - Each chunk `i` uses a unique 96-bit nonce `base_nonce XOR big_endian(i)` and authenticates `header_bytes || uint32(i) || is_final_flag` as AEAD Additional Authenticated Data (AAD), preventing chunk reordering, truncation, or trailing-byte injection.
- **Legacy `TCB1` Rejection:** Archives starting with `TCB1` raise `UnsupportedBackupFormatError` and are never silently reinterpreted or deleted.

## 2. Key Management & Separation
- Encryption keys (`BACKUP_ENCRYPTION_KEY`) are supplied via environment/secret manager, never stored inside `.dump.enc`, `.meta.json`, `latest_backup.json`, or logs.
- Manifests record only a non-secret 12-char `key_id` (`SHA-256("tcbg-key-id|" + secret)[:12]`) and an HMAC-SHA256 `manifest_hmac` protecting against manifest tampering or archive substitution.
- Production CLI execution (`ENV=production`) refuses to fall back to `SESSION_SECRET` and requires `BACKUP_ENCRYPTION_KEY` explicitly.

## 3. Least-Privilege Database Role (`tc_backup_role`)
- Provisioned by `ensure_backup_role()` in `app/storage/pg_backup.py`:
  - `LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT`
  - `GRANT USAGE ON SCHEMA public`
  - `GRANT SELECT ON ALL TABLES IN SCHEMA public` and `SEQUENCES`
  - `ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES / SEQUENCES`
- Verified in `tests/unit/test_phase12_6_closure.py` to permit `pg_dump` while rejecting `DELETE`, `INSERT` into `pg_schema_migrations`, and `CREATE TABLE` with `InsufficientPrivilege`.

## 4. Temporary File & Memory Controls
- `create_encrypted_pg_backup()` and `restore_encrypted_pg_backup()` stream in 1 MiB chunks, use `tempfile.mkstemp` with `chmod 0o600` (`_restrict_file_permissions`), and unlink temporary files in `finally` blocks on failure or completion.
