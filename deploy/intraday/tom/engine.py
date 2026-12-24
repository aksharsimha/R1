"""One TOM trading cycle, wired end to end.

``TomEngine.run_cycle()`` is the single entry point. The tab's "Run a cycle"
button calls it, and a future scheduled job (``python -m tom``) will too.

* Market open   -> stop-loss exits, then lenses -> TOM -> risk guard -> paper trade
                   for every stock in the universe, each journaled by the Reviewer.
* Every cycle   -> the Reviewer fills in outcomes that have matured.
* Market closed -> the Coach reviews, if 3 trading days have passed since its last review.

Market data and the paper account are injected (``MarketData``, ``Broker``) so the
whole cycle can be tested without the network.
"""

from __future__ import annotations

import json
import os
import threading
import time as time_module
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Callable, Optional, Protocol

from tom.agent import Tom
from tom.coach import WEEKLY_REVIEW_DAYS, Coach, CoachReport, week_key
from tom.costs import trade_costs
from tom.market_calendar import is_trading_day, trading_days_between
from tom.portfolio_brain import (HoleRules, PortfolioBrain, classify_entry, load_sectors, root_cause,
                                 write_postmortem)
from tom.debate import (CALLS_PER_DEBATE, MAX_CALLS_PER_DAY, MAX_DEBATES_PER_CYCLE, MIN_CONVICTION_TO_DEBATE,
                        NOON_HOUR, RESERVE_MIN_CONVICTION, Debate, DebateBudget, DebateResult)
from tom.lenses import BehaviouralLens, ClassicalLens
from tom.minds import MindsBook, MindsPanel, gated_votes_by_symbol, score_minds, votes_by_symbol
from tom.casebook import CaseBook, falsifier_text
from tom import stock_filter
from tom.models import Action, Decision, DecisionPath, GuardVerdict, LensView, MarketSnapshot
from tom.performance import Performance
from tom.reviewer import Execution, Reviewer
from tom.risk_guard import PortfolioView, Position, RiskGuard
from tom.settings import CoreSatellitePlan, RiskLimits, SettingsStore, write_json_atomic
from tom import diary
try:                        # the reward economy is an optional bolt-on; the engine runs fine without it
    from tom import rewards
    from tom.settings import RewardPolicy
except Exception:
    rewards = None
    RewardPolicy = None

IST = timezone(timedelta(hours=5, minutes=30))   # India has no daylight saving
DEFAULT_DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tom_data")
STARTING_CAPITAL = 100_000.0     # ₹1 lakh of virtual money
MARKET_CLOSE = time(15, 30)      # the Coach writes its daily note only after this, IST
DEFAULT_UNIVERSE = (
    "RELIANCE", "TCS", "INFY", "HDFCBANK", "ICICIBANK", "SBIN", "ITC", "BHARTIARTL", "LT",
    "WIPRO", "AXISBANK", "KOTAKBANK", "SUNPHARMA", "BAJFINANCE", "TITAN", "ASIANPAINT", "MARUTI",
)

# Streamlit serves every user from one process; only one cycle may touch TOM's files at a time.
_CYCLE_LOCK = threading.Lock()
CYCLE_LOCK_STALE_SECONDS = 15 * 60   # a cycle takes ~1 minute; an older lock is from a crash
BREAKOUT_WINDOW = 20                  # a new high over this many prior closes counts as a breakout

# Intraday entry trigger (entry timing, not a risk limit). A fresh buy waits until the
# stock shows intraday strength: at or above today's open, and within INTRADAY_HIGH_PULLBACK
# of the day's high so far. This keeps TOM from buying a daily BUY signal into an intraday
# fade; if the trigger isn't met this cycle the buy is deferred (HOLD) and reconsidered next
# cycle. The open and running high are tracked per symbol across the day's cycles in state.
INTRADAY_ENTRY_ENABLED = True
INTRADAY_HIGH_PULLBACK = 0.005       # 0.5%: how far below the day's high a buy may still fire


def intraday_gate(bar: Optional[dict], price: float,
                  pullback: float = INTRADAY_HIGH_PULLBACK) -> tuple[bool, str]:
    """Whether a fresh buy may fire now, given the day's intraday ``bar`` ({open, high}).

    Returns ``(ok, reason)``. A buy fires only at or above today's open and within
    ``pullback`` of the day's high so far — intraday confirmation, not a fade. With no
    bar yet (the first look of the day) or a non-positive price, it does not block.
    """
    if bar is None or price <= 0:
        return True, ""
    price = round(price, 4)   # the stored open/high are rounded too; compare like with like
    if price < bar["open"]:
        return False, f"price {price:.2f} is below today's open {bar['open']:.2f}"
    if bar["high"] > 0 and price < bar["high"] * (1 - pullback):
        return False, f"price {price:.2f} is {1 - price / bar['high']:.1%} off today's high {bar['high']:.2f}"
    return True, ""


def now_ist() -> datetime:
    """Current time in India (IST)."""
    return datetime.now(IST)


class MarketData(Protocol):
    """What TOM needs from a market-data source (live, or a fake in tests)."""
    def is_open(self, now: datetime) -> bool:
        """Is the NSE open for trading at this moment?"""
    def snapshot(self, symbol: str, now: datetime) -> Optional[MarketSnapshot]:
        """Everything TOM may know about one stock now, or None if there's no price."""
    def price(self, symbol: str) -> Optional[float]:
        """Latest price only, for the core index fund."""
    def daily_closes(self, symbol: str) -> list[tuple[date, float]]:
        """Daily closing prices, oldest first, for trends and outcomes."""


class Broker(Protocol):
    """What TOM needs from a paper account (the real one, or a fake in tests)."""
    def load(self) -> dict:
        """Load the account."""
    def save(self, account: dict) -> None:
        """Save the account."""
    def buy(self, account: dict, symbol: str, quantity: int, price: float) -> None:
        """Buy shares (raises ValueError if the account refuses)."""
    def sell(self, account: dict, symbol: str, quantity: int, price: float) -> None:
        """Sell shares (raises ValueError if the account refuses)."""


class PaperBroker:
    """TOM's own paper account, stored with the same format as students' accounts.

    A new account starts with ``starting_capital`` of virtual cash and no monthly
    SIP top-ups, so TOM's returns come only from his own trading.
    """

    USERNAME = "tom"

    def __init__(self, data_dir: str, starting_capital: float = STARTING_CAPITAL):
        self.data_dir = data_dir
        self.starting_capital = starting_capital

    def load(self) -> dict:
        """Load TOM's account, creating it with the starting capital on first use."""
        import virtual_trading
        path = os.path.join(self.data_dir, "users", self.USERNAME, "virtual_trading.json")
        if not os.path.exists(path):
            account = virtual_trading.load_account(self.USERNAME, self.data_dir)
            account["cash"] = float(self.starting_capital)
            account["starting_capital"] = float(self.starting_capital)
            account["sim_state"]["next_sip_date"] = None      # no SIP for TOM
            account["transactions"] = []
            virtual_trading.save_account(account, self.USERNAME, self.data_dir)
        account = virtual_trading.load_account(self.USERNAME, self.data_dir)
        account["starting_capital"] = self._stored_starting_capital(path)
        return account

    def _stored_starting_capital(self, path: str) -> float:
        try:
            with open(path, "r", encoding="utf-8") as fh:
                return float(json.load(fh).get("starting_capital", self.starting_capital))
        except (OSError, ValueError):
            return float(self.starting_capital)

    def save(self, account: dict) -> None:
        """Save TOM's account to tom_data/users/tom."""
        import virtual_trading
        virtual_trading.save_account(account, self.USERNAME, self.data_dir)

    def buy(self, account: dict, symbol: str, quantity: int, price: float) -> float:
        """Buy through virtual_trading.buy and charge the trading costs; returns the costs."""
        import virtual_trading
        virtual_trading.buy(account, symbol, quantity, price)
        return self._charge(account, symbol, "BUY", quantity, price)

    def sell(self, account: dict, symbol: str, quantity: int, price: float) -> float:
        """Sell through virtual_trading.sell and charge the trading costs; returns the costs."""
        import virtual_trading
        virtual_trading.sell(account, symbol, quantity, price)
        return self._charge(account, symbol, "SELL", quantity, price)

    @staticmethod
    def _charge(account: dict, symbol: str, side: str, quantity: float, price: float) -> float:
        total = trade_costs(symbol, side, quantity, price)["total"]
        account["cash"] = float(account.get("cash", 0.0)) - total
        metrics = account.setdefault("metrics", {})
        metrics["total_costs"] = round(float(metrics.get("total_costs", 0.0)) + total, 2)
        account["transactions"][-1]["costs"] = total
        return total


@dataclass
class CycleReport:
    """What happened in one cycle: decisions, trades, errors and the Coach's result."""
    started_at: str
    market_open: bool = False
    decisions: list[dict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    outcomes_filled: int = 0
    coach: Optional[CoachReport] = None
    note: str = ""
    debates: int = 0

    @property
    def trades(self) -> list[dict]:
        """Only the decisions that turned into an executed order."""
        return [d for d in self.decisions if d["executed_quantity"]]


@dataclass
class MindsReport:
    """What the morning Minds run did: opinions recorded, graded, and each Mind's score."""
    started_at: str
    opinions: int = 0
    graded: int = 0
    errors: list[str] = field(default_factory=list)
    scores: dict = field(default_factory=dict)
    note: str = ""


@dataclass
class FilterReport:
    """What the morning stock-filter run did: the funnel counts and the top picks."""
    started_at: str
    scanned: int = 0       # whole NSE list seen this morning (stage 1 in)
    liquid: int = 0        # survived the liquidity cut (stage 1 out / stage 2 in)
    ranked: int = 0        # had enough history to score (stage 2)
    top: list = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    note: str = ""


class TomEngine:
    """Runs TOM's cycles, wiring data, lenses, brains, guard, account, Reviewer and Coach together."""
    def __init__(
        self,
        market: MarketData,
        *,
        data_dir: str = DEFAULT_DATA_DIR,
        broker: Optional[Broker] = None,
        limits: RiskLimits = RiskLimits(),
        reward_policy=None,
        plan: Optional[CoreSatellitePlan] = CoreSatellitePlan(),
        universe: tuple[str, ...] = DEFAULT_UNIVERSE,
        clock: Callable[[], datetime] = now_ist,
        max_workers: int = 8,
        debater: Optional[Debate] = None,
        minds: Optional[MindsPanel] = None,
        universe_source=None,
        history_feed=None,
        holes: Optional[HoleRules] = None,
    ):
        self.market = market
        self.debater = debater
        self.minds = minds
        self.universe_source = universe_source
        self.history_feed = history_feed
        self.minds_book = MindsBook(data_dir)
        self.data_dir = data_dir
        self.broker = broker or PaperBroker(data_dir)
        self.plan = plan
        self.guard = RiskGuard(limits, plan)
        self.reward_policy = reward_policy if reward_policy is not None else (RewardPolicy() if RewardPolicy else None)
        self.universe = universe
        self.clock = clock
        self.max_workers = max_workers
        self.store = SettingsStore(data_dir)
        self.reviewer = Reviewer(data_dir)
        self.coach = Coach(self.store, data_dir)
        self.diarist = diary.Diarist.from_debater(debater, data_dir)
        self.performance = Performance(data_dir)
        self.classical = ClassicalLens()
        self.behavioural = BehaviouralLens()
        self.tom = Tom()
        # The 7 logical holes patch (R-4..R-12). HoleRules(enabled=False) = the old TOM, exactly.
        self.brain = PortfolioBrain(holes if holes is not None else HoleRules(),
                                    load_sectors(os.path.join(data_dir, "sectors.json")))
        self._cycle_state: dict = {}
        self.casebook = CaseBook(data_dir)             # S-7 / S-9 / S-11 / S-12
        self._state_path = os.path.join(data_dir, "state.json")
        self._lock_path = os.path.join(data_dir, ".cycle.lock")

    # ── public ────────────────────────────────────────────────────────────

    def run_cycle(self) -> CycleReport:
        """Run one full cycle (only one at a time, even across programs) and report what happened."""
        busy = CycleReport(started_at=self.clock().isoformat(), note="Another TOM cycle is already running")
        if not _CYCLE_LOCK.acquire(blocking=False):
            return busy
        try:
            if not self._take_file_lock():
                return busy
            try:
                return self._run_cycle()
            finally:
                self._release_file_lock()
        finally:
            _CYCLE_LOCK.release()

    def run_minds(self) -> MindsReport:
        """Run every Mind once over the universe, record each opinion, and grade matured ones.

        Separate from ``run_cycle``: the Minds are observers in Stage 1, so this
        touches only the Minds journal, never the account. Meant to run once each
        trading morning on the server.
        """
        now = self.clock()
        report = MindsReport(started_at=now.isoformat())
        if self.minds is None:
            report.note = "No Minds configured"
            return report
        core = self.plan.core_symbol if self.plan else None
        account = self.broker.load()
        symbols = sorted((set(self.universe) | set(account.get("holdings", {}))) - {core})
        fetch = CycleReport(started_at=now.isoformat())
        snapshots = self._fetch_snapshots(symbols, now, fetch)
        report.errors.extend(fetch.errors)
        for symbol in symbols:
            snapshot = snapshots.get(symbol)
            if snapshot is None:
                continue
            for opinion in self.minds.opine(snapshot):
                self.minds_book.record(opinion, decided_at=snapshot.taken_at, base_price=snapshot.price)
                report.opinions += 1
        try:
            report.graded = self.minds_book.fill_outcomes(self.market.daily_closes, now.date())
        except Exception as exc:
            report.errors.append(f"Minds grading failed: {exc}")
        report.scores = {name: s.to_dict() for name, s in score_minds(self.minds_book.records()).items()}
        return report

    def run_filter(self, pool: Optional[tuple[str, ...]] = None) -> FilterReport:
        """Run the morning funnel — full NSE list → liquid ~500 → top 30 → the day's watchlist.

        A once-a-morning job, separate from ``run_cycle`` and ``run_minds``. With a
        universe source (``tom/nse_universe.py``) it scans the whole market from one
        bhavcopy download; without one, or if NSE is unreachable, it falls back to a
        curated pool. Either way it writes ``state['watchlist']`` and the cycle then
        trades that, plus whatever TOM already holds.
        """
        now = self.clock()
        report = FilterReport(started_at=now.isoformat())
        core = self.plan.core_symbol if self.plan else None
        benchmark_return = self._benchmark_return(core, report)

        closes_by_symbol, volumes_by_symbol = self._funnel_universe(now, core, report)
        if closes_by_symbol is None:
            pool = tuple(s for s in (pool or stock_filter.CANDIDATE_POOL) if s != core)
            closes_by_symbol, volumes_by_symbol = self._pool_history(pool, report)
            report.scanned = report.liquid = len(closes_by_symbol)

        ranked = stock_filter.rank_pool(closes_by_symbol, benchmark_return,
                                        volumes_by_symbol=volumes_by_symbol)
        report.ranked = len(closes_by_symbol)
        ranked = self._apply_event_points(ranked, closes_by_symbol, volumes_by_symbol,
                                          benchmark_return, now, report)
        report.top = [{"symbol": s.symbol, "points": s.points, "reason": s.reason} for s in ranked]
        state = self.load_state()
        state["watchlist"] = {"date": now.date().isoformat(), "symbols": [s.symbol for s in ranked]}
        write_json_atomic(self._state_path, state)
        if not ranked:
            report.note = "No stocks ranked; the cycle falls back to the fixed list"
        return report

    def _apply_event_points(self, ranked, closes_by_symbol, volumes_by_symbol,
                            benchmark_return: float, now: datetime, report: FilterReport):
        """Second funnel pass: read news for the top ``EVENT_SHORTLIST`` and add the event points.

        The 85-point pass ranks the whole liquid list cheaply (no news); only the
        shortlist gets a news read, then it's re-scored to 100 and the top 30 taken.
        Degrade-safe: a name with no news just keeps its 85-point score.
        """
        shortlist = ranked[:stock_filter.EVENT_SHORTLIST]
        if not shortlist:
            return ranked
        symbols = [s.symbol for s in shortlist]
        snaps = self._fetch_snapshots(symbols, now, CycleReport(started_at=now.isoformat()))
        rescored = []
        for score in shortlist:
            snap = snaps.get(score.symbol)
            event_score = (stock_filter.news_event_score([(n.sentiment, n.relevance) for n in snap.news])
                           if snap is not None and snap.news else None)
            closes = list(closes_by_symbol.get(score.symbol, []))
            volumes = (volumes_by_symbol or {}).get(score.symbol)
            result = stock_filter.score_stock(
                closes[:-1], closes[-1], benchmark_return,
                volumes=list(volumes) if volumes is not None else None,
                event_score=event_score,
            ) if len(closes) > stock_filter.MIN_HISTORY else None
            rescored.append(stock_filter.FilterScore(score.symbol, result.points, result.reason)
                            if result is not None else score)
        rescored.sort(key=lambda s: s.points, reverse=True)
        return rescored[:stock_filter.WATCHLIST_SIZE]

    def _benchmark_return(self, core: Optional[str], report: FilterReport) -> float:
        if not core:
            return 0.0
        try:
            return stock_filter.window_return([c for _d, c in self.market.daily_closes(core)])
        except Exception as exc:
            report.errors.append(f"benchmark ({core}) failed: {exc}")
            return 0.0

    def _funnel_universe(self, now: datetime, core: Optional[str], report: FilterReport):
        """Full market → liquidity cut → closes + volumes for the survivors, or (None, None).

        Returns ``(None, None)`` when there is no universe source or it yields nothing,
        so the caller falls back to the curated pool.
        """
        source = self.universe_source
        if source is None:
            return None, None
        try:
            source.refresh(now.date())
            rows = source.latest_rows()
        except Exception as exc:
            report.errors.append(f"NSE universe unavailable, using the fallback pool: {exc}")
            return None, None
        if not rows:
            report.errors.append("NSE universe empty, using the fallback pool")
            return None, None
        report.scanned = len(rows)
        liquid = set(stock_filter.liquid_universe(
            rows, exclude=source.restricted(), median_turnovers=source.median_turnovers()))
        liquid -= set(self.plan.anchor_candidates) if self.plan else set()
        report.liquid = len(liquid)
        return source.closes_by_symbol(liquid), source.volumes_by_symbol(liquid)

    def _pool_history(self, pool: tuple[str, ...], report: FilterReport):
        """Closes (and volume if we have it) for the fallback pool.

        Prefers the stored history feed (``tom/history_feed.py``: closes + volume,
        survives NSE being down); if there's no feed or it's empty, falls back to
        the market's daily closes alone (no volume points).
        """
        if self.history_feed is not None:
            try:
                self.history_feed.refresh(pool)
                subset = set(pool)
                closes = self.history_feed.closes_by_symbol(subset)
                if closes:
                    return closes, self.history_feed.volumes_by_symbol(subset)
                report.errors.append("History feed empty; using the market's daily closes (no volume)")
            except Exception as exc:
                report.errors.append(f"History feed failed, using daily closes: {exc}")
        closes_by_symbol: dict[str, list[float]] = {}
        for symbol in pool:
            try:
                closes_by_symbol[symbol] = [c for _d, c in self.market.daily_closes(symbol)]
            except Exception as exc:
                report.errors.append(f"{symbol}: closes failed: {exc}")
        return closes_by_symbol, None

    def _view_without(self, account: dict, prices: dict, drop: str, day_start_value: float):
        """A portfolio view as if ``drop`` had just been sold — its slot freed and its
        value moved into cash — used to check a rotation buy will actually place before we
        sell the laggard. (Crediting the proceeds keeps total value steady, so this trial
        doesn't look like an intraday loss and wrongly trip the daily-loss guard.)"""
        holdings = account.get("holdings", {})
        trimmed = dict(account)
        trimmed["holdings"] = {s: h for s, h in holdings.items() if s != drop}
        dropped = holdings.get(drop)
        cash = float(account.get("cash", 0.0))
        if dropped and prices.get(drop):
            cash += float(dropped.get("quantity", 0)) * float(prices[drop])
        trimmed["cash"] = cash
        return self._view(trimmed, prices, day_start_value)

    def _rotation_target(self, view, in_watchlist: set, limits) -> Optional[str]:
        """The weakest holding worth swapping out: a satellite that has fallen off today's
        watchlist and is not a winner (so winners are never rotated). The most flat/losing
        such name is chosen. None if nothing qualifies."""
        keep_winner = limits.rotation_keep_winner_pct / 100.0
        best, best_return = None, None
        for symbol, pos in view.satellite_positions.items():
            if symbol in in_watchlist:          # still earning its slot — leave it
                continue
            price = view.prices.get(symbol)
            if price is None or pos.average_cost <= 0:
                continue
            ret = price / pos.average_cost - 1.0
            if ret > keep_winner:               # a winner — let it run, never rotate out
                continue
            if best_return is None or ret < best_return:
                best, best_return = symbol, ret
        return best

    def _consider_rotation(self, blocked_full: dict, view, watchlist, account: dict, prices: dict,
                           snapshots: dict, evidence: dict, now, version, day_start_value: float, report):
        """Swap one flat laggard for the strongest turned-away pick, at most once a cycle.

        The newcomer must be in the top half of the watchlist; the laggard must have left
        the watchlist and not be a winner. The buy is only made once we've checked it will
        actually place after the slot is freed, so we never sell with nothing to replace it.
        """
        limits = self.guard.limits
        if self.guard.daily_loss_breached(view):
            return view
        rank = {sym: i for i, sym in enumerate(watchlist)}
        in_watchlist = set(watchlist)
        top_half = set(watchlist[: max(1, len(watchlist) // 2)])
        candidates = sorted((s for s in blocked_full if s in top_half),
                            key=lambda s: rank.get(s, len(watchlist)))
        for sym in candidates:
            snapshot, classical, behavioural, decision, _ = blocked_full[sym]
            fits = self.guard.check_buy(sym, snapshot.price, decision.size_fraction * view.value, view)
            if fits.quantity > 0 and (not self.brain.rules.enabled or self.brain.check_buy(
                    sym, snapshot.price, fits.quantity, view, getattr(self, "_cycle_closes", {}),
                    days_since_exit=self._days_since_exit(sym, now))[0]):
                continue                        # room freed up this cycle; the newcomer fits without a swap
            # (evening review M3: a shrunk size the brain rejects as too small does NOT count as "fits" -- try a swap)
            if self.brain.rules.enabled:
                if self.brain.rules.one_swap_per_day and self._cycle_state.get("rotation_day") == now.date().isoformat():
                    break                       # R-12: one swap per day, steady, never a binge
                target = self.brain.rotation_target(view, getattr(self, "_cycle_closes", {}),
                                                    limits.rotation_keep_winner_pct)
            else:
                target = self._rotation_target(view, in_watchlist, limits)
            if target is None:
                break                           # nothing flat enough to swap out
            held = view.positions[target]
            tsnap = snapshots.get(target)
            tprice = tsnap.price if tsnap else view.prices.get(target, held.average_cost)
            trial = self._view_without(account, prices, target, day_start_value)
            buy_check = self.guard.check_buy(sym, snapshot.price, decision.size_fraction * trial.value, trial)
            if buy_check.quantity <= 0:
                continue                        # even after freeing this slot the buy still wouldn't place
            if self.brain.rules.enabled:
                ok, _trace = self.brain.check_buy(sym, snapshot.price, buy_check.quantity, trial,
                                                  getattr(self, "_cycle_closes", {}),
                                                  days_since_exit=self._days_since_exit(sym, now))
                if not ok:
                    continue                    # the newcomer fails the portfolio brain; don't sell for it
            # Margin guard: only swap if the newcomer's assumed edge over the laggard covers
            # the round-trip cost of selling it and buying in. Under the 45/45/10 plan the
            # capital wall is nearly always tight, so without this TOM would churn on ties.
            round_trip = (trade_costs(target, "SELL", held.quantity, tprice)["total"]
                          + trade_costs(sym, "BUY", buy_check.quantity, snapshot.price)["total"])
            edge_value = buy_check.quantity * snapshot.price * limits.rotation_edge_pct / 100.0
            if edge_value <= round_trip:
                continue                        # the switch doesn't pay for itself; leave the laggard be
            ret = (tprice / held.average_cost - 1.0) if held.average_cost else 0.0
            why_out = ("has stalled over 20 days (R-12: given what it had)" if self.brain.rules.enabled
                       else "has left the top-30 watchlist")
            sell = Decision(Action.SELL, DecisionPath.ROTATION, 1.0,
                            f"Rotation: {target} {why_out} and is flat ({ret:+.1%}); "
                            f"freeing its slot for {sym} (watchlist #{rank.get(sym, 0) + 1})", 1.0)
            sell_verdict = self.guard.check_sell(target, held.quantity, view)
            sell_exec = self._execute(account, target, Action.SELL, sell_verdict, tprice, report)
            self._journal(tsnap or snapshot, None, None, sell, sell_verdict, sell_exec, version.version, report)
            if not sell_exec:
                break                           # the sell didn't go through; don't buy against a slot we didn't free
            self._cycle_state["rotation_day"] = now.date().isoformat()
            view = self._view(account, prices, day_start_value)
            buy = Decision(Action.BUY, DecisionPath.ROTATION, decision.confidence,
                           f"Rotation in, took {target}'s slot: {decision.reason}", decision.size_fraction)
            buy_verdict = self.guard.check_buy(sym, snapshot.price, decision.size_fraction * view.value, view)
            buy_exec = self._execute(account, sym, Action.BUY, buy_verdict, snapshot.price, report)
            self._journal(snapshot, classical, behavioural, buy, buy_verdict, buy_exec, version.version, report)
            if buy_exec:
                evidence[sym] = self._evidence_now(snapshot)
                view = self._view(account, prices, day_start_value)
            blocked_full.pop(sym, None)
            break                               # one rotation per cycle, to avoid cost-thrash
        return view

    # A lock file stops two programs (the scheduled runner and the app's "Run one
    # cycle now" button) from editing TOM's account and journal at the same time.
    # A lock older than CYCLE_LOCK_STALE_SECONDS is from a crashed run and is replaced.
    def _take_file_lock(self) -> bool:
        os.makedirs(self.data_dir, exist_ok=True)
        try:
            fd = os.open(self._lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                age = time_module.time() - os.path.getmtime(self._lock_path)
            except OSError:
                return False
            if age < CYCLE_LOCK_STALE_SECONDS:
                return False
            try:
                os.remove(self._lock_path)
                fd = os.open(self._lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except OSError:
                return False
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(f"pid {os.getpid()} since {self.clock().isoformat()}\n")
        return True

    def _release_file_lock(self) -> None:
        try:
            os.remove(self._lock_path)
        except OSError:
            pass

    def load_state(self) -> dict:
        """TOM's small state file: day-start value, Coach dates and Groq budget."""
        try:
            with open(self._state_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    # ── cycle ─────────────────────────────────────────────────────────────

    def _run_cycle(self) -> CycleReport:
        now = self.clock()
        report = CycleReport(started_at=now.isoformat())
        state = self.load_state()

        try:
            report.market_open = bool(self.market.is_open(now))
        except Exception as exc:
            report.errors.append(f"Couldn't check market hours: {exc}")
            report.market_open = False

        if report.market_open:
            self._trade(now, state, report)
        else:
            report.note = "Market closed: no trades. Reviewing outcomes instead."

        try:
            report.outcomes_filled = self.reviewer.fill_outcomes(self.market.daily_closes, now.date())
        except Exception as exc:
            report.errors.append(f"Reviewer couldn't fill outcomes: {exc}")

        if self.brain.rules.enabled and self.brain.rules.case_book:
            bench = self.plan.core_symbol if self.plan else None
            try:                                          # S-12 grade matured cases; S-7 check falsifiers
                self.casebook.grade(self.market.daily_closes, now.date(), bench)
                self.casebook.check_falsifiers(state.setdefault("holdings_meta", {}), self.market.daily_closes,
                                               now.date(), bench)
                if not report.market_open:                # S-9 the nightly calibration table
                    self.casebook.calibration(now.date())
            except Exception as exc:
                report.errors.append(f"Case book step failed: {exc}")

        if not report.market_open:
            report.coach = self._coach_step(now, state)

        self._record_performance(now, report)
        state["last_cycle_at"] = now.isoformat()
        write_json_atomic(self._state_path, state)
        return report

    def _trade(self, now: datetime, state: dict, report: CycleReport) -> None:
        version = self.store.current()
        settings = version.settings.normalised()
        account = self.broker.load()
        self._cycle_state = state                 # review H1: set BEFORE any exit, so every record lands in saved state

        anchor = set(self.plan.anchor_candidates) if self.plan else set()
        watchlist = (state.get("watchlist") or {}).get("symbols") or list(self.universe)
        symbols = sorted((set(watchlist) | set(account.get("holdings", {}))) - anchor)
        snapshots = self._fetch_snapshots(symbols, now, report)
        report.errors += [f"ERROR: {s} is HELD but has no price this look: stop, target and square-off can't act on it"
                          for s in sorted(set(account.get("holdings", {})) - anchor - set(snapshots))]
        prices = {sym: snap.price for sym, snap in snapshots.items()}
        anchor_prices = self._anchor_prices(account.get("holdings", {}), report) if self.plan else {}
        prices.update(anchor_prices)

        view = self._view(account, prices, day_start_value=0.0)
        day_start = state.get("day_start") or {}
        if day_start.get("date") != now.date().isoformat():
            day_start = {"date": now.date().isoformat(), "value": round(view.value, 2)}
            if all(sym in prices for sym, h in account.get("holdings", {}).items() if float(h.get("quantity", 0)) > 0):
                state["day_start"] = day_start      # kept only once every holding has a real price; else tried again next look
        day_start_value = float(day_start["value"])
        view = self._view(account, prices, day_start_value)
        self._update_peaks(account, view, prices)
        view = self._view(account, prices, day_start_value)
        self._update_intraday(state, snapshots, now)

        exited: set[str] = set()
        for symbol in self.guard.stop_loss_exits(view):
            snapshot = snapshots[symbol]
            held = view.positions[symbol]
            decision = Decision(
                Action.SELL, DecisionPath.STOP_LOSS, 1.0,
                f"Stop-loss: price {snapshot.price:.2f} is {self.guard.limits.stop_loss_pct:g}%+ "
                f"below average cost {held.average_cost:.2f}",
                1.0,
            )
            verdict = self.guard.check_sell(symbol, held.quantity, view)
            execution = self._execute(account, symbol, decision.action, verdict, snapshot.price, report)
            self._journal(snapshot, None, None, decision, verdict, execution, version.version, report)
            exited.add(symbol)
            view = self._view(account, prices, day_start_value)

        for symbol in self.guard.trailing_exits(view):
            snapshot = snapshots[symbol]
            held = view.positions[symbol]
            decision = Decision(
                Action.SELL, DecisionPath.TRAILING_STOP, 1.0,
                self.guard.trailing_reason(symbol, snapshot.price, held),   # honest text: 6% trail or R-13 floor
                1.0,
            )
            verdict = self.guard.check_sell(symbol, held.quantity, view)
            execution = self._execute(account, symbol, decision.action, verdict, snapshot.price, report)
            self._journal(snapshot, None, None, decision, verdict, execution, version.version, report)
            exited.add(symbol)
            view = self._view(account, prices, day_start_value)

        # The 7-holes patch: per-holding records (entry date / price / reason), the R-7 daily review and the R-8
        # self-report. Holdings bought before the patch get today as their (unknown) entry date -- conservative.
        closes = {sym: snap.prior_closes for sym, snap in snapshots.items()}
        self._cycle_closes = closes
        meta = state.setdefault("holdings_meta", {})
        for sym, pos in view.satellite_positions.items():
            if sym not in meta:                   # review M2: the real entry date from the account's own history
                buys = [t for t in account.get("transactions", []) if t.get("type") == "BUY" and t.get("symbol") == sym]
                entered = (buys[-1].get("timestamp") or "")[:10] if buys else ""
                meta[sym] = {"entered": entered or now.date().isoformat(), "price": pos.average_cost, "kind": "trend",
                             "reason": "held before the 7-holes patch"}
        if self.brain.rules.enabled:
            rj = state.get("rejustify_day") or {}
            if rj.get("date") != now.date().isoformat():
                rj = {"date": now.date().isoformat(), "count": 0}
            left = self.brain.rules.max_rejustify_exits_per_day - int(rj["count"])
            for symbol, why, _cause in self.brain.rejustify(view, closes, meta, now.date(), trading_days_between,
                                                            max_exits=left):
                if symbol in exited or symbol not in snapshots:
                    continue
                snapshot = snapshots[symbol]
                held = view.positions[symbol]
                decision = Decision(Action.SELL, DecisionPath.REJUSTIFY, 1.0, why, 1.0)
                verdict = self.guard.check_sell(symbol, held.quantity, view)
                execution = self._execute(account, symbol, decision.action, verdict, snapshot.price, report)
                self._journal(snapshot, None, None, decision, verdict, execution, version.version, report)
                exited.add(symbol)
                if execution:
                    rj["count"] = int(rj["count"]) + 1
                view = self._view(account, prices, day_start_value)
            state["rejustify_day"] = rj
            state["self_report"] = dict(self.brain.self_report(view, closes), date=now.date().isoformat())

        if anchor_prices:
            self._rebalance_anchor(account, anchor_prices, view, now, version.version, report)
            view = self._view(account, prices, day_start_value)

        # 1. Lenses and TOM's rule-based call for every stock. The Minds' morning
        #    vote (if any) is advisory: it nudges confidence but never overrules.
        if self.brain.rules.enabled:                    # S-6: Minds pressure only on strong agreement
            minds_votes = gated_votes_by_symbol(self.minds_book.records(), now.date().isoformat(),
                                                self.brain.rules.minds_min_agree, self.brain.rules.minds_max_spread)
        else:
            minds_votes = votes_by_symbol(self.minds_book.records(), now.date().isoformat())
        calls: dict[str, tuple[MarketSnapshot, LensView, LensView, Decision]] = {}
        for symbol in symbols:
            snapshot = snapshots.get(symbol)
            if snapshot is None or symbol in exited:
                continue
            try:
                classical = self.classical.evaluate(snapshot, settings)
                behavioural = self.behavioural.evaluate(snapshot, settings)
                calls[symbol] = (snapshot, classical, behavioural,
                                 self.tom.decide(classical, behavioural, settings, minds_votes.get(symbol)))
            except Exception as exc:
                report.errors.append(f"{symbol}: decision failed: {exc}")

        # Which calls are contested close calls, and which of those are a HOLD that
        # already stands from earlier today (same day, no fresh news since). The
        # debate-gap rule only applies when TOM actually has a debater: with no Groq
        # key he has no debate step, so his rule call stands as before.
        needs_debate = ({sym for sym, (snap, c, b, d) in calls.items()
                         if self._is_close_call(sym, c, b, d, view)}
                        if self.debater is not None else set())
        hold_memory = state.get("held_today") or {}
        if hold_memory.get("date") != now.date().isoformat():
            hold_memory = {"date": now.date().isoformat(), "news_ts": {},
                           "cash_waitlist": [], "cash_seen": view.cash}
        hold_memory.setdefault("cash_waitlist", [])
        hold_news = hold_memory["news_ts"]
        # When capital frees during the day (a holding exits, a sell lands -> cash rises), the
        # names earlier turned away ONLY for lack of capital get their day-long "already held"
        # flag cleared, so this cycle re-reads them fresh (lenses -> debate -> guard). A name
        # that has cooled still HOLDs; one that is still strong now gets funded by the freed cash.
        # (A logical gap, not a code error: without this, a sticky hold could mask a buy TOM
        #  wanted while the cash to fund it sat idle. See tom/BUGS.md: CASHWAKE.)
        waitlist = hold_memory["cash_waitlist"]
        if waitlist and view.cash > float(hold_memory.get("cash_seen", view.cash)) + 1.0:
            for sym in waitlist:
                hold_news.pop(sym, None)
            hold_memory["cash_waitlist"] = waitlist = []
        hold_memory["cash_seen"] = view.cash
        sticky_hold = {sym for sym in needs_debate
                       if sym in hold_news and not self._has_new_news(calls[sym][0], hold_news[sym])}

        # 2. Close calls go to the bull-vs-bear debate, skipping any hold that still
        #    stands from earlier today (within the per-cycle and per-day limits).
        debates, debated, budget_blocked = self._run_debates(
            calls, view, now, state, report, skip=sticky_hold)

        # 3. Final decisions through the risk guard, one at a time.
        evidence = state.setdefault("holdings_evidence", {})   # per holding, the evidence at its last buy
        blocked_full: dict = {}   # wanted new-name buys turned away for lack of room (slots full OR capital tapped out)
        for symbol, (snapshot, classical, behavioural, decision) in calls.items():
            debate = debates.get(symbol)
            close_call = symbol in needs_debate
            if symbol in sticky_hold:
                decision = Decision(Action.HOLD, decision.path, decision.confidence,
                                    "Close call already held earlier today; no new news, so TOM keeps the hold")
            elif debate is not None:
                decision = self.tom.consider_debate(decision, debate, classical, behavioural, settings)
            elif close_call and decision.action is Action.BUY:
                # A close call the debate couldn't settle this cycle: TOM never buys on
                # an undebated close call. (A protective SELL is still allowed below.)
                why = ("the debate failed" if symbol in debated else
                       "the daily debate limit is used up" if budget_blocked else
                       "no debate slot was free this cycle")
                decision = Decision(Action.HOLD, decision.path, decision.confidence,
                                    f"Close call and {why}; TOM doesn't buy")

            if (decision.action is Action.BUY and symbol not in view.positions and self.brain.rules.enabled
                    and decision.confidence < settings.min_confidence + self.brain.rules.entry_margin):
                # S-5 hysteresis: the bar to ENTER a new name sits above the bar to KEEP one.
                try:                                      # S-11: an idea S-5 blocked is still a case (measures S-5)
                    self.casebook.record(symbol=symbol, day=now.date().isoformat(), price=snapshot.price,
                                         confidence=decision.confidence, path=decision.path.value + "+S5_BLOCKED",
                                         executed_qty=0, intended_value=0.0,
                                         reason="blocked by the S-5 entry bar: " + decision.reason)
                except Exception as exc:
                    report.errors.append(f"case book record failed: {exc}")
                decision = Decision(Action.HOLD, decision.path, decision.confidence,
                                    f"S-5 entry bar: {decision.confidence:.0%} is below "
                                    f"{settings.min_confidence + self.brain.rules.entry_margin:.0%} for a new name "
                                    f"(keep bar {settings.min_confidence:.0%}); {decision.reason}")
            if decision.action is Action.BUY:
                entry_ok, entry_why = self._intraday_entry_ok(symbol, snapshot.price, state)
                if not entry_ok:
                    decision = Decision(Action.HOLD, decision.path, decision.confidence,
                                        "Already holds it; he buys a stock at most once a day" if symbol in view.positions
                                        else f"Entry deferred — {entry_why}; waiting for intraday strength")   # LEFTOVERS

            verdict: Optional[GuardVerdict] = None
            if decision.action is Action.BUY and symbol in view.positions:
                # Adding to a holding (a top-up) needs genuinely new evidence: a fresh
                # news event or a new breakout. The 10%-per-stock guard still applies.
                stored = evidence.get(symbol)
                if stored is None:
                    evidence[symbol] = self._evidence_now(snapshot)   # baseline: no top-up until something new
                    verdict = GuardVerdict(False, 0, "First read of this holding; a top-up now needs a later "
                                                     "event or a fresh breakout")
                elif not self._has_new_evidence(snapshot, stored):
                    verdict = GuardVerdict(False, 0, "Top-up needs new evidence: a new event or a fresh breakout")
                else:
                    verdict = self.guard.check_buy(symbol, snapshot.price, decision.size_fraction * view.value, view)
            elif decision.action is Action.BUY:
                verdict = self.guard.check_buy(symbol, snapshot.price, decision.size_fraction * view.value, view)
            elif decision.action is Action.SELL:
                held = view.positions.get(symbol)
                verdict = self.guard.check_sell(symbol, held.quantity * decision.size_fraction if held else 0, view)

            # The 7-holes patch (R-4/R-5/R-6/R-11): an approved buy must also pass the portfolio brain -- costs,
            # stop-noise, sector, correlation with the book and the weakest holding. Its trace joins the reason.
            if decision.action is Action.BUY and verdict is not None and verdict.approved and self.brain.rules.enabled:
                ok, trace = self.brain.check_buy(symbol, snapshot.price, verdict.quantity, view, closes,
                                                 is_top_up=symbol in view.positions,
                                                 days_since_exit=self._days_since_exit(symbol, now))
                if not ok:
                    # review M3: a buy the guard had to SHRINK for lack of capital keeps its "no room" meaning,
                    # so it still joins the cash-waitlist and the rotation step.
                    prefix = "no room for a viable position -- " if verdict.reason.startswith("Shrunk") else ""
                    verdict = GuardVerdict(False, 0, prefix + trace)
                elif trace:
                    decision = Decision(decision.action, decision.path, decision.confidence,
                                        f"{decision.reason} | {trace}", decision.size_fraction)

            # A strong new name the lenses want but that a full book OR a tapped-out capital
            # limit (the cash floor / the 45% satellite sleeve) turned away isn't dropped here —
            # it's set aside for the rotation step, which frees room by selling flat dead weight.
            # Under the 45/45/10 plan the capital wall usually bites before all 11 slots fill, so
            # rotation must watch capital too, not just the slot count. (Top-ups and sells are
            # never rotated; only new buys.)
            capacity_blocked = (len(view.satellite_positions) >= self.guard.limits.max_open_positions
                                or "no room" in (verdict.reason if verdict else ""))
            # A new-name buy turned away for lack of CAPITAL (the cash floor / the 45% satellite
            # sleeve), not slots, joins the day's cash-waitlist so it is revisited the moment cash
            # frees -- instead of a stale "already held" quietly masking a buy TOM still wants.
            if (decision.action is Action.BUY and symbol not in view.positions
                    and verdict is not None and not verdict.approved
                    and "no room" in verdict.reason and symbol not in waitlist):
                waitlist.append(symbol)
            if (decision.action is Action.BUY and symbol not in view.positions
                    and self.guard.limits.rotate_when_full and verdict is not None and not verdict.approved
                    and not self.guard.daily_loss_breached(view)
                    and capacity_blocked):
                blocked_full[symbol] = (snapshot, classical, behavioural, decision, verdict)
                continue

            execution = self._execute(account, symbol, decision.action, verdict, snapshot.price, report)
            self._journal(snapshot, classical, behavioural, decision, verdict, execution, version.version, report,
                          debate=debate)
            if execution:
                view = self._view(account, prices, day_start_value)
                if decision.action is Action.BUY:
                    evidence[symbol] = self._evidence_now(snapshot)   # reset the bar after adding

            # A HOLD on a close call lasts the day (unless fresh news arrives), so TOM
            # doesn't re-debate the same stock every cycle. A close call merely crowded
            # out of this cycle's debate slots stays eligible for a later cycle.
            if close_call and decision.action is Action.HOLD:
                settled = symbol in sticky_hold or debate is not None or symbol in debated or budget_blocked
                if settled:
                    hold_news[symbol] = self._newest_news(snapshot)

        # 4. Rotation: if strong new picks were turned away for lack of room -- a full book OR a
        #    tapped-out capital limit -- swap out flat dead weight (a holding off the watchlist).
        if blocked_full:
            view = self._consider_rotation(blocked_full, view, watchlist, account, prices,
                                           snapshots, evidence, now, version, day_start_value, report)
            # Whatever we couldn't make room for is still journalled as turned-away, so the
            # record shows TOM wanted it but the book was full.
            for symbol, (snapshot, classical, behavioural, decision, verdict) in blocked_full.items():
                self._journal(snapshot, classical, behavioural, decision, verdict, None, version.version, report)

        # Forget the evidence baseline for anything TOM no longer holds.
        holdings = account.get("holdings", {})
        for sym in [s for s in evidence if float(holdings.get(s, {}).get("quantity", 0)) <= 0]:
            evidence.pop(sym, None)

        state["held_today"] = hold_memory
        self.broker.save(account)

    def _run_debates(self, calls: dict, view: PortfolioView, now: datetime, state: dict,
                     report: CycleReport, skip: frozenset = frozenset(),
                     ) -> tuple[dict[str, DebateResult], set, bool]:
        """Debate the strongest close calls. Returns (verdicts, attempted symbols, daily limit hit)."""
        if self.debater is None:
            return {}, set(), False
        cap = (rewards.effective_debate_calls(self.reward_policy, self.data_dir, now.date())
               if rewards is not None else MAX_CALLS_PER_DAY)
        budget = DebateBudget.for_today(state.get("debate_budget"), now.date(), cap=cap)
        morning = now.astimezone(IST).hour < NOON_HOUR    # half the day's budget before noon, half after

        # Only genuinely contested calls earn a (paid) debate slot: the strongest lens must
        # clear MIN_CONVICTION_TO_DEBATE. A weaker near-tie is still a close call -- it never
        # buys undebated -- but it HOLDs without burning a Groq call. Sorted loudest-first so
        # the per-cycle slots go to the strongest contests.
        contested = sorted(
            (sym for sym, (_s, c, b, d) in calls.items()
             if self._is_close_call(sym, c, b, d, view) and sym not in skip
             and max(abs(c.score), abs(b.score)) >= MIN_CONVICTION_TO_DEBATE),
            key=lambda sym: -max(abs(calls[sym][1].score), abs(calls[sym][2].score)),
        )
        chosen = []
        budget_blocked = False
        for rank, symbol in enumerate(contested[:MAX_DEBATES_PER_CYCLE]):
            if budget.can_afford(CALLS_PER_DEBATE, morning=morning):
                budget.spend(CALLS_PER_DEBATE, morning=morning)   # counted up front, so failures still use budget
                chosen.append(symbol)
                continue
            # This half-day's share is spent. The day's single loudest contest -- if it is a
            # genuine slam-dunk -- may still tap the all-day reserve, so one is never starved.
            conviction = max(abs(calls[symbol][1].score), abs(calls[symbol][2].score))
            if (rank == 0 and conviction >= RESERVE_MIN_CONVICTION
                    and budget.can_afford(CALLS_PER_DEBATE, reserve=True)):
                budget.spend(CALLS_PER_DEBATE, reserve=True)
                chosen.append(symbol)
                report.errors.append(f"{symbol}: the {'morning' if morning else 'afternoon'} debate budget is "
                                     f"spent, so TOM used the day's high-conviction reserve")
                continue
            report.errors.append(f"Debate budget for the {'morning' if morning else 'afternoon'} half is used "
                                 f"up ({budget.cap} Groq calls/day, split at noon); rules decide the rest")
            budget_blocked = True
            break

        # One debate at a time: Groq limits tokens per minute, and parallel debates hit HTTP 429.
        results: dict[str, DebateResult] = {}
        for i, symbol in enumerate(chosen):
            snapshot, classical, behavioural, decision = calls[symbol]
            try:
                results[symbol] = self.debater.run(snapshot, classical, behavioural, decision)
            except Exception as exc:
                report.errors.append(f"{symbol}: debate failed, TOM doesn't buy ({str(exc)[:120]})")
                if "429" in str(exc):
                    skipped = chosen[i + 1:]
                    if skipped:
                        report.errors.append(f"Groq rate limit: skipped debates for {', '.join(skipped)}; "
                                             f"TOM doesn't buy those")
                    break
        state["debate_budget"] = budget.to_dict()
        report.debates = len(results)
        return results, set(chosen), budget_blocked

    # ── helpers ───────────────────────────────────────────────────────────

    def _anchor_prices(self, holdings: dict, report: CycleReport) -> dict[str, float]:
        """Latest price for the ETF filling each anchor bucket (the held one, else the default)."""
        prices: dict[str, float] = {}
        for bucket in self.plan.buckets:
            held = next((c for c in bucket.candidates
                         if float(holdings.get(c, {}).get("quantity", 0)) > 0), None)
            symbol = held or bucket.candidates[0]
            try:
                price = self.market.price(symbol)
            except Exception as exc:
                report.errors.append(f"{symbol}: no anchor price, {bucket.region} not rebalanced ({exc})")
                continue
            if price:
                prices[symbol] = price
            else:
                report.errors.append(f"{symbol}: no anchor price, {bucket.region} not rebalanced")
        return prices

    def _rebalance_anchor(self, account: dict, anchor_prices: dict[str, float], view: PortfolioView,
                          now: datetime, version: int, report: CycleReport) -> None:
        for order in self.guard.anchor_orders(anchor_prices, view):
            price = anchor_prices[order.symbol]
            action = Action.BUY if order.side == "BUY" else Action.SELL
            decision = Decision(action, DecisionPath.CORE_REBALANCE, 1.0, order.reason, 0.0)
            verdict = GuardVerdict(True, order.quantity, "Anchor rebalancing")
            snapshot = MarketSnapshot(order.symbol, now, price, price, (), (), 0.0)
            execution = self._execute(account, order.symbol, action, verdict, price, report)
            self._journal(snapshot, None, None, decision, verdict, execution, version, report)

    def _coach_step(self, now: datetime, state: dict) -> CoachReport:
        """Daily note after the close on trading days; weekly changes on Saturday (Sunday catch-up)."""
        local = now.astimezone(IST)
        today = local.date()
        if is_trading_day(today):
            if local.time() < MARKET_CLOSE:
                return CoachReport(False, "Coach writes its notes after the 3:30 PM close")
            if state.get("coach_last_note") == today.isoformat():
                return CoachReport(False, "Coach already wrote today's note")
            state["coach_last_note"] = today.isoformat()
            report = self.coach.write_note(self.reviewer.records(), now)
            self._reward_step(report, now, applied=False)
            self._diary_step(now)
            return report
        if local.weekday() in WEEKLY_REVIEW_DAYS:
            week = week_key(today)
            if state.get("coach_last_week") == week:
                return CoachReport(False, f"Weekly review for {week} already done")
            state["coach_last_week"] = week
            report = self.coach.weekly_review(self.reviewer.records(), now)
            self._reward_step(report, now, applied=True)
            return report
        return CoachReport(False, "Holiday: Coach notes on trading days and reviews on Saturday")

    def _reward_step(self, report: CoachReport, now: datetime, *, applied: bool) -> None:
        """Turn this review's scorecard into next week's debate budget.

        Saturday (``applied``): decide and persist the reward. Daily: only a preview, so the
        log shows what the week is tracking toward. Rewards disabled: preview only, nothing
        persisted. Never touches risk -- only the debate (thinking) budget. A no-op when the
        reward economy is not installed (the optional bolt-on ships separately).
        """
        if rewards is None or self.reward_policy is None or not getattr(report, "scorecard", None):
            return
        policy = self.reward_policy
        if applied and policy.enabled:
            outcome = rewards.apply_weekly(report.scorecard, policy, self.data_dir, now)
            report.reward = {**outcome.to_dict(), "applied": True}
        else:
            outcome = rewards.evaluate(report.scorecard, policy, now.date())
            report.reward = {**outcome.to_dict(), "applied": False}

    def _diary_step(self, now: datetime) -> None:
        """After the close: TOM writes his own journal entry in his voice.

        Read-only and entirely off the trade path -- it reads the journal and the paper
        account and writes a few sentences. It never raises into the cycle, so a diary
        hiccup can never disturb TOM's trading.
        """
        try:
            local = now.astimezone(IST)
            self.diarist.write_entry(self.reviewer.records(), self.broker.load(), local)
        except Exception:
            pass

    @staticmethod
    def _breakout_high(snapshot: MarketSnapshot) -> Optional[float]:
        """The prior 20-day high; a price above it is a breakout. None if the history is too short."""
        closes = snapshot.prior_closes
        return max(closes[-BREAKOUT_WINDOW:]) if len(closes) >= BREAKOUT_WINDOW else None

    @classmethod
    def _evidence_now(cls, snapshot: MarketSnapshot) -> dict:
        """The evidence baseline to store at a buy: the newest headline time and a breakout high-water mark."""
        high = cls._breakout_high(snapshot)
        ref = max(snapshot.price, high) if high is not None else snapshot.price
        return {"news_ts": cls._newest_news(snapshot), "high": round(ref, 4)}

    @classmethod
    def _has_new_evidence(cls, snapshot: MarketSnapshot, stored: dict) -> bool:
        """True if a new event or a fresh breakout has appeared since TOM last bought this stock."""
        if cls._has_new_news(snapshot, stored.get("news_ts", "")):
            return True
        high = cls._breakout_high(snapshot)
        return high is not None and snapshot.price > high and snapshot.price > stored.get("high", 0.0)

    @staticmethod
    def _is_close_call(symbol: str, classical: LensView, behavioural: LensView,
                       decision: Decision, view: PortfolioView) -> bool:
        """A contested call worth debating: lenses disagreed or TOM vetoed, and a trade is possible."""
        if decision.path not in (DecisionPath.TIE_BREAK, DecisionPath.VETOED):
            return False
        sides = {classical.action, behavioural.action}
        return Action.BUY in sides or (Action.SELL in sides and symbol in view.positions)

    @staticmethod
    def _newest_news(snapshot: MarketSnapshot) -> str:
        """ISO time of the most recent dated headline in the snapshot, or "" if none has a time."""
        times = [item.published_at for item in snapshot.news if item.published_at is not None]
        return max(times).isoformat() if times else ""

    @staticmethod
    def _has_new_news(snapshot: MarketSnapshot, since_iso: str) -> bool:
        """Is there a dated headline newer than ``since_iso`` (a reason to re-open a day-long hold)?"""
        times = [item.published_at for item in snapshot.news if item.published_at is not None]
        if not times:
            return False
        if not since_iso:
            return True            # we had no dated news when TOM held; now we do
        try:
            since = datetime.fromisoformat(since_iso)
        except ValueError:
            return True
        return max(times) > since

    def _record_performance(self, now: datetime, report: CycleReport) -> None:
        """Note TOM's value next to the index fund's price, if every price is available."""
        if not self.plan:
            return
        try:
            account = self.broker.load()
            held = [s for s, h in account.get("holdings", {}).items() if float(h.get("quantity", 0)) > 0]
            prices = {s: self.market.price(s) for s in set(held) | {self.plan.core_symbol}}
            if not all(prices.values()):
                return
            value = self._view(account, prices, 0.0).value
            self.performance.record(now, value, prices[self.plan.core_symbol])
        except Exception as exc:
            report.errors.append(f"Couldn't record performance: {exc}")

    def _fetch_snapshots(self, symbols: list[str], now: datetime, report: CycleReport) -> dict[str, MarketSnapshot]:
        def fetch(symbol: str):
            try:
                return symbol, self.market.snapshot(symbol, now), None
            except Exception as exc:
                return symbol, None, exc

        snapshots: dict[str, MarketSnapshot] = {}
        with ThreadPoolExecutor(max_workers=max(1, min(self.max_workers, len(symbols)))) as pool:
            for symbol, snapshot, exc in pool.map(fetch, symbols):
                if snapshot is not None:
                    snapshots[symbol] = snapshot
                else:
                    report.errors.append(f"{symbol}: skipped, " + (str(exc) if exc else "no price available"))
        return snapshots

    def _execute(self, account: dict, symbol: str, action: Action, verdict: Optional[GuardVerdict],
                 price: float, report: CycleReport) -> Optional[Execution]:
        if verdict is None or not verdict.approved:
            return None
        try:
            if action is Action.BUY:
                costs = self.broker.buy(account, symbol, verdict.quantity, price)
            elif action is Action.SELL:
                costs = self.broker.sell(account, symbol, verdict.quantity, price)
            else:
                return None
        except ValueError as exc:
            report.errors.append(f"{symbol}: paper account refused the order: {exc}")
            return None
        return Execution(verdict.quantity, price, costs or 0.0)

    def _journal(self, snapshot, classical, behavioural, decision, verdict, execution, version, report,
                 debate: Optional[DebateResult] = None) -> None:
        if execution is not None and self.brain.rules.enabled and decision.path is not DecisionPath.CORE_REBALANCE:
            self._holding_record(snapshot, decision, execution)
        if (self.brain.rules.enabled and self.brain.rules.case_book and decision.action is Action.BUY
                and decision.path is not DecisionPath.CORE_REBALANCE
                and not (self.plan and snapshot.symbol in self.plan.anchor_candidates)):
            try:                                          # S-11: every BUY idea is a case, acted on or not
                self.casebook.record(symbol=snapshot.symbol, day=snapshot.taken_at.date().isoformat(),
                                     price=snapshot.price, confidence=decision.confidence, path=decision.path.value,
                                     executed_qty=execution.quantity if execution else 0,
                                     intended_value=(execution.quantity * execution.price if execution
                                                     else (verdict.quantity * snapshot.price if verdict and verdict.quantity
                                                           else 0.0)),
                                     reason=decision.reason)
            except Exception as exc:                      # review must-fix 1: a records problem never stops a cycle
                report.errors.append(f"case book record failed: {exc}")
        self.reviewer.record(
            snapshot=snapshot, classical=classical, behavioural=behavioural, decision=decision,
            verdict=verdict, execution=execution, settings_version=version,
            debate=debate.to_dict() if debate else None,
        )
        report.decisions.append({
            "symbol": snapshot.symbol,
            "price": snapshot.price,
            "classical": classical.action.value if classical else "-",
            "behavioural": behavioural.action.value if behavioural else "-",
            "decision": decision.action.value,
            "path": decision.path.value,
            "confidence": decision.confidence,
            "reason": decision.reason,
            "guard": verdict.reason if verdict else "",
            "executed_quantity": execution.quantity if execution else 0,
            "debated": debate is not None,
        })

    def _days_since_exit(self, symbol: str, now) -> Optional[int]:
        """Trading days since TOM last sold ``symbol`` (None if never / long ago) -- feeds the re-buy cooldown."""
        exited = (self._cycle_state.get("exit_cooldown") or {}).get(symbol)
        if not exited:
            return None
        try:
            return trading_days_between(date.fromisoformat(exited), now.date())
        except Exception:
            return None

    def _holding_record(self, snapshot, decision, execution) -> None:
        """R-9: remember why each holding was bought; on its exit, write a post-mortem with a root cause."""
        sym = snapshot.symbol
        if self.plan and sym in self.plan.anchor_candidates:
            return
        meta = self._cycle_state.setdefault("holdings_meta", {})
        today = snapshot.taken_at.date().isoformat()
        if decision.action is Action.BUY:
            kind = classify_entry(snapshot.prior_closes, execution.price)
            meta.setdefault(sym, {"entered": today, "price": execution.price, "reason": decision.reason[:300],
                                  "path": decision.path.value, "kind": kind,
                                  "falsifier": falsifier_text(execution.price)})      # S-7
        elif decision.action is Action.SELL:
            rec = meta.pop(sym, None) or {}
            try:                                          # S-7: a holding sold early still gets its verdict
                self.casebook.falsifier_on_sale(sym, rec, execution.price, today, decision.path.value)
            except Exception:
                pass
            if self.brain.rules.rebuy_cooldown_days > 0:
                self._cycle_state.setdefault("exit_cooldown", {})[sym] = today
            else:                                     # LEFTOVERS: no re-buy block, so no sale dates to keep
                self._cycle_state.pop("exit_cooldown", None)
            entry = float(rec.get("price") or 0.0)
            ret = (execution.price / entry - 1.0) * 100.0 if entry else None
            held = None
            if rec.get("entered"):
                try:
                    held = trading_days_between(date.fromisoformat(rec["entered"]), snapshot.taken_at.date())
                except Exception:
                    held = None
            try:
                write_postmortem(self.data_dir, {
                    "symbol": sym, "entered": rec.get("entered"), "exited": today, "trading_days_held": held,
                    "entry_price": entry or None, "exit_price": execution.price,
                    "return_pct": None if ret is None else round(ret, 2),
                    "why_bought": rec.get("reason"), "why_sold": decision.reason[:300], "exit_path": decision.path.value,
                    "root_cause": root_cause(decision.path.value, decision.reason)})
            except OSError:
                pass

    def _update_peaks(self, account: dict, view: PortfolioView, prices: dict[str, float]) -> None:
        """Ratchet each satellite holding's high-water mark up to today's live price.

        Only a live price fetched this cycle moves it, and it never falls, so a stale or
        jittery tick can't lower the mark and knock a holding out on a false low. A fresh
        buy is seeded at its own cost, so the mark is always meaningful.
        """
        holdings = account.get("holdings", {})
        for sym, pos in view.satellite_positions.items():
            price = prices.get(sym)
            if price is None or sym not in holdings:
                continue
            base = max(pos.peak_price, pos.average_cost)
            holdings[sym]["peak_price"] = round(max(base, price), 4)

    def _update_intraday(self, state: dict, snapshots: dict[str, MarketSnapshot], now: datetime) -> None:
        """Track each symbol's opening price and running intraday high for today.

        Updated once per cycle for every symbol with a live price, so the intraday entry
        trigger can tell whether a buy would fire into strength or into a fade. Resets at
        the first cycle of each new day. The high only ratchets up.
        """
        key = now.date().isoformat()
        intraday = state.get("intraday") or {}
        if intraday.get("date") != key:
            intraday = {"date": key, "bars": {}}
        bars = intraday["bars"]
        for sym, snap in snapshots.items():
            if snap.price <= 0:
                continue
            bar = bars.get(sym)
            if bar is None:
                bars[sym] = {"open": round(snap.price, 4), "high": round(snap.price, 4)}
            elif snap.price > bar["high"]:
                bar["high"] = round(snap.price, 4)
        state["intraday"] = intraday

    def _intraday_entry_ok(self, symbol: str, price: float, state: dict) -> tuple[bool, str]:
        """Whether a fresh buy of ``symbol`` may fire this cycle on intraday strength."""
        if not INTRADAY_ENTRY_ENABLED:
            return True, ""
        bar = ((state.get("intraday") or {}).get("bars") or {}).get(symbol)
        return intraday_gate(bar, price)

    def _view(self, account: dict, prices: dict[str, float], day_start_value: float) -> PortfolioView:
        positions = {
            sym: Position(float(h.get("quantity", 0.0)), float(h.get("average_cost", 0.0)),
                          float(h.get("peak_price", 0.0)))
            for sym, h in account.get("holdings", {}).items()
            if float(h.get("quantity", 0.0)) > 0
        }
        return PortfolioView(
            cash=float(account.get("cash", 0.0)),
            positions=positions,
            prices={sym: p for sym, p in prices.items() if sym in positions},
            day_start_value=day_start_value,
            core_symbol=self.plan.core_symbol if self.plan else None,
            anchor_symbols=frozenset(self.plan.anchor_candidates) if self.plan else frozenset(),
        )
