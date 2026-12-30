"""The customer's name, asked when the sales team number is shared (user, 2026-12-30), saved for the dashboard."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from app.agent.tools import TOOL_SPECS, ToolContext, run_tool
from app.core import sales_numbers
from app.core.client_config import load_client_config
from app.inventory import MockInventoryAdapter
from app.providers.llm import ToolCall
from app.storage.sqlite_repo import SQLiteRepository

PHONE = "919800000001"
NOW = datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)


def _ctx(clients_dir: Path, tmp_path: Path) -> tuple[ToolContext, SQLiteRepository]:
    repo = SQLiteRepository(tmp_path / "name.db")
    return ToolContext(load_client_config("truechoice", clients_dir), repo, MockInventoryAdapter([]), PHONE, NOW), repo


def test_save_customer_name_saves_it_for_the_dashboard(clients_dir, tmp_path) -> None:
    c, repo = _ctx(clients_dir, tmp_path)
    result = run_tool(c, ToolCall("1", "save_customer_name", {"name": "  Rasheed  K. "}))
    assert not result.is_error and json.loads(result.content)["status"] == "saved"
    assert repo.get_customer("truechoice", PHONE).name == "Rasheed K"
    assert "name" in c.saved


def test_save_customer_name_rejects_what_is_not_a_name(clients_dir, tmp_path) -> None:
    c, repo = _ctx(clients_dir, tmp_path)
    for bad in ("", "9876543210", "...", "x" * 61):
        assert run_tool(c, ToolCall("1", "save_customer_name", {"name": bad})).is_error
    customer = repo.get_customer("truechoice", PHONE)
    assert customer is None or customer.name is None


def test_the_ai_is_told_to_ask_the_name_with_the_sales_number(tmp_path) -> None:
    note = sales_numbers.prompt_note(SQLiteRepository(tmp_path / "n.db"), "truechoice")
    assert "ask their name" in note and "save_customer_name" in note
    assert any(spec.name == "save_customer_name" for spec in TOOL_SPECS)


# User, 2026-12-30: a shop location question → "our salesperson will give you the details".
def test_location_questions_go_to_the_salesperson(clients_dir) -> None:
    from app.agent import prompts
    system = prompts.build_system_prompt(load_client_config("truechoice", clients_dir))
    assert "our salesperson will give the location details" in system
