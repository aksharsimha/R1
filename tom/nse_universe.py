"""The whole NSE in one download a day: the funnel's full list + volume feed.

The morning funnel needs three things for *every* traded stock, not just a
hand-picked pool: its close, its traded value (for the liquidity cut) and its
volume (for the volume points). NSE publishes all of that for the whole market
in a single file — the **security-wise full bhavcopy** — one CSV per trading
day with a row per symbol.

This module fetches that file and **accumulates it**: each day's rows are
appended to a small rolling store (the last ~70 sessions), so the history the
points filter needs is built from the bhavcopies themselves — no per-symbol
history fetch, ever. The first run seeds the store by pulling the last ~60
sessions; after that it is one download a morning.

Everything here is **degrade-safe**: if NSE can't be reached (it often blocks
non-Indian IPs — this is validated on the server, not the laptop), ``refresh``
keeps whatever is already stored and the funnel falls back to its curated pool.
The parsing and the store are pure and fully tested offline; only the live
download depends on the network.

The reused ranking maths live in ``tom/stock_filter.py``; this file only feeds
it the market.
"""

from __future__ import annotations

import csv
import io
import json
import os
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from statistics import median
from typing import Optional

from tom.market_calendar import is_trading_day
from tom.settings import write_json_atomic

# The security-wise full bhavcopy: SYMBOL, SERIES, …, CLOSE_PRICE, …, TTL_TRD_QNTY,
# TURNOVER_LACS, … — a row per symbol for one session. Dated DDMMYYYY.
BHAVCOPY_URL = "https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{ddmmyyyy}.csv"

MAX_SESSIONS = 70          # rolling window kept on disk (≥ 50-day SMA + a buffer)
SEED_SESSIONS = 60         # how far back the first run reaches to build history
EQ_SERIES = "EQ"           # ordinary rolling-settlement equity only (no BE/BZ/illiquid series)
STORE_NAME = "nse_universe.json"
RESTRICTED_NAME = "nse_restricted.json"   # optional ASM/GSM exclusion list (symbols), best-effort


@dataclass(frozen=True)
class MarketRow:
    """One symbol's numbers for one session, from the bhavcopy."""
    symbol: str
    series: str
    close: float
    volume: float          # shares traded
    turnover: float        # traded value (₹ lakhs) — what the liquidity cut ranks on


def parse_bhavcopy(text: str) -> dict[str, MarketRow]:
    """Parse one day's full bhavcopy CSV into ``{symbol: MarketRow}`` (EQ series only).

    Robust to NSE's leading spaces in headers and fields. A row that can't be
    read as numbers is skipped rather than failing the whole file.
    """
    rows: dict[str, MarketRow] = {}
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        return rows
    keys = {name.strip(): name for name in reader.fieldnames}
    need = ("SYMBOL", "SERIES", "CLOSE_PRICE", "TTL_TRD_QNTY", "TURNOVER_LACS")
    if not all(k in keys for k in need):
        return rows
    for raw in reader:
        try:
            series = (raw[keys["SERIES"]] or "").strip()
            if series != EQ_SERIES:
                continue
            symbol = (raw[keys["SYMBOL"]] or "").strip().upper()
            close = float((raw[keys["CLOSE_PRICE"]] or "").strip())
            volume = float((raw[keys["TTL_TRD_QNTY"]] or "0").strip() or 0)
            turnover = float((raw[keys["TURNOVER_LACS"]] or "0").strip() or 0)
        except (KeyError, ValueError):
            continue
        if symbol and close > 0:
            rows[symbol] = MarketRow(symbol, series, close, volume, turnover)
    return rows


def _recent_trading_days(latest: date, count: int) -> list[date]:
    """The ``count`` most recent trading days up to and including ``latest`` (oldest first)."""
    days: list[date] = []
    day = latest
    while len(days) < count:
        if is_trading_day(day):
            days.append(day)
        day -= timedelta(days=1)
    return list(reversed(days))


SPLIT_RATIO = 0.6   # SPLITFILTER (22 Dec 2026): NSE's daily file is not adjusted; a one-day fall below 60% is a split or bonus


def split_adjusted(closes, volumes=None):
    """(closes, volumes) with every day before a split scaled to today's shares: prices x ratio, volumes / ratio.
    The split day itself counts as flat (its true move is unknown). Stored data is never changed."""
    c = list(closes); v = list(volumes) if volumes is not None else None
    for i in range(len(c) - 1, 0, -1):
        if c[i - 1] > 0 and c[i] / c[i - 1] < SPLIT_RATIO:
            r = c[i] / c[i - 1]
            for j in range(i):
                c[j] *= r
                if v is not None and r > 0:
                    v[j] /= r
    return c, v


class NseUniverse:
    """A rolling store of the NSE full bhavcopy: fetch daily, keep the last ~70 sessions.

    The fetcher is injected (``fetch``) so the whole funnel is testable without
    the network: pass a function ``date -> csv text`` in tests, the live NSE
    download in production.
    """

    def __init__(self, data_dir: str, fetch=None, max_sessions: int = MAX_SESSIONS):
        self.path = os.path.join(data_dir, STORE_NAME)
        self.restricted_path = os.path.join(data_dir, RESTRICTED_NAME)
        self.max_sessions = max_sessions
        self._fetch_text = fetch or self._download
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
        return {"sessions": [], "symbols": {}}

    def _save(self) -> None:
        write_json_atomic(self.path, self._store)

    @property
    def sessions(self) -> list[str]:
        """The session dates held, oldest first (ISO strings)."""
        return list(self._store.get("sessions", []))

    def _trim(self) -> None:
        keep = set(self._store["sessions"][-self.max_sessions:])
        self._store["sessions"] = [s for s in self._store["sessions"] if s in keep]
        for sym in list(self._store["symbols"]):
            days = {d: v for d, v in self._store["symbols"][sym].items() if d in keep}
            if days:
                self._store["symbols"][sym] = days
            else:
                del self._store["symbols"][sym]   # dropped off the back of the window entirely

    def _ingest(self, day: str, rows: dict[str, MarketRow]) -> None:
        if day not in self._store["sessions"]:
            self._store["sessions"].append(day)
            self._store["sessions"].sort()
        for sym, row in rows.items():
            self._store["symbols"].setdefault(sym, {})[day] = [row.close, row.volume, row.turnover]

    # ── refresh ───────────────────────────────────────────────────────────────

    def refresh(self, latest: date, lookback: int = SEED_SESSIONS, max_downloads: int = SEED_SESSIONS) -> int:
        """Make sure the last ``lookback`` trading sessions are stored; download the missing ones.

        Returns how many sessions were newly downloaded. Degrade-safe: a day that
        can't be fetched (network blocked, holiday, file not published yet) is
        skipped, the store keeps everything it already had, and nothing raises.
        """
        wanted = [d.isoformat() for d in _recent_trading_days(latest, lookback)]
        have = set(self._store["sessions"])
        missing = [d for d in wanted if d not in have][:max_downloads]
        fetched = 0
        for iso in missing:
            day = date.fromisoformat(iso)
            try:
                text = self._fetch_text(day)
            except Exception:
                text = None
            if not text:
                continue
            rows = parse_bhavcopy(text)
            if rows:
                self._ingest(iso, rows)
                fetched += 1
        if fetched:
            self._trim()
            self._save()
        return fetched

    # ── what the funnel reads ──────────────────────────────────────────────────

    def latest_rows(self) -> dict[str, tuple[float, float, float]]:
        """The most recent session's numbers per symbol: ``(close, volume, turnover)``."""
        if not self._store["sessions"]:
            return {}
        last = self._store["sessions"][-1]
        out: dict[str, tuple[float, float, float]] = {}
        for sym, days in self._store["symbols"].items():
            row = days.get(last)
            if row:
                out[sym] = (float(row[0]), float(row[1]), float(row[2]))
        return out

    def _series(self, index: int, subset: Optional[set[str]] = None) -> dict[str, list[float]]:
        sessions = self._store["sessions"]
        out: dict[str, list[float]] = {}
        for sym, days in self._store["symbols"].items():
            if subset is not None and sym not in subset:
                continue
            seq = [float(days[s][index]) for s in sessions if s in days]
            if seq:
                out[sym] = seq
        return out

    def closes_by_symbol(self, subset: Optional[set[str]] = None) -> dict[str, list[float]]:
        """Each symbol's daily closes over the stored window, oldest first, adjusted for splits and bonuses (SPLITFILTER)."""
        return {s: split_adjusted(c)[0] for s, c in self._series(0, subset).items()}

    def volumes_by_symbol(self, subset: Optional[set[str]] = None) -> dict[str, list[float]]:
        """Each symbol's daily volumes over the stored window, oldest first, in today's share count (SPLITFILTER)."""
        closes = self._series(0, subset)
        out = {}
        for s, v in self._series(1, subset).items():
            c = closes.get(s)
            out[s] = split_adjusted(c, v)[1] if c and len(c) == len(v) else v
        return out

    def median_turnovers(self, subset: Optional[set[str]] = None) -> dict[str, float]:
        """Each symbol's median daily traded value (₹ lakhs) over the stored window.

        The *typical* liquidity of a name, not a single session's. The liquidity
        cut floors on this so a stock that is normally thin can't qualify just
        because one pump day spiked its turnover — the median shrugs off a spike.
        """
        return {sym: median(seq) for sym, seq in self._series(2, subset).items() if seq}

    def restricted(self) -> set[str]:
        """Symbols to exclude from the liquid list (ASM/GSM), from a local file if present.

        Kept as a simple on-disk list so the exclusion works the moment the list
        exists, without binding the funnel to an NSE endpoint we can't test here.
        Empty when there's no file.
        """
        try:
            with open(self.restricted_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            names = data.get("symbols", data) if isinstance(data, dict) else data
            return {str(s).strip().upper() for s in names}
        except (OSError, json.JSONDecodeError, AttributeError, TypeError):
            return set()

    # ── live download (server only; blocked from most non-Indian IPs) ───────────

    @staticmethod
    def _download(day: date) -> Optional[str]:
        """Fetch one session's full bhavcopy CSV text from NSE, or None if unreachable."""
        import nse_live   # reuse its browser headers and cookie-primed host
        import requests

        url = BHAVCOPY_URL.format(ddmmyyyy=day.strftime("%d%m%Y"))
        session = requests.Session()
        session.headers.update(nse_live.BROWSER_HEADERS)
        try:
            session.get(nse_live.NSE_BASE_URL, timeout=5)   # prime cookies like the quote path does
            resp = session.get(url, timeout=10)
            if resp.status_code == 200 and resp.text and "SYMBOL" in resp.text[:200].upper():
                return resp.text
        except Exception:
            return None
        finally:
            session.close()
        return None


def default_universe(data_dir: str) -> NseUniverse:
    """The live NSE universe store for ``data_dir`` (downloads from NSE)."""
    return NseUniverse(data_dir)
