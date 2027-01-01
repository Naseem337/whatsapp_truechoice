"""Make sure the WhatsApp numbers in the client's config are accounts in the dashboard (live 2027-01-01).

After the test number changed, the dashboard's account list only had the retired old number, the inbox opened
on it by default, and chats on the new number seemed to vanish. On every start, each configured number gets an
active account (label and branch staff set are kept). Numbers no longer configured are left as they are.
"""

from __future__ import annotations

import logging
from typing import Any

from app.core.client_config import ClientConfig

log = logging.getLogger(__name__)


def ensure_configured_accounts(repo: Any, config: ClientConfig) -> list[str]:
    """Number ids added or re-activated now. Nothing happens on a store without the v2 schema."""
    if not (hasattr(repo, "has_v2_schema") and repo.has_v2_schema() and hasattr(repo, "upsert_whatsapp_account")):
        return []
    cid = config.client_id
    existing = {str(a.get("number_id")): a for a in repo.list_whatsapp_accounts(cid)}
    labels = {n.phone_number_id: n.label for n in config.whatsapp.numbers}
    changed: list[str] = []
    for nid in config.whatsapp.number_ids():
        nid = str(nid or "").strip()
        if not nid.isdigit():  # unset or a placeholder: never make an account for it
            continue
        acc = existing.get(nid)
        if acc is not None and acc.get("status") == "active":
            continue
        repo.upsert_whatsapp_account(
            cid, nid,
            phone_number_id=str((acc or {}).get("phone_number_id") or nid),
            display_phone=str((acc or {}).get("display_phone") or ""),
            label=str((acc or {}).get("label") or labels.get(nid) or ("Main number" if nid == config.whatsapp.phone_number_id else nid)),
            branch_id=str((acc or {}).get("branch_id") or ""),
            status="active",
        )
        changed.append(nid)
    if changed:
        log.info("WhatsApp accounts made active for %s: %s", cid, ", ".join(f"…{n[-4:]}" for n in changed))
    return changed
