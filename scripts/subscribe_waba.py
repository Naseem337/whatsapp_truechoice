"""Subscribe the True Choice WhatsApp Business Account to this app, then read it back.

    .venv\\Scripts\\python.exe scripts\\subscribe_waba.py

Meta sends real customer messages only when the WABA itself is subscribed to the app
(the webhook script sets the app's fields, not this). Run once; it is safe to run again.
Prints the subscribed app names and the webhook fields, never the token.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # so `app` imports from scripts/

from app.core.client_config import load_client_config
from app.settings import EnvSecretResolver, get_settings

GRAPH = "https://graph.facebook.com/v25.0"
ENV_FILE = Path(__file__).resolve().parent.parent / ".env"


def _env_value(key: str) -> str:
    """Read one value from the environment (Railway) or .env, without printing it."""
    import os

    if os.environ.get(key):
        return os.environ[key]
    if not ENV_FILE.exists():
        return ""
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        m = re.match(rf"\s*{re.escape(key)}\s*=\s*(.*)$", line)
        if m:
            return m.group(1).strip().strip('"').strip("'")
    return ""


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    config = load_client_config("truechoice", get_settings().clients_dir)
    token = EnvSecretResolver().get(config.whatsapp.access_token_secret)
    waba = _env_value("TRUECHOICE_WHATSAPP_WABA_ID")
    if not token or not waba:
        print("Missing the access token or TRUECHOICE_WHATSAPP_WABA_ID in .env (values not shown).")
        return 2

    resp = httpx.post(f"{GRAPH}/{waba}/subscribed_apps", data={"access_token": token}, timeout=30)
    print(f"Subscribe request: HTTP {resp.status_code} {resp.text[:200]}")

    check = httpx.get(f"{GRAPH}/{waba}/subscribed_apps", params={"access_token": token}, timeout=30)
    print(f"Read-back: HTTP {check.status_code}")
    for item in check.json().get("data", []):
        app = item.get("whatsapp_business_api_data", {})
        print(f"  app: {app.get('name', '?')} (id {app.get('id', '?')})  fields: {item.get('subscribed_fields', [])}")
    return 0 if resp.status_code == 200 else 1


if __name__ == "__main__":
    raise SystemExit(main())
