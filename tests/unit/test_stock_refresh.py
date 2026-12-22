"""The stock list is refreshed in the background, so a customer's message never waits for the download."""

from __future__ import annotations

from types import SimpleNamespace

from app.inventory import CompositeInventoryAdapter, InventoryError, MockInventoryAdapter
from app.scheduler import keep_stock_fresh


class FakeStock:
    def __init__(self, fail: bool = False) -> None:
        self.fail, self.calls = fail, 0

    def refresh(self) -> None:
        self.calls += 1
        if self.fail:
            raise InventoryError("Carlet API request failed: down")


class TwoRounds:
    """Stands in for the stop event: stops after the second wait."""

    def __init__(self) -> None:
        self.waits: list[float] = []

    def wait(self, seconds: float) -> bool:
        self.waits.append(seconds)
        return len(self.waits) >= 2


def test_every_client_is_refreshed_and_a_failure_is_logged_once(caplog) -> None:
    good, bad = FakeStock(), FakeStock(fail=True)
    runtime = SimpleNamespace(clients={"a": SimpleNamespace(inventory=good), "b": SimpleNamespace(inventory=bad)})
    stop = TwoRounds()
    with caplog.at_level("WARNING"):
        keep_stock_fresh(runtime, stop, every_s=240)
    assert (good.calls, bad.calls, stop.waits) == (2, 2, [240, 240])
    assert caplog.text.count("Stock list for b can't be loaded") == 1  # not once every 4 minutes


def test_composite_refresh_reaches_the_dealer_stock() -> None:
    dealer = FakeStock()
    CompositeInventoryAdapter(dealer, repo=SimpleNamespace(), client_id="truechoice").refresh()
    assert dealer.calls == 1
    MockInventoryAdapter([]).refresh()  # local stock: nothing to do
