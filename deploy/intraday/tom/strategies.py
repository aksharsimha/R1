"""Fixed, pre-decided price strategies TOM can trade on when there is no news.

Each function looks only at past daily closes plus the current price and
returns a ``StrategySignal`` with a score from -1 (sell) to +1 (buy), or
``None`` when there isn't enough history to judge.

Classical lens uses: moving-average trend, 20-day breakout.
Behavioural lens uses: RSI extremes (crowd panic / euphoria).
"""

from __future__ import annotations

from dataclasses import dataclass
from statistics import fmean
from typing import Optional, Sequence

from tom.models import clamp


@dataclass(frozen=True)
class StrategySignal:
    """One strategy's verdict: a score from -1 to +1 and the reason."""
    name: str
    score: float      # -1 .. +1
    reason: str


def sma(values: Sequence[float], n: int) -> Optional[float]:
    """Simple moving average of the last n values (None if there are too few)."""
    if len(values) < n or n <= 0:
        return None
    return fmean(values[-n:])


def rsi(closes: Sequence[float], n: int = 14) -> Optional[float]:
    """Wilder's Relative Strength Index, 0..100."""
    if len(closes) < n + 1:
        return None
    changes = [b - a for a, b in zip(closes[:-1], closes[1:])]
    gains = [max(c, 0.0) for c in changes]
    losses = [max(-c, 0.0) for c in changes]
    avg_gain, avg_loss = fmean(gains[:n]), fmean(losses[:n])
    for gain, loss in zip(gains[n:], losses[n:]):
        avg_gain = (avg_gain * (n - 1) + gain) / n
        avg_loss = (avg_loss * (n - 1) + loss) / n
    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0
    return 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)


def moving_average_trend(price: float, closes: Sequence[float]) -> Optional[StrategySignal]:
    """Trend following: 20-day average above the 50-day average, and price above both, is an uptrend."""
    fast, slow = sma(closes, 20), sma(closes, 50)
    if fast is None or slow is None or slow <= 0:
        return None
    gap_pct = (fast / slow - 1.0) * 100.0
    score = clamp(gap_pct / 3.0, -1.0, 1.0)
    if score > 0 and price < fast:
        score *= 0.5      # uptrend, but today's price has slipped under the fast average
    elif score < 0 and price > fast:
        score *= 0.5
    direction = "above" if gap_pct >= 0 else "below"
    return StrategySignal("ma_trend", round(score, 4),
                          f"20-day average is {abs(gap_pct):.1f}% {direction} the 50-day average")


def breakout(price: float, closes: Sequence[float], n: int = 20) -> Optional[StrategySignal]:
    """Donchian breakout: a new n-day high is a buy, a new n-day low is a sell."""
    if len(closes) < n:
        return None
    high, low = max(closes[-n:]), min(closes[-n:])
    if price > high:
        return StrategySignal("breakout", round(clamp(0.5 + (price / high - 1.0) * 25, 0.0, 1.0), 4),
                              f"Broke above the {n}-day high of {high:.2f}")
    if price < low:
        return StrategySignal("breakout", round(-clamp(0.5 + (1.0 - price / low) * 25, 0.0, 1.0), 4),
                              f"Broke below the {n}-day low of {low:.2f}")
    return StrategySignal("breakout", 0.0, f"Inside its {n}-day range")


def rsi_extremes(price: float, closes: Sequence[float]) -> Optional[StrategySignal]:
    """Crowd overreaction without news: oversold (RSI < 30) is a buy, overbought (RSI > 70) a sell."""
    value = rsi(list(closes) + [price])
    if value is None:
        return None
    if value < 30:
        return StrategySignal("rsi", round(clamp((30 - value) / 15, 0.3, 1.0), 4),
                              f"RSI {value:.0f}: oversold, the crowd has likely panicked")
    if value > 70:
        return StrategySignal("rsi", round(-clamp((value - 70) / 15, 0.3, 1.0), 4),
                              f"RSI {value:.0f}: overbought, the crowd is likely euphoric")
    return StrategySignal("rsi", 0.0, f"RSI {value:.0f}: no crowd extreme")
