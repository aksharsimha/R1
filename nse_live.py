"""
NSE / Indian Market Live Price Fetcher
======================================
Fetches real-time stock and ETF prices for Indian equities (NSE/BSE)
with sub-second latency and zero delays (vs yfinance's ~15-minute delay).

Architecture:
- Tier 0: FYERS broker API (fyers_feed.py) — live socket ticks + REST quotes,
  used whenever credentials and today's token are present
- Primary Tier: Direct Real-Time Market Feed (Google Finance Real-Time + BSE India Live API)
- Fallback Tier 1: NSE India Direct API (rate-limited, session-managed)
- Fallback Tier 2: Yahoo Finance fast_info
- Fallback Tier 3: Disk-backed persistent cache (price_cache.json), only after hours and only a closing price
- Market Hours Detection: 9:15 AM – 3:30 PM IST (Mon–Fri, excluding NSE holidays)
- Short TTL in-memory caching (15s) to eliminate redundant queries

Built for QUEST.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
import threading
import warnings
from datetime import datetime, date, timedelta
from typing import Dict, List, Optional, Tuple

import requests
from bs4 import BeautifulSoup
import pytz

try:
    import yfinance as yf
except ImportError:
    yf = None

try:
    import fyers_feed
except Exception:
    fyers_feed = None

warnings.filterwarnings("ignore")

# =====================================================================
# Constants
# =====================================================================
IST = pytz.timezone("Asia/Kolkata")

NSE_BASE_URL = "https://www.nseindia.com"
NSE_QUOTE_URL = f"{NSE_BASE_URL}/api/quote-equity"

# Browser-like headers to avoid blocks
BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/125.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate, br",
    "Connection": "keep-alive",
}

# Rate limiting: minimum gap between NSE requests (seconds)
MIN_REQUEST_GAP = 0.25

# Special symbol mappings (e.g. REITs or tickers that differ across exchanges)
SYMBOL_ALIASES = {
    "NXST": {"gf": ["NXST:NSE", "NXST:BOM", "543913:BOM"], "bse": "543913"},
    "NXST.NS": {"gf": ["NXST:NSE", "NXST:BOM", "543913:BOM"], "bse": "543913"},
    "NXST.BO": {"gf": ["NXST:NSE", "NXST:BOM", "543913:BOM"], "bse": "543913"},
    "ETERNAL": {"gf": ["ETERNAL:NSE", "ETERNAL:BOM"], "bse": "543320"},
    "ETERNAL.NS": {"gf": ["ETERNAL:NSE", "ETERNAL:BOM"], "bse": "543320"},
    "SILVERBEES": {"gf": ["SILVERBEES:NSE", "SILVERBEES:BOM"], "bse": "533100"},
    "SILVERBEES.NS": {"gf": ["SILVERBEES:NSE", "SILVERBEES:BOM"], "bse": "533100"},
    "MON100": {"gf": ["MON100:NSE", "MON100:BOM"]},
    "MON100.NS": {"gf": ["MON100:NSE", "MON100:BOM"]},
}

# For tickers that are listed on BSE (.BO) but have a more accurate NSE (.NS) feed on Yahoo Finance,
# map them here so _yf_closing_price() uses the NSE settlement price (same as Groww/Zerodha).
YF_TICKER_OVERRIDES = {
    # Add BSE-to-NSE overrides here if a BSE ticker's post-market tick differs from the NSE close
}

# Manual after-hours prices, used only when FYERS is unavailable. Keep empty
# unless a feed is known to be wrong: a pinned price goes stale the next day
# (NXST was frozen at ₹167.28 from Sep 2026 while it traded near ₹158).
SETTLEMENT_PRICE_OVERRIDES: Dict[str, float] = {}

# Known BSE scrip codes for top Indian equities (for instant BSE fallback)
BSE_SCRIP_CODES = {
    "RELIANCE": "500325",
    "TATASTEEL": "500470",
    "RECLTD": "532955",
    "JIOFIN": "543940",
    "COALINDIA": "533278",
    "IRCTC": "542830",
    "BEL": "500049",
    "HDFCBANK": "500180",
    "ICICIBANK": "532174",
    "INFY": "500209",
    "TCS": "532540",
    "SBIN": "500112",
    "BHARTIARTL": "532454",
    "ITC": "500875",
    "LT": "500510",
    "AXISBANK": "532215",
    "KOTAKBANK": "500247",
    "WIPRO": "507685",
    "HCLTECH": "532281",
    "NXST": "543913",
}

# NSE trading holidays (offline fallback)
NSE_HOLIDAYS_FALLBACK = {
    "2026-01-26": "Republic Day",
    "2026-02-15": "Maha Shivaratri",
    "2026-03-04": "Holi",
    "2026-03-21": "Eid-Ul-Fitr (Ramzan Id)",
    "2026-03-26": "Ram Navami",
    "2026-04-01": "Annual Bank Closing",
    "2026-04-03": "Good Friday",
    "2026-04-14": "Dr. Ambedkar Jayanti",
    "2026-05-01": "Maharashtra Day",
    "2026-05-28": "Bakri Id",
    "2026-06-26": "Muharram",
    "2026-08-15": "Independence Day",
    "2026-09-04": "Ganesh Chaturthi",
    "2026-10-02": "Mahatma Gandhi Jayanti",
    "2026-10-20": "Dussehra",
    "2026-11-08": "Diwali Laxmi Pujan",
    "2026-11-10": "Diwali Balipratipada",
    "2026-11-24": "Guru Nanak Jayanti",
    "2026-12-25": "Christmas",
}

# Holiday auto-fetch config
NSE_HOLIDAY_URL = f"{NSE_BASE_URL}/api/holiday-master"
HOLIDAY_CACHE_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "nse_holidays.json"
)
HOLIDAY_REFRESH_SECS = 7 * 86400  # refresh weekly

# Cache TTL for live prices (seconds)
LIVE_CACHE_TTL = 15

# STOPCLOCK (16 Dec 2026): an old price is no price.
YF_MAX_AGE = 20 * 60        # Yahoo runs up to ~15 minutes late; a last trade older than this is refused while the market trades
CLOSE_WINDOW = 5 * 60       # after hours, a stored price counts as the close only if taken this near to it (or later)

# Session cookie lifetime
SESSION_MAX_AGE = 120


# =====================================================================
# NSE Session Manager (thread-safe singleton)
# =====================================================================
class _NSESession:
    """Manages a requests.Session for direct NSE requests."""

    def __init__(self):
        self._session: Optional[requests.Session] = None
        self._last_cookie_time: float = 0
        self._last_request_time: float = 0
        self._lock = threading.Lock()

    def _init_session(self) -> requests.Session:
        sess = requests.Session()
        sess.headers.update(BROWSER_HEADERS)
        try:
            resp = sess.get(NSE_BASE_URL, timeout=5, allow_redirects=True)
            if resp.status_code == 200:
                self._last_cookie_time = time.time()
        except Exception:
            pass
        return sess

    def _ensure_session(self):
        now = time.time()
        if (
            self._session is None
            or (now - self._last_cookie_time) > SESSION_MAX_AGE
        ):
            self._session = self._init_session()

    def _rate_limit(self):
        now = time.time()
        elapsed = now - self._last_request_time
        if elapsed < MIN_REQUEST_GAP:
            time.sleep(MIN_REQUEST_GAP - elapsed)
        self._last_request_time = time.time()

    def get(self, url: str, params: dict = None, retries: int = 0) -> dict:
        with self._lock:
            self._ensure_session()
            self._rate_limit()
            resp = self._session.get(
                url,
                params=params,
                timeout=3,
                allow_redirects=True,
            )
            resp.raise_for_status()
            return resp.json()

    def close(self):
        if self._session:
            self._session.close()
            self._session = None


_nse_session = _NSESession()


# =====================================================================
# In-Memory Price Cache
# =====================================================================
class _PriceCache:
    """Simple TTL cache for live prices."""

    def __init__(self, ttl: int = LIVE_CACHE_TTL):
        self._cache: Dict[str, Tuple[float, float]] = {}  # symbol -> (price, timestamp)
        self._ttl = ttl
        self._lock = threading.Lock()

    def get(self, symbol: str) -> Optional[float]:
        with self._lock:
            if symbol in self._cache:
                price, ts = self._cache[symbol]
                if (time.time() - ts) < self._ttl:
                    return price
                del self._cache[symbol]
        return None

    def set(self, symbol: str, price: float):
        with self._lock:
            self._cache[symbol] = (price, time.time())

    def drop(self, symbol: str):
        """Forget one symbol's price."""
        with self._lock:
            self._cache.pop(symbol, None)

    def clear(self):
        with self._lock:
            self._cache.clear()


_price_cache = _PriceCache()
_cache_src: Dict[str, str] = {}      # where each memory-cached price came from (for an honest label)


# =====================================================================
# Persistent Price Store (disk-backed last-known-good prices)
# =====================================================================
class _PersistentPriceStore:
    """Disk-backed cache of the last successfully fetched price per symbol."""

    def __init__(self, path: str = None, max_age: int = 86400):
        if path is None:
            path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "price_cache.json")
        self._path = path
        self._max_age = max_age  # default: 24h
        self._lock = threading.Lock()
        self._data: Dict[str, Dict[str, float]] = {}
        self._load()

    def _load(self):
        try:
            with open(self._path, "r", encoding="utf-8") as f:
                self._data = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            self._data = {}

    def _flush(self):
        try:
            tmp = self._path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._data, f)
            os.replace(tmp, self._path)
        except OSError:
            pass

    # Live pages price ~20 symbols every few seconds; rewriting the whole file
    # on each one meant ~13 writes/s into a OneDrive-synced folder. Keep every
    # update in memory and write the file at most this often.
    FLUSH_INTERVAL = 30  # seconds

    def set(self, symbol: str, price: float, ts: Optional[float] = None):
        """Store a price with the time it was taken (``ts``; default now), never a later one."""
        with self._lock:
            now = time.time()
            self._data[symbol] = {"price": float(price), "ts": ts or now}
            if now - getattr(self, "_last_flush", 0.0) >= self.FLUSH_INTERVAL:
                self._flush()
                self._last_flush = now

    def get(self, symbol: str, since: float = 0.0) -> Optional[float]:
        """The stored price, if under a day old and taken at or after ``since`` (epoch)."""
        with self._lock:
            entry = self._data.get(symbol)
            if not entry:
                return None
            if (time.time() - entry.get("ts", 0)) > self._max_age or entry.get("ts", 0) < since:
                return None
            return entry.get("price")

    def drop(self, symbol: str):
        """Forget one symbol's price."""
        with self._lock:
            self._data.pop(symbol, None)


_persistent_store = _PersistentPriceStore()


# =====================================================================
# Circuit Breaker
# =====================================================================
class _CircuitBreaker:
    def __init__(self, threshold: int = 5, cooldown: int = 180):
        self._threshold = threshold
        self._cooldown = cooldown
        self._failures = 0
        self._opened_at: float = 0.0
        self._lock = threading.Lock()

    def allow(self) -> bool:
        with self._lock:
            if self._failures < self._threshold:
                return True
            if (time.time() - self._opened_at) >= self._cooldown:
                self._failures = self._threshold - 1
                return True
            return False

    def record_success(self):
        with self._lock:
            self._failures = 0
            self._opened_at = 0.0

    def record_failure(self):
        with self._lock:
            self._failures += 1
            if self._failures >= self._threshold and self._opened_at == 0.0:
                self._opened_at = time.time()

    @property
    def is_open(self) -> bool:
        with self._lock:
            return self._failures >= self._threshold


_circuit_breaker = _CircuitBreaker()


# =====================================================================
# Holiday Calendar (auto-fetched from NSE, cached to disk)
# =====================================================================
class _HolidayCalendar:
    def __init__(self):
        self._lock = threading.Lock()
        self._holidays: Dict[str, str] = {}
        self._fetched_at: float = 0.0
        self._loaded = False

    def _load(self):
        try:
            with open(HOLIDAY_CACHE_FILE, "r", encoding="utf-8") as f:
                blob = json.load(f)
            self._holidays = dict(blob.get("holidays", {}))
            self._fetched_at = float(blob.get("fetched_at", 0))
        except (FileNotFoundError, json.JSONDecodeError, OSError, ValueError):
            self._holidays = {}
            self._fetched_at = 0.0
        if not self._holidays:
            self._holidays = dict(NSE_HOLIDAYS_FALLBACK)
        self._loaded = True

    def _save(self):
        try:
            tmp = HOLIDAY_CACHE_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"fetched_at": self._fetched_at,
                           "holidays": self._holidays}, f, indent=2)
            os.replace(tmp, HOLIDAY_CACHE_FILE)
        except OSError:
            pass

    def _ensure_loaded(self):
        if not self._loaded:
            with self._lock:
                if not self._loaded:
                    self._load()

    def refresh(self, force: bool = False) -> bool:
        self._ensure_loaded()
        if not force and (time.time() - self._fetched_at) < HOLIDAY_REFRESH_SECS:
            return False
        try:
            data = _nse_session.get(NSE_HOLIDAY_URL, params={"type": "trading"}, retries=0)
            segment = data.get("CM") or []
            parsed: Dict[str, str] = {}
            for item in segment:
                td = item.get("tradingDate")
                if not td:
                    continue
                try:
                    d = datetime.strptime(td, "%d-%b-%Y").date()
                except ValueError:
                    continue
                parsed[d.strftime("%Y-%m-%d")] = (
                    item.get("description") or "Trading Holiday"
                ).strip()
            if parsed:
                with self._lock:
                    self._holidays = parsed
                    self._fetched_at = time.time()
                    self._save()
                return True
        except Exception:
            pass
        return False

    def is_holiday(self, d: date) -> bool:
        self._ensure_loaded()
        return d.strftime("%Y-%m-%d") in self._holidays

    def all_holidays(self) -> Dict[str, str]:
        self._ensure_loaded()
        with self._lock:
            return dict(self._holidays)


_holiday_calendar = _HolidayCalendar()


def is_nse_holiday(d: date) -> bool:
    return _holiday_calendar.is_holiday(d)


def refresh_holiday_calendar(force: bool = False) -> bool:
    return _holiday_calendar.refresh(force=force)


def get_holiday_calendar() -> Dict[str, str]:
    return _holiday_calendar.all_holidays()


# =====================================================================
# Helper: Convert Yahoo ticker to clean symbol
# =====================================================================
def _yahoo_to_nse(ticker: str) -> str:
    """Convert Yahoo Finance ticker format to clean plain symbol.
    
    Examples:
        'TATASTEEL.NS' -> 'TATASTEEL'
        'RECLTD.BO'    -> 'RECLTD'
        'NXST.NS'      -> 'NXST'
        '^NSEI'        -> '' (Index)
    """
    if not ticker or ticker.startswith("^"):
        return ""
    for suffix in (".NS", ".BO", ".ns", ".bo"):
        if ticker.endswith(suffix):
            return ticker[:-len(suffix)]
    return ticker


# =====================================================================
# Market Hours Detection
# =====================================================================
def is_market_open() -> bool:
    """Check if NSE/BSE is currently open (9:15 AM – 3:30 PM IST, Mon–Fri)."""
    now = datetime.now(IST)
    if now.weekday() >= 5:  # Weekend
        return False
    if is_nse_holiday(now.date()):
        return False
    market_open = now.replace(hour=9, minute=15, second=0, microsecond=0)
    market_close = now.replace(hour=15, minute=30, second=0, microsecond=0)
    return market_open <= now <= market_close


def get_market_status() -> str:
    """Return a human-readable market status string."""
    now = datetime.now(IST)
    if now.weekday() >= 5:
        return "Weekend — Market Closed"
    if is_nse_holiday(now.date()):
        return "Holiday — Market Closed"

    pre_open = now.replace(hour=9, minute=0, second=0, microsecond=0)
    market_open = now.replace(hour=9, minute=15, second=0, microsecond=0)
    market_close = now.replace(hour=15, minute=30, second=0, microsecond=0)
    post_close = now.replace(hour=16, minute=0, second=0, microsecond=0)

    if pre_open <= now < market_open:
        return "Pre-Open Session"
    elif market_open <= now <= market_close:
        return "Market Open"
    elif market_close < now <= post_close:
        return "Post-Closing Session"
    elif now > post_close:
        return "Market Closed (After Hours)"
    else:
        return "Market Closed (Pre-Market)"


def latest_session_date(now: Optional[datetime] = None) -> date:
    """The most recent trading day whose session has started (IST).

    Today once the market has opened on a trading day; otherwise the previous
    trading day. A daily close older than this is stale.
    """
    now = now or datetime.now(IST)
    d = now.date()
    opened = now.replace(hour=9, minute=15, second=0, microsecond=0)
    if d.weekday() < 5 and not is_nse_holiday(d) and now >= opened:
        return d
    d -= timedelta(days=1)
    while d.weekday() >= 5 or is_nse_holiday(d):
        d -= timedelta(days=1)
    return d


def market_clock(now: Optional[float] = None) -> float:
    """Epoch of now while the market trades, else of its last close: a price's age is counted in market time."""
    now = time.time() if now is None else now
    day = latest_session_date(datetime.fromtimestamp(now, IST))
    return min(now, IST.localize(datetime(day.year, day.month, day.day, 15, 30)).timestamp())


# =====================================================================
# Real-Time Price Fetchers (Google Finance & BSE)
# =====================================================================
def _extract_google_finance_price(html_text: str) -> Optional[float]:
    """Parse live stock price from Google Finance HTML."""
    try:
        soup = BeautifulSoup(html_text, "html.parser")
        # Primary price element on Google Finance instrument quote pages
        for sel in ["div.YMlKec.fxKbKc", "div.N6SYTe"]:
            el = soup.select_one(sel)
            if el and el.text:
                cleaned = re.sub(r"[^\d.]", "", el.text)
                try:
                    val = float(cleaned)
                    if val > 0:
                        return val
                except ValueError:
                    pass

        # No whole-page ₹-regex fallback here on purpose. It matched the FIRST ₹ price
        # anywhere in the HTML -- often a "related / most active" stock in a shared
        # sidebar -- so whenever Google's hashed price class names rotated and the
        # selectors above missed, it returned a DIFFERENT stock's price. That is how the
        # same wrong value (e.g. 2830.79) leaked onto ICICIBANK and GROWW at once.
        # Returning None lets get_nse_live_price fall through to the BSE/NSE sources;
        # no price is far safer than a confident wrong one for a trading feed.
    except Exception:
        pass
    return None


log = logging.getLogger(__name__)
GOOGLE_PAUSE = 30 * 60      # Google refused us or showed its robot check: leave it alone this long
_google_quiet_until = 0.0


def _google_refuses(resp) -> bool:
    """Is this Google's refusal or robot check instead of a price page? Then stop asking for a while; never work around it."""
    global _google_quiet_until
    if resp.status_code != 429 and "/sgsync" not in str(resp.url) and "/sorry/" not in str(resp.url):
        return False
    _google_quiet_until = time.time() + GOOGLE_PAUSE
    log.warning("Google Finance refuses price requests; not asking again for %d minutes, Yahoo is used", GOOGLE_PAUSE // 60)
    return True


def _fetch_google_finance_price(symbol: str) -> Optional[float]:
    """Fetch real-time stock price from Google Finance."""
    if time.time() < _google_quiet_until:
        return None
    clean_sym = _yahoo_to_nse(symbol).upper()
    if not clean_sym:
        return None

    # Check symbol aliases
    queries = []
    if symbol in SYMBOL_ALIASES:
        queries.extend(SYMBOL_ALIASES[symbol].get("gf", []))
    elif clean_sym in SYMBOL_ALIASES:
        queries.extend(SYMBOL_ALIASES[clean_sym].get("gf", []))

    # Standard exchange queries
    queries.extend([f"{clean_sym}:NSE", f"{clean_sym}:BOM"])

    for q in dict.fromkeys(queries):
        url = f"https://www.google.com/finance/quote/{q}"
        try:
            resp = requests.get(
                url,
                headers=BROWSER_HEADERS,
                timeout=3.5,
            )
            if _google_refuses(resp):
                return None
            if resp.status_code == 200:
                price = _extract_google_finance_price(resp.text)
                if price is not None and price > 0:
                    return price
        except Exception:
            continue
    return None


def _fetch_bse_live_price(symbol: str) -> Optional[float]:
    """Fetch real-time price from BSE official API."""
    clean_sym = _yahoo_to_nse(symbol).upper()
    scrip_code = None

    if symbol in SYMBOL_ALIASES and "bse" in SYMBOL_ALIASES[symbol]:
        scrip_code = SYMBOL_ALIASES[symbol]["bse"]
    elif clean_sym in SYMBOL_ALIASES and "bse" in SYMBOL_ALIASES[clean_sym]:
        scrip_code = SYMBOL_ALIASES[clean_sym]["bse"]
    elif clean_sym in BSE_SCRIP_CODES:
        scrip_code = BSE_SCRIP_CODES[clean_sym]

    if not scrip_code:
        return None

    url = f"https://api.bseindia.com/BseIndiaAPI/api/getScripHeaderData/w?Debtflag=&scripcode={scrip_code}&seriesid="
    try:
        resp = requests.get(
            url,
            headers={
                "User-Agent": BROWSER_HEADERS["User-Agent"],
                "Referer": "https://www.bseindia.com/",
                "Accept": "application/json, text/plain, */*",
            },
            timeout=3.0,
        )
        if resp.status_code == 200:
            data = resp.json()
            ltp_str = data.get("CurrRate", {}).get("LTP")
            if ltp_str:
                return float(str(ltp_str).replace(",", ""))
    except Exception:
        pass
    return None


def _fetch_nse_direct_price(symbol: str) -> Optional[float]:
    """Attempt direct quote from NSE India (if session/cookies permit)."""
    clean_sym = _yahoo_to_nse(symbol).upper()
    if not clean_sym or not _circuit_breaker.allow():
        return None

    try:
        data = _nse_session.get(
            NSE_QUOTE_URL,
            params={"symbol": clean_sym},
        )
        price_info = data.get("priceInfo", {})
        ltp = price_info.get("lastPrice")
        if ltp is not None:
            val = float(ltp)
            _circuit_breaker.record_success()
            return val
        _circuit_breaker.record_failure()
    except Exception:
        _circuit_breaker.record_failure()
    return None


# A source that keeps answering nothing (robot check, blocked, page changed) costs seconds per stock on
# every load. After a few misses in a row it is tried on a stock it must know: if that fails too, the source
# is left alone for a while and the next one is used. A stock it simply doesn't list never pauses it.
SOURCE_PAUSE = 180       # seconds
SOURCE_MISSES = 3        # misses in a row before the source itself is tested
SOURCE_TEST_SYMBOL = "RELIANCE.NS"
_source_lock = threading.Lock()
_source_misses: Dict[object, int] = {}      # source, or (source, symbol) -> misses in a row
_source_quiet: Dict[object, float] = {}     # source, or (source, symbol) -> paused until


def _ask_source(fetch, symbol: str, test_symbol: str = SOURCE_TEST_SYMBOL):
    """fetch(symbol), unless that source is not answering (or keeps missing this symbol)."""
    now = time.time()
    with _source_lock:
        until = _source_quiet.get(fetch, 0.0)
        if now < until or now < _source_quiet.get((fetch, symbol), 0.0):
            return None
        if until:                            # pause over: this one call tests it, the others keep skipping
            _source_quiet[fetch] = now + SOURCE_PAUSE
    if until and not _source_answers(fetch, test_symbol):
        return None
    start = time.time()
    price = fetch(symbol)
    slow = time.time() - start > 0.1         # an instant None means "not listed here", which costs nothing
    with _source_lock:
        if price:
            _source_misses[fetch] = 0
            _source_misses.pop((fetch, symbol), None)
            return price
        if not slow:
            return price
        key = (fetch, symbol)
        _source_misses[key] = _source_misses.get(key, 0) + 1
        if _source_misses[key] >= 2:         # one miss can be a hiccup
            _source_quiet[key] = time.time() + SOURCE_PAUSE
            _source_misses.pop(key)
        _source_misses[fetch] = _source_misses.get(fetch, 0) + 1
        if _source_misses[fetch] != SOURCE_MISSES:
            return price
    _source_answers(fetch, test_symbol)
    return price


def _source_answers(fetch, test_symbol: str) -> bool:
    """Try the source on a stock it must know, and pause or un-pause it."""
    ok = bool(fetch(test_symbol))
    with _source_lock:
        _source_misses[fetch] = 0
        if ok:
            _source_quiet.pop(fetch, None)
        else:
            _source_quiet[fetch] = time.time() + SOURCE_PAUSE
    return ok


def prefetch_quotes(tickers: List[str]) -> None:
    """Warm the FYERS tick table for many tickers with one batched request.

    Call before pricing a list of tickers one by one (e.g. from a thread
    pool): otherwise each ticker costs its own rate-limited REST call.
    """
    _fyers_quotes(list(tickers))


def _fyers_quotes(tickers: List[str]) -> Dict[str, dict]:
    """Quotes from the FYERS feed, or {} when it isn't configured / logged in."""
    if fyers_feed is None:
        return {}
    try:
        return fyers_feed.get_quotes(tickers)
    except Exception:
        return {}


# =====================================================================
# Real-Time Benchmark Indices
# =====================================================================
def _fetch_google_index(query: str) -> Optional[Dict[str, float]]:
    """{'last', 'chg'} of an index from Google Finance, or None."""
    try:
        resp = requests.get(f"https://www.google.com/finance/quote/{query}", headers=BROWSER_HEADERS, timeout=3.5)
        if resp.status_code != 200:
            return None
        price = _extract_google_finance_price(resp.text)
        if not price:
            return None
        soup = BeautifulSoup(resp.text, "html.parser")
        chg_el = soup.select_one("div.JwPp0e") or soup.select_one("span.CldjBe")
        m_chg = re.search(r"([+-]?[\d.]+)%", chg_el.text) if chg_el else None
        # Google's markup changes; when the % can't be read, leave the
        # index to the yfinance fallback rather than showing a fake 0.00%
        return {"last": price, "chg": float(m_chg.group(1))} if m_chg else None
    except Exception:
        return None


def get_realtime_index_quotes() -> Dict[str, Dict[str, float]]:
    """Fetch real-time index values for NIFTY 50 and SENSEX.
    
    Returns:
        Dict like {'NIFTY 50': {'last': 24200.0, 'chg': 0.5}, ...}
    """
    out: Dict[str, Dict[str, float]] = {}
    index_queries = {
        "NIFTY 50": "NIFTY_50:INDEXNSE",
        "SENSEX": "SENSEX:INDEXBOM",
    }

    # FYERS live feed first
    fy_map = {"NIFTY 50": "^NSEI", "SENSEX": "^BSESN"}
    fy_quotes = _fyers_quotes(list(fy_map.values()))
    for label, ticker in fy_map.items():
        q = fy_quotes.get(ticker)
        if q:
            chg = q["chp"]
            if chg is None and q["prev_close"]:
                chg = (q["ltp"] - q["prev_close"]) / q["prev_close"] * 100
            # DEADFALLBACK (23 Dec 2026): no % change and no previous close means the change is UNKNOWN.
            # Keep it None, so tom/data.py runs its Yahoo backup instead of reading a fake 0% (calm) day.
            out[label] = {"last": q["ltp"], "chg": chg}

    for label, query in index_queries.items():
        if label not in out:
            quote = _ask_source(_fetch_google_index, query, test_symbol=query)
            if quote:
                out[label] = quote

    # Fallback to yfinance if Google Finance failed
    if len(out) < len(index_queries) and yf is not None:
        yf_map = {"NIFTY 50": "^NSEI", "SENSEX": "^BSESN"}
        for label, ticker in yf_map.items():
            if label not in out:
                try:
                    fi = yf.Ticker(ticker).fast_info
                    last = float(fi.last_price)
                    prev = float(fi.previous_close)
                    chg = ((last - prev) / prev * 100) if prev else None   # DEADFALLBACK: no previous close = unknown, not 0%
                    out[label] = {"last": last, "chg": chg}
                except Exception:
                    pass

    return out


# =====================================================================
# Core: Fetch Live Price from Real-Time Sources
# =====================================================================
def get_nse_live_price(symbol: str) -> Optional[float]:
    """Fetch the real-time last traded price (LTP) for a symbol.
    
    Tries Google Finance real-time feed first, then BSE official API,
    then NSE direct scraper.
    
    Args:
        symbol: Yahoo-format ticker (e.g. 'TATASTEEL.NS') or plain symbol.
    
    Returns:
        Real-time price as float, or None if unreachable.
    """
    clean_sym = _yahoo_to_nse(symbol).upper()
    if not clean_sym:
        return None

    # Check cache first
    cached = _price_cache.get(clean_sym)
    if cached is not None:
        return cached

    # 1. Primary: Google Finance Real-Time
    price = _ask_source(_fetch_google_finance_price, symbol)
    if price is not None and price > 0:
        _price_cache.set(clean_sym, price)
        _cache_src[clean_sym] = "nse_live"
        _persistent_store.set(clean_sym, price)
        return price

    # 2. Secondary: BSE India Direct API
    price = _ask_source(_fetch_bse_live_price, symbol)
    if price is not None and price > 0:
        _price_cache.set(clean_sym, price)
        _cache_src[clean_sym] = "nse_live"
        _persistent_store.set(clean_sym, price)
        return price

    # 3. Tertiary: NSE direct scraper
    price = _ask_source(_fetch_nse_direct_price, symbol)
    if price is not None and price > 0:
        _price_cache.set(clean_sym, price)
        _cache_src[clean_sym] = "nse_live"
        _persistent_store.set(clean_sym, price)
        return price

    return None


def get_nse_live_prices(symbols: List[str]) -> Dict[str, float]:
    """Fetch live prices for multiple symbols in batch."""
    results: Dict[str, float] = {}
    for sym in symbols:
        price = get_nse_live_price(sym)
        if price is not None:
            results[sym] = price
    return results


# =====================================================================
# Fallback: yfinance price fetchers
# =====================================================================
def _yf_closing_price(ticker: str) -> Optional[float]:
    """Get the official NSE/BSE market closing price (3:30 PM settlement).
    
    Uses yfinance daily history Close, which reflects the official exchange
    closing settlement price (same as Groww/Zerodha), NOT the 4 PM 
    post-market session tick returned by fast_info.last_price.
    
    If the ticker has an override in YF_TICKER_OVERRIDES (e.g. NXST.BO -> NXST.NS),
    it uses the override to get a more accurate NSE settlement price.
    """
    if yf is None:
        return None
    # Apply ticker override if available (e.g. BSE tickers with stale post-market ticks)
    lookup = YF_TICKER_OVERRIDES.get(ticker, ticker)
    try:
        hist = yf.Ticker(lookup).history(period="5d", interval="1d")
        if hist.empty:
            return None
        # Yahoo sometimes posts a thin symbol's bar a day late (NXST.NS had no
        # 26 Oct 2026 bar that evening). An older bar is NOT today's close —
        # reject it so the scrapers supply the real one.
        if hist.index[-1].date() < latest_session_date():
            return None
        close_val = float(hist["Close"].iloc[-1])
        if close_val > 0:
            return close_val
    except Exception:
        pass
    return None


def _yf_prev_close(ticker: str) -> Optional[float]:
    """Close of the trading day before the latest session, from daily bars.

    Date-based rather than fast_info.previous_close, so a late-posted bar on
    Yahoo can't shift which day counts as "previous".
    """
    if yf is None:
        return None
    lookup = YF_TICKER_OVERRIDES.get(ticker, ticker)
    try:
        hist = yf.Ticker(lookup).history(period="10d", interval="1d")
        session = latest_session_date()
        before = hist[[ts.date() < session for ts in hist.index]]
        if not before.empty:
            val = float(before["Close"].iloc[-1])
            return val if val > 0 else None
    except Exception:
        pass
    return None


def _yf_fast_price(ticker: str) -> Optional[float]:
    """Fallback: last traded price from Yahoo's one-minute bars, which say when the trade was.

    (fast_info.last_price carries no time: when Yahoo is behind it is yesterday's close, looking like now.)
    A trade older than YF_MAX_AGE in market hours, or from an earlier session after them, is refused.
    Prefer _yf_closing_price when market is closed.
    """
    if yf is None:
        return None
    # Apply the same exchange override used elsewhere (e.g. NXST.BO -> NXST.NS)
    # so this always agrees with _yf_closing_price / prev_close lookups.
    lookup = YF_TICKER_OVERRIDES.get(ticker, ticker)
    try:
        closes = yf.Ticker(lookup).history(period="1d", interval="1m")["Close"].dropna()
        traded, price = closes.index[-1], float(closes.iloc[-1])
        late = (time.time() - traded.timestamp() > YF_MAX_AGE if is_market_open()
                else traded.tz_convert(IST).date() < latest_session_date())
        return None if late or price <= 0 else price
    except Exception:
        return None


# =====================================================================
# Unified Live Price Getter (Real-Time -> yfinance -> Cached -> Historical)
# =====================================================================
def get_live_price(
    ticker: str,
    allow_yf_fallback: bool = True,
) -> Tuple[Optional[float], str]:
    """Get the freshest available market price for a ticker.
    
    Resolution hierarchy:
    - Whenever FYERS is logged in: FYERS (live ticks in hours, official close after) -> source "fyers"
    - During market hours (9:15 AM - 3:30 PM): Real-time live feed (Google Finance & BSE API)
    - After market close: Official exchange closing settlement price (yfinance daily
      history Close — same value Groww/Zerodha show), falling back to fast_info's
      last traded price only if the settlement close isn't available yet.
    - Fallback: after hours, the price stored at the last close. While the market trades: (None, "historical"),
      never an old price
    
    Args:
        ticker: Yahoo-format ticker (e.g. 'TATASTEEL.NS') or plain symbol.
        allow_yf_fallback: If True, try yfinance when real-time feed fails.
    
    Returns:
        Tuple of (price, source).
    """
    clean_sym = _yahoo_to_nse(ticker).upper()
    if not clean_sym:
        return None, "historical"

    mkt_open = is_market_open()

    # 0. FYERS: the live price during market hours, and the exchange's official
    #    close after it (matches yfinance's settlement close, but without
    #    yfinance's lag on thinly covered symbols like NXST)
    fy = _fyers_quotes([ticker]).get(ticker)
    if fy:
        _persistent_store.set(clean_sym, fy["ltp"], fy.get("ts"))
        return fy["ltp"], "fyers"            # label the real source (was mislabelled "nse_live")

    # When market is CLOSED, check SETTLEMENT_PRICE_OVERRIDES next
    if not mkt_open and allow_yf_fallback:
        if clean_sym in SETTLEMENT_PRICE_OVERRIDES:
            ov = SETTLEMENT_PRICE_OVERRIDES[clean_sym]
            _price_cache.set(clean_sym, ov)
            _cache_src[clean_sym] = "nse_live"
            _persistent_store.set(clean_sym, ov)
            return ov, "nse_live"

    # In-memory cache check
    cached_mem = _price_cache.get(clean_sym)
    if cached_mem is not None:
        return cached_mem, _cache_src.get(clean_sym, "cached")   # seconds-old: keep the label of what fetched it

    # When market is CLOSED, prefer official exchange settlement prices (yfinance daily close)
    if not mkt_open and allow_yf_fallback:
        closing_price = _yf_closing_price(ticker)
        if closing_price is not None and closing_price > 0:
            _price_cache.set(clean_sym, closing_price)
            _cache_src[clean_sym] = "yfinance"
            _persistent_store.set(clean_sym, closing_price)
            return closing_price, "yfinance"

    # 1. During market hours (or fallback), try real-time live feed (Google Finance & BSE API)
    realtime_price = get_nse_live_price(ticker)
    if realtime_price is not None:           # get_nse_live_price stored it when it fetched it
        return realtime_price, "nse_live"

    # 2. Fallback to yfinance fast_info
    if allow_yf_fallback:
        yf_price = _yf_fast_price(ticker)
        if yf_price is not None:             # not stored: it can be minutes old already
            return yf_price, "yfinance"

    # 3. After hours only: the price stored at the close. While the market trades an old price is no price
    cached_disk = None if mkt_open else _persistent_store.get(clean_sym, since=market_clock() - CLOSE_WINDOW)
    if cached_disk is not None:
        return cached_disk, "cached"

    # 4. Final fallback
    return None, "historical"


def get_live_quote(
    ticker: str,
) -> Tuple[Optional[float], Optional[float], str]:
    """Fetch both (last_price, previous_close, source) for a symbol."""
    clean_sym = _yahoo_to_nse(ticker).upper()
    if not clean_sym:
        return None, None, "historical"

    if not is_market_open() and clean_sym in SETTLEMENT_PRICE_OVERRIDES:
        ov = SETTLEMENT_PRICE_OVERRIDES[clean_sym]
        _price_cache.set(clean_sym, ov)
        _cache_src[clean_sym] = "nse_live"
        _persistent_store.set(clean_sym, ov)
        return ov, ov, "nse_live"

    price, src = get_live_price(ticker)
    prev = None
    # FYERS prev close (usually already in the tick table) saves a yfinance call
    fy = _fyers_quotes([ticker]).get(ticker)
    if fy and fy["prev_close"]:
        prev = fy["prev_close"]
    if prev is None:
        prev = _yf_prev_close(ticker)
    # Sanity band: a live/scraped price more than 20% away from the trusted previous
    # close is almost certainly bad data -- NSE daily circuit limits are 5/10/20%, so a
    # real single-day move can't exceed this. Reject it, drop it from the in-memory and disk
    # caches so it can't linger or be re-served, and return no price rather than let TOM trade
    # on garbage. (It used to return yesterday's close stamped as now: an old price as new.)
    if price is not None and prev and prev > 0 and abs(price / prev - 1.0) > 0.20:
        _price_cache.drop(clean_sym)
        _persistent_store.drop(clean_sym)
        price, src = None, "prev_close_guard"
    return price, prev, src



# =====================================================================
# Cleanup
# =====================================================================
def close():
    """Release resources. Call on app shutdown if needed."""
    _nse_session.close()
    _price_cache.clear()


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    print("Current time (IST):", datetime.now(IST))
    print("Market open:", is_market_open())
    print("Market status:", get_market_status())
    print("--- Live Price Samples ---")
    for s in ["RELIANCE.NS", "TATASTEEL.NS", "RECLTD.NS", "JIOFIN.NS", "NXST.NS", "SILVERBEES.NS", "MON100.NS"]:
        p, src = get_live_price(s)
        print(f"{s:15} -> ₹{p} ({src})")
    print("--- Index Quotes ---")
    print(get_realtime_index_quotes())