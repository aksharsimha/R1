"""
FYERS Live Market Data
======================
Real-time NSE/BSE quotes for QUEST through the FYERS API v3 (free with a
FYERS account). nse_live.py uses this as its first price tier; when FYERS
is not configured, or today's token is missing, every call returns None and
the existing scraper / yfinance chain takes over unchanged.

Architecture:
- Credentials: [fyers] in .streamlit/secrets.toml (or FYERS_* env vars)
- Access token: .streamlit/fyers_token.json, written by fyers_login.py.
  FYERS tokens expire daily at 6:30 AM IST. If a `pin` is configured the
  15-day refresh token renews it automatically; otherwise rerun the login.
- Live ticks: one background Data Socket streams every symbol QUEST has asked
  for into an in-memory tick table.
- REST quotes (50 symbols per call) serve symbols the socket hasn't delivered
  yet, rate-limited under FYERS' 10 requests/second cap.
- Symbol master: FYERS' public NSE_CM / BSE_CM CSVs, cached daily, map Yahoo
  tickers (TATASTEEL.NS, NXST.NS, ^NSEI) to FYERS symbols (NSE:NXST-RR ...).

Only Indian tickers (.NS / .BO / Indian indices) are handled here. US stocks
stay on Yahoo Finance.

Built for QUEST.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import threading
import time
import logging
from datetime import datetime, timedelta
from typing import Dict, Iterable, List, Optional

import pytz
import requests

try:
    import tomllib
except ImportError:  # Python < 3.11
    tomllib = None

try:
    from fyers_apiv3 import fyersModel
    from fyers_apiv3.FyersWebsocket import data_ws
except ImportError:
    fyersModel = None
    data_ws = None

log = logging.getLogger(__name__)

# =====================================================================
# Constants
# =====================================================================
IST = pytz.timezone("Asia/Kolkata")

_ROOT = os.path.dirname(os.path.abspath(__file__))
SECRETS_FILE = os.path.join(_ROOT, ".streamlit", "secrets.toml")
TOKEN_FILE = os.path.join(_ROOT, ".streamlit", "fyers_token.json")
SYMBOL_CACHE_FILE = os.path.join(_ROOT, "fyers_symbols.json")
LOG_DIR = os.path.join(_ROOT, ".fyers_logs")

API_BASE = "https://api-t1.fyers.in/api/v3"
DATA_BASE = "https://api-t1.fyers.in/data"
SYMBOL_MASTER_URLS = {
    "NSE": "https://public.fyers.in/sym_details/NSE_CM.csv",
    "BSE": "https://public.fyers.in/sym_details/BSE_CM.csv",
}

# Yahoo index tickers -> FYERS index symbols
INDEX_SYMBOLS = {
    "^NSEI": "NSE:NIFTY50-INDEX",
    "^NSEBANK": "NSE:NIFTYBANK-INDEX",
    "^BSESN": "BSE:SENSEX-INDEX",
}

# Access tokens die at 6:30 AM IST; refresh tokens last 15 days
TOKEN_ROLLOVER = (6, 30)
REFRESH_TOKEN_DAYS = 15

# A REST quote is reused this long when the socket hasn't streamed the symbol
REST_QUOTE_TTL = 5
# Socket ticks are trusted only while some message arrived this recently
SOCKET_SILENCE_LIMIT = 30
# STOPCLOCK (16 Dec 2026): a tick older than this is not a price and is left out, so callers go to the public feeds.
# Age counts in market time (nse_live.market_clock): after the close, the last minutes' tick is still the closing price.
REST_MAX_AGE = 60              # or REST_QUOTE_TTL if longer. 60 s = what virtual_trading's quote cache already allows
STREAM_MAX_AGE = 300           # stream alive but this stock quiet: after 5 minutes FYERS is asked to confirm the price
DAILY_LIMIT_CODE = -360        # "You've reached the Standard plan limit of 5,000 requests/day"
DAILY_LIMIT_RECHECK = 30 * 60  # used up: ask again after midnight IST, or at most this often (the reset time is a guess)
# FYERS Standard plan allows 10 req/s; stay just under it
MIN_REST_GAP = 0.12
REST_BATCH = 50

# FYERS error codes meaning "token expired / invalid"
TOKEN_ERROR_CODES = {-8, -15, -16, -17}

# NSE series preference when a symbol trades in more than one
_NSE_SERIES_PREF = ("EQ", "BE", "BZ", "RR", "IV", "SM", "ST")


# =====================================================================
# Config & Token Store
# =====================================================================
_config_cache: Optional[dict] = None
_config_loaded = False


def load_config() -> Optional[dict]:
    """Read FYERS credentials from env vars, else .streamlit/secrets.toml."""
    global _config_cache, _config_loaded
    if _config_loaded:
        return _config_cache
    cfg = {}
    if tomllib is not None:
        try:
            with open(SECRETS_FILE, "rb") as f:
                cfg = dict(tomllib.load(f).get("fyers", {}))
        except (OSError, ValueError):
            cfg = {}
    for key in ("client_id", "app_id", "secret_key", "redirect_uri", "pin", "totp_secret"):
        env = os.environ.get(f"FYERS_{key.upper()}")
        if env:
            cfg[key] = env
    required = ("app_id", "secret_key", "redirect_uri")
    _config_cache = cfg if all(cfg.get(k) for k in required) else None
    _config_loaded = True
    return _config_cache


def app_id_hash(cfg: dict) -> str:
    return hashlib.sha256(f"{cfg['app_id']}:{cfg['secret_key']}".encode()).hexdigest()


def _last_rollover_ts() -> float:
    """Epoch of the most recent 6:30 AM IST, when yesterday's token died."""
    now = datetime.now(IST)
    boundary = now.replace(hour=TOKEN_ROLLOVER[0], minute=TOKEN_ROLLOVER[1],
                           second=0, microsecond=0)
    if now < boundary:
        boundary -= timedelta(days=1)
    return boundary.timestamp()


class _TokenStore:
    """Disk-backed access/refresh token, invalidated at the daily rollover."""

    def __init__(self, path: str = TOKEN_FILE):
        self._path = path
        self._lock = threading.Lock()
        self._data: dict = {}
        self._mtime: float = -1.0
        self._rejected = False  # API said the token is dead

    def _reload_if_changed(self):
        try:
            mtime = os.path.getmtime(self._path)
        except OSError:
            self._data, self._mtime = {}, -1.0
            return
        if mtime != self._mtime:
            try:
                with open(self._path, "r", encoding="utf-8") as f:
                    self._data = json.load(f)
            except (OSError, json.JSONDecodeError):
                self._data = {}
            self._mtime = mtime
            self._rejected = False

    def save(self, access_token: str, refresh_token: Optional[str] = None):
        with self._lock:
            now = time.time()
            data = dict(self._data)
            data["access_token"] = access_token
            data["issued_at"] = now
            if refresh_token:
                data["refresh_token"] = refresh_token
                data["refresh_issued_at"] = now
            tmp = self._path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp, self._path)
            self._data = data
            self._mtime = os.path.getmtime(self._path)
            self._rejected = False

    def mark_rejected(self):
        with self._lock:
            self._rejected = True

    def access_token(self) -> Optional[str]:
        with self._lock:
            self._reload_if_changed()
            tok = self._data.get("access_token")
            if not tok or self._rejected:
                return None
            if float(self._data.get("issued_at", 0)) < _last_rollover_ts():
                return None
            return tok

    def refresh_token(self) -> Optional[str]:
        with self._lock:
            self._reload_if_changed()
            tok = self._data.get("refresh_token")
            issued = float(self._data.get("refresh_issued_at", 0))
            if tok and (time.time() - issued) < REFRESH_TOKEN_DAYS * 86400:
                return tok
            return None


_token_store = _TokenStore()
_refresh_lock = threading.Lock()
_last_refresh_attempt: float = 0.0
_refresh_disabled = False      # set once FYERS reports the refresh API is off (SEBI, code -16)


def _refresh_access_token(cfg: dict) -> Optional[str]:
    """Renew today's access token with the refresh token + PIN (if configured).

    NOTE: FYERS disabled this API to comply with SEBI (error -16); the daily
    ``fyers_daily_login`` (TOTP) is the real path now. This stays as a harmless
    fallback, but once FYERS says it's off we stop calling it and log why, instead
    of failing silently every few minutes.
    """
    global _last_refresh_attempt, _refresh_disabled
    pin = cfg.get("pin")
    rt = _token_store.refresh_token()
    if _refresh_disabled or not pin or not rt:
        return None
    with _refresh_lock:
        if time.time() - _last_refresh_attempt < 300:  # don't hammer on failure
            return _token_store.access_token()
        _last_refresh_attempt = time.time()
        try:
            resp = requests.post(
                f"{API_BASE}/validate-refresh-token",
                json={
                    "grant_type": "refresh_token",
                    "appIdHash": app_id_hash(cfg),
                    "refresh_token": rt,
                    "pin": str(pin),
                },
                timeout=10,
            )
            body = resp.json()
            if body.get("s") == "ok" and body.get("access_token"):
                _token_store.save(body["access_token"])
                return body["access_token"]
            if body.get("code") == -16 or "disabled" in str(body.get("message", "")).lower():
                _refresh_disabled = True
                log.warning("FYERS refresh-token API disabled (%s); a fresh daily login is "
                            "required (run fyers_daily_login).", body.get("message") or "code -16")
            else:
                log.warning("FYERS token refresh failed: %s", body.get("message") or body)
        except Exception as exc:
            log.warning("FYERS token refresh error: %s", exc)
    return None


def get_access_token() -> Optional[str]:
    """Today's valid access token, refreshing it if possible; else None."""
    cfg = load_config()
    if cfg is None:
        return None
    return _token_store.access_token() or _refresh_access_token(cfg)


def save_login(access_token: str, refresh_token: Optional[str] = None):
    """Persist tokens from a fresh login (used by fyers_login.py)."""
    _token_store.save(access_token, refresh_token)
    _rest_breaker_reset()


def is_ready() -> bool:
    """True when credentials and today's token are available."""
    return fyersModel is not None and get_access_token() is not None


# =====================================================================
# Symbol Master (Yahoo ticker -> FYERS symbol)
# =====================================================================
class _SymbolMaster:
    """Daily-cached map of trading symbol -> FYERS symbol per exchange."""

    def __init__(self):
        self._lock = threading.Lock()
        self._maps: Dict[str, Dict[str, str]] = {}
        self._day: str = ""
        self._loaded = False

    @staticmethod
    def _parse(exchange: str, text: str) -> Dict[str, str]:
        # Columns: 2 = instrument type (10 = index), 9 = FYERS symbol,
        # 13 = underlying trading symbol
        out: Dict[str, str] = {}
        rank: Dict[str, int] = {}
        for row in csv.reader(io.StringIO(text)):
            if len(row) < 14 or row[2] == "10":
                continue
            fy_sym, name = row[9].strip(), row[13].strip().upper()
            if not fy_sym or not name:
                continue
            if exchange == "BSE":
                out.setdefault(name, fy_sym)  # BSE groups (A/B/T...) are one listing
                continue
            series = fy_sym.rsplit("-", 1)[-1]
            r = (_NSE_SERIES_PREF.index(series) if series in _NSE_SERIES_PREF
                 else len(_NSE_SERIES_PREF))
            if name not in out or r < rank[name]:
                out[name], rank[name] = fy_sym, r
        return out

    def _load_disk(self):
        try:
            with open(SYMBOL_CACHE_FILE, "r", encoding="utf-8") as f:
                blob = json.load(f)
            self._maps = blob.get("maps", {})
            self._day = blob.get("day", "")
        except (OSError, json.JSONDecodeError):
            self._maps, self._day = {}, ""

    def _download(self) -> bool:
        maps = {}
        for exch, url in SYMBOL_MASTER_URLS.items():
            try:
                resp = requests.get(url, timeout=20)
                resp.raise_for_status()
                maps[exch] = self._parse(exch, resp.text)
            except Exception:
                return False
        self._maps = maps
        self._day = datetime.now(IST).strftime("%Y-%m-%d")
        try:
            tmp = SYMBOL_CACHE_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"day": self._day, "maps": self._maps}, f)
            os.replace(tmp, SYMBOL_CACHE_FILE)
        except OSError:
            pass
        return True

    RETRY_SECS = 600  # after a failed download, wait before trying again

    def _refresh_bg(self):
        try:
            self._download()
        finally:
            self._refreshing = False

    def _ensure(self):
        today = datetime.now(IST).strftime("%Y-%m-%d")
        if self._loaded and self._day == today:
            return
        with self._lock:
            if not self._loaded:
                self._load_disk()
                self._loaded = True
            if self._day == today or getattr(self, "_refreshing", False):
                return
            if time.time() - getattr(self, "_last_attempt", 0.0) < self.RETRY_SECS:
                return  # a recent download failed; don't block every price call on it
            self._last_attempt = time.time()
            if self._maps:
                # Yesterday's map is fine for now — refresh without blocking prices
                self._refreshing = True
                threading.Thread(target=self._refresh_bg, daemon=True,
                                 name="fyers-symbols").start()
            else:
                self._download()  # first run ever: nothing to map with yet

    def lookup(self, exchange: str, name: str) -> Optional[str]:
        self._ensure()
        return self._maps.get(exchange, {}).get(name.upper())


_symbol_master = _SymbolMaster()


def to_fyers_symbol(ticker: str) -> Optional[str]:
    """Map a Yahoo-format Indian ticker to its FYERS symbol.

    Examples:
        'TATASTEEL.NS' -> 'NSE:TATASTEEL-EQ'
        'NXST.NS'      -> 'NSE:NXST-RR'
        'RECLTD.BO'    -> 'NSE:RECLTD-EQ' (NSE preferred, BSE if NSE-only miss)
        '^NSEI'        -> 'NSE:NIFTY50-INDEX'
        'AAPL'         -> None (not an Indian ticker)
    """
    if not ticker:
        return None
    t = ticker.strip().upper()
    if t in INDEX_SYMBOLS:
        return INDEX_SYMBOLS[t]
    if t.endswith(".NS"):
        return _symbol_master.lookup("NSE", t[:-3])
    if t.endswith(".BO"):
        name = t[:-3]
        return _symbol_master.lookup("NSE", name) or _symbol_master.lookup("BSE", name)
    return None


# =====================================================================
# Tick Table (filled by the socket and by REST quotes)
# =====================================================================
_ticks: Dict[str, dict] = {}  # fyers symbol -> {ltp, prev_close, chp, ts, via}
_ticks_lock = threading.Lock()


def _store_tick(fy_sym: str, ltp, prev_close, chp, via: str):
    try:
        ltp = float(ltp)
    except (TypeError, ValueError):
        return
    if ltp <= 0:
        return
    tick = {"ltp": ltp, "prev_close": None, "chp": None, "ts": time.time(), "via": via}
    try:
        if prev_close is not None and float(prev_close) > 0:
            tick["prev_close"] = float(prev_close)
    except (TypeError, ValueError):
        pass
    try:
        if chp is not None:
            tick["chp"] = float(chp)
    except (TypeError, ValueError):
        pass
    with _ticks_lock:
        old = _ticks.get(fy_sym)
        # Socket ticks sometimes omit prev close; keep the last known one
        if tick["prev_close"] is None and old:
            tick["prev_close"] = old.get("prev_close")
        _ticks[fy_sym] = tick


# =====================================================================
# Live Data Socket (background, one per process)
# =====================================================================
class _LiveSocket:
    """Owns the FYERS data socket and the set of subscribed symbols."""

    def __init__(self):
        self._lock = threading.Lock()
        self._sock = None
        self._token: Optional[str] = None
        self._connected = False
        self._wanted: set = set()
        self._subscribed: set = set()
        self._sub_pending = False
        self._last_msg_ts: float = 0.0

    # --- SDK callbacks -------------------------------------------------
    def _on_message(self, msg):
        if not isinstance(msg, dict):
            return
        self._last_msg_ts = time.time()
        sym, ltp = msg.get("symbol"), msg.get("ltp")
        if sym and ltp is not None:
            _store_tick(sym, ltp, msg.get("prev_close_price"), msg.get("chp"), "socket")

    def _on_connect(self):
        self._connected = True
        with self._lock:
            self._subscribed = set()
        self._schedule_subscribe()

    def _on_close(self, msg=None):
        self._connected = False

    def _on_error(self, msg=None):
        if isinstance(msg, dict) and msg.get("code") in TOKEN_ERROR_CODES:
            _token_store.mark_rejected()
            self._connected = False

    # --- lifecycle -----------------------------------------------------
    def ensure(self, cfg: dict, token: str):
        """Start (or restart after a token change) the socket in the background."""
        if data_ws is None:
            return
        with self._lock:
            # _token is set as soon as a connect starts (the socket object only
            # exists once the background thread has built it), so concurrent
            # callers in the same moment don't each open their own connection.
            if self._token == token:
                return
            old = self._sock
            self._token = token
            self._connected = False
        if old is not None:
            try:
                old.close_connection()
            except Exception:
                pass
        threading.Thread(target=self._connect, args=(cfg, token), daemon=True,
                         name="fyers-socket").start()

    def _connect(self, cfg: dict, token: str):
        os.makedirs(LOG_DIR, exist_ok=True)
        try:
            sock = data_ws.FyersDataSocket(
                access_token=f"{cfg['app_id']}:{token}",
                log_path=LOG_DIR,
                litemode=False,
                write_to_file=False,
                reconnect=True,
                on_connect=self._on_connect,
                on_close=self._on_close,
                on_error=self._on_error,
                on_message=self._on_message,
            )
            # Run the SDK's socket thread (and the ping/queue threads it spawns)
            # as daemons so scripts importing nse_live can still exit.
            sock.background_flag = True
            with self._lock:
                self._sock = sock
            sock.connect()
        except Exception:
            with self._lock:
                self._sock, self._token = None, None

    def want(self, symbols: Iterable[str]):
        """Make sure these FYERS symbols are (or will be) streamed."""
        with self._lock:
            new = set(symbols) - self._wanted
            self._wanted |= new
        if new and self._connected:
            self._schedule_subscribe()

    def _schedule_subscribe(self):
        with self._lock:
            if self._sub_pending:
                return
            self._sub_pending = True
        threading.Thread(target=self._subscribe_worker, daemon=True,
                         name="fyers-subscribe").start()

    def _subscribe_worker(self):
        time.sleep(0.3)  # let a burst of want() calls coalesce
        with self._lock:
            self._sub_pending = False
            sock = self._sock
            todo = sorted(self._wanted)
        if sock is None or not todo or not self._connected:
            return
        try:
            # The SDK re-subscribes its latest list on reconnect, so always
            # send the full set rather than just the new symbols.
            sock.subscribe(symbols=todo, data_type="SymbolUpdate")
            with self._lock:
                self._subscribed = set(todo)
        except Exception:
            pass

    def is_streaming(self, fy_sym: str) -> bool:
        return self.connected and fy_sym in self._subscribed

    @property
    def connected(self) -> bool:
        # "Connected" alone isn't trusted: the socket must also be delivering
        # messages, or REST quotes take over again.
        return self._connected and (time.time() - self._last_msg_ts) < SOCKET_SILENCE_LIMIT

    def close(self):
        with self._lock:
            sock, self._sock, self._token = self._sock, None, None
            self._connected = False
        if sock is not None:
            try:
                sock.close_connection()
            except Exception:
                pass


_live_socket = _LiveSocket()


# =====================================================================
# REST Quotes
# =====================================================================
_rest_lock = threading.Lock()
_last_rest_call: float = 0.0
_rest_failures = 0
_rest_open_until: float = 0.0
_limit_logged_on = ""          # the IST day the used-up daily limit was logged


def _rest_breaker_reset():
    global _rest_failures, _rest_open_until
    _rest_failures, _rest_open_until = 0, 0.0


def _daily_limit_hit():
    """Stop asking FYERS until midnight IST (one check every 30 minutes); say so once a day."""
    global _rest_open_until, _limit_logged_on
    now = datetime.fromtimestamp(time.time(), IST)
    midnight = IST.localize(datetime(now.year, now.month, now.day) + timedelta(days=1))
    _rest_open_until = min(time.time() + DAILY_LIMIT_RECHECK, midnight.timestamp())
    if _limit_logged_on != now.date().isoformat():
        _limit_logged_on = now.date().isoformat()
        log.error("ERROR: FYERS daily request limit is used up. Not asking again until midnight, except one check every "
                  "%d minutes; prices come from the live stream (if any) and the public feeds.", DAILY_LIMIT_RECHECK // 60)


def _rest_quotes(cfg: dict, token: str, fy_syms: List[str]):
    """Fetch quotes for up to 50 FYERS symbols and store them as ticks."""
    global _last_rest_call, _rest_failures, _rest_open_until
    if not fy_syms or time.time() < _rest_open_until:
        return
    with _rest_lock:
        if time.time() < _rest_open_until:       # refused while this call waited its turn
            return
        gap = time.time() - _last_rest_call
        if gap < MIN_REST_GAP:
            time.sleep(MIN_REST_GAP - gap)
        _last_rest_call = time.time()
        try:
            resp = requests.get(
                f"{DATA_BASE}/quotes",
                params={"symbols": ",".join(fy_syms)},
                headers={"Authorization": f"{cfg['app_id']}:{token}"},
                timeout=4,
            )
            body = resp.json()
        except Exception:
            body = None
    if not isinstance(body, dict) or body.get("s") != "ok":
        if isinstance(body, dict) and body.get("code") in TOKEN_ERROR_CODES:
            _token_store.mark_rejected()
        if isinstance(body, dict) and body.get("code") == DAILY_LIMIT_CODE and "day" in str(body.get("message")).lower():
            _daily_limit_hit()
            return
        _rest_failures += 1
        if _rest_failures >= 5:
            _rest_open_until = time.time() + 60
        return
    _rest_failures = 0
    for item in body.get("d") or []:
        v = item.get("v") or {}
        if item.get("s") == "ok" and isinstance(v, dict):
            _store_tick(item.get("n") or v.get("symbol"), v.get("lp"),
                        v.get("prev_close_price"), v.get("chp"), "rest")


# =====================================================================
# Public API
# =====================================================================
def _is_price(fy_sym: str, tick: Optional[dict], now: float, clock: float) -> bool:
    """Is this stored tick still a price? ``clock`` is ``now`` while the market trades, else its last close."""
    quiet_ok = clock < now or _live_socket.is_streaming(fy_sym)
    limit = STREAM_MAX_AGE if quiet_ok else max(REST_QUOTE_TTL, REST_MAX_AGE)
    return tick is not None and clock - tick["ts"] <= limit


def get_quotes(tickers: Iterable[str]) -> Dict[str, dict]:
    """Live quotes for Yahoo-format Indian tickers.

    Returns:
        {ticker: {'ltp': float, 'prev_close': float|None, 'chp': float|None,
                  'ts': epoch it arrived, 'fyers_symbol': str, 'via': 'socket'|'rest'}}
        Tickers FYERS can't serve right now are simply left out; so are prices that are too old.
    """
    if fyersModel is None:
        return {}
    cfg = load_config()
    token = get_access_token() if cfg else None
    if not token:
        return {}

    mapping = {}
    for t in tickers:
        fy = to_fyers_symbol(t)
        if fy:
            mapping[t] = fy
    if not mapping:
        return {}

    _live_socket.ensure(cfg, token)
    _live_socket.want(mapping.values())

    from nse_live import market_clock       # here, not at the top: nse_live imports this module
    now = time.time()
    clock = market_clock(now)
    stale = []
    with _ticks_lock:
        for fy in set(mapping.values()):
            tick = _ticks.get(fy)
            fresh = _is_price(fy, tick, now, clock) and (
                _live_socket.is_streaming(fy) or now - tick["ts"] < REST_QUOTE_TTL
            )
            if not fresh:
                stale.append(fy)
    for i in range(0, len(stale), REST_BATCH):
        _rest_quotes(cfg, token, stale[i:i + REST_BATCH])

    out = {}
    with _ticks_lock:
        for t, fy in mapping.items():
            tick = _ticks.get(fy)
            if _is_price(fy, tick, now, clock):
                out[t] = {**tick, "fyers_symbol": fy}
    return out


def get_quote(ticker: str) -> Optional[dict]:
    """Live quote for one Yahoo-format Indian ticker, or None."""
    return get_quotes([ticker]).get(ticker)


def status() -> dict:
    """Connection summary for diagnostics / UI badges."""
    return {
        "configured": load_config() is not None,
        "sdk_installed": fyersModel is not None,
        "token_valid": _token_store.access_token() is not None,
        "socket_connected": _live_socket.connected,
        "symbols_tracked": len(_ticks),
    }


def close():
    """Stop the live socket. Call on app shutdown if needed."""
    _live_socket.close()


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    print("Status:", status())
    samples = ["RELIANCE.NS", "TATASTEEL.NS", "NXST.NS", "SILVERBEES.NS", "^NSEI", "^BSESN"]
    for s in samples:
        print(f"{s:15} -> {to_fyers_symbol(s)}")
    if is_ready():
        for t, q in get_quotes(samples).items():
            print(f"{t:15} ₹{q['ltp']:<10} prev {q['prev_close']}  ({q['via']})")
    else:
        print("No valid FYERS token yet — run: python fyers_login.py")
