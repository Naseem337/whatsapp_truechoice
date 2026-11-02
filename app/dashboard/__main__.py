"""Manage dashboard logins from the terminal (the admin screen for this comes in Step 12c).

  python -m app.dashboard add-salesman --client truechoice --username anil --name Anil --pin 4821 --showroom Pattambi
  python -m app.dashboard list --client truechoice
  python -m app.dashboard deactivate --client truechoice --username anil
"""

from __future__ import annotations

import argparse
import re
import sys

from app.core.clock import SystemClock
from app.dashboard.auth import ADMIN_USERNAME, hash_pin
from app.runtime import build_repository
from app.settings import get_settings
from app.storage.models import StaffUser


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.dashboard")
    sub = parser.add_subparsers(dest="cmd", required=True)
    add = sub.add_parser("add-salesman", help="create or update a salesman (also resets the PIN)")
    add.add_argument("--username", required=True)
    add.add_argument("--name", required=True)
    add.add_argument("--pin", required=True)
    add.add_argument("--showroom", required=True, help="e.g. Makkaraparamba, Panangangara, Pattambi, Cochin")
    sub.add_parser("list")
    off = sub.add_parser("deactivate")
    off.add_argument("--username", required=True)
    for p in sub.choices.values():
        p.add_argument("--client", required=True)
    args = parser.parse_args(argv)

    repo = build_repository(get_settings())
    if args.cmd == "list":
        for u in repo.list_staff(args.client, active_only=False):
            print(f"{u.username:15} {u.name:20} {u.role:9} {u.showroom or '-':15} {'active' if u.active else 'OFF'}")
        return 0
    username = args.username.strip().lower()
    if args.cmd == "deactivate":
        user = repo.get_staff(args.client, username)
        if not user:
            print("No such user.")
            return 1
        user.active = False
        repo.save_staff(user)
        print(f"{username} can no longer sign in.")
        return 0
    if username == ADMIN_USERNAME or not re.fullmatch(r"[a-z0-9_.-]{2,30}", username):
        print("Username: 2-30 letters/digits, and not 'admin'.")
        return 1
    if len(args.pin) < 4:
        print("PIN must be at least 4 characters.")
        return 1
    existing = repo.get_staff(args.client, username)
    repo.save_staff(StaffUser(args.client, username, args.name, existing.created_at if existing else SystemClock().now(),
                              "salesman", hash_pin(args.pin), args.showroom, True))
    print(f"Saved salesman {username} ({args.showroom}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
