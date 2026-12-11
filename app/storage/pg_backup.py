"""Independent encrypted PostgreSQL backup, verification, retention, and isolated restore (Stage 12.6)."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import shutil
import stat
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import psycopg
from psycopg import sql
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.storage.pg_pool import UnsafeTargetError, assert_safe_test_target

_MAGIC_V2 = b"TCBG"
_LEGACY_TCB1 = b"TCB1"
_FORMAT_VERSION = 2
_DEFAULT_CHUNK_SIZE = 1024 * 1024  # 1 MiB bounded streaming chunks
_SALT_LEN = 16
_NONCE_LEN = 12
BACKUP_TOOL_VERSION = "12.6.2"
BACKUP_ENCRYPTION_FORMAT = "AES-256-GCM-CHUNKED-V2"
BACKUP_ADVISORY_LOCK_ID = 7264201


class UnsupportedBackupFormatError(ValueError):
    """Raised when an archive uses legacy TCB1 custom encryption or an unknown format."""


class DuplicateBackupError(RuntimeError):
    """Raised when another backup process already holds the backup advisory lock."""


def compute_key_id(secret: str) -> str:
    """Return a non-secret 12-char key identifier derived from the encryption secret."""
    if not (secret or "").strip():
        raise ValueError("encryption_key is required.")
    return hashlib.sha256(b"tcbg-key-id|" + secret.encode("utf-8")).hexdigest()[:12]


def generate_backup_key() -> str:
    """Generate a high-entropy 256-bit (32-byte) URL-safe random backup key."""
    return secrets.token_urlsafe(32)


def _derive_aes256_key(secret: str, salt: bytes) -> bytes:
    if not (secret or "").strip():
        raise ValueError("Encryption key is required for PostgreSQL backups.")
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        info=b"truechoice-pg-backup-aes256gcm-v2",
    )
    return hkdf.derive(secret.encode("utf-8"))


def _chunk_nonce(base_nonce: bytes, chunk_index: int) -> bytes:
    idx_bytes = chunk_index.to_bytes(_NONCE_LEN, "big")
    return bytes(a ^ b for a, b in zip(base_nonce, idx_bytes))


def _encode_header(
    *,
    salt: bytes,
    base_nonce: bytes,
    chunk_size: int,
    key_id: str,
    aad_metadata: dict[str, Any] | None = None,
) -> bytes:
    key_id_bytes = key_id.encode("utf-8")
    if len(key_id_bytes) > 255:
        raise ValueError("key_id too long.")
    meta_bytes = json.dumps(aad_metadata or {}, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return (
        _MAGIC_V2
        + bytes([_FORMAT_VERSION])
        + chunk_size.to_bytes(4, "big")
        + salt
        + base_nonce
        + bytes([len(key_id_bytes)])
        + key_id_bytes
        + len(meta_bytes).to_bytes(4, "big")
        + meta_bytes
    )


def _decode_header(stream: Any) -> tuple[bytes, int, bytes, bytes, str, dict[str, Any]]:
    prefix = stream.read(4 + 1 + 4 + _SALT_LEN + _NONCE_LEN + 1)
    if len(prefix) < 4:
        raise ValueError("Truncated or empty backup archive.")
    if prefix[:4] == _LEGACY_TCB1:
        raise UnsupportedBackupFormatError(
            "Legacy TCB1 custom encryption is unsupported for production recovery; "
            "do not silently reinterpret it. Create a new AES-256-GCM backup."
        )
    if prefix[:4] != _MAGIC_V2:
        raise UnsupportedBackupFormatError("Unsupported backup archive format (missing TCBG header).")
    min_prefix = 4 + 1 + 4 + _SALT_LEN + _NONCE_LEN + 1
    if len(prefix) < min_prefix:
        raise ValueError("Truncated TCBG backup header.")
    ver = prefix[4]
    if ver != _FORMAT_VERSION:
        raise UnsupportedBackupFormatError(f"Unsupported TCBG format version: {ver}")
    chunk_size = int.from_bytes(prefix[5:9], "big")
    if chunk_size <= 0 or chunk_size > 64 * 1024 * 1024:
        raise ValueError("Invalid chunk size in backup header.")
    salt = prefix[9 : 9 + _SALT_LEN]
    base_nonce = prefix[9 + _SALT_LEN : 9 + _SALT_LEN + _NONCE_LEN]
    key_id_len = prefix[9 + _SALT_LEN + _NONCE_LEN]
    key_id_bytes = stream.read(key_id_len)
    meta_len_bytes = stream.read(4)
    if len(key_id_bytes) < key_id_len or len(meta_len_bytes) < 4:
        raise ValueError("Truncated TCBG key_id or metadata length.")
    meta_len = int.from_bytes(meta_len_bytes, "big")
    if meta_len > 1024 * 1024:
        raise ValueError("Metadata header exceeds maximum allowed size.")
    meta_bytes = stream.read(meta_len)
    if len(meta_bytes) < meta_len:
        raise ValueError("Truncated TCBG metadata header.")
    header_bytes = prefix + key_id_bytes + meta_len_bytes + meta_bytes
    meta = json.loads(meta_bytes.decode("utf-8"))
    return header_bytes, chunk_size, salt, base_nonce, key_id_bytes.decode("utf-8"), meta


def encrypt_stream(
    src_stream: Any,
    dst_stream: Any,
    secret: str,
    *,
    aad_metadata: dict[str, Any] | None = None,
    chunk_size: int = _DEFAULT_CHUNK_SIZE,
) -> dict[str, Any]:
    """Stream-encrypt plaintext into AES-256-GCM chunked TCBG format with bounded memory."""
    salt = secrets.token_bytes(_SALT_LEN)
    base_nonce = secrets.token_bytes(_NONCE_LEN)
    key_id = compute_key_id(secret)
    aes_key = _derive_aes256_key(secret, salt)
    aesgcm = AESGCM(aes_key)
    header_bytes = _encode_header(
        salt=salt,
        base_nonce=base_nonce,
        chunk_size=chunk_size,
        key_id=key_id,
        aad_metadata=aad_metadata,
    )
    dst_stream.write(header_bytes)
    total_plain = 0
    total_cipher = len(header_bytes)
    idx = 0
    current = src_stream.read(chunk_size)
    while True:
        nxt = src_stream.read(chunk_size)
        is_final = len(nxt) == 0
        total_plain += len(current)
        aad = header_bytes + idx.to_bytes(4, "big") + (b"\x01" if is_final else b"\x00")
        ct = aesgcm.encrypt(_chunk_nonce(base_nonce, idx), current, aad)
        frame = len(ct).to_bytes(4, "big") + ct
        dst_stream.write(frame)
        total_cipher += len(frame)
        if is_final:
            break
        current = nxt
        idx += 1
    return {
        "key_id": key_id,
        "cipher": BACKUP_ENCRYPTION_FORMAT,
        "raw_bytes": total_plain,
        "encrypted_bytes": total_cipher,
        "chunks": idx + 1,
    }


def decrypt_stream(
    src_stream: Any,
    dst_stream: Any | None,
    secret: str,
) -> dict[str, Any]:
    """Authenticate and stream-decrypt a TCBG archive; rejects wrong key, tamper, or truncation."""
    if not (secret or "").strip():
        raise ValueError("Encryption key is required to decrypt PostgreSQL backups.")
    header_bytes, _chunk_size, salt, base_nonce, key_id, meta = _decode_header(src_stream)
    aes_key = _derive_aes256_key(secret, salt)
    aesgcm = AESGCM(aes_key)
    idx = 0
    saw_final = False
    total_plain = 0
    first_bytes = b""

    while True:
        len_bytes = src_stream.read(4)
        if not len_bytes:
            break
        if len(len_bytes) < 4:
            raise ValueError("Truncated chunk length in encrypted backup.")
        ct_len = int.from_bytes(len_bytes, "big")
        if ct_len < 16 or ct_len > 128 * 1024 * 1024:
            raise ValueError("Invalid encrypted chunk size.")
        ct = src_stream.read(ct_len)
        if len(ct) < ct_len:
            raise ValueError("Truncated ciphertext chunk in encrypted backup.")

        # Try non-final first unless EOF follows; authenticate exact final flag
        aad_nonfinal = header_bytes + idx.to_bytes(4, "big") + b"\x00"
        aad_final = header_bytes + idx.to_bytes(4, "big") + b"\x01"
        plaintext: bytes | None = None
        is_final = False
        try:
            plaintext = aesgcm.decrypt(_chunk_nonce(base_nonce, idx), ct, aad_nonfinal)
        except InvalidTag:
            try:
                plaintext = aesgcm.decrypt(_chunk_nonce(base_nonce, idx), ct, aad_final)
                is_final = True
            except InvalidTag as exc:
                raise ValueError("Backup authentication failed (tampered artifact or wrong key).") from exc

        if not first_bytes and plaintext:
            first_bytes = plaintext[:16]
        total_plain += len(plaintext)
        if dst_stream is not None:
            dst_stream.write(plaintext)
        idx += 1
        if is_final:
            trailing = src_stream.read(1)
            if trailing:
                raise ValueError("Trailing unauthenticated data after final backup chunk.")
            saw_final = True
            break

    if not saw_final:
        raise ValueError("Truncated encrypted backup (missing authenticated final chunk).")
    return {
        "key_id": key_id,
        "metadata": meta,
        "raw_bytes": total_plain,
        "chunks": idx,
        "header_magic": first_bytes[:5],
    }


def encrypt_bytes(plaintext: bytes, secret: str, *, aad_metadata: dict[str, Any] | None = None) -> bytes:
    """In-memory helper over encrypt_stream for small payloads/tests."""
    import io

    src = io.BytesIO(plaintext)
    dst = io.BytesIO()
    encrypt_stream(src, dst, secret, aad_metadata=aad_metadata)
    return dst.getvalue()


def decrypt_bytes(blob: bytes, secret: str) -> bytes:
    """In-memory helper over decrypt_stream for small payloads/tests."""
    import io

    src = io.BytesIO(blob)
    dst = io.BytesIO()
    decrypt_stream(src, dst, secret)
    return dst.getvalue()


def _restrict_file_permissions(path: Path) -> None:
    """Restrict file access to owner read/write where supported."""
    try:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    except Exception:
        pass


def _parsed_dsn(dsn: str) -> tuple[str, int, str, str, str]:
    p = urlparse(dsn)
    return (
        p.hostname or "127.0.0.1",
        int(p.port or 5432),
        (p.path or "").lstrip("/"),
        p.username or "postgres",
        p.password or "",
    )


def ensure_backup_role(
    admin_dsn: str,
    *,
    role_name: str = "tc_backup_role",
    password: str = "tc_backup_dev_pw",
) -> dict[str, Any]:
    """Create or update a least-privilege read-only backup role in isolated PostgreSQL."""
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role_name,)).fetchone()
        if not exists:
            conn.execute(
                sql.SQL("CREATE ROLE {} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT PASSWORD {}").format(
                    sql.Identifier(role_name),
                    sql.Literal(password),
                )
            )
        else:
            conn.execute(
                sql.SQL("ALTER ROLE {} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT PASSWORD {}").format(
                    sql.Identifier(role_name),
                    sql.Literal(password),
                )
            )
        conn.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(sql.Identifier(role_name)))
        conn.execute(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA public TO {}").format(sql.Identifier(role_name)))
        conn.execute(sql.SQL("GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO {}").format(sql.Identifier(role_name)))
        conn.execute(
            sql.SQL("ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO {}").format(
                sql.Identifier(role_name)
            )
        )
        conn.execute(
            sql.SQL("ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON SEQUENCES TO {}").format(
                sql.Identifier(role_name)
            )
        )
    return {"role": role_name, "privileges": "SELECT_ONLY_ON_PUBLIC_TABLES_AND_SEQUENCES"}


def _run_pg_dump_to_file(
    dsn: str,
    dump_path: Path,
    *,
    container_name: str = "truechoice-postgres-dev",
    timeout_seconds: int = 300,
) -> None:
    pg_dump_bin = shutil.which("pg_dump")
    host, port, dbname, user, password = _parsed_dsn(dsn)
    if pg_dump_bin:
        env = dict(os.environ)
        if password:
            env["PGPASSWORD"] = password
        with open(dump_path, "wb") as out_f:
            proc = subprocess.run(
                [pg_dump_bin, "-h", host, "-p", str(port), "-U", user, "-d", dbname, "-Fc", "--no-owner", "--no-privileges"],
                env=env,
                stdout=out_f,
                stderr=subprocess.PIPE,
                timeout=timeout_seconds,
                check=False,
            )
        if proc.returncode != 0:
            raise RuntimeError(f"pg_dump failed: {proc.stderr.decode(errors='replace')[:300]}")
        return

    if host not in ("127.0.0.1", "localhost", "::1"):
        raise RuntimeError("pg_dump binary not found on PATH for remote PostgreSQL host.")
    cmd = [
        "docker", "exec", "-e", f"PGPASSWORD={password}", container_name,
        "pg_dump", "-h", "127.0.0.1", "-p", "5432", "-U", user, "-d", dbname,
        "-Fc", "--no-owner", "--no-privileges",
    ]
    with open(dump_path, "wb") as out_f:
        proc = subprocess.run(cmd, stdout=out_f, stderr=subprocess.PIPE, timeout=timeout_seconds, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"docker pg_dump failed: {proc.stderr.decode(errors='replace')[:300]}")


def _run_pg_restore_from_file(
    dsn: str,
    dump_path: Path,
    *,
    container_name: str = "truechoice-postgres-dev",
    timeout_seconds: int = 300,
) -> None:
    pg_restore_bin = shutil.which("pg_restore")
    host, port, dbname, user, password = _parsed_dsn(dsn)
    if pg_restore_bin:
        env = dict(os.environ)
        if password:
            env["PGPASSWORD"] = password
        with open(dump_path, "rb") as in_f:
            proc = subprocess.run(
                [pg_restore_bin, "-h", host, "-p", str(port), "-U", user, "-d", dbname, "--clean", "--if-exists", "--no-owner", "--no-privileges"],
                stdin=in_f,
                env=env,
                capture_output=True,
                timeout=timeout_seconds,
                check=False,
            )
        if proc.returncode not in (0, 1):
            raise RuntimeError(f"pg_restore failed: {proc.stderr.decode(errors='replace')[:300]}")
        return

    if host not in ("127.0.0.1", "localhost", "::1"):
        raise RuntimeError("pg_restore binary not found on PATH for remote PostgreSQL host.")
    cmd = [
        "docker", "exec", "-i", "-e", f"PGPASSWORD={password}", container_name,
        "pg_restore", "-h", "127.0.0.1", "-p", "5432", "-U", user, "-d", dbname,
        "--clean", "--if-exists", "--no-owner", "--no-privileges",
    ]
    with open(dump_path, "rb") as in_f:
        proc = subprocess.run(cmd, stdin=in_f, capture_output=True, timeout=timeout_seconds, check=False)
    if proc.returncode not in (0, 1):
        raise RuntimeError(f"docker pg_restore failed: {proc.stderr.decode(errors='replace')[:300]}")


def _manifest_hmac(manifest: dict[str, Any], secret: str) -> str:
    payload = json.dumps(
        {k: v for k, v in manifest.items() if k != "manifest_hmac"},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hmac.new(secret.encode("utf-8"), b"tcbg-manifest|" + payload, hashlib.sha256).hexdigest()


def prune_pg_backups(
    backup_dir: str | Path,
    *,
    keep_days: int = 14,
    now: datetime | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Safely prune expired pg-backup-* artifacts within backup_dir while protecting latest_backup.json."""
    root = Path(backup_dir).resolve()
    if not root.exists():
        return {"pruned": 0, "candidates": [], "dry_run": dry_run}
    ts_dt = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    cutoff = ts_dt - timedelta(days=max(1, int(keep_days)))

    protected_file: str | None = None
    latest_ptr = root / "latest_backup.json"
    if latest_ptr.exists() and not latest_ptr.is_symlink():
        try:
            protected_file = json.loads(latest_ptr.read_text(encoding="utf-8")).get("backup_file")
        except Exception:
            protected_file = None

    candidates: list[str] = []
    pruned = 0
    for item in sorted(root.glob("pg-backup-*.meta.json")):
        if item.is_symlink():
            continue
        try:
            resolved_item = item.resolve()
            resolved_item.relative_to(root)
            meta = json.loads(item.read_text(encoding="utf-8"))
            if protected_file and meta.get("backup_file") == protected_file:
                continue
            c_at = datetime.fromisoformat(meta.get("completed_at") or meta["created_at"])
            if c_at < cutoff:
                prefix = item.name[: -len(".meta.json")]
                candidates.append(prefix)
                if not dry_run:
                    for ext in (".meta.json", ".sha256", ".dump.enc"):
                        target = (root / f"{prefix}{ext}")
                        if target.is_symlink():
                            continue
                        if target.exists():
                            target.resolve().relative_to(root)
                            target.unlink()
                    pruned += 1
        except Exception:
            continue
    return {"pruned": pruned, "candidates": candidates, "dry_run": dry_run, "protected": protected_file}


def create_encrypted_pg_backup(
    dsn: str,
    backup_dir: str | Path,
    *,
    encryption_key: str,
    keep_days: int = 14,
    now: datetime | None = None,
    container_name: str = "truechoice-postgres-dev",
    environment: str = "development",
    timeout_seconds: int = 300,
    dry_run_prune: bool = False,
) -> dict[str, Any]:
    """Create a standard AES-256-GCM encrypted, verified PostgreSQL backup."""
    if not (encryption_key or "").strip():
        raise ValueError("encryption_key is required.")
    started_dt = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    out_dir = Path(backup_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    backup_id = f"pgbak-{started_dt.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"
    host, port, dbname, _user, _pw = _parsed_dsn(dsn)

    with psycopg.connect(dsn) as lock_conn:
        got_lock = bool(lock_conn.execute("SELECT pg_try_advisory_lock(%s)", (BACKUP_ADVISORY_LOCK_ID,)).fetchone()[0])
        if not got_lock:
            raise DuplicateBackupError("Another PostgreSQL backup already holds the advisory lock.")
        try:
            ver_row = lock_conn.execute("SELECT COALESCE(MAX(version), 0) FROM pg_schema_migrations").fetchone()
            schema_ver = int(ver_row[0] or 0) if ver_row else 0
            pg_ver = str(lock_conn.execute("SHOW server_version").fetchone()[0])
            mig_rows = lock_conn.execute(
                "SELECT version, name, checksum FROM pg_schema_migrations ORDER BY version ASC"
            ).fetchall()
            migration_checksums = [{"version": int(r[0]), "name": r[1], "checksum": r[2]} for r in mig_rows]
            tbl_cnt = int(
                lock_conn.execute("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='public'").fetchone()[0]
            )
            source_fp = hashlib.sha256(
                f"{host}:{port}/{dbname}|v{schema_ver}|{json.dumps(migration_checksums, sort_keys=True)}".encode("utf-8")
            ).hexdigest()[:16]

            stem = f"pg-backup-{started_dt.strftime('%Y%m%d-%H%M%S')}"
            enc_path = out_dir / f"{stem}.dump.enc"
            tmp_enc = out_dir / f"{stem}.dump.enc.tmp"

            fd, raw_tmp_str = tempfile.mkstemp(prefix="tc_pgdump_", suffix=".dump", dir=str(out_dir))
            os.close(fd)
            raw_tmp = Path(raw_tmp_str)
            _restrict_file_permissions(raw_tmp)
            try:
                _run_pg_dump_to_file(
                    dsn,
                    raw_tmp,
                    container_name=container_name,
                    timeout_seconds=timeout_seconds,
                )
                raw_dump_bytes = raw_tmp.stat().st_size
                aad_meta = {
                    "backup_id": backup_id,
                    "database": dbname,
                    "schema_version": schema_ver,
                    "started_at": started_dt.isoformat(),
                }
                with open(raw_tmp, "rb") as src_f, open(tmp_enc, "wb") as dst_f:
                    _restrict_file_permissions(tmp_enc)
                    enc_stats = encrypt_stream(src_f, dst_f, encryption_key, aad_metadata=aad_meta)
            except Exception:
                if tmp_enc.exists():
                    tmp_enc.unlink(missing_ok=True)
                raise
            finally:
                raw_tmp.unlink(missing_ok=True)

            os.replace(tmp_enc, enc_path)
            _restrict_file_permissions(enc_path)

            sha_h = hashlib.sha256()
            with open(enc_path, "rb") as f:
                while chunk := f.read(1024 * 1024):
                    sha_h.update(chunk)
            artifact_sha = sha_h.hexdigest()

            sha_path = out_dir / f"{stem}.sha256"
            sha_path.write_text(f"{artifact_sha}  {enc_path.name}\n", encoding="utf-8")

            # Verify archive BEFORE writing/promoting latest_backup.json
            verify_res = verify_encrypted_pg_backup(enc_path, encryption_key=encryption_key)
            completed_dt = datetime.now(timezone.utc)

            manifest: dict[str, Any] = {
                "backup_id": backup_id,
                "backup_file": enc_path.name,
                "environment": environment,
                "database": dbname,
                "host": host,
                "port": port,
                "postgres_version": pg_ver,
                "schema_version": schema_ver,
                "migration_checksums": migration_checksums,
                "table_count": tbl_cnt,
                "backup_tool_version": BACKUP_TOOL_VERSION,
                "started_at": started_dt.isoformat(),
                "completed_at": completed_dt.isoformat(),
                "created_at": completed_dt.isoformat(),
                "encrypted": True,
                "encryption_format": BACKUP_ENCRYPTION_FORMAT,
                "cipher": BACKUP_ENCRYPTION_FORMAT,
                "key_id": enc_stats["key_id"],
                "artifact_sha256": artifact_sha,
                "size_bytes": enc_path.stat().st_size,
                "raw_dump_bytes": raw_dump_bytes,
                "verification_status": "verified" if verify_res.get("ok") else "failed",
                "restore_verification_status": "not_run",
                "source_fingerprint": source_fp,
            }
            manifest["manifest_hmac"] = _manifest_hmac(manifest, encryption_key)

            meta_path = out_dir / f"{stem}.meta.json"
            meta_tmp = out_dir / f"{stem}.meta.json.tmp"
            meta_tmp.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
            os.replace(meta_tmp, meta_path)

            latest_tmp = out_dir / "latest_backup.json.tmp"
            latest_tmp.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
            os.replace(latest_tmp, out_dir / "latest_backup.json")

            prune_res = prune_pg_backups(out_dir, keep_days=keep_days, now=completed_dt, dry_run=dry_run_prune)
            manifest["pruned"] = prune_res["pruned"]
            manifest["path"] = str(enc_path)
            return manifest
        finally:
            try:
                lock_conn.execute("SELECT pg_advisory_unlock(%s)", (BACKUP_ADVISORY_LOCK_ID,))
            except Exception:
                pass


def verify_encrypted_pg_backup(
    enc_path: str | Path,
    *,
    encryption_key: str,
    verify_manifest: bool = True,
) -> dict[str, Any]:
    """Verify SHA-256, optional manifest HMAC, AES-256-GCM authentication, and PGDMP header."""
    p = Path(enc_path)
    if not p.exists():
        raise FileNotFoundError(f"Backup artifact not found: {p}")

    sha_h = hashlib.sha256()
    with open(p, "rb") as f:
        while chunk := f.read(1024 * 1024):
            sha_h.update(chunk)
    actual_sha = sha_h.hexdigest()

    sha_file = Path(str(p).removesuffix(".dump.enc") + ".sha256")
    if sha_file.exists():
        expected_sha = sha_file.read_text(encoding="utf-8").strip().split()[0]
        if expected_sha != actual_sha:
            raise ValueError(f"SHA-256 mismatch: expected {expected_sha}, got {actual_sha}")

    meta_file = Path(str(p).removesuffix(".dump.enc") + ".meta.json")
    if verify_manifest and meta_file.exists():
        manifest = json.loads(meta_file.read_text(encoding="utf-8"))
        if manifest.get("artifact_sha256") and manifest["artifact_sha256"] != actual_sha:
            raise ValueError("Manifest artifact_sha256 does not match backup archive (possible substitution).")
        if manifest.get("manifest_hmac"):
            expected_hmac = _manifest_hmac(manifest, encryption_key)
            if not hmac.compare_digest(str(manifest["manifest_hmac"]), expected_hmac):
                raise ValueError("Manifest HMAC verification failed (possible manifest tampering).")

    with open(p, "rb") as src_f:
        dec_res = decrypt_stream(src_f, None, encryption_key)

    if dec_res["header_magic"] != b"PGDMP":
        raise ValueError("Decrypted payload is not a valid PostgreSQL custom dump (missing PGDMP header).")
    return {
        "ok": True,
        "artifact_sha256": actual_sha,
        "raw_dump_bytes": dec_res["raw_bytes"],
        "key_id": dec_res["key_id"],
        "encryption_format": BACKUP_ENCRYPTION_FORMAT,
    }


def validate_restore_target(
    target_dsn: str,
    *,
    allow_destructive: bool = False,
    current_app_dsn: str | None = None,
    allowed_hosts: tuple[str, ...] = ("127.0.0.1", "localhost", "::1"),
) -> None:
    """Strict safeguard against restoring onto production, active, or non-disposable databases."""
    if not allow_destructive:
        raise UnsafeTargetError("Destructive restore requires explicit allow_destructive=True confirmation.")
    assert_safe_test_target(target_dsn, allow_destructive=True)
    host, port, dbname, _user, _pw = _parsed_dsn(target_dsn)
    if host not in allowed_hosts:
        raise UnsafeTargetError(f"Restore target host '{host}' is not in allowed isolated hosts {allowed_hosts}.")
    if any(tok in dbname.lower() for tok in ("prod", "production", "live")):
        raise UnsafeTargetError(f"Refusing restore onto production-like database '{dbname}'.")
    if current_app_dsn:
        cur = _parsed_dsn(current_app_dsn)
        if (host, port, dbname) == (cur[0], cur[1], cur[2]):
            raise UnsafeTargetError("Refusing restore onto the currently active application database.")


def restore_encrypted_pg_backup(
    enc_path: str | Path,
    target_dsn: str,
    *,
    encryption_key: str,
    allow_destructive: bool = True,
    current_app_dsn: str | None = None,
    container_name: str = "truechoice-postgres-dev",
    timeout_seconds: int = 300,
) -> dict[str, Any]:
    """Verify, stream-decrypt into a restricted temp file, and restore into an isolated target DB."""
    validate_restore_target(
        target_dsn,
        allow_destructive=allow_destructive,
        current_app_dsn=current_app_dsn,
    )
    p = Path(enc_path)
    verify_encrypted_pg_backup(p, encryption_key=encryption_key)

    fd, tmp_dump_str = tempfile.mkstemp(prefix="tc_pgrestore_", suffix=".dump")
    os.close(fd)
    tmp_dump = Path(tmp_dump_str)
    _restrict_file_permissions(tmp_dump)
    try:
        with open(p, "rb") as src_f, open(tmp_dump, "wb") as dst_f:
            decrypt_stream(src_f, dst_f, encryption_key)
        _run_pg_restore_from_file(
            target_dsn,
            tmp_dump,
            container_name=container_name,
            timeout_seconds=timeout_seconds,
        )
    finally:
        tmp_dump.unlink(missing_ok=True)

    with psycopg.connect(target_dsn) as conn:
        ver = int(conn.execute("SELECT COALESCE(MAX(version), 0) FROM pg_schema_migrations").fetchone()[0])
        tbl_cnt = int(
            conn.execute("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='public'").fetchone()[0]
        )
    return {"ok": True, "schema_version": ver, "table_count": tbl_cnt}


def collect_system_health(
    repo: Any,
    settings: Any,
    *,
    client_id: str | None = None,
    include_global: bool = False,
) -> dict[str, Any]:
    """Return sanitized database, pool, webhook queue, and backup health metrics."""
    repo_type = type(repo).__name__
    backend = "postgresql" if repo_type == "PostgresRepository" else getattr(settings, "database_backend", "sqlite")
    db_ok = True
    if hasattr(repo, "ping"):
        try:
            db_ok = bool(repo.ping())
        except Exception:
            db_ok = False
    schema_ver = 0
    if hasattr(repo, "schema_version"):
        try:
            schema_ver = int(repo.schema_version())
        except Exception:
            schema_ver = 0
    pool_info: dict[str, Any] = {}
    if include_global:
        pool_mgr = getattr(repo, "_pool", None)
        if pool_mgr is not None and hasattr(pool_mgr, "pool"):
            try:
                st = pool_mgr.pool.get_stats()
                pool_info = {
                    "pool_min": st.get("pool_min"),
                    "pool_max": st.get("pool_max"),
                    "pool_size": st.get("pool_size"),
                    "pool_available": st.get("pool_available"),
                    "requests_waiting": st.get("requests_waiting"),
                }
            except Exception:
                pool_info = {}
    wh_counts: dict[str, int] = {"pending": 0, "processing": 0, "processed": 0, "dead_letter": 0}
    oldest_pending_seconds: int | None = None
    try:
        if hasattr(repo, "_table_exists") and repo._table_exists("inbound_webhook_events"):
            with repo._lock:
                if client_id:
                    rows = repo._connection.execute(
                        "SELECT status, COUNT(*) AS cnt FROM inbound_webhook_events WHERE client_id=? GROUP BY status",
                        (client_id,),
                    ).fetchall()
                    oldest_row = repo._connection.execute(
                        "SELECT MIN(created_at) AS oldest FROM inbound_webhook_events WHERE client_id=? AND status='pending'",
                        (client_id,),
                    ).fetchone()
                elif include_global:
                    rows = repo._connection.execute(
                        "SELECT status, COUNT(*) AS cnt FROM inbound_webhook_events GROUP BY status"
                    ).fetchall()
                    oldest_row = repo._connection.execute(
                        "SELECT MIN(created_at) AS oldest FROM inbound_webhook_events WHERE status='pending'"
                    ).fetchone()
                else:
                    rows = []
                    oldest_row = None
            for r in rows:
                wh_counts[str(r["status"])] = int(r["cnt"] or 0)
            if oldest_row and oldest_row["oldest"]:
                try:
                    dt = datetime.fromisoformat(str(oldest_row["oldest"]))
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    oldest_pending_seconds = max(0, int((datetime.now(timezone.utc) - dt).total_seconds()))
                except Exception:
                    oldest_pending_seconds = None
    except Exception:
        pass

    last_backup: dict[str, Any] | None = None
    backup_status = "unknown"
    backup_age_hours: float | None = None
    try:
        data_dir = Path(getattr(settings, "data_dir", "data"))
        latest_file = data_dir / "pg_backups" / "latest_backup.json"
        if latest_file.exists():
            raw = json.loads(latest_file.read_text(encoding="utf-8"))
            created_raw = raw.get("completed_at") or raw.get("created_at")
            if created_raw:
                c_dt = datetime.fromisoformat(str(created_raw))
                if c_dt.tzinfo is None:
                    c_dt = c_dt.replace(tzinfo=timezone.utc)
                backup_age_hours = round(max(0.0, (datetime.now(timezone.utc) - c_dt).total_seconds() / 3600.0), 2)
            backup_status = str(raw.get("verification_status") or "unknown")
            last_backup = {
                "backup_id": raw.get("backup_id"),
                "backup_file": raw.get("backup_file"),
                "created_at": created_raw,
                "schema_version": raw.get("schema_version"),
                "encrypted": bool(raw.get("encrypted")),
                "encryption_format": raw.get("encryption_format") or raw.get("cipher"),
                "key_id": raw.get("key_id"),
                "size_bytes": raw.get("size_bytes"),
                "artifact_sha256": raw.get("artifact_sha256"),
                "verification_status": backup_status,
                "restore_verification_status": raw.get("restore_verification_status") or "unknown",
                "backup_age_hours": backup_age_hours,
            }
    except Exception:
        last_backup = None
        backup_status = "error"

    return {
        "status": "ok" if db_ok else "degraded",
        "backend": backend,
        "repository_type": repo_type,
        "schema_version": schema_ver,
        "pool": pool_info,
        "webhook_queue": {**wh_counts, "oldest_pending_seconds": oldest_pending_seconds},
        "backup_status": backup_status,
        "backup_age_hours": backup_age_hours,
        "last_backup": last_backup,
    }
