"""One portfolio analysis shared by every page and session.

Analysing a portfolio asks the market for every holding, which can take seconds. The result depends only on the
holdings themselves, so it is kept for TTL seconds per exact set of holdings: a second tab, a new login or the Hub
reuses it, and any change to the holdings is a different key and is analysed afresh.
"""
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import risk_analyzer

TTL = 180          # seconds
_MAX_KEPT = 64

_kept = {}         # holdings key -> (time analysed, df, summary)
_busy = {}         # holdings key -> lock, so the same portfolio is analysed once at a time
_guard = threading.Lock()


def _key(assets):
    return tuple((a.name, a.asset_type, a.identifier, a.amount, a.quantity) for a in assets)


def peek(assets):
    """(df, summary, time analysed) if a fresh analysis is ready, else None. Never waits.

    Callers get their own copies: the pages write their composite score into the summary.
    """
    with _guard:
        hit = _kept.get(_key(assets))
    if hit is None or time.time() - hit[0] >= TTL:
        return None
    return hit[1].copy(), dict(hit[2]), hit[0]


def get(assets):
    """(df, summary, time analysed), analysing now if nothing fresh is ready."""
    key = _key(assets)
    with _guard:
        lock = _busy.setdefault(key, threading.Lock())
    try:
        with lock:
            ready = peek(assets)
            if ready:
                return ready
            now = time.time()
            # The analysis asks for live prices first and price histories after; fetching the histories meanwhile
            # (they are cached for the analysis to pick up) saves that second wait.
            with ThreadPoolExecutor(max_workers=8) as pool:
                for asset in assets:
                    pool.submit(risk_analyzer.fetch_history, asset, "2y")
                df, summary = risk_analyzer.analyze_portfolio(assets, period="2y", verbose=False)
            if df.empty:                       # nothing could be priced: don't make others wait on that answer
                return df, summary, now
            with _guard:
                _kept[key] = (now, df, summary)
                for old in sorted(_kept, key=lambda k: _kept[k][0])[:-_MAX_KEPT]:
                    del _kept[old]
            return df.copy(), dict(summary), now
    finally:
        with _guard:
            if not lock.locked():
                _busy.pop(key, None)


def warm(assets):
    """Start the analysis in the background so the next page finds it ready."""
    if not assets or peek(assets):
        return
    with _guard:
        if _key(assets) in _busy:
            return

    def _run():
        try:
            get(assets)
        except Exception:
            pass                               # the page that needs it will try again and report

    threading.Thread(target=_run, name="portfolio-warm", daemon=True).start()
