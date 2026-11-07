"""Fill the dashboard with Kerala-style demo data (see app/dashboard/demo.py).

  python scripts/seed_demo.py --client truechoice --pin 4821
  python scripts/seed_demo.py --client truechoice --remove      # take the demo data out again

Safe by design: it never creates an alert lead or consent, so nothing is sent to these numbers. Do not use this on a
database holding real customers you care about seeing, since the demo leads appear next to them.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.clock import SystemClock  # noqa: E402
from app.dashboard.demo import LEADS, TEAM, seed_demo  # noqa: E402
from app.runtime import build_repository  # noqa: E402
from app.settings import get_settings  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--client", required=True)
    parser.add_argument("--pin", help="PIN for the demo salesmen (at least 4 characters)")
    parser.add_argument("--remove", action="store_true", help="delete the demo leads and salesmen")
    args = parser.parse_args()
    repo = build_repository(get_settings())
    cid = args.client

    if args.remove:
        for row in LEADS:
            repo.delete_customer_data(cid, row[0])
        for username, _name, _room in TEAM:
            user = repo.get_staff(cid, username)
            if user:
                user.active = False
                repo.save_staff(user)
        print("Demo leads removed; demo salesmen deactivated.")
        return 0

    if not args.pin or len(args.pin) < 4:
        print("Give --pin with at least 4 characters (it is the sign-in PIN of the demo salesmen).")
        return 1
    team, leads = seed_demo(repo, cid, args.pin, SystemClock().now())
    print(f"Added {team} salesmen and {leads} demo leads for {cid}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
