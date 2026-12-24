"""Live market data for TOM, built on QUEST's existing feeds.

* Prices and daily history: ``virtual_trading`` (FYERS -> NSE -> Yahoo chain).
* News:                     ``news_sentiment.get_asset_sentiment`` (Yahoo news,
                             0-100 connection score), re-scored by the three-model
                             sentiment ensemble (``tom.sentiment``); keyword score if all fail.
* Market mood:              NIFTY 50 day change (FYERS live index, Yahoo fallback).

The heavy imports happen inside methods so ``tom`` can be imported, and
tested, without the network.
"""

from __future__ import annotations

import time
from datetime import date, datetime, timezone
from typing import Optional

from tom.engine import IST
from tom.models import MarketSnapshot, NewsItem, clamp
from tom.ratings import rating_phrase_sentiment
from tom.sentiment import EnsembleScore, SentimentEnsemble, shared_ensemble

_MARKET_MOOD_TTL_SECONDS = 60
_NEWS_PER_STOCK = 8


def parse_published(value) -> Optional[datetime]:
    """Turn Yahoo's pubDate (ISO string or epoch seconds) into an aware datetime."""
    if value in (None, ""):
        return None
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        text = str(value).strip().replace("Z", "+00:00")
        parsed = datetime.fromisoformat(text)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except (ValueError, OverflowError, OSError):
        return None


class LiveMarketData:
    """Real prices, history, news and market mood from QUEST's feeds."""
    def __init__(self, scorer: Optional[SentimentEnsemble] = None):
        self._mood: Optional[tuple[float, float]] = None   # (fetched_at, nifty_change_pct)
        self.scorer = scorer or shared_ensemble()

    def price(self, symbol: str) -> Optional[float]:
        """Latest price only, no news (used for the core index ETF)."""
        import virtual_trading
        quote = virtual_trading.get_quote(symbol)
        return float(quote["price"]) if quote and quote.get("price") else None

    def is_open(self, now: datetime) -> bool:
        """Ask nse_live whether the market is open now."""
        import nse_live
        return bool(nse_live.is_market_open())

    def daily_closes(self, symbol: str) -> list[tuple[date, float]]:
        """About 6 months of daily closes from virtual_trading's chart cache."""
        import virtual_trading
        by_day: dict[date, float] = {}
        for point in virtual_trading.get_cached_chart(symbol, "3M"):
            stamp = parse_published(point.get("time"))
            if stamp is not None:
                by_day[stamp.astimezone(IST).date()] = float(point["price"])
        return sorted(by_day.items())

    def snapshot(self, symbol: str, now: datetime) -> Optional[MarketSnapshot]:
        """Price, history, scored news and market mood for one stock right now."""
        import news_sentiment
        import virtual_trading

        quote = virtual_trading.get_quote(symbol)
        if not quote or not quote.get("price"):
            return None

        today = now.astimezone(IST).date()
        history = [(day, close) for day, close in self.daily_closes(symbol) if day < today]
        prior = tuple(close for _day, close in history)

        sentiment = news_sentiment.get_asset_sentiment(f"{symbol}.NS", limit=_NEWS_PER_STOCK)
        # A broken feed is flagged, not hidden: the lenses fall back to strategy rules and
        # say "news feed unavailable" in their reasons, so the journal shows why.
        news_available = not sentiment.get("error")
        articles = sentiment.get("articles", [])
        texts = [" ".join(filter(None, (a.get("title", ""), a.get("summary", "")))) for a in articles]
        ensemble = self.scorer.score(texts) if articles else []
        news = tuple(
            self._news_item(article, ensemble[i] if ensemble else None)
            for i, article in enumerate(articles)
        )

        mood, known = self._market_mood()
        return MarketSnapshot(
            symbol=symbol,
            taken_at=now,
            price=float(quote["price"]),
            previous_close=float(quote.get("previous_close") or quote["price"]),
            prior_closes=prior,
            news=news,
            market_change_pct=mood,
            market_known=known,
            news_available=news_available,
            news_error=str(sentiment.get("error") or "")[:300],
            prior_dates=tuple(day for day, _close in history),
        )

    @staticmethod
    def _news_item(article: dict, scored: Optional[EnsembleScore]) -> NewsItem:
        common = dict(
            title=str(article.get("title", "")),
            relevance=clamp(float(article.get("connection_score", 0)) / 100.0, 0.0, 1.0),
            published_at=parse_published(article.get("date")),
        )
        # A broker-rating phrase ("Strong Sell", "Downgrade") forces the sign, because the
        # models misread rating jargon; the model scores are still kept for the journal.
        override = rating_phrase_sentiment(common["title"])
        if scored is None:      # every model failed: keep news_sentiment's keyword score
            base = clamp(float(article.get("score", 0.0)), -1.0, 1.0)
            return NewsItem(sentiment=override if override is not None else base,
                            rating_override=override, **common)
        return NewsItem(
            sentiment=override if override is not None else clamp(scored.score, -1.0, 1.0),
            scored_by="ensemble",
            model_scores=tuple(sorted(scored.per_model.items())),
            agreement=scored.agreement,
            rating_override=override,
            **common,
        )

    def _market_change_pct(self) -> float:
        return self._market_mood()[0]

    def _market_mood(self) -> tuple[float, bool]:
        """(NIFTY's change today, known). If it cannot be read: (0.0, False): calm for the lenses, but BV1 and the grading
        do not treat a guess as an up day (SIGNFLIP, 23 Dec). Value and flag come from one cache entry, so threads that
        refresh at the same moment can never pair one thread's value with another's flag (review)."""
        cached = self._mood
        if cached and time.time() - cached[0] < _MARKET_MOOD_TTL_SECONDS:
            return cached[1], cached[2]
        change, known = 0.0, False
        try:
            import nse_live
            nifty = nse_live.get_realtime_index_quotes().get("NIFTY 50") or {}
            if nifty.get("chg") is not None:
                change, known = float(nifty["chg"]), True
            else:
                import yfinance as yf
                info = yf.Ticker("^NSEI").fast_info
                last, prev = float(info.last_price), float(info.previous_close)
                if prev and last:
                    change, known = (last / prev - 1.0) * 100.0, True
        except Exception:
            change, known = 0.0, False    # unknown mood counts as calm, never as a made-up number
        self._mood = (time.time(), change, known)
        return change, known
