"""Plain data types shared by every TOM component.

Everything here is immutable so a snapshot or a lens view can be journaled
exactly as TOM saw it when he decided.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, datetime
from enum import Enum
from typing import Optional


class Action(str, Enum):
    """BUY, SELL or HOLD."""
    BUY = "BUY"
    SELL = "SELL"
    HOLD = "HOLD"


class DecisionPath(str, Enum):
    """How TOM reached a decision. The Coach grades each path separately."""

    NO_SIGNAL = "NO_SIGNAL"    # both lenses said HOLD
    AGREED = "AGREED"          # both lenses agreed and TOM confirmed
    VETOED = "VETOED"          # both lenses agreed but TOM was not confident enough
    TIE_BREAK = "TIE_BREAK"    # lenses disagreed, TOM decided
    STOP_LOSS = "STOP_LOSS"    # forced exit by the risk guard, not a TOM decision
    CORE_REBALANCE = "CORE_REBALANCE"  # keeping the core index holding at its target share
    DEBATE = "DEBATE"          # a close call settled by the bull-vs-bear debate
    ROTATION = "ROTATION"      # slots were full, so a flat laggard was swapped for a stronger pick
    TRAILING_STOP = "TRAILING_STOP"  # a winner rolled over; sold to protect the gain (R-13: at ~break-even at worst)
    REJUSTIFY = "REJUSTIFY"    # R-7: the daily "would I buy this today?" review found the reason gone (time stop / thesis broke)


@dataclass(frozen=True)
class NewsItem:
    """One headline as TOM sees it: score, relevance, time and each model's score."""
    title: str
    sentiment: float                    # -1.0 (very negative) .. +1.0 (very positive)
    relevance: float                    # 0.0 .. 1.0, how clearly the story is about this stock
    published_at: Optional[datetime]    # timezone-aware; None if the source gave no time
    scored_by: str = "keywords"         # "ensemble" or "keywords"
    model_scores: tuple[tuple[str, float], ...] = ()   # each sentiment model's own score
    agreement: float = 1.0              # 1 = the sentiment models agree, 0 = opposite extremes
    story_count: int = 1                # headlines merged into this event
    rating_override: Optional[float] = None  # set when a broker-rating phrase forces the sign


@dataclass(frozen=True)
class MarketSnapshot:
    """Everything TOM is allowed to know about one stock at one moment."""

    symbol: str
    taken_at: datetime                  # timezone-aware
    price: float
    previous_close: float
    prior_closes: tuple[float, ...]     # daily closes before today, oldest first
    news: tuple[NewsItem, ...]
    market_change_pct: float            # NIFTY 50 change today, in percent
    news_available: bool = True         # False when the news feed failed (not merely quiet)
    news_error: str = ""                # why the feed failed
    prior_dates: tuple[date, ...] = ()  # the trading day of each prior close
    market_known: bool = True           # SIGNFLIP (23 Dec): False when NIFTY could not be read and market_change_pct is a stand-in 0.0

    def change_since(self, moment: Optional[datetime]) -> Optional[float]:
        """Percent move since the last close before ``moment``; None if the dates aren't known."""
        if moment is None or len(self.prior_dates) != len(self.prior_closes):
            return None
        local = moment.astimezone(self.taken_at.tzinfo)
        for day, close in zip(reversed(self.prior_dates), reversed(self.prior_closes)):
            closed_before = day < local.date() or (day == local.date() and (local.hour, local.minute) >= (15, 30))
            if closed_before and close > 0:
                return (self.price / close - 1.0) * 100.0
        return None

    @property
    def day_change_pct(self) -> float:
        """Today's move in percent."""
        if self.previous_close <= 0:
            return 0.0
        return (self.price / self.previous_close - 1.0) * 100.0


@dataclass(frozen=True)
class LensView:
    """One lens's verdict on one stock: action, score, confidence and reasons."""
    lens: str
    action: Action
    score: float          # signed conviction, -1 .. +1 (positive = bullish)
    confidence: float     # 0 .. 1
    reasons: tuple[str, ...]

    def to_dict(self) -> dict:
        """The view as a dict, for the journal."""
        data = asdict(self)
        data["action"] = self.action.value
        data["reasons"] = list(self.reasons)
        return data


@dataclass(frozen=True)
class Decision:
    """TOM's decision on one stock: action, path, confidence, reason and size."""
    action: Action
    path: DecisionPath
    confidence: float
    reason: str
    # BUY: fraction of portfolio value TOM wants to put in. SELL: fraction of the holding.
    size_fraction: float = 0.0

    def to_dict(self) -> dict:
        """The decision as a dict, for the journal."""
        data = asdict(self)
        data["action"] = self.action.value
        data["path"] = self.path.value
        return data


@dataclass(frozen=True)
class GuardVerdict:
    """The risk guard's answer: approved or not, how many shares, and why."""
    approved: bool
    quantity: int
    reason: str

    def to_dict(self) -> dict:
        """The verdict as a dict, for the journal."""
        return asdict(self)


def clamp(value: float, low: float, high: float) -> float:
    """Keep a value between low and high."""
    return max(low, min(high, value))


def sign(value: float) -> int:
    """+1, 0 or -1."""
    return (value > 0) - (value < 0)
