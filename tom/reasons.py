"""Why TOM bought each stock, and whether those reasons still hold (Akshar, 10 and 15 Dec 2026).

At a buy, the reasons that were true are written down. At each day's closing look every one is checked again and the answer
is recorded. From 72 hours after the buy, if more than 75% of them are gone and the stock is in minus, TOM sells the next morning (HoleRules.reason_exit).
"""
from __future__ import annotations

from datetime import date
from typing import Optional

NEWS_GOOD = 0.2          # news at least this good at the buy counts as a reason
WORDS = {"TREND": "price above its 20-day average", "AVERAGES": "20-day average above the 50-day average",
         "BREAKOUT": "above the 20-day high it broke", "NEWS": "good news"}


def _average(closes, n: int) -> Optional[float]:
    return sum(closes[-n:]) / n if len(closes) >= n else None


def price_reasons(price: float, closes, level: Optional[float] = None) -> dict:
    """{reason: true now?} from prices. ``level`` is the broken high written down at the buy (None = at the buy itself)."""
    closes = list(closes)
    fast, slow = _average(closes, 20), _average(closes, 50)
    top = level if level else (max(closes[-20:]) if fast else None)
    return {"TREND": bool(fast and price > fast), "AVERAGES": bool(fast and slow and fast > slow),
            "BREAKOUT": bool(top and (price >= top if level else price > top))}


def write_down(price: float, closes, news: Optional[float] = None) -> dict:
    """The reasons that are true at a buy. ``news`` is the news score (-1..+1), or None when there was none."""
    closes = list(closes)
    true_now = price_reasons(price, closes)
    names = [n for n, ok in true_now.items() if ok]
    if news is not None and news >= NEWS_GOOD:
        names.append("NEWS")
    return {"names": names, "level": max(closes[-20:]) if closes else None}


def closes_before(snapshot, day: str) -> list:
    """The snapshot's closes from before ``day`` (to work out the reasons of a stock bought before this existed)."""
    dates = list(snapshot.prior_dates or ())
    if len(dates) != len(snapshot.prior_closes):
        return []
    first = date.fromisoformat(day)
    return [c for d, c in zip(dates, snapshot.prior_closes) if d < first]


def check(why: dict, price: float, closes, news: Optional[float] = None) -> list:
    """The written reasons that no longer hold. No news today is not bad news: NEWS only fails when the news is negative."""
    now = price_reasons(price, closes, why.get("level"))
    now["NEWS"] = news is None or news >= 0
    return [n for n in why.get("names", []) if not now.get(n, True)]


def checkable(why: dict, news: Optional[float]) -> list:
    """The written reasons that can be judged now. Without usable news, NEWS is left out: it is neither kept nor lost."""
    return [n for n in why.get("names", []) if n != "NEWS" or news is not None]


def theory_is_dead(names: list, gone: list, share: float) -> bool:
    """Has MORE than ``share`` of the checkable reasons gone? With nothing to check, never."""
    return bool(names) and len(gone) / len(names) > share


def in_words(names: list, gone: list) -> str:
    """Short text for the notes and the cockpit."""
    if not names:
        return "no checkable reason written down"
    if not gone:
        return f"all {len(names)} reasons still hold"
    return f"{len(gone)} of {len(names)} reasons gone ({', '.join(WORDS.get(g, g) for g in gone)})"
