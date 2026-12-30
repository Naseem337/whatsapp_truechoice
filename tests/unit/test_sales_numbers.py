"""Sales team numbers set by admin on the Settings page; the bot shares them (user, 2026-12-30)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core import sales_numbers
from app.core.client_config import load_client_config
from app.core.clock import FixedClock
from app.dashboard.service import DashboardService
from app.main import create_app
from app.runtime import Runtime
from app.settings import SecretNotFound
from app.storage.models import StaffUser
from app.storage.sqlite_repo import SQLiteRepository

NOW = datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)
CID = "truechoice"
CLIENTS_DIR = Path(__file__).resolve().parents[2] / "clients"


class _Secrets:
    def get(self, name: str) -> str:
        if name == "truechoice/dashboard_password":
            return "boss-pass"
        raise SecretNotFound(name)


def test_the_demo_number_is_used_until_admin_saves_one(tmp_path: Path) -> None:
    repo = SQLiteRepository(tmp_path / "s.db")
    assert sales_numbers.DEMO_SALES_NUMBER in sales_numbers.prompt_note(repo, CID)
    sales_numbers.save(repo, CID, "+91 98470 11111", {"Pattambi": "9847022222", "Cochin": ""}, NOW)
    note = sales_numbers.prompt_note(repo, CID)
    assert "Pattambi showroom: 9847022222" in note and "any other showroom: +91 98470 11111" in note
    assert sales_numbers.DEMO_SALES_NUMBER not in note and "Cochin" not in note
    with pytest.raises(ValueError):
        sales_numbers.save(repo, CID, "call me", {}, NOW)


def test_only_admin_reads_and_saves_the_numbers(tmp_path: Path, api_login) -> None:
    repo = SQLiteRepository(tmp_path / "s.db")
    cfg = load_client_config(CID, CLIENTS_DIR)
    svc = DashboardService(cfg, repo, FixedClock(NOW), "boss-pass")
    svc.add_salesman(StaffUser(CID, "admin", "Boss", NOW, role="admin"), "se1", "Anil", "3333", "Cochin", role="sales_executive")
    with TestClient(create_app(Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))), follow_redirects=False) as client:
        api_login(client, CID, "admin", "boss-pass")
        got = client.get(f"/api/v1/{CID}/settings/sales-numbers").json()
        assert got["default"] == "" and got["demo_number"] == sales_numbers.DEMO_SALES_NUMBER
        res = client.put(f"/api/v1/{CID}/settings/sales-numbers",
                         json={"default": "+91 98470 11111", "showrooms": {"Pattambi": "9847022222"}})
        assert res.status_code == 200 and res.json()["showrooms"] == {"Pattambi": "9847022222"}
        assert client.put(f"/api/v1/{CID}/settings/sales-numbers", json={"default": "abc"}).status_code == 400

        api_login(client, CID, "se1", "3333")
        assert client.get(f"/api/v1/{CID}/settings/sales-numbers").status_code == 403
        assert client.put(f"/api/v1/{CID}/settings/sales-numbers", json={"default": "9847033333"}).status_code == 403
    repo.close()
