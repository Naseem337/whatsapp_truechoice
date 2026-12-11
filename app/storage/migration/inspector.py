"""Read-only SQLite source inspector."""

from __future__ import annotations

import hashlib
import os
import sqlite3
from pathlib import Path
from typing import Any


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def inspect_sqlite_source(source_path: Path) -> dict[str, Any]:
    """Inspect an SQLite database strictly in read-only mode without modifying it or its WAL."""
    src = Path(source_path).resolve()
    if not src.exists() or not src.is_file():
        raise FileNotFoundError(f"SQLite source not found: {src}")

    sidecars = [
        s.name
        for s in (Path(f"{src}-wal"), Path(f"{src}-shm"))
        if s.exists()
    ]
    st = src.stat()
    sha256 = _sha256_file(src)

    conn = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    try:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        tables = [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        ]
        if "schema_migrations" in tables:
            row = conn.execute("SELECT COALESCE(MAX(version), 1) FROM schema_migrations").fetchone()
            schema_version = int(row[0] or 1) if row else 1
        else:
            schema_version = 1
        row_counts = {
            t: int(conn.execute(f'SELECT count(1) FROM "{t}"').fetchone()[0])
            for t in tables
        }
    finally:
        conn.close()

    return {
        "source_name": src.name,
        "size_bytes": st.st_size,
        "mtime": st.st_mtime,
        "sha256": sha256,
        "sidecars": sidecars,
        "integrity": integrity,
        "schema_version": schema_version,
        "table_count": len(tables),
        "tables": tables,
        "row_counts": row_counts,
        "total_rows": sum(row_counts.values()),
    }
