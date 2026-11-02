from datetime import datetime, timezone

import pytest

from app.leads.rating import classify_turn, rate_yard_visitor, update_rating
from app.storage.sqlite_repo import SQLiteRepository

NOW = datetime(2026, 10, 31, 10, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize("text, tools, handoff, expected", [
    ("Hi", [], None, "cold"),
    ("swift undo?", ["search_cars"], None, "cold"),
    ("ee car nte details parayamo", ["get_car_details"], None, "warm"),
    ("emi ethra varum", ["emi_estimate"], None, "warm"),
    ("next month nokkam, ippo venda", ["search_cars"], None, "warm"),
    ("pinne vilikkam", [], None, "warm"),
    ("ഇപ്പോൾ വേണ്ട, പിന്നെ നോക്കാം", [], None, "warm"),
    ("alert ayakkamo", ["save_requirement"], None, "warm"),
    ("innu thanne venam", [], None, "hot"),
    ("I need a car urgently", [], None, "hot"),
    ("നാളെ വരാം", [], None, "hot"),
    ("nale showroom-il varam", ["save_enquiry"], None, "hot"),
    ("salesman vilikkamo", ["handoff_to_human"], "customer request", "hot"),
    ("random", [], "llm_unavailable", "cold"),  # the bot's own failure is not a salesman need
    ("random", [], "guardrail", "cold"),
])
def test_classify_turn(text, tools, handoff, expected) -> None:
    assert classify_turn(text, tools, handoff)[0] == expected


def test_rating_only_goes_up_and_learns_showroom() -> None:
    repo = SQLiteRepository(":memory:")
    assert update_rating(repo, "c", "+91", NOW, "Hi", []).temp == "cold"
    assert update_rating(repo, "c", "+91", NOW, "details", ["get_car_details"], None, "Pattambi").temp == "warm"
    assert repo.get_rating("c", "+91").showroom == "Pattambi"
    assert update_rating(repo, "c", "+91", NOW, "Hi", []).temp == "warm"  # a quiet turn never cools it
    assert update_rating(repo, "c", "+91", NOW, "call me", ["handoff_to_human"], "customer request").temp == "hot"


def test_salesman_choice_sticks() -> None:
    repo = SQLiteRepository(":memory:")
    update_rating(repo, "c", "+91", NOW, "Hi", [])
    rating = repo.get_rating("c", "+91")
    rating.temp, rating.source, rating.updated_by = "cold", "salesman", "anil"
    repo.save_rating(rating)
    after = update_rating(repo, "c", "+91", NOW, "innu venam", ["save_enquiry"], None, "Cochin")
    assert (after.temp, after.source, after.showroom) == ("cold", "salesman", "Cochin")  # showroom still learned


def test_yard_visitor_is_warm_and_list_filters() -> None:
    repo = SQLiteRepository(":memory:")
    rate_yard_visitor(repo, "c", "+91", NOW)
    update_rating(repo, "c", "+92", NOW, "Hi", [])
    assert [r.phone for r in repo.list_ratings("c", "warm")] == ["+91"]
    assert [r.phone for r in repo.list_ratings("c", "cold")] == ["+92"]
    assert repo.list_ratings("other") == []
    repo.delete_customer_data("c", "+91")
    assert repo.get_rating("c", "+91") is None
