"""WAL-consistent SQLite snapshot acquisition and isolated V1-V12 upgrade rehearsal."""

from __future__ import annotations

import hashlib
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.storage.migrations_v2 import run_v2_migrations
from app.storage.migrations_v3 import run_v3_migrations
from app.storage.migrations_v4 import run_v4_migrations
from app.storage.migrations_v5 import run_v5_migrations
from app.storage.migrations_v6 import run_v6_migrations
from app.storage.migrations_v7 import run_v7_migrations
from app.storage.migrations_v8 import run_v8_migrations
from app.storage.migrations_v9 import run_v9_migrations
from app.storage.migrations_v10 import run_v10_migrations
from app.storage.migrations_v11 import run_v11_migrations
from app.storage.migrations_v12 import run_v12_migrations
from app.storage.migration.inspector import inspect_sqlite_source

SQLITE_UPGRADE_STEPS = (
    (2, run_v2_migrations),
    (3, run_v3_migrations),
    (4, run_v4_migrations),
    (5, run_v5_migrations),
    (6, run_v6_migrations),
    (7, run_v7_migrations),
    (8, run_v8_migrations),
    (9, run_v9_migrations),
    (10, run_v10_migrations),
    (11, run_v11_migrations),
    (12, run_v12_migrations),
)


def create_sqlite_snapshot(source_path: Path, snapshot_path: Path) -> dict[str, Any]:
    """Acquire a WAL-consistent snapshot using sqlite3.Connection.backup() without touching source."""
    src = Path(source_path).resolve()
    dst = Path(snapshot_path).resolve()
    if src == dst:
        raise ValueError("Snapshot path must not overlap with source path.")
    if not src.exists():
        raise FileNotFoundError(f"Source database does not exist: {src}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()

    t0 = time.perf_counter()
    # Read-only connection still reads committed WAL frames cleanly during backup()
    src_conn = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    dst_conn = sqlite3.connect(str(dst))
    try:
        src_conn.backup(dst_conn)
        dst_conn.commit()
    finally:
        dst_conn.close()
        src_conn.close()
    duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    snap_info = inspect_sqlite_source(dst)
    if snap_info["integrity"] != "ok":
        raise RuntimeError(f"Snapshot integrity check failed: {snap_info['integrity']}")
    return {
        "snapshot_id": f"snap_{hashlib.sha256(f'{dst.name}:{time.time()}'.encode()).hexdigest()[:12]}",
        "snapshot_path": str(dst),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "duration_ms": duration_ms,
        **snap_info,
    }


def upgrade_sqlite_snapshot_to_v12(snapshot_path: Path) -> dict[str, Any]:
    """Rehearse V2-V12 migrations sequentially on an isolated snapshot (never on data/app.sqlite3)."""
    snap = Path(snapshot_path).resolve()
    if snap.name == "app.sqlite3" and snap.parent.name == "data":
        raise RuntimeError("Refusing to run V2-V12 migrations against data/app.sqlite3 directly.")

    per_version: list[dict[str, Any]] = []
    for ver, fn in SQLITE_UPGRADE_STEPS:
        t0 = time.perf_counter()
        applied = fn(snap)
        per_version.append({
            "version": ver,
            "applied": bool(applied),
            "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        })

    conn = sqlite3.connect(str(snap))
    try:
        fk_issues = [dict(zip(("table", "rowid", "parent", "fkid"), r)) for r in conn.execute("PRAGMA foreign_key_check").fetchall()]
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        conn.close()

    info = inspect_sqlite_source(snap)
    return {
        "snapshot_path": str(snap),
        "steps": per_version,
        "foreign_key_issues": fk_issues,
        "integrity": integrity,
        "final_schema_version": info["schema_version"],
        "table_count": info["table_count"],
        "sha256": info["sha256"],
    }
