"""Shared fixtures. Tests never need real API keys or network access."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from app.core.clock import IST, FixedClock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CLIENTS_DIR = PROJECT_ROOT / "clients"


@pytest.fixture(autouse=True)
def _ignore_local_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    """A developer's .env may override the LLM chain or inventory; tests use committed defaults.
    (An empty value wins over .env, because load_dotenv never overwrites existing vars.)"""
    monkeypatch.setenv("LLM_CHAIN", "")
    monkeypatch.setenv("TRUECHOICE_INVENTORY_ADAPTER", "")  # tests use the mock stock


@pytest.fixture
def clock() -> FixedClock:
    """Thursday 16 Oct 2026, 10:00 IST."""
    return FixedClock(datetime(2026, 10, 16, 10, 0, tzinfo=IST))


@pytest.fixture
def clients_dir() -> Path:
    return CLIENTS_DIR


@pytest.fixture
def api_login():
    """Log a TestClient in to the staff API: api_login(client, "truechoice", "admin", "boss-pass").
    Sets the Bearer header on the client for later calls and returns the login response."""

    def _login(client, client_id: str, username: str, pin: str, *, expect_ok: bool = True):
        client.headers.pop("Authorization", None)
        client.cookies.clear()
        res = client.post(f"/api/v1/{client_id}/auth/login", json={"username": username, "pin": pin})
        if expect_ok:
            assert res.status_code == 200, res.text
            client.headers["Authorization"] = f"Bearer {res.json()['token']}"
        return res

    return _login
