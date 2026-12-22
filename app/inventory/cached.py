"""A dealer's whole stock list, downloaded at once and cached (Carlet API, Google Sheet)."""

from __future__ import annotations

import logging
from collections.abc import Callable

from app.inventory.base import Car, InventoryError

log = logging.getLogger(__name__)

# The background job refreshes every 240 s and its failures restart this wait, so in an outage customers get the
# last copy at once instead of each one waiting for the download to time out.
RETRY_AFTER_S = 240.0


class CachedDownload:
    """Keeps the last good copy for `cache_seconds`; on an outage it is used for up to `stale_seconds`, after that
    InventoryError (the alert engine then sends nothing). A failed download isn't tried again for `retry_after_s`:
    the last copy, or the error, comes back at once. `refresh()` downloads now; the background job calls it every
    few minutes (app/scheduler.py), so a customer's message never waits for the download (live 2026-12-22: the
    Carlet list took 1.4-6.5 s, inside the reply, for the first message after the cache ran out)."""

    _source = "Stock source"  # names it in the log

    def _init_cache(self, *, cache_seconds: float, stale_seconds: float, retry_after_s: float,
                    monotonic: Callable[[], float]) -> None:
        self._cache_seconds = cache_seconds
        self._stale_seconds = stale_seconds
        self._retry_after_s = retry_after_s
        self._monotonic = monotonic
        self._cars: dict[str, Car] = {}
        self._loaded_at: float | None = None
        self._failed_at: float | None = None
        self._last_error = ""

    def _download(self) -> list[Car]:
        raise NotImplementedError

    def _load(self, force: bool = False) -> dict[str, Car]:
        now = self._monotonic()
        age = None if self._loaded_at is None else now - self._loaded_at
        if not force and age is not None and age < self._cache_seconds:
            return self._cars
        usable = age is not None and age < self._stale_seconds
        if not force and self._failed_at is not None and now - self._failed_at < self._retry_after_s:
            if usable:  # it failed a moment ago: don't make this customer wait for another timeout
                return self._cars
            raise InventoryError(self._last_error)
        try:
            cars = self._download()
        except InventoryError as exc:
            self._failed_at, self._last_error = now, str(exc)
            if usable:
                log.warning("%s unreachable; using the copy from %.0f s ago", self._source, age)
                return self._cars
            raise
        self._cars, self._loaded_at, self._failed_at = {c.id: c for c in cars}, now, None
        return self._cars

    def refresh(self) -> None:
        self._load(force=True)
