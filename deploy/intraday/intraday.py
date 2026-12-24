"""INTRADAY TOM — a separate copy of TOM that buys and sells the same day (paper money). Akshar's order, 15 Dec 2026.

Same eyes and brain as TOM (funnel, both lenses, portfolio brain, own Coach, journal and account); different rules:
  watch only until 09:50 (no buy at the 09:48 look, rule A); new buys 09:50-14:30; a list of 10 plus up to 10 more revealed by their strength today (from a
  reserve the live-winners scan refills from NSE's gainers every 15 min); at most 5 buys a day (2 by 10:30, 4 by 12:00), 18% each, never the same stock twice
  in a day; sell at -2% (stop) or +3% (target); from 15:10 sell everything; stop buying after a 2% loss on the day.
Runs from its own folder. No AI debates and no Minds: those allowances belong to TOM. News comes from his OWN feeds
(tom/own_news.py, NEWSBLACKOUT fix): a few business papers' RSS feeds no other TOM uses, one batch every 10 minutes, kept
in his own folder; he never asks Google or Yahoo for news. tom_data/own_news/OFF brings back the old way (NewsYieldsToTom).
Run:  python -m tom.intraday
"""
from __future__ import annotations

import collections
import logging
import time as time_module
from dataclasses import dataclass, replace
from datetime import datetime, time, timedelta
from typing import Callable

from tom import stock_filter
from tom.engine import DEFAULT_DATA_DIR, IST, TomEngine, now_ist
from tom.portfolio_brain import HoleRules
from tom.risk_guard import GuardVerdict, PortfolioView, Position, RiskGuard
from tom.settings import RiskLimits

log = logging.getLogger("tom")

OPEN_FROM, LAST_ENTRY, SQUARE_OFF = time(9, 50), time(14, 30), time(15, 10)
# A (Akshar, 24 Dec 2026): no buy at the 09:48 look. His 9 buys made there averaged -0.68% before costs, his 8 later buys
# +0.63%. First buy is now possible at 09:53.
# B (Akshar, 24 Dec 2026, MOODFIGHT): the mood lens may not block a stock that is clearly winning today. On 17 Dec it said
# SELL all day on BLS (+13%) and HUBTOWN (+8%); on 23 Dec on POLYMED (+4%). A mood SELL on a stock up 1%+ on the day and
# 1+ point better than NIFTY counts as no view; the classical lens and every normal gate (above the open, near the high,
# the guard) still decide.
WINNER_MIN_UP, WINNER_BEAT_MKT = 1.0, 1.0
MAX_BUYS_A_DAY, POSITION_PCT, TARGET_PCT = 5, 18.0, 3.0
EVERY_MIN, WATCH = 5, 10
# THE REVEAL LIST (Akshar, 22 Dec 2026: "a broken but time sensitive list of 30 where 10 slowly reveal themselves").
# The morning ranking keeps 30. He trades the top 10 from the start; the other 20 wait in a reserve, priced in the same
# single FYERS request, and one joins his list only after showing today's strength. Revealed names then face every
# normal rule (both views, the gates, the guard). Nothing about selling changes.
POOL = 30
REVEAL_FROM, REVEAL_UNTIL = time(9, 45), time(14, 0)
REVEAL_LADDER = ((time(10, 30), 3), (time(12, 0), 6), (time(14, 0), 10))    # at most this many revealed by each time
REVEAL_PER_LOOK = 2       # never more than two new names in one look: they reveal themselves slowly
REVEAL_STREAK = 2         # strong at this many looks in a row, so a single spike does not count
REVEAL_MIN_UP = 1.0       # up at least 1% on the day (against yesterday's close)
REVEAL_BEAT_MKT = 1.0     # and at least 1 point better than NIFTY on the day
REVEAL_NEAR_HIGH = 0.5    # and at or above its first price today, within 0.5% of its high so far
# SAVE A SLOT (Akshar, 23 Dec 2026, after 23 Dec spent all 5 buys at 09:48, before any winner was revealed): buys are
# spread over the day, so slots are left for the names the market proves strong later.
BUY_LADDER = ((time(10, 30), 2), (time(12, 0), 4), (time(14, 30), 5))      # at most this many buys by each time
# LIVE WINNERS (Akshar, 23 Dec 2026: "a fresh input from the market making him see who are the actual winners"). Every
# 15 minutes he reads NSE's public top-gainers lists (no FYERS, no news allowance) and adds new strong, liquid names to
# the reserve. They still have to pass the reveal test (two strong looks in a row) and every normal rule.
SCAN_FROM, SCAN_UNTIL, SCAN_EVERY_MIN = time(9, 40), time(13, 45), 15
SCAN_ADD = 5              # at most this many new names into the reserve per scan
RESERVE_MAX = 24          # never more than this many waiting: 10 + 10 revealed + 24 + 5 held + NIFTY = 50, one FYERS request
SCAN_MIN_UP, SCAN_MAX_UP = 1.0, 12.0     # up 1% to 12% on the day: above 12% is often a circuit or a one-off spike
SCAN_MIN_TURNOVER_CR = 25.0              # traded at least Rs 25 crore today, so a paper order could really fill
SCAN_MIN_PRICE = 50.0
SCAN_LISTS = ("NIFTY", "NIFTYNEXT50", "FOSec", "allSec")
GAINERS_URL = "https://www.nseindia.com/api/live-analysis-variations"
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
OFFSET_MIN = 3          # looks at :03, :08, :13 ... so he never asks for prices or news at the moment TOM does (:00, :15 ...)
NEWS_PAUSE_MIN = 60     # if the news site says 'too many requests', he goes quiet and leaves it to TOM

LIMITS = RiskLimits(max_daily_loss_pct=2.0, max_position_pct=POSITION_PCT, stop_loss_pct=2.0, max_open_positions=5,
                    min_cash_pct=10.0, rotate_when_full=False, trail_enabled=False)
HOLES = HoleRules(max_rejustify_exits_per_day=0, rebuy_cooldown_days=0)      # multi-day rules make no sense in one day


def buys_allowed_by(now: time) -> int:
    for until, most in BUY_LADDER:
        if now <= until:
            return most
    return MAX_BUYS_A_DAY


@dataclass
class IntradayGuard(RiskGuard):
    """TOM's risk guard with a clock: entry window, daily buy count, target, and the 15:10 square-off."""
    clock: Callable[[], datetime] = now_ist
    bought_today: Callable[[], list] = list

    def check_buy(self, symbol: str, price: float, desired_value: float, view: PortfolioView) -> GuardVerdict:
        now = self.clock().astimezone(IST).time()
        if now < OPEN_FROM:
            return GuardVerdict(False, 0, f"Intraday: only watching until {OPEN_FROM:%H:%M}")
        if now > LAST_ENTRY:
            return GuardVerdict(False, 0, f"Intraday: no new buys after {LAST_ENTRY:%H:%M}")
        bought = self.bought_today()
        if symbol in bought or symbol in view.positions:
            return GuardVerdict(False, 0, "Intraday: already traded this stock today")
        if len(set(bought) | set(view.positions)) >= MAX_BUYS_A_DAY:     # positions: buys made earlier in this same cycle
            return GuardVerdict(False, 0, f"Intraday: {MAX_BUYS_A_DAY} buys today, the daily limit")
        most = buys_allowed_by(now)
        if len(set(bought) | set(view.positions)) >= most:
            return GuardVerdict(False, 0, f"Intraday: {most} buys allowed by now; saving a slot for today's proven winners")
        return super().check_buy(symbol, price, view.value * POSITION_PCT / 100.0, view)

    def _why_exit(self, sym: str, price: float, pos: Position) -> str:
        if self.clock().astimezone(IST).time() >= SQUARE_OFF:
            return f"Intraday square-off at {SQUARE_OFF:%H:%M}: nothing is held overnight"
        if sym not in self.bought_today():
            return "Intraday: left over from an earlier day, sold at the first chance"
        if pos.average_cost > 0 and price >= pos.average_cost * (1 + TARGET_PCT / 100.0):
            return f"Intraday target: up {(price / pos.average_cost - 1) * 100:.1f}% (target {TARGET_PCT:g}%)"
        return ""

    def trailing_exits(self, view: PortfolioView) -> list[str]:
        out = [s for s in super().stop_loss_exits(view)]            # already sold by the stop step
        return sorted(s for s, p in view.positions.items()
                      if s in view.prices and s not in out and self._why_exit(s, view.prices[s], p))

    def trailing_reason(self, sym: str, price: float, pos: Position) -> str:
        return self._why_exit(sym, price, pos)


def build(market, data_dir: str = DEFAULT_DATA_DIR, clock: Callable[[], datetime] = now_ist, **kw) -> TomEngine:
    """The intraday engine: TOM's engine, no anchor funds, the intraday guard."""
    eng = TomEngine(market, data_dir=data_dir, limits=LIMITS, plan=None, holes=HOLES, clock=clock,
                    debater=None, minds=None, **kw)

    def bought_today() -> list:
        day = clock().astimezone(IST).date().isoformat()
        return [t["symbol"] for t in eng.broker.load().get("transactions", [])
                if t.get("type") == "BUY" and str(t.get("timestamp", "")).startswith(day)]
    eng.guard = IntradayGuard(LIMITS, None, clock, bought_today)
    eng.behavioural.evaluate = _mood_spares_winners(eng.behavioural.evaluate)
    return eng


def is_winner_today(snapshot) -> bool:
    """B: up WINNER_MIN_UP% on the day and WINNER_BEAT_MKT points better than NIFTY."""
    try:
        day, mkt = float(snapshot.day_change_pct), float(snapshot.market_change_pct)
    except (TypeError, ValueError, AttributeError):
        return False
    return day >= WINNER_MIN_UP and day - mkt >= WINNER_BEAT_MKT


def _mood_spares_winners(evaluate):
    """B (MOODFIGHT): wrap the mood lens so its SELL on a stock that is winning today counts as no view (HOLD)."""
    from tom.models import Action, LensView

    def wrapped(snapshot, settings):
        view = evaluate(snapshot, settings)
        if view.action is Action.SELL and is_winner_today(snapshot):
            return LensView(view.lens, Action.HOLD, 0.0, 0.0,
                            (f"Mood SELL set aside: {snapshot.symbol} is up {snapshot.day_change_pct:+.1f}% today, "
                             f"NIFTY {snapshot.market_change_pct:+.1f}% (Intraday rule B, MOODFIGHT)",) + tuple(view.reasons))
        return view
    return wrapped


class SharedFyers:
    """FYERS allows 5,000 requests a day on the login both TOMs share. This one makes a single combined request per
    cycle and is refused any other, so he uses under 200 a day; a stock FYERS misses falls back to the public feed."""
    DAILY_MAX = 200
    FROZEN_LOOKS = 3                          # this many looks in a row with every price the same: something is stuck

    def __init__(self, feed):
        self.feed, self.sent, self._open, self._real = feed, 0, False, feed._rest_quotes
        self._last, self._same, self.last = {}, 1, {}
        feed.data_ws = None                  # no live stream: that belongs to TOM
        feed.REST_QUOTE_TTL = EVERY_MIN * 60 - 30      # also the oldest price he accepts: never the previous look's
        feed._rest_quotes = self._gate

    def _gate(self, cfg, token, syms):
        if self._open and self.sent < self.DAILY_MAX and time_module.time() >= getattr(self.feed, "_rest_open_until", 0):
            self.sent += 1
            self._real(cfg, token, syms)

    def refresh(self, symbols) -> int:
        """One combined request for every symbol this cycle needs; returns how many fresh prices it brought.
        The fresh quotes themselves are kept in ``last`` ({'SYM': quote}, the index as '^NSEI') for the reveal list."""
        self._open, asked, self.last = True, time_module.time(), {}
        try:
            got = self.feed.get_quotes([f"{s}.NS" for s in sorted(set(symbols))] + ["^NSEI"])
            self.last = {t[:-3] if t.endswith(".NS") else t: q for t, q in got.items() if q.get("ts", 0) >= asked}
            return sum(q["ts"] >= asked for q in got.values())
        except Exception:
            log.exception("FYERS refresh failed; using the public feed")
            return 0
        finally:
            self._open = False

    def watch(self, prices: dict) -> bool:
        """Compare the prices he really used (any source) with the last look's; log an ERROR if all stand still."""
        both = [s for s in prices if s in self._last]
        self._same = self._same + 1 if both and all(prices[s] == self._last[s] for s in both) else 1
        self._last = prices or self._last
        if self._same >= self.FROZEN_LOOKS:
            log.error("ERROR: all %d prices unchanged for %d looks in a row: they are probably frozen", len(both), self._same)
        return self._same >= self.FROZEN_LOOKS


class NewsYieldsToTom:
    """TOM gets the fastest news at all times. If a news request is refused, this one stops asking for an hour."""

    def __init__(self, module, clock: Callable[[], datetime] = now_ist):
        self.real, self.error, self.clock, self.until = module.fetch_news, module.NewsSourceError, clock, None
        module.fetch_news = self

    def __call__(self, *a, **kw):
        if self.until and self.clock() < self.until:
            raise self.error("paused: news requests are left to TOM")
        try:
            return self.real(*a, **kw)
        except self.error:
            self.until = self.clock() + timedelta(minutes=NEWS_PAUSE_MIN)
            raise


class RevealList:
    """The reveal list: top 10 from the morning, 20 more in reserve that join one by one as they prove themselves today.

    State lives in ``state['reveal']`` = {date, pool, revealed, streak, bars}; ``bars`` is this list's own record of each
    reserve name's first price and high today. A revealed name's bar is copied into the engine's intraday bars, so the
    engine's own entry gate (above the open, near the high) judges it by the whole day, not from the moment it joined.
    """

    def __init__(self, eng, clock: Callable[[], datetime] = now_ist):
        self.eng, self.clock = eng, clock

    def _save(self, state: dict) -> None:
        from tom.settings import write_json_atomic
        write_json_atomic(self.eng._state_path, state)

    def start(self) -> None:
        """After the morning filter: keep the top 10 as the list, the rest of the top 30 as the reserve. A restart on the
        same day keeps what was already revealed."""
        state, today = self.eng.load_state(), self.clock().astimezone(IST).date().isoformat()
        wl = state.get("watchlist") or {}
        names = list(wl.get("symbols") or [])
        if wl.get("date") != today or not names:
            return                                            # no fresh ranking: the fixed list, no reserve
        old = state.get("reveal") or {}
        keep = old if old.get("date") == today else {}
        source = keep.get("source", {})
        added = [s for s in keep.get("pool", []) if source.get(s) == "live winners" and s not in names]   # a restart keeps them
        revealed = list(dict.fromkeys(s for s in keep.get("revealed", []) if s in names or s in added))
        waiting_added = [s for s in added if s not in revealed]
        extra = len(names[WATCH:POOL]) + len(waiting_added) - len([s for s in revealed if s in names[WATCH:POOL]]) - RESERVE_MAX
        if extra > 0:                                         # keep one FYERS request: the oldest added names go
            drop = set(sorted(waiting_added, key=lambda s: keep.get("added_at", {}).get(s, ""))[:extra])
            added = [s for s in added if s not in drop]
        else:
            drop = set()
        pool = list(dict.fromkeys(names[WATCH:POOL] + added))
        clean = lambda d: {k: v for k, v in (d or {}).items() if k not in drop}     # a dropped name starts fresh if added again
        state["reveal"] = {"date": today, "pool": pool, "revealed": revealed, "streak": clean(keep.get("streak")),
                           "bars": clean(keep.get("bars")), "source": clean(source), "added_at": clean(keep.get("added_at"))}
        state["watchlist"] = {"date": today, "symbols": list(dict.fromkeys(names[:WATCH] + revealed))}
        self._save(state)
        log.info("reveal list: %d on the list, %d in reserve", WATCH + len(revealed), len(pool) - len(revealed))

    def reserve(self, state: dict | None = None) -> list:
        """Reserve names not yet revealed today: priced every look, in the same single request."""
        r = (state or self.eng.load_state()).get("reveal") or {}
        if r.get("date") != self.clock().astimezone(IST).date().isoformat():
            return []
        return [s for s in r.get("pool", []) if s not in r.get("revealed", [])]

    @staticmethod
    def allowed_by(now: time) -> int:
        for until, most in REVEAL_LADDER:
            if now <= until:
                return most
        return 0

    def update(self, quotes: dict) -> list:
        """One look: track each reserve name, reveal the strongest ones that qualify. Returns the names revealed now."""
        state = self.eng.load_state()
        r = state.get("reveal") or {}
        now = self.clock().astimezone(IST)
        if r.get("date") != now.date().isoformat():
            return []
        mkt = (quotes.get("^NSEI") or {}).get("chp")
        bars, streak, waiting = r.setdefault("bars", {}), r.setdefault("streak", {}), self.reserve(state)
        if mkt is None:                                        # (review 2: a missing index quote reset every streak)
            for s in waiting:                                  # still record today's open and high (review 3)
                p = (quotes.get(s) or {}).get("ltp")
                if p and p > 0:
                    bar = bars.setdefault(s, {"open": round(p, 4), "high": round(p, 4)})
                    bar["high"] = round(max(bar["high"], p), 4)
            state["reveal"] = r
            self._save(state)
            log.warning("reveal list: no NIFTY price this look; streaks kept as they are")
            return []
        strong = {}
        for s in waiting:
            q = quotes.get(s) or {}
            p, chp = q.get("ltp"), q.get("chp")
            if not p or p <= 0:
                streak[s] = 0                                  # no fresh price: no proof this look
                continue
            bar = bars.setdefault(s, {"open": round(p, 4), "high": round(p, 4)})
            bar["high"] = round(max(bar["high"], p), 4)
            ok = (chp is not None and mkt is not None and chp >= REVEAL_MIN_UP and chp - mkt >= REVEAL_BEAT_MKT
                  and p >= bar["open"] and p >= bar["high"] * (1 - REVEAL_NEAR_HIGH / 100.0))
            streak[s] = streak.get(s, 0) + 1 if ok else 0
            if streak[s] >= REVEAL_STREAK:
                strong[s] = chp
        new = []
        if REVEAL_FROM <= now.time() <= REVEAL_UNTIL:
            room = min(REVEAL_PER_LOOK, self.allowed_by(now.time()) - len(r.get("revealed", [])))
            new = sorted(strong, key=lambda s: (-strong[s], s))[:max(0, room)]
        if new:
            r["revealed"] = list(r.get("revealed", [])) + new
            wl = state.get("watchlist") or {"date": r["date"], "symbols": []}
            wl["symbols"] = list(wl.get("symbols", [])) + [s for s in new if s not in wl.get("symbols", [])]
            state["watchlist"] = wl
            day = state.get("intraday") or {}
            if day.get("date") != r["date"]:
                day = {"date": r["date"], "bars": {}}
            for s in new:
                day["bars"][s] = dict(bars[s])
            state["intraday"] = day
            for s in new:
                log.info("REVEALED %s: up %.2f%% vs NIFTY %+.2f%%, strong %d looks in a row (%d of %d today)",
                         s, strong[s], mkt, streak[s], r["revealed"].index(s) + 1, REVEAL_LADDER[-1][1])
        state["reveal"] = r
        self._save(state)
        return new


def _crore(text) -> float:
    """NSE writes turnover as '373.63 Cr' or '48.63 L' (lakh). Returns crore; 0 if unreadable."""
    try:
        s = str(text).replace(",", "").strip()
        if s.endswith("Cr"):
            return float(s[:-2])
        if s.endswith("L"):
            return float(s[:-1]) / 100.0
        return float(s) / 1e7
    except ValueError:
        return 0.0


class LiveWinners:
    """Every 15 minutes: NSE's public top-gainers lists -> new strong, liquid names into the reveal reserve.

    Only adds names to wait in the reserve; the reveal test and every normal rule still decide. Traps it refuses:
    a corporate action today (split/bonus make the % change false: BOSCHLTD showed -94% on its split day), a % change
    that does not match its own prices, a circuit-sized jump, thin trading, penny prices, names outside his universe.
    One NSE request per scan (about 17 a day), never FYERS, never the news allowance. If NSE fails, nothing changes.
    """

    def __init__(self, eng, reveal: RevealList, fetch=None, clock: Callable[[], datetime] = now_ist):
        self.eng, self.reveal, self.clock, self.last_scan = eng, reveal, clock, None
        self.fetch, self.fails, self.fail_day = fetch or self._nse, 0, None

    _session = None

    @classmethod
    def _nse(cls) -> dict:
        """One GET of the gainers list. Asks for gzip, not brotli: the server's Python cannot unpack brotli, so with the
        shared nse_live headers every answer was unreadable (BROTLIBLIND, 23 Dec). One session, kept all day."""
        if cls._session is None:
            cls._new_session()
        resp = cls._session.get(GAINERS_URL, params={"index": "gainers"}, timeout=5)
        if resp.status_code in (401, 403):                    # refused: fresh session, visit the home page once, one retry
            cls._new_session()
            try:
                cls._session.get("https://www.nseindia.com", timeout=5)
            except Exception:
                pass
            resp = cls._session.get(GAINERS_URL, params={"index": "gainers"}, timeout=5)
        resp.raise_for_status()
        return resp.json()

    @classmethod
    def _new_session(cls) -> None:
        import requests
        import nse_live
        cls._session = requests.Session()
        cls._session.headers.update({**nse_live.BROWSER_HEADERS, "Accept-Encoding": "gzip, deflate",
                                     "Accept": "application/json, text/plain, */*"})

    def _universe(self) -> tuple[set, set]:
        """Every NSE symbol his morning funnel knows (it has their price history), and the ASM/GSM-flagged ones to skip.
        Empty known set = no store: then only the other traps filter."""
        src = getattr(self.eng, "universe_source", None)
        if src is None:
            return set(), set()
        try:
            return set(src.latest_rows()), set(src.restricted())
        except Exception:
            return set(), set()

    def due(self) -> bool:
        now = self.clock().astimezone(IST)
        if not SCAN_FROM <= now.time() <= SCAN_UNTIL:
            return False
        if self.fail_day == now.date() and self.fails >= 2:
            return False                                       # NSE refused twice in a row: leave it alone for the day
        return self.last_scan is None or now - self.last_scan >= timedelta(minutes=SCAN_EVERY_MIN - 1)

    def pick(self, data: dict, known: set, skip: set) -> list:
        """The candidates in this NSE answer, strongest first: [(symbol, open, high, change%)]."""
        d = self.clock().astimezone(IST).date()
        today = f"{d.day:02d}-{MONTHS[d.month - 1]}-{d.year}"            # NSE writes 23-Dec-2026; no locale involved
        seen, out, self.cuts = set(), [], collections.Counter()
        for lst in SCAN_LISTS:
            for row in ((data.get(lst) or {}).get("data") or []):
                s = str(row.get("symbol", "")).upper()
                if not s or s in seen or s in skip or row.get("series") != "EQ":
                    continue
                seen.add(s)
                try:
                    ltp, prev, chp = float(row["ltp"]), float(row["prev_price"]), float(row["perChange"])
                    op, hi = float(row["open_price"]), float(row["high_price"])
                except (KeyError, TypeError, ValueError):
                    self.cuts["unreadable"] += 1; continue
                if known and s not in known:
                    self.cuts["unknown"] += 1; continue
                if str(row.get("ca_ex_dt", "")).lower() == today.lower():
                    self.cuts["action today"] += 1; continue                                   # split / bonus / dividend today: the % is not real
                if prev <= 0 or abs((ltp / prev - 1) * 100 - chp) > 0.5:
                    self.cuts["% mismatch"] += 1; continue                                   # its own prices disagree with its % change
                if not (SCAN_MIN_UP <= chp <= SCAN_MAX_UP) or ltp < SCAN_MIN_PRICE:
                    self.cuts["size/price"] += 1; continue
                if _crore(row.get("turnover")) < SCAN_MIN_TURNOVER_CR:
                    self.cuts["thin"] += 1; continue
                out.append((s, op, hi, chp))
        return sorted(out, key=lambda r: (-r[3], r[0]))

    def _make_room(self, r: dict, state: dict, want: int) -> None:
        """The reserve is full: drop waiting names that are not strong right now (streak 0), oldest live-winner names
        first, then the morning reserve from the bottom of its ranking. A name on a streak is never dropped."""
        waiting = self.reveal.reserve(state)
        over = len(waiting) + want - RESERVE_MAX
        if over <= 0:
            return
        streak, added_at = r.get("streak", {}), r.get("added_at", {})
        cold = [s for s in waiting if not streak.get(s)]
        order = sorted((s for s in cold if s in added_at), key=lambda s: added_at[s]) + \
                [s for s in reversed(waiting) if s in cold and s not in added_at]
        drop = set(order[:over])
        if drop:
            r["pool"] = [s for s in r.get("pool", []) if s not in drop]
            for s in drop:
                r.get("bars", {}).pop(s, None); added_at.pop(s, None); streak.pop(s, None)
            log.info("live winners: %s leave the reserve (not strong now) to make room", ", ".join(sorted(drop)))

    def scan(self) -> list:
        """One scan if due; returns the names added to the reserve."""
        if not self.due():
            return []
        self.last_scan = self.clock().astimezone(IST)
        state = self.eng.load_state()
        r = state.get("reveal") or {}
        if r.get("date") != self.last_scan.date().isoformat():
            return []
        try:
            data = self.fetch()
        except Exception as e:                                   # NSE down or refusing: trade the list as it is
            day = self.last_scan.date()
            self.fails = self.fails + 1 if self.fail_day == day else 1
            self.fail_day = day
            log.log(logging.ERROR if self.fails >= 2 else logging.WARNING,
                    "%slive winners: NSE gainers unavailable (%s, %d in a row); reserve unchanged%s",
                    "ERROR: " if self.fails >= 2 else "", type(e).__name__, self.fails,
                    "; LIVE WINNERS OFF for the rest of today" if self.fails >= 2 else "")
            return []
        self.fails = 0
        pool = list(r.get("pool", []))
        skip = set(pool) | set((state.get("watchlist") or {}).get("symbols", [])) | set(self.eng.broker.load().get("holdings", {}))
        known, risky = self._universe()
        skip |= risky
        cands = self.pick(data, known, skip)
        log.info("live winners: %d candidates (cut: %s)", len(cands), dict(self.cuts) or "none")
        want = min(SCAN_ADD, len(cands))
        self._make_room(r, state, want)
        room = max(0, min(want, RESERVE_MAX - len(self.reveal.reserve(state))))
        new, pool = cands[:room], list(r.get("pool", []))         # the pool as it is after making room
        if not new:
            state["reveal"] = r
            self.reveal._save(state)
            return []
        bars = r.setdefault("bars", {})
        added_at = r.setdefault("added_at", {})
        for s, op, hi, chp in new:
            pool.append(s)
            added_at[s] = self.last_scan.isoformat()
            bars[s] = {"open": round(op, 4), "high": round(max(op, hi), 4)}   # the real open and high from NSE
        r["pool"], r["source"] = pool, {**r.get("source", {}), **{s: "live winners" for s, *_ in new}}
        state["reveal"] = r
        self.reveal._save(state)
        log.info("LIVE WINNERS: %s join the reserve (%s)", ", ".join(s for s, *_ in new),
                 ", ".join(f"{s} {c:+.1f}%" for s, _, _, c in new))
        return [s for s, *_ in new]


def next_look(now: datetime) -> datetime:
    """The next 5-minute look, three minutes off TOM's clock."""
    from tom.__main__ import _next_slot
    shift = timedelta(minutes=OFFSET_MIN)
    return _next_slot(now - shift, EVERY_MIN) + shift


def screen_labels(rep):
    """SQUAREOFFLABEL (23 Dec): the engine files the 15:10 square-off under TRAILING_STOP (it rides the trailing-exit step).
    For the log line only, call it SQUARE_OFF. The journal keeps TRAILING_STOP, so the Coach and Reviewer see nothing new."""
    for d in rep.decisions:
        if d.get("path") == "TRAILING_STOP" and str(d.get("reason", "")).startswith("Intraday square-off"):
            d["path"] = "SQUARE_OFF"
    return rep


def look(eng, fyers: SharedFyers, reveal: "RevealList | None" = None, winners: "LiveWinners | None" = None) -> None:
    """One look at the market: the live-winners scan (every 15 minutes), one combined price request (his list, his
    holdings and the reserve), the reveal list, then one cycle."""
    from tom.__main__ import _log_report
    if winners:
        try:
            winners.scan()
        except Exception:
            log.exception("live winners scan failed; reserve unchanged")
    try:
        names = (eng.load_state().get("watchlist") or {}).get("symbols") or list(eng.universe)
        names = list(names) + list(eng.broker.load().get("holdings", {}))
        extra = reveal.reserve() if reveal else []
        got = fyers.refresh(names + extra)
        log.info("FYERS prices: %d fresh of %d; requests today: %d", got, len(set(names + extra)) + 1, fyers.sent)
        if reveal:
            try:
                reveal.update(fyers.last)
            except Exception:
                log.exception("reveal list failed this look; trading his list as it is")
        rep = screen_labels(eng.run_cycle()); _log_report(rep)
        if rep.market_open:
            fyers.watch({d["symbol"]: d["price"] for d in rep.decisions})
    except Exception:
        log.exception("cycle crashed; trying again next slot")


def last_tries(eng, fyers: SharedFyers, clock: Callable[[], datetime] = now_ist, sleep=time_module.sleep) -> None:
    """After the 15:28 look: if a stock had no price and is still held, look again each new minute until the close."""
    while eng.broker.load().get("holdings"):
        wake = clock().astimezone(IST).replace(second=2, microsecond=0) + timedelta(minutes=1)     # a missed quote is remembered for its minute
        if wake.time() >= time(15, 30):
            break
        sleep(max(1.0, (wake - clock()).total_seconds()))
        look(eng, fyers)


def main() -> int:
    from tom.__main__ import _log_filter, _log_report, _setup_logging, default_history_feed, default_universe
    from tom.data import LiveMarketData
    import fyers_feed
    import news_sentiment
    import news_sources
    from tom import own_news
    fyers = SharedFyers(fyers_feed)
    _setup_logging(DEFAULT_DATA_DIR)              # REVIEW 24 Dec: first, so the 'own news ON/OFF' line reaches runner.log
    try:
        own = own_news.install(news_sentiment, news_sources, DEFAULT_DATA_DIR)    # NEWSBLACKOUT fix: his own feeds
    except Exception:
        log.exception("own news failed to start; the old news path is used")
        own = None
    if own is None:
        NewsYieldsToTom(news_sentiment)
    stock_filter.WATCHLIST_SIZE, stock_filter.EVENT_SHORTLIST = POOL, POOL   # rank 30, all with a news read (SHORTPOOL fix 22 Dec); trade 10; 20 wait in reserve
    eng = build(LiveMarketData(), universe_source=default_universe(DEFAULT_DATA_DIR),
                history_feed=default_history_feed(DEFAULT_DATA_DIR), max_workers=2)
    log.info("INTRADAY TOM started (paper money; separate from TOM)")
    reveal = RevealList(eng)
    winners = LiveWinners(eng, reveal)
    try:
        _log_filter(eng.run_filter())
        reveal.start()
    except Exception:
        log.exception("morning filter failed; using the fixed list")
    while True:
        time_module.sleep(max(1.0, (next_look(now_ist()) - now_ist()).total_seconds()))
        look(eng, fyers, reveal, winners)
        if now_ist().astimezone(IST).time() >= time(15, 28):
            break
    last_tries(eng, fyers)
    held = eng.broker.load().get("holdings", {})
    log.log(logging.ERROR if held else logging.INFO, "end of day: %s", f"STILL HOLDING {list(held)}" if held else "flat, all cash")
    time_module.sleep(max(1.0, (now_ist().replace(hour=15, minute=50, second=0) - now_ist()).total_seconds()))
    try:
        _log_report(eng.run_cycle())                    # after the close: grading, Coach, diary
    except Exception:
        log.exception("evening review failed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
