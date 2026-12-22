"""Manual daily SQLite backup command: python -m app.tools.backup"""

from __future__ import annotations

import argparse
from pathlib import Path

from app.settings import get_settings
from app.storage.backup import run_daily_backup


def main(argv: list[str] | None = None) -> int:
    settings = get_settings()
    parser = argparse.ArgumentParser(description="Create a WAL-safe daily SQLite backup and prune old backups.")
    parser.add_argument("--source", default=str(settings.sqlite_path or settings.data_dir / "app.sqlite3"))
    parser.add_argument("--data-dir", default=None,
                        help="the backups/ folder goes here (default: next to the database, like the daily job)")
    parser.add_argument("--keep-days", type=int, default=14)
    args = parser.parse_args(argv)

    data_dir = Path(args.data_dir) if args.data_dir else Path(args.source).parent
    dest = run_daily_backup(Path(args.source), data_dir, keep_days=args.keep_days, force=True)
    if dest is None:
        print("No backup made: another backup is running, or the disk is nearly full (see the log)")
        return 1
    print(f"Backup created at {dest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
