"""Explicit CLI for Stage 12.3 SQLite-to-PostgreSQL migration rehearsal."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import psycopg
from psycopg import sql

from app.storage.migration.inspector import inspect_sqlite_source
from app.storage.migration.mapping import detect_schema_drift
from app.storage.migration.migrator import get_migration_status, migrate_sqlite_to_postgres, prepare_pg_target
from app.storage.migration.preflight import run_preflight_validation
from app.storage.migration.reconcile import reconcile_sqlite_to_postgres
from app.storage.migration.snapshot import create_sqlite_snapshot, upgrade_sqlite_snapshot_to_v12
from app.storage.pg_migrations import run_pg_migrations
from app.storage.pg_pool import assert_safe_test_target, redact_dsn


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.storage.migration")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_ins = sub.add_parser("inspect-source")
    p_ins.add_argument("--source", required=True, type=Path)

    p_snap = sub.add_parser("snapshot")
    p_snap.add_argument("--source", required=True, type=Path)
    p_snap.add_argument("--snapshot", required=True, type=Path)

    p_upg = sub.add_parser("upgrade-snapshot")
    p_upg.add_argument("--snapshot", required=True, type=Path)

    p_val = sub.add_parser("validate")
    p_val.add_argument("--source", required=True, type=Path)

    p_prep = sub.add_parser("prepare-target")
    p_prep.add_argument("--target", required=True)

    p_dry = sub.add_parser("dry-run")
    p_dry.add_argument("--source", required=True, type=Path)
    p_dry.add_argument("--target", required=True)

    p_mig = sub.add_parser("migrate")
    p_mig.add_argument("--source", required=True, type=Path)
    p_mig.add_argument("--target", required=True)
    p_mig.add_argument("--batch-size", type=int, default=500)
    p_mig.add_argument("--run-id", default=None)

    p_res = sub.add_parser("resume")
    p_res.add_argument("--source", required=True, type=Path)
    p_res.add_argument("--target", required=True)
    p_res.add_argument("--run-id", required=True)

    p_rec = sub.add_parser("reconcile")
    p_rec.add_argument("--source", required=True, type=Path)
    p_rec.add_argument("--target", required=True)

    p_st = sub.add_parser("status")
    p_st.add_argument("--target", required=True)

    p_rst = sub.add_parser("reset-target")
    p_rst.add_argument("--target", required=True)
    p_rst.add_argument("--confirm-target-db", required=True)

    args = parser.parse_args(argv)
    try:
        if args.cmd == "inspect-source":
            print(json.dumps(inspect_sqlite_source(args.source), indent=2))
        elif args.cmd == "snapshot":
            print(json.dumps(create_sqlite_snapshot(args.source, args.snapshot), indent=2))
        elif args.cmd == "upgrade-snapshot":
            print(json.dumps(upgrade_sqlite_snapshot_to_v12(args.snapshot), indent=2))
        elif args.cmd == "validate":
            res = run_preflight_validation(args.source)
            print(json.dumps(res, indent=2))
            return 0 if res["ok"] else 2
        elif args.cmd == "prepare-target":
            assert_safe_test_target(args.target, allow_destructive=False)
            applied = run_pg_migrations(args.target)  # v1 baseline + v3 (columns SQLite gained later)
            prepare_pg_target(args.target)
            print(json.dumps({"ok": True, "target": redact_dsn(args.target), "schema_applied": applied}, indent=2))
        elif args.cmd == "dry-run":
            res = migrate_sqlite_to_postgres(args.source, args.target, dry_run=True)
            print(json.dumps(res, indent=2))
        elif args.cmd == "migrate":
            res = migrate_sqlite_to_postgres(
                args.source, args.target, batch_size=args.batch_size, run_id=args.run_id
            )
            print(json.dumps(res, indent=2))
        elif args.cmd == "resume":
            res = migrate_sqlite_to_postgres(
                args.source, args.target, run_id=args.run_id, resume=True
            )
            print(json.dumps(res, indent=2))
        elif args.cmd == "reconcile":
            res = reconcile_sqlite_to_postgres(args.source, args.target)
            print(json.dumps({k: v for k, v in res.items() if k != "tables"}, indent=2))
            return 0 if res["ok"] else 3
        elif args.cmd == "status":
            assert_safe_test_target(args.target, allow_destructive=False)
            print(json.dumps(get_migration_status(args.target), indent=2))
        elif args.cmd == "reset-target":
            assert_safe_test_target(args.target, allow_destructive=True)
            db_name = args.target.rsplit("/", 1)[-1].split("?", 1)[0]
            if args.confirm_target_db != db_name:
                raise ValueError("--confirm-target-db does not match target database name.")
            with psycopg.connect(args.target, autocommit=True) as conn:
                conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
            print(json.dumps({"ok": True, "reset": redact_dsn(args.target)}, indent=2))
        return 0
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
