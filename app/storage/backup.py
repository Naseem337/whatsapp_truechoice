"""WAL-safe SQLite online backup, restore, and validation utilities.

Usage:
    Backup:   python -m app.storage.backup backup --source data/app.sqlite3 --dest backups/app-backup.sqlite3
    Restore:  python -m app.storage.backup restore --backup backups/app-backup.sqlite3 --target data/app.sqlite3
"""

from __future__ import annotations

import argparse
import logging
import os
import re
import sqlite3
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from shutil import disk_usage

from app.storage.sqlite_repo import SQLiteRepository

log = logging.getLogger(__name__)

# Backups sit on the same disk as the live database (so they survive deploys): never fill it up.
MIN_FREE_BYTES = 50 * 1024 * 1024


def space_needed(source: str | Path) -> int:
    """Room for a backup of `source` (with its -wal file) twice over, plus MIN_FREE_BYTES for the live DB."""
    files = (Path(source), Path(f"{source}-wal"))
    return 2 * sum(p.stat().st_size for p in files if p.exists()) + MIN_FREE_BYTES


def _table_row_counts(conn: sqlite3.Connection) -> dict[str, int]:
    tables = [
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
    ]
    return {t: int(conn.execute(f"SELECT COUNT(*) FROM \"{t}\"").fetchone()[0]) for t in tables}


def verify_database(path: str | Path) -> dict[str, int]:
    """Open via SQLiteRepository to verify schema/migrations, integrity, and return per-table row counts."""
    db_path = Path(path)
    if not db_path.exists():
        raise FileNotFoundError(f"Database not found: {db_path}")
    repo = SQLiteRepository(db_path)
    try:
        integrity = repo._connection.execute("PRAGMA quick_check").fetchone()[0]
        if integrity != "ok":
            raise RuntimeError(f"SQLite integrity check failed for {db_path}: {integrity}")
        return _table_row_counts(repo._connection)
    finally:
        repo.close()


def backup_database(source: str | Path, destination: str | Path) -> tuple[Path, dict[str, int]]:
    """Create a transactionally consistent online backup (including committed WAL frames).

    Never copies only the main .sqlite3 file; uses sqlite3.Connection.backup() into a staging
    file and atomically replaces destination, leaving source untouched.
    """
    src_path = Path(source)
    if not src_path.exists():
        raise FileNotFoundError(f"Source database not found: {src_path}")
    dest_path = Path(destination)
    dest_path.parent.mkdir(parents=True, exist_ok=True)

    fd, tmp_name = tempfile.mkstemp(prefix=f".{dest_path.name}.", suffix=".tmp", dir=str(dest_path.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)

    src_conn: sqlite3.Connection | None = None
    dst_conn: sqlite3.Connection | None = None
    try:
        src_conn = sqlite3.connect(src_path, timeout=10.0)
        src_conn.execute("PRAGMA busy_timeout = 5000")
        dst_conn = sqlite3.connect(tmp_path)
        src_conn.backup(dst_conn)
        dst_conn.close()
        dst_conn = None
        src_conn.close()
        src_conn = None

        counts = verify_database(tmp_path)
        os.replace(tmp_path, dest_path)
        return dest_path, counts
    except Exception:
        for conn in (dst_conn, src_conn):
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def restore_database(backup: str | Path, target: str | Path) -> dict[str, int]:
    """Validate a backup and restore it cleanly to target (clearing stale WAL/SHM sidecars).

    Should be run while the application process is stopped for target.
    """
    backup_path = Path(backup)
    target_path = Path(target)
    expected_counts = verify_database(backup_path)
    target_path.parent.mkdir(parents=True, exist_ok=True)

    fd, tmp_name = tempfile.mkstemp(prefix=f".{target_path.name}.", suffix=".tmp", dir=str(target_path.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)

    src_conn: sqlite3.Connection | None = None
    dst_conn: sqlite3.Connection | None = None
    try:
        src_conn = sqlite3.connect(backup_path, timeout=10.0)
        dst_conn = sqlite3.connect(tmp_path)
        src_conn.backup(dst_conn)
        dst_conn.close()
        dst_conn = None
        src_conn.close()
        src_conn = None

        for ext in ("-wal", "-shm"):
            sidecar = Path(f"{target_path}{ext}")
            if sidecar.exists():
                sidecar.unlink()
        os.replace(tmp_path, target_path)
    except Exception:
        for conn in (dst_conn, src_conn):
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise

    restored_counts = verify_database(target_path)
    if restored_counts != expected_counts:
        raise RuntimeError(f"Restored row count mismatch: {restored_counts} != {expected_counts}")
    return restored_counts


def run_daily_backup(
    source: str | Path,
    data_dir: str | Path,
    *,
    keep_days: int = 14,
    now: datetime | None = None,
    force: bool = False,
) -> Path | None:
    """Create <data_dir>/backups/app-YYYY-MM-DD.sqlite3 once per day (multi-worker safe) and prune old files.
    Skipped, with an error logged, when the disk hasn't space_needed() free."""
    today = (now or datetime.now(timezone.utc)).date()
    backups_dir = Path(data_dir) / "backups"
    backups_dir.mkdir(parents=True, exist_ok=True)
    dest = backups_dir / f"app-{today.isoformat()}.sqlite3"
    if not force and dest.exists():
        return None

    lock_path = backups_dir / f".backup-{today.isoformat()}.lock"
    # Clean up stale lock (>10 minutes old) from a crashed worker
    try:
        if lock_path.exists() and (time.time() - lock_path.stat().st_mtime) > 600:
            lock_path.unlink(missing_ok=True)
    except OSError:
        pass

    try:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
    except FileExistsError:
        log.info("Daily backup already in progress in another worker (%s)", lock_path.name)
        return None

    created: Path | None = None
    try:
        if force or not dest.exists():
            free, need = disk_usage(backups_dir).free, space_needed(source)
            if free < need:
                log.error("Daily SQLite backup skipped: only %.0f MB free in %s, %.0f MB needed",
                          free / 2**20, backups_dir, need / 2**20)
            else:
                created, counts = backup_database(source, dest)
                log.info("Daily SQLite backup verified at %s (%d total rows)", created, sum(counts.values()))

        pat = re.compile(r"^app-(\d{4}-\d{2}-\d{2})\.sqlite3$")
        for p in backups_dir.iterdir():
            m = pat.match(p.name)
            if not m:
                continue
            try:
                file_date = datetime.strptime(m.group(1), "%Y-%m-%d").date()
            except ValueError:
                continue
            if (today - file_date).days >= keep_days:
                p.unlink(missing_ok=True)
    except Exception:
        log.exception("Daily SQLite backup failed for %s", dest)
        raise
    finally:
        lock_path.unlink(missing_ok=True)
    return created


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="WAL-safe SQLite backup & restore utility")
    sub = parser.add_subparsers(dest="command", required=True)

    p_bak = sub.add_parser("backup", help="Create a consistent online backup")
    p_bak.add_argument("--source", required=True, help="Path to source SQLite DB")
    p_bak.add_argument("--dest", required=True, help="Path to destination backup DB")

    p_res = sub.add_parser("restore", help="Validate and restore a backup DB")
    p_res.add_argument("--backup", required=True, help="Path to backup SQLite DB")
    p_res.add_argument("--target", required=True, help="Path to target SQLite DB")

    args = parser.parse_args(argv)
    if args.command == "backup":
        dest, counts = backup_database(args.source, args.dest)
        print(f"Backup verified at {dest} ({sum(counts.values())} total rows)")
    else:
        counts = restore_database(args.backup, args.target)
        print(f"Restore verified at {args.target} ({sum(counts.values())} total rows)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
