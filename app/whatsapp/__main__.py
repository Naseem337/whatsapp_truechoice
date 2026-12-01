"""Read-only inspector for Meta WhatsApp Coexistence webhook subscriptions and approved templates.

Usage:
    .venv\\Scripts\\python.exe -m app.whatsapp --client truechoice

Never modifies Meta settings, phone registration, tokens, or webhooks.
"""

from __future__ import annotations

import argparse
import json
import sys

from app.core.client_config import load_client_config
from app.settings import EnvSecretResolver, SecretNotFound, get_settings
from app.whatsapp.client import WhatsAppClient, WhatsAppError


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--client", default="truechoice")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")

    settings = get_settings()
    config = load_client_config(args.client, settings.clients_dir)
    secrets = EnvSecretResolver()
    wa_cfg = config.whatsapp
    try:
        token = secrets.get(wa_cfg.access_token_secret)
    except SecretNotFound as exc:
        print(f"Cannot inspect live Meta account: {exc}")
        return 1
    try:
        app_secret = secrets.get(wa_cfg.app_secret_secret)
    except SecretNotFound:
        app_secret = ""

    client = WhatsAppClient(wa_cfg.phone_number_id, token, api_version=wa_cfg.graph_api_version, waba_id=wa_cfg.waba_id)
    report = client.inspect_coexistence(app_secret=app_secret)
    try:
        templates = client.list_approved_templates()
        report["approved_templates"] = [
            {"name": t["name"], "language": t["language"], "category": t["category"], "header": t["header_type"]}
            for t in templates
        ]
    except WhatsAppError as exc:
        report["approved_templates"] = []
        report["errors"].append(f"templates: {exc}")

    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
