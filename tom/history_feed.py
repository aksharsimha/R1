"""Past history that survives NSE being down — the funnel's fallback feed.

When the NSE bhavcopy is unreachable (``tom/nse_universe.py`` can't download it —
common off an Indian IP), the funnel falls back to the curated pool
(``stock_filter.CANDIDATE_POOL``). This module gives that fallback real history
to rank on: daily **closes and volume** for the pool, fetched from Yahoo Finance
(which works where the NSE endpoint doesn't) and **kept on disk**.

Because it's stored (``tom_data/pool_history.json``, a rolling ~70 sessions), the
history is still there even on a day when *both* NSE and Yahoo fail — the funnel
ranks on the last good data rather than going blind. One batched fetch a morning
tops it up.

Same read interface as ``NseUniverse`` (``closes_by_symbol`` / ``volumes_by_symbol``),
so the engine treats the two feeds the same. Degrade-safe throughout: a failed
fetch never raises, it just leaves the store as it was. The fetch is injected, so
the merge/trim/read logic is fully tested offline; only the live Yahoo call isn't.
"""

from __future__ import annotations

import json
import os
from datetime import date
from typing import Callable, Optional

from tom.settings import write_json_atomic

MAX_SESSIONS = 70          # rolling window kept on disk, like the NSE store
LOOKBACK = "4mo"           # how much history a top-up pulls (≥ 50-day SMA + a buffer)
STORE_NAME = "pool_history.json"

# A fetch takes the symbols and returns {symbol: [(iso_date, close, volume), ...]}.
Fetcher = Callable[[tuple[str, ...]], dict]


class HistoryFeed:
    """Disk-cached daily closes + volume for the fallback pool, from Yahoo Finance."""

    def __init__(self, data_dir: str, fetch: Optional[Fetcher] = None, max_sessions: int = MAX_SESSIONS):
        self.path = os.path.join(data_dir, STORE_NAME)
        self.max_sessions = max_sessions
        self._fetch_rows = fetch or self._download
        self._store = self._load()

    # ── store ───────────────────────────────────────────────────────────────

    def _load(self) -> dict:
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict) and "symbols" in data:
                return data
        except (OSError, json.JSONDecodeError):
            pass
        return {"symbols": {}}

    def _save(self) -> None:
        write_json_atomic(self.path, self._store)

    def _trim_symbol(self, days: dict) -> dict:
        keep = sorted(days)[-self.max_sessions:]
        return {d: days[d] for d in keep}

    # ── refresh ───────────────────────────────────────────────────────────────

    def refresh(self, symbols: tuple[str, ...]) -> int:
        """Top up the stored history for ``symbols``; return how many were updated.

        Degrade-safe: if the fetch fails or returns nothing, the store is left
        exactly as it was (so yesterday's history still backs the funnel).
        """
        try:
            fetched = self._fetch_rows(tuple(symbols))
        except Exception:
            fetched = {}
        updated = 0
        for symbol, rows in (fetched or {}).items():
            days = self._store["symbols"].get(symbol, {})
            changed = False
            for iso, close, volume in rows:
                if close and close > 0:
                    days[iso] = [float(close), float(volume or 0.0)]
                    changed = True
            if changed:
                self._store["symbols"][symbol] = self._trim_symbol(days)
                updated += 1
        if updated:
            self._save()
        return updated

    # ── what the funnel reads ──────────────────────────────────────────────────

    def _series(self, index: int, subset: Optional[set[str]]) -> dict[str, list[float]]:
        out: dict[str, list[float]] = {}
        for symbol, days in self._store["symbols"].items():
            if subset is not None and symbol not in subset:
                continue
            seq = [float(days[d][index]) for d in sorted(days)]
            if seq:
                out[symbol] = seq
        return out

    def closes_by_symbol(self, subset: Optional[set[str]] = None) -> dict[str, list[float]]:
        """Each symbol's daily closes over the stored window, oldest first."""
        return self._series(0, subset)

    def volumes_by_symbol(self, subset: Optional[set[str]] = None) -> dict[str, list[float]]:
        """Each symbol's daily volumes over the stored window, oldest first."""
        return self._series(1, subset)

    # ── live fetch (Yahoo Finance; works where the NSE endpoint doesn't) ─────────

    @staticmethod
    def _download(symbols: tuple[str, ...]) -> dict:
        """Daily OHLCV for the pool from Yahoo in one batched call, as (date, close, volume)."""
        import yfinance as yf

        tickers = [f"{s}.NS" for s in symbols]
        data = yf.download(tickers, period=LOOKBACK, interval="1d",
                           group_by="ticker", threads=True, progress=False, auto_adjust=False)
        out: dict[str, list] = {}
        for symbol, ticker in zip(symbols, tickers):
            try:
                frame = data[ticker] if len(tickers) > 1 else data
                closes, volumes = frame["Close"], frame["Volume"]
            except (KeyError, TypeError):
                continue
            rows = []
            for stamp, close in closes.items():
                try:
                    vol = volumes.get(stamp, 0.0)
                    if close == close and close > 0:            # skip NaN / blank days
                        rows.append((stamp.date().isoformat(), float(close), float(vol or 0.0)))
                except (ValueError, TypeError):
                    continue
            if rows:
                out[symbol] = rows
        return out


def default_history_feed(data_dir: str) -> HistoryFeed:
    """The live fallback history feed for ``data_dir`` (fetches from Yahoo Finance)."""
    return HistoryFeed(data_dir)
