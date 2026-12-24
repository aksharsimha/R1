"""NSE trading-day arithmetic: weekdays minus exchange holidays."""

from __future__ import annotations

import json
import os
from datetime import date, timedelta
from functools import lru_cache

_HOLIDAY_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "nse_holidays.json")


@lru_cache(maxsize=1)
def _holidays() -> frozenset[date]:
    try:
        with open(_HOLIDAY_FILE, "r", encoding="utf-8") as fh:
            raw = json.load(fh).get("holidays", {})
        return frozenset(date.fromisoformat(day) for day in raw)
    except (OSError, ValueError, AttributeError):
        return frozenset()


def is_trading_day(day: date, holidays: frozenset[date] | None = None) -> bool:
    """A weekday that isn't an NSE holiday."""
    holidays = _holidays() if holidays is None else holidays
    return day.weekday() < 5 and day not in holidays


def trading_days_between(start: date, end: date, holidays: frozenset[date] | None = None) -> int:
    """Trading days after ``start`` up to and including ``end`` (0 if end <= start)."""
    count = 0
    day = start + timedelta(days=1)
    while day <= end:
        if is_trading_day(day, holidays):
            count += 1
        day += timedelta(days=1)
    return count


def add_trading_days(start: date, n: int, holidays: frozenset[date] | None = None) -> date:
    """The date n trading days after start."""
    day = start
    while n > 0:
        day += timedelta(days=1)
        if is_trading_day(day, holidays):
            n -= 1
    return day
