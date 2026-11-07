"""Vercel showcase: the dashboard with demo data, no real keys and no WhatsApp.

Vercel runs this as a short-lived function, so the database is a throwaway file in /tmp that is filled with the
Kerala demo data whenever the function starts. Notes and calls saved during a demo can disappear when Vercel starts a
fresh copy; that is fine for showing the screens. The real bot runs on Render, never here.
"""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Must be set before the app is imported. setdefault: values from the Vercel dashboard win.
os.environ.setdefault("SQLITE_PATH", "/tmp/demo.sqlite3")
os.environ.setdefault("ALERTS_EVERY_MINUTES", "0")
os.environ.setdefault("APP_ENV", "aws")  # only a label; the setting has no Vercel value
os.environ.setdefault("TRUECHOICE_WHATSAPP_PHONE_NUMBER_ID", "demo")
os.environ.setdefault("TRUECHOICE_WHATSAPP_TOKEN", "demo")  # never works: there is no real WhatsApp here
os.environ.setdefault("TRUECHOICE_WHATSAPP_APP_SECRET", "demo")
os.environ.setdefault("TRUECHOICE_WHATSAPP_VERIFY_TOKEN", "demo")
os.environ.setdefault("TRUECHOICE_STAFF_NUMBERS", "")
os.environ.setdefault("TRUECHOICE_INVENTORY_ADAPTER", "mock")

from app.dashboard.demo import seed_demo  # noqa: E402
from app.main import app  # noqa: E402

_client_id = "truechoice"
_runtime = app.state.runtime.get(_client_id)
if not _runtime.repo.list_staff(_client_id, active_only=False):
    seed_demo(_runtime.repo, _client_id, os.environ.get("DEMO_PIN", "4821"), _runtime.clock.now())

from fastapi.responses import RedirectResponse  # noqa: E402


@app.get("/", include_in_schema=False)
def _home() -> RedirectResponse:
    return RedirectResponse(f"/d/{_client_id}/", status_code=307)
