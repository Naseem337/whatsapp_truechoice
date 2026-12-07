"""Injectable clock + IST helpers.

All business rules (send window, expiry, 24 h auto-resume…) take a Clock so tests can
freeze or advance time. India has no DST, so IST is a fixed +05:30 offset; this avoids
needing the tzdata package on Windows.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Protocol

IST = timezone(timedelta(hours=5, minutes=30), name="IST")


class Clock(Protocol):
    def now(self) -> datetime:
        """Current time as a timezone-aware UTC datetime."""
        ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(timezone.utc)


class FixedClock:
    """Test clock: starts at a given instant and only moves when told to."""

    def __init__(self, start: datetime) -> None:
        if start.tzinfo is None:
            raise ValueError("FixedClock needs a timezone-aware datetime")
        self._now = start.astimezone(timezone.utc)

    def now(self) -> datetime:
        return self._now

    def set(self, when: datetime) -> None:
        self._now = when.astimezone(timezone.utc)

    def advance(self, **kwargs: float) -> None:
        """clock.advance(hours=25) etc."""
        self._now += timedelta(**kwargs)


def to_ist(dt: datetime) -> datetime:
    return dt.astimezone(IST)


def ist_today(clock: Clock) -> date:
    """Calendar date in India; daily caps and counters reset on this."""
    return to_ist(clock.now()).date()


def parse_hhmm(value: str) -> time:
    """'09:00' -> time(9, 0)."""
    hours, minutes = value.split(":")
    return time(int(hours), int(minutes))


def tz_for(name: str) -> timezone:
    if name in ("Asia/Kolkata", "Asia/Calcutta", "IST"):
        return IST
    from zoneinfo import ZoneInfo

    return ZoneInfo(name)  # type: ignore[return-value]


def in_call_hours(dt: datetime, start: str, end: str, tz_name: str = "Asia/Kolkata",
                  days: tuple[int, ...] | list[int] = (0, 1, 2, 3, 4, 5),
                  holidays: tuple[str, ...] | list[str] = ()) -> bool:
    local = dt.astimezone(tz_for(tz_name))
    if local.weekday() not in days or local.date().isoformat() in holidays:
        return False
    return parse_hhmm(start) <= local.time() < parse_hhmm(end)


def next_call_window(dt: datetime, start: str, end: str, tz_name: str = "Asia/Kolkata",
                     days: tuple[int, ...] | list[int] = (0, 1, 2, 3, 4, 5),
                     holidays: tuple[str, ...] | list[str] = ()) -> datetime:
    """Return dt if inside call_hours; otherwise advance to the next opening time (UTC)."""
    tz = tz_for(tz_name)
    local = dt.astimezone(tz)
    s_time = parse_hhmm(start)
    e_time = parse_hhmm(end)
    hol_set = set(holidays)
    if local.weekday() in days and local.date().isoformat() not in hol_set:
        if s_time <= local.time() < e_time:
            return dt.astimezone(timezone.utc)
        if local.time() < s_time:
            candidate = datetime.combine(local.date(), s_time, tzinfo=tz)
            return candidate.astimezone(timezone.utc)
    for offset in range(1, 31):
        next_date = local.date() + timedelta(days=offset)
        if next_date.weekday() in days and next_date.isoformat() not in hol_set:
            candidate = datetime.combine(next_date, s_time, tzinfo=tz)
            return candidate.astimezone(timezone.utc)
    return dt.astimezone(timezone.utc)


def in_window(dt: datetime, start: str, end: str) -> bool:
    """True if dt (any tz) falls inside [start, end) in IST. Window must not cross midnight."""
    t = to_ist(dt).time()
    return parse_hhmm(start) <= t < parse_hhmm(end)
