"""Dependency-ordered SQLite-to-PostgreSQL data migrator with checkpoints and safe resume."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from app.storage.migration.inspector import inspect_sqlite_source
from app.storage.migration.mapping import build_schema_mapping, detect_schema_drift
from app.storage.migration.preflight import run_preflight_validation
from app.storage.pg_migrations import PG_MIGRATION_V1_VERSION, PG_MIGRATION_V2_VERSION, require_pg_schema_version
from app.storage.pg_pool import assert_safe_test_target

MAPPING_VERSION = "v12_to_pg_v1_0"

RUNS_TABLE_DDL = """CREATE TABLE IF NOT EXISTS pg_migration_runs (
    run_id TEXT PRIMARY KEY,
    source_sha256 TEXT NOT NULL,
    source_version INTEGER NOT NULL,
    target_version INTEGER NOT NULL,
    mapping_version TEXT NOT NULL,
    status TEXT NOT NULL,
    completed_tables TEXT NOT NULL DEFAULT '[]',
    imported_counts TEXT NOT NULL DEFAULT '{}',
    error_message TEXT NOT NULL DEFAULT '',
    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at TIMESTAMPTZ
);"""


def _dependency_order(mapping: dict[str, Any]) -> list[str]:
    deps: dict[str, set[str]] = {t: set() for t in mapping}
    for t, info in mapping.items():
        for fk in info["foreign_keys"]:
            ref = fk["table"]
            if ref != t and ref in deps:
                deps[t].add(ref)
    ordered: list[str] = []
    remaining = dict(deps)
    while remaining:
        ready = sorted([t for t, d in remaining.items() if not d])
        if not ready:
            ready = sorted(remaining.keys())
        for t in ready:
            ordered.append(t)
            remaining.pop(t, None)
            for d in remaining.values():
                d.discard(t)
    return ordered


def prepare_pg_target(pg_dsn: str, expected_version: int = PG_MIGRATION_V1_VERSION) -> None:
    """Ensure pg_migration_runs execution register exists (requires V1 or V2 schema already applied)."""
    require_pg_schema_version(pg_dsn, expected_version)
    with psycopg.connect(pg_dsn, autocommit=False) as conn:
        conn.execute(RUNS_TABLE_DDL)
        conn.commit()


def _reset_table_sequences(pg_conn: psycopg.Connection[Any], table: str, cols: list[dict[str, Any]]) -> None:
    for c in cols:
        if c["pg_type"] == "bigint" and c["pk_pos"] == 1:
            seq_row = pg_conn.execute(
                "SELECT pg_get_serial_sequence(%s, %s) AS seq",
                (table, c["name"]),
            ).fetchone()
            seq_name = seq_row["seq"] if seq_row else None
            if seq_name:
                pg_conn.execute(
                    sql.SQL("SELECT setval(%s, COALESCE((SELECT MAX({}) FROM {}), 1), EXISTS(SELECT 1 FROM {}))").format(
                        sql.Identifier(c["name"]),
                        sql.Identifier(table),
                        sql.Identifier(table),
                    ),
                    (seq_name,),
                )


def _table_has_existing_data(pg_conn: psycopg.Connection[Any], tables: list[str]) -> list[str]:
    nonempty = []
    for t in tables:
        row = pg_conn.execute(sql.SQL("SELECT 1 FROM {} LIMIT 1").format(sql.Identifier(t))).fetchone()
        if row is not None:
            nonempty.append(t)
    return nonempty


def migrate_sqlite_to_postgres(
    sqlite_v12_path: Path,
    pg_dsn: str,
    *,
    dry_run: bool = False,
    batch_size: int = 500,
    run_id: str | None = None,
    resume: bool = False,
    inject_failure_at_table: str | None = None,
) -> dict[str, Any]:
    """Execute or dry-run a validated, checkpointed SQLite V12 -> PostgreSQL migration."""
    assert_safe_test_target(pg_dsn, allow_destructive=False)
    src = Path(sqlite_v12_path).resolve()
    src_info = inspect_sqlite_source(src)
    preflight = run_preflight_validation(src)
    if not preflight["ok"]:
        raise RuntimeError(f"Preflight validation failed with {preflight['blocking_count']} blocking error(s).")

    drift = detect_schema_drift(src, pg_dsn)
    if not drift["ok"]:
        raise RuntimeError(f"Schema drift detected: {drift}")

    mapping = build_schema_mapping(src)
    order = _dependency_order(mapping)

    if dry_run:
        return {
            "mode": "dry_run",
            "ok": True,
            "source_sha256": src_info["sha256"],
            "source_rows": src_info["total_rows"],
            "table_order": order,
            "preflight": preflight,
            "drift": drift,
        }

    expected_pg_ver = PG_MIGRATION_V2_VERSION if "inbound_webhook_events" in mapping else PG_MIGRATION_V1_VERSION
    prepare_pg_target(pg_dsn, expected_version=expected_pg_ver)
    eff_run_id = run_id or f"mig_{uuid.uuid4().hex[:12]}"
    t_start = time.perf_counter()

    with psycopg.connect(pg_dsn, row_factory=dict_row, autocommit=False) as pg_conn:
        completed_tables: list[str] = []
        imported_counts: dict[str, int] = {}

        if resume:
            rrow = pg_conn.execute(
                "SELECT * FROM pg_migration_runs WHERE run_id=%s",
                (eff_run_id,),
            ).fetchone()
            if not rrow:
                raise RuntimeError(f"Cannot resume unknown run_id {eff_run_id!r}.")
            if rrow["source_sha256"] != src_info["sha256"]:
                raise RuntimeError("Source snapshot SHA-256 mismatch on resume.")
            if rrow["status"] == "completed":
                return {
                    "mode": "resume",
                    "ok": True,
                    "run_id": eff_run_id,
                    "already_completed": True,
                    "imported_counts": json.loads(rrow["imported_counts"]),
                }
            completed_tables = list(json.loads(rrow["completed_tables"] or "[]"))
            imported_counts = dict(json.loads(rrow["imported_counts"] or "{}"))
            pg_conn.execute(
                "UPDATE pg_migration_runs SET status='running', error_message='' WHERE run_id=%s",
                (eff_run_id,),
            )
            pg_conn.commit()
        else:
            nonempty = _table_has_existing_data(pg_conn, order)
            if nonempty:
                raise RuntimeError(f"Target database is not empty (populated tables: {nonempty[:5]}).")
            pg_conn.execute(
                """INSERT INTO pg_migration_runs (
                    run_id, source_sha256, source_version, target_version, mapping_version, status
                ) VALUES (%s, %s, %s, %s, %s, 'running')""",
                (eff_run_id, src_info["sha256"], src_info["schema_version"], PG_MIGRATION_V1_VERSION, MAPPING_VERSION),
            )
            pg_conn.commit()

        sq_conn = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
        try:
            for tbl in order:
                if tbl in completed_tables:
                    continue
                if inject_failure_at_table and tbl == inject_failure_at_table:
                    raise RuntimeError(f"Injected migration failure at table {tbl!r}.")

                cols = mapping[tbl]["columns"]
                col_names = [c["name"] for c in cols]
                sel_sql = sql.SQL("SELECT {} FROM {}").format(
                    sql.SQL(", ").join(sql.Identifier(c) for c in col_names),
                    sql.Identifier(tbl),
                )
                # Read from SQLite using exact column list
                sq_cur = sq_conn.execute(f'SELECT {", ".join(f""""{c}" """.strip() for c in col_names)} FROM "{tbl}"')
                ins_sql = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                    sql.Identifier(tbl),
                    sql.SQL(", ").join(sql.Identifier(c) for c in col_names),
                    sql.SQL(", ").join(sql.Placeholder() for _ in col_names),
                )

                tbl_count = 0
                try:
                    with pg_conn.cursor() as pg_cur:
                        while True:
                            batch = sq_cur.fetchmany(batch_size)
                            if not batch:
                                break
                            # Convert sqlite memoryview/bytes cleanly for bytea
                            rows_norm = [
                                tuple(bytes(v) if isinstance(v, memoryview) else v for v in row)
                                for row in batch
                            ]
                            pg_cur.executemany(ins_sql, rows_norm)
                            tbl_count += len(rows_norm)
                    _reset_table_sequences(pg_conn, tbl, cols)
                    completed_tables.append(tbl)
                    imported_counts[tbl] = tbl_count
                    pg_conn.execute(
                        "UPDATE pg_migration_runs SET completed_tables=%s, imported_counts=%s WHERE run_id=%s",
                        (json.dumps(completed_tables), json.dumps(imported_counts), eff_run_id),
                    )
                    pg_conn.commit()
                except Exception:
                    pg_conn.rollback()
                    raise

            pg_conn.execute(
                "UPDATE pg_migration_runs SET status='completed', completed_at=NOW() WHERE run_id=%s",
                (eff_run_id,),
            )
            pg_conn.commit()
        except Exception as exc:
            pg_conn.rollback()
            try:
                pg_conn.execute(
                    "UPDATE pg_migration_runs SET status='failed', error_message=%s WHERE run_id=%s",
                    (str(exc)[:500], eff_run_id),
                )
                pg_conn.commit()
            except Exception:
                pg_conn.rollback()
            raise
        finally:
            sq_conn.close()

    return {
        "mode": "resume" if resume else "migrate",
        "ok": True,
        "run_id": eff_run_id,
        "source_sha256": src_info["sha256"],
        "tables_migrated": len(completed_tables),
        "total_rows_migrated": sum(imported_counts.values()),
        "imported_counts": imported_counts,
        "duration_ms": round((time.perf_counter() - t_start) * 1000.0, 2),
    }


def get_migration_status(pg_dsn: str) -> list[dict[str, Any]]:
    with psycopg.connect(pg_dsn, row_factory=dict_row) as conn:
        exists = conn.execute("SELECT to_regclass('public.pg_migration_runs') AS reg").fetchone()
        if not exists or not exists["reg"]:
            return []
        rows = conn.execute("SELECT * FROM pg_migration_runs ORDER BY started_at DESC LIMIT 20").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["started_at"] = d["started_at"].isoformat() if d.get("started_at") else None
            d["completed_at"] = d["completed_at"].isoformat() if d.get("completed_at") else None
            out.append(d)
        return out
