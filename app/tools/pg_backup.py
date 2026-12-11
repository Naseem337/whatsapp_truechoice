"""CLI tool for encrypted PostgreSQL backup, verification, retention, and isolated restore."""

from __future__ import annotations

import argparse
import json
import os
import sys

from app.settings import get_settings
from app.storage.pg_backup import (
    create_encrypted_pg_backup,
    prune_pg_backups,
    restore_encrypted_pg_backup,
    verify_encrypted_pg_backup,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="TrueChoice PostgreSQL Backup & Restore CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_bak = sub.add_parser("backup", help="Create AES-256-GCM encrypted PostgreSQL backup")
    p_bak.add_argument("--dir", default="")
    p_bak.add_argument("--keep-days", type=int, default=14)
    p_bak.add_argument("--dry-run-prune", action="store_true")

    p_ver = sub.add_parser("verify", help="Verify encrypted PostgreSQL backup")
    p_ver.add_argument("path")

    p_res = sub.add_parser("restore", help="Restore encrypted backup to isolated *_test/*_dev target")
    p_res.add_argument("path")
    p_res.add_argument("--target-dsn", required=True)
    p_res.add_argument("--confirm-destructive", action="store_true")

    p_prune = sub.add_parser("prune", help="Prune expired pg-backup-* artifacts")
    p_prune.add_argument("--dir", default="")
    p_prune.add_argument("--keep-days", type=int, default=14)
    p_prune.add_argument("--dry-run", action="store_true")

    args = parser.parse_args(argv)
    settings = get_settings()
    key = os.environ.get("BACKUP_ENCRYPTION_KEY") or ""
    if not key.strip() and args.cmd in ("backup", "verify", "restore"):
        if settings.app_env == "production":
            print("ERROR: BACKUP_ENCRYPTION_KEY must be set separately in production.", file=sys.stderr)
            return 2
        key = settings.session_secret

    if args.cmd == "backup":
        dsn = os.environ.get("DATABASE_URL") or settings.database_url
        out_dir = args.dir or str(settings.data_dir / "pg_backups")
        res = create_encrypted_pg_backup(
            dsn,
            out_dir,
            encryption_key=key,
            keep_days=args.keep_days,
            environment=settings.app_env,
            dry_run_prune=args.dry_run_prune,
        )
        print(json.dumps(res, indent=2))
        return 0

    if args.cmd == "verify":
        res = verify_encrypted_pg_backup(args.path, encryption_key=key)
        print(json.dumps(res, indent=2))
        return 0

    if args.cmd == "restore":
        res = restore_encrypted_pg_backup(
            args.path,
            args.target_dsn,
            encryption_key=key,
            allow_destructive=bool(args.confirm_destructive),
            current_app_dsn=os.environ.get("DATABASE_URL") or settings.database_url,
        )
        print(json.dumps(res, indent=2))
        return 0

    if args.cmd == "prune":
        out_dir = args.dir or str(settings.data_dir / "pg_backups")
        res = prune_pg_backups(out_dir, keep_days=args.keep_days, dry_run=args.dry_run)
        print(json.dumps(res, indent=2))
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
