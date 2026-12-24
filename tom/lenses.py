"""The two lenses TOM looks through before every trade.

Both are deterministic rules for now. Each returns a ``LensView`` with an
action, a signed score, a confidence and plain-English reasons, so the
Reviewer can record *why* a lens said what it said.

When there is news, each lens reads it first. When there is none (a quiet
stock, or the news feed is down), each lens falls back to fixed price
strategies from ``tom.strategies`` so TOM can still trade.
"""

from __future__ import annotations

from datetime import timedelta
from statistics import fmean
from typing import Optional

from tom.events import group_events
from tom.models import Action, LensView, MarketSnapshot, NewsItem, clamp, sign
from tom.settings import TomSettings
from tom.strategies import StrategySignal, breakout, moving_average_trend, rsi_extremes

# Price moves are scaled against this many percent to turn them into -1..+1 scores.
_TREND_SCALE_PCT = 5.0
# A NIFTY day move at least this big (%) means the whole market is herding.
_HERDING_MARKET_PCT = 1.5
# Strategy-only calls (no news) get this much of the confidence a news-backed call would.
_NO_NEWS_CONFIDENCE = 0.8
# When the three sentiment models agree less than this, news-based confidence is cut.
_LOW_AGREEMENT = 0.6
_DISAGREEMENT_FACTOR = 0.8


def usable_news(snapshot: MarketSnapshot, settings: TomSettings) -> list[NewsItem]:
    """News TOM may use: published inside the lookback window and not after the snapshot.

    Items with no timestamp are dropped. Without one there's no way to prove
    TOM saw them before deciding, and that would let future information leak in.
    """
    oldest = snapshot.taken_at - timedelta(hours=settings.news_lookback_hours)
    fresh = [
        item for item in snapshot.news
        if item.published_at is not None and oldest <= item.published_at <= snapshot.taken_at
    ]
    return group_events(snapshot.symbol, fresh)      # one event counts once


def item_sentiment(item: NewsItem, settings: TomSettings) -> float:
    """One story's sentiment under TOM's *current* model weights.

    The raw score of every model is kept on the item, so when the Coach changes
    the 80/10/10 split, the lenses use the new split straight away.
    """
    if item.rating_override is not None:
        return item.rating_override     # a broker rating overrides the models, which misparse it
    if not item.model_scores:
        return item.sentiment
    weights = settings.sentiment_weights
    used = [(weights.get(key, 0.0), value) for key, value in item.model_scores if weights.get(key, 0.0) > 0]
    total = sum(w for w, _ in used)
    if total <= 0:
        return item.sentiment
    return clamp(sum(w * v for w, v in used) / total, -1.0, 1.0)


def news_signal(items: list[NewsItem], settings: TomSettings) -> float:
    """Relevance-weighted average sentiment, -1..+1 (0 when there is nothing relevant)."""
    total_weight = sum(item.relevance for item in items)
    if total_weight <= 0:
        return 0.0
    return clamp(sum(item_sentiment(item, settings) * item.relevance for item in items) / total_weight, -1.0, 1.0)


def sentiment_check(items: list[NewsItem]) -> tuple[float, Optional[str]]:
    """What the three sentiment models say together: (confidence multiplier, reason).

    Agreement is averaged across stories, weighted by relevance. Below
    ``_LOW_AGREEMENT`` the lens's confidence is cut, because the models
    can't agree on what the news means.
    """
    scored = [item for item in items if item.model_scores]
    if not scored:
        return 1.0, None
    weights = [item.relevance or 0.01 for item in scored]
    agreement = sum(w * item.agreement for w, item in zip(weights, scored)) / sum(weights)
    per_model: dict[str, list[float]] = {}
    for item in scored:
        for key, value in item.model_scores:
            per_model.setdefault(key, []).append(value)
    breakdown = ", ".join(f"{key} {fmean(values):+.2f}" for key, values in sorted(per_model.items()))
    if len(per_model) < 3:
        breakdown += f" (only {len(per_model)} of 3 models ran)"
    if agreement < _LOW_AGREEMENT:
        return _DISAGREEMENT_FACTOR, f"Sentiment models disagree ({agreement:.0%} agreement): {breakdown}"
    return 1.0, f"Sentiment models agree ({agreement:.0%}): {breakdown}"


def _stories(items: list[NewsItem]) -> str:
    headlines = sum(item.story_count for item in items)
    return f"{len(items)} recent events ({headlines} headlines)"


def move_since_news(snapshot: MarketSnapshot, items: list[NewsItem], news: float) -> tuple[float, str]:
    """How far the price has moved since the news it's judged against first broke.

    Uses the earliest event that points the same way as the overall news. Without
    price dates, it falls back to today's move.
    """
    same_way = [i.published_at for i in items if i.published_at and sign(i.sentiment) == sign(news)
                and abs(i.sentiment) >= 0.3]
    moved = snapshot.change_since(min(same_way)) if same_way else None
    if moved is None:
        return snapshot.day_change_pct, "today"
    return moved, f"since the news broke on {min(same_way).astimezone(snapshot.taken_at.tzinfo):%d %b}"


def _no_news_reason(snapshot: MarketSnapshot) -> str:
    if not snapshot.news_available:
        return "News feed unavailable; using strategy rules only"
    return "No recent news; using strategy rules only"


def _action_for(score: float, threshold: float) -> Action:
    if score >= threshold:
        return Action.BUY
    if score <= -threshold:
        return Action.SELL
    return Action.HOLD


def _strength(score: float, settings: TomSettings) -> float:
    """Confidence from score size alone: full confidence at twice the action threshold."""
    return min(1.0, abs(score) / max(settings.act_threshold * 2, 1e-9))


def _agreement(signals: list[StrategySignal], score: float) -> float:
    """Share of the non-neutral strategy signals that point the same way as the final score."""
    voting = [s for s in signals if s.score != 0]
    if not voting or score == 0:
        return 0.0
    return sum(1 for s in voting if sign(s.score) == sign(score)) / len(voting)


class ClassicalLens:
    """What *should* happen to the price? News impact plus price trend and breakout rules."""

    name = "classical"

    def evaluate(self, snapshot: MarketSnapshot, settings: TomSettings) -> LensView:
        """Score one stock from news, trend and breakout (strategy rules alone if there's no news)."""
        items = usable_news(snapshot, settings)
        trend, trend_reason = self._short_trend(snapshot)
        signals = [s for s in (moving_average_trend(snapshot.price, snapshot.prior_closes),
                               breakout(snapshot.price, snapshot.prior_closes)) if s is not None]
        technical_parts = [trend] + [s.score for s in signals]
        technical = fmean(technical_parts) if technical_parts else 0.0
        reasons = [trend_reason] + [s.reason for s in signals]

        if items:
            news = news_signal(items, settings)
            score = settings.news_weight * news + (1.0 - settings.news_weight) * technical
            confidence = _strength(score, settings)
            reasons.insert(0, f"{_stories(items)}, weighted sentiment {news:+.2f}")
            factor, model_reason = sentiment_check(items)
            confidence *= factor
            if model_reason:
                reasons.insert(1, model_reason)
            if sign(news) != 0 and sign(news) != sign(technical):
                confidence *= 0.6
                reasons.append("News and price strategies point in opposite directions")
        else:
            score = technical
            confidence = _strength(score, settings) * _NO_NEWS_CONFIDENCE * max(_agreement(signals, score), 0.5)
            reasons.insert(0, _no_news_reason(snapshot))

        return LensView(self.name, _action_for(score, settings.act_threshold),
                        round(clamp(score, -1, 1), 4), round(clamp(confidence, 0, 1), 4), tuple(reasons))

    @staticmethod
    def _short_trend(snapshot: MarketSnapshot) -> tuple[float, str]:
        closes = snapshot.prior_closes
        if len(closes) < 20:
            return 0.0, "Not enough price history for a trend"
        sma20 = fmean(closes[-20:])
        vs_sma_pct = (snapshot.price / sma20 - 1.0) * 100.0
        five_day_pct = (snapshot.price / closes[-5] - 1.0) * 100.0
        trend = clamp((0.6 * vs_sma_pct + 0.4 * five_day_pct) / _TREND_SCALE_PCT, -1.0, 1.0)
        return trend, f"Price {vs_sma_pct:+.1f}% vs 20-day average, {five_day_pct:+.1f}% over 5 days"


class BehaviouralLens:
    """How is the crowd likely to *misprice* the stock?

    * Overreaction: a very large one-day move tends to partly reverse -> lean against it.
    * Underreaction: strong news the price hasn't followed tends to drift in -> follow the news.
    * No news: RSI extremes show crowd panic (buy) or euphoria (sell).
    * Herding: when the whole market is swinging hard, every call is less reliable.
    """

    name = "behavioural"

    def evaluate(self, snapshot: MarketSnapshot, settings: TomSettings) -> LensView:
        """Score one stock from overreaction, underreaction, RSI extremes and herding."""
        items = usable_news(snapshot, settings)
        news = news_signal(items, settings)
        move = snapshot.day_change_pct
        since, since_label = move_since_news(snapshot, items, news)
        reasons: list[str] = []

        if abs(move) >= settings.overreaction_pct:
            excess = (abs(move) - settings.overreaction_pct) / settings.overreaction_pct
            score = -sign(move) * clamp(0.3 + excess, 0.0, 1.0)
            confidence = clamp(0.4 + 0.3 * excess, 0.0, 0.8)   # fading a move is risky; never fully sure
            reasons.append(f"Moved {move:+.1f}% today: likely overreaction, expect a partial reversal")
        elif items and abs(news) >= 0.3 and (abs(since) < settings.underreaction_pct or sign(since) == -sign(news)):
            score = news
            factor, model_reason = sentiment_check(items)
            confidence = clamp(abs(news), 0.0, 1.0) * factor
            reasons.append(f"News {news:+.2f} but price only {since:+.1f}% {since_label}: likely underreaction, expect drift")
            if model_reason:
                reasons.append(model_reason)
        elif not items:
            reasons.append(_no_news_reason(snapshot))
            signal = rsi_extremes(snapshot.price, snapshot.prior_closes)
            score = signal.score if signal else 0.0
            confidence = clamp(0.35 + 0.4 * abs(score), 0.0, 0.75) if score else 0.0
            reasons.append(signal.reason if signal else "Not enough price history for RSI")
        elif abs(news) < 0.3:
            score = 0.0
            confidence = 0.0
            reasons.append(f"News is too mild ({news:+.2f}) to expect a crowd mistake")
        else:
            score = 0.0
            confidence = 0.0
            reasons.append(f"Price already reflects the news ({since:+.1f}% {since_label}); no crowd mistake to exploit")

        if abs(snapshot.market_change_pct) >= _HERDING_MARKET_PCT:
            confidence *= 0.7
            mood = "euphoric" if snapshot.market_change_pct > 0 else "fearful"
            reasons.append(f"Market is {mood} (NIFTY {snapshot.market_change_pct:+.1f}%): herding, lower confidence")

        return LensView(self.name, _action_for(score, settings.act_threshold),
                        round(clamp(score, -1, 1), 4), round(clamp(confidence, 0, 1), 4), tuple(reasons))
