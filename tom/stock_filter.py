"""The stock funnel: narrow a large pool down to the day's watchlist.

The full design is in ``tom/TODAY.md``. This builds the part that runs on daily
closes — the **morning points filter**. Each stock earns points for a clean
uptrend, a 20-day breakout, strength against NIFTY and an RSI extreme; the top
names become TOM's watchlist for the day, and the cycle only looks at those
(plus whatever TOM already holds).

It is **long-biased** on purpose: TOM never shorts, so a stock earns points for
bullish setups, not for falling hard.

The full funnel runs in two stages:

* **Liquidity cut** (:func:`liquid_universe`): the whole NSE equity list
  (~2,300 symbols) down to the ~500 most tradable, by traded value, EQ-only,
  above a price floor, minus anything on the ASM/GSM restricted list.
* **Points filter** (:func:`score_stock` / :func:`rank_pool`): those ~500 are
  scored on trend, 20-day breakout, strength vs NIFTY, RSI and a **volume
  surge**, and the top 30 become the day's watchlist.

Both stages are fed by ``tom/nse_universe.py`` (one bhavcopy download a day,
accumulated into history). Only the **event** points (scored news) still wait
for a feed. When no universe source is available the engine falls back to
``CANDIDATE_POOL``. The reused signal maths live in ``tom/strategies.py``.
"""

from __future__ import annotations

from dataclasses import dataclass
from statistics import fmean
from typing import Optional, Sequence

from tom.models import clamp
from tom.strategies import breakout, moving_average_trend, rsi

MIN_HISTORY = 30          # closes needed before a stock can be ranked
MOMENTUM_WINDOW = 20      # trading days for the "strength vs NIFTY" comparison
VOLUME_WINDOW = 20        # trading days for the average-volume baseline
WATCHLIST_SIZE = 30       # how many names the funnel hands the cycle (room for up to 11 picks + holdings)
EVENT_SHORTLIST = 60      # how many top names get a news read for the event points (the "deep reads")
LIQUID_SIZE = 500         # how many names survive the liquidity cut
MIN_PRICE = 50.0          # drop penny/illiquid names below this close
MIN_TURNOVER_LACS = 100.0 # and anything that traded less than ₹1 crore (100 lakh) that day
MIN_MEDIAN_TURNOVER_LACS = 500.0  # and anything whose *typical* day is under ₹5 crore (median over the
                                  # stored window) — keeps out names that are only liquid on a pump day

# The points. TODAY.md's design, now complete: trend 20 + breakout 20 + volume 20
# + vs NIFTY 15 + RSI 10 + events 15 = 100.
TREND_POINTS = 20.0
BREAKOUT_POINTS = 20.0
VOLUME_POINTS = 20.0
RELATIVE_POINTS = 15.0
RSI_POINTS = 10.0
EVENT_POINTS = 15.0
FULL_STRENGTH_OUTPERFORMANCE = 0.05   # beating NIFTY by 5% over the window = full relative points
FULL_STRENGTH_VOLUME = 1.0            # today's volume at 2× its average = full volume points
FULL_STRENGTH_EVENT = 0.5             # mean positive (sentiment × relevance) of 0.5 = full event points

# The fallback pool, used only when the NSE universe feed is unreachable. In the
# normal path the funnel ranks the whole market (``tom/nse_universe.py``), not this.
# ~180 liquid NSE names (roughly the NIFTY 200), so even with NSE down the funnel
# still ranks a broad market, not a handful. History for these comes from the
# fallback feed (``tom/history_feed.py``), which carries volume too.
CANDIDATE_POOL: tuple[str, ...] = (
    # mega / large caps
    "RELIANCE", "TCS", "HDFCBANK", "ICICIBANK", "INFY", "SBIN", "BHARTIARTL", "ITC", "LT", "KOTAKBANK",
    "AXISBANK", "BAJFINANCE", "HINDUNILVR", "MARUTI", "SUNPHARMA", "TITAN", "ASIANPAINT", "WIPRO",
    "HCLTECH", "ULTRACEMCO", "NESTLEIND", "BAJAJFINSV", "TATAMOTORS", "TATASTEEL", "POWERGRID", "NTPC",
    "ONGC", "COALINDIA", "ADANIENT", "ADANIPORTS", "JSWSTEEL", "GRASIM", "HINDALCO", "CIPLA", "DRREDDY",
    "TECHM", "BRITANNIA", "HEROMOTOCO", "EICHERMOT", "INDUSINDBK", "APOLLOHOSP", "TATACONSUM", "SBILIFE",
    "HDFCLIFE", "BPCL", "M&M", "LTIM", "ADANIGREEN", "DMART", "BAJAJ-AUTO",
    # banks / NBFC / financials
    "BANKBARODA", "PNB", "CANBK", "UNIONBANK", "IDFCFIRSTB", "FEDERALBNK", "AUBANK", "BANDHANBNK",
    "CHOLAFIN", "SHRIRAMFIN", "MUTHOOTFIN", "BAJAJHLDNG", "PFC", "RECLTD", "LICHSGFIN", "SBICARD",
    "HDFCAMC", "ICICIPRULI", "ICICIGI", "LICI", "IRFC", "IEX", "BSE", "CDSL", "ANGELONE",
    # IT
    "PERSISTENT", "COFORGE", "MPHASIS", "LTTS", "OFSS", "TATAELXSI",
    # auto and ancillaries
    "TVSMOTOR", "ASHOKLEY", "BHARATFORG", "MOTHERSON", "BOSCHLTD", "BALKRISIND", "MRF", "TIINDIA",
    "SONACOMS", "EXIDEIND",
    # pharma and health
    "DIVISLAB", "TORNTPHARM", "ZYDUSLIFE", "LUPIN", "AUROPHARMA", "BIOCON", "ALKEM", "MAXHEALTH",
    "FORTIS", "LAURUSLABS", "IPCALAB", "ABBOTINDIA", "GLENMARK", "MANKIND",
    # FMCG and consumer
    "DABUR", "MARICO", "GODREJCP", "COLPAL", "VBL", "UNITDSPR", "PGHH", "EMAMILTD", "JUBLFOOD", "RADICO",
    # industrials, chemicals, capital goods
    "SIEMENS", "ABB", "BEL", "HAL", "BHEL", "CUMMINSIND", "THERMAX", "SRF", "PIIND", "AARTIIND",
    "DEEPAKNTR", "UPL", "PIDILITIND", "ASTRAL", "SUPREMEIND", "POLYCAB", "HAVELLS", "VOLTAS",
    "CROMPTON", "DIXON", "KEI", "LINDEINDIA",
    # metals and energy
    "VEDL", "SAIL", "NMDC", "JINDALSTEL", "JSWENERGY", "TATAPOWER", "ADANIPOWER", "ADANIENSOL", "NHPC",
    "SJVN", "IOC", "GAIL", "PETRONET", "IGL", "MGL", "OIL", "TATACHEM", "HINDPETRO",
    # cement and realty
    "AMBUJACEM", "ACC", "SHREECEM", "DALBHARAT", "JKCEMENT", "RAMCOCEM", "DLF", "GODREJPROP",
    "OBEROIRLTY", "PRESTIGE", "PHOENIXLTD", "LODHA",
    # consumer, retail, platforms, other
    "TRENT", "PAGEIND", "NAUKRI", "ETERNAL", "NYKAA", "PAYTM", "POLICYBZR", "IRCTC", "INDIGO",
    "INDHOTEL", "DELHIVERY", "BATAINDIA", "INDUSTOWER", "TATACOMM",
)


@dataclass(frozen=True)
class FilterScore:
    """One stock's place in the funnel: its points and why."""
    symbol: str
    points: float
    reason: str


def window_return(closes: Sequence[float], n: int = MOMENTUM_WINDOW) -> float:
    """Return over the last ``n`` trading days (0 if there isn't enough history)."""
    if len(closes) <= n or closes[-n - 1] <= 0:
        return 0.0
    return closes[-1] / closes[-n - 1] - 1.0


def news_event_score(items: Sequence[tuple[float, float]]) -> float:
    """A 0–1 funnel score from recent headlines, each a ``(sentiment, relevance)`` pair.

    Long-biased, like the rest of the funnel: only positive sentiment earns points,
    weighted by how clearly the story is about the stock. Returns 0 when there's no
    (positive) news.
    """
    weighted = [max(sentiment, 0.0) * clamp(relevance, 0.0, 1.0) for sentiment, relevance in items]
    if not weighted:
        return 0.0
    return clamp((sum(weighted) / len(weighted)) / FULL_STRENGTH_EVENT, 0.0, 1.0)


def score_stock(history: Sequence[float], price: float, benchmark_return: float = 0.0,
                volumes: Optional[Sequence[float]] = None,
                event_score: Optional[float] = None) -> Optional[FilterScore]:
    """Points for one stock from its closes and the price, or None if too little history.

    ``history`` is past daily closes (oldest first), ``price`` the latest close,
    ``benchmark_return`` NIFTY's return over the same window, ``volumes`` the daily
    traded volumes over the same window when known, and ``event_score`` a 0–1 news
    score (from :func:`news_event_score`) when the name has had a news read.
    """
    if len(history) < MIN_HISTORY or price <= 0:
        return None
    points = 0.0
    why: list[str] = []

    trend = moving_average_trend(price, history)
    if trend is not None and trend.score > 0:
        points += TREND_POINTS * min(trend.score, 1.0)
        why.append("uptrend")

    broke = breakout(price, history)
    if broke is not None and broke.score > 0:
        points += BREAKOUT_POINTS * min(broke.score, 1.0)
        why.append("breakout")

    relative = window_return(list(history) + [price]) - benchmark_return
    if relative > 0:
        points += RELATIVE_POINTS * clamp(relative / FULL_STRENGTH_OUTPERFORMANCE, 0.0, 1.0)
        why.append(f"+{relative:.0%} vs NIFTY")

    strength = rsi(list(history) + [price])
    if strength is not None:
        if strength < 30:
            points += RSI_POINTS * clamp((30 - strength) / 15, 0.0, 1.0)
            why.append(f"oversold {strength:.0f}")
        elif 45 <= strength <= 68:
            points += RSI_POINTS * 0.5 * clamp((strength - 45) / 23, 0.0, 1.0)
            why.append(f"firm {strength:.0f}")

    # Volume surge: today trading above its own recent average confirms the move.
    if volumes is not None and len(volumes) >= VOLUME_WINDOW + 1:
        baseline = fmean(volumes[-VOLUME_WINDOW - 1:-1])
        today = volumes[-1]
        if baseline > 0 and today > baseline:
            points += VOLUME_POINTS * clamp((today / baseline - 1.0) / FULL_STRENGTH_VOLUME, 0.0, 1.0)
            why.append(f"{today / baseline:.1f}x volume")

    # Event points: positive scored news on the name (filled on the funnel's shortlist).
    if event_score is not None and event_score > 0:
        points += EVENT_POINTS * clamp(event_score, 0.0, 1.0)
        why.append("news")

    return FilterScore(symbol="", points=round(points, 2), reason=", ".join(why) or "no signal")


def liquid_universe(latest_rows: dict[str, tuple[float, float, float]],
                    exclude: Optional[set[str]] = None, top_n: int = LIQUID_SIZE,
                    min_price: float = MIN_PRICE, min_turnover: float = MIN_TURNOVER_LACS,
                    median_turnovers: Optional[dict[str, float]] = None,
                    min_median_turnover: float = MIN_MEDIAN_TURNOVER_LACS) -> list[str]:
    """The liquidity cut: the full list down to the ~``top_n`` most tradable names.

    ``latest_rows`` maps each symbol to ``(close, volume, turnover_lacs)`` for the
    latest session (as ``tom/nse_universe.py`` provides it). Names below the price
    or turnover floor, or on the ``exclude`` (ASM/GSM) list, are dropped; the rest
    are ranked by traded value and the top ``top_n`` returned.

    When ``median_turnovers`` is given (each symbol's median daily traded value over
    the stored window), a name must also *typically* trade above ``min_median_turnover``.
    That keeps out stocks that are normally thin and only cleared today's floor because
    a pump spiked a single session — the median ignores the spike. Without the map (the
    fallback pool has no history store) only today's floor applies.
    """
    exclude = exclude or set()
    eligible = [
        (symbol, turnover)
        for symbol, (close, _volume, turnover) in latest_rows.items()
        if symbol not in exclude and close >= min_price and turnover >= min_turnover
        and (median_turnovers is None or median_turnovers.get(symbol, 0.0) >= min_median_turnover)
    ]
    eligible.sort(key=lambda st: st[1], reverse=True)
    return [symbol for symbol, _turnover in eligible[:top_n]]


def rank_pool(closes_by_symbol: dict[str, Sequence[float]], benchmark_return: float = 0.0,
              top_n: int = WATCHLIST_SIZE,
              volumes_by_symbol: Optional[dict[str, Sequence[float]]] = None) -> list[FilterScore]:
    """Rank every stock in the pool by points; return the top ``top_n``, best first.

    Each value in ``closes_by_symbol`` is that stock's daily closes, oldest first,
    with the latest close last; ``volumes_by_symbol`` (optional) carries the same
    for daily volumes, enabling the volume points. A stock with too little history
    is skipped.
    """
    volumes_by_symbol = volumes_by_symbol or {}
    scored: list[FilterScore] = []
    for symbol, closes in closes_by_symbol.items():
        closes = list(closes)
        if len(closes) <= MIN_HISTORY:
            continue
        volumes = volumes_by_symbol.get(symbol)
        result = score_stock(closes[:-1], closes[-1], benchmark_return,
                             volumes=list(volumes) if volumes is not None else None)
        if result is not None:
            scored.append(FilterScore(symbol, result.points, result.reason))
    scored.sort(key=lambda s: (-s.points, s.symbol))      # equal points: by name, never by chance (bug COINFLIP)
    return scored[:top_n]
