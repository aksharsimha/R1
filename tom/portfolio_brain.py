"""The portfolio brain: Akshar's 7 logical holes, patched (rules R-4 to R-12 in tom/RULES.md).

TOM used to judge each stock alone, ignore costs at entry, keep "not bad enough to sell" holdings by default, and
never write post-mortems. This module gives him the missing reasoning. It is pure logic on data TOM already has
(the snapshot's daily closes, the account, a small per-holding record) and it can only BLOCK a buy, ADD a reasoned
exit, or WRITE a record -- it never enlarges a trade or touches the hard risk limits.

    R-4 / R-6  cost-aware entry: the position must clear its own round trip (buy + sell charges, the flat DP fee),
               and a stock whose ordinary daily swing would trip the -5% stop by noise is not bought.
    R-5        connect the dots: a buy is judged against the book -- at most N per known sector, not moving with
               the book (average 60-day correlation), and not weaker than the weakest holding.
    R-7        re-justify every holding daily: exit when the idea has not worked (time stop) or the reason broke
               (close under the 50-day average while losing).
    R-8        know his own portfolio: a self-report each cycle (weights, correlation, winners/losers, momentum).
    R-9        learn from mistakes: every satellite exit gets a post-mortem with a root cause (postmortems.jsonl).
    R-11       participate, don't react: every buy carries the trace of the checks above in its reason.
    R-12       digestive rotation: merit is how a holding is doing NOW (20-day momentum); one swap per day.

Every threshold lives in ``HoleRules`` and, like ``RiskLimits``, only a person changes it. ``HoleRules(enabled=False)``
restores the old behaviour exactly (for the lab replay: "TOM as is" vs "TOM patched").
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, field
from datetime import date
from typing import Optional

from tom.costs import trade_costs
from tom.reasons import in_words


@dataclass(frozen=True)
class HoleRules:
    """Person-set thresholds for the 7-holes patch (starting values from tom/RULES.md, 10 Dec 2026)."""
    enabled: bool = True
    max_roundtrip_cost_pct: float = 1.0     # R-4: buy + sell charges must be at most this % of the position
    max_daily_swing_pct: float = 2.5        # R-6: average absolute daily move (20 days) above this trips a -5% stop by noise
    max_per_sector: int = 2                 # R-5: at most this many holdings per KNOWN sector
    max_avg_corr: float = 0.7               # R-5: average 60-day return correlation with the book
    corr_lookback: int = 60
    momentum_days: int = 20                 # R-5 / R-12: "how it is doing now"
    time_stop_days: int = 20                # R-7: trading days held with less than time_stop_min_gain_pct -> exit
    time_stop_min_gain_pct: float = 1.0
    thesis_ma_days: int = 50                # R-7: close below this average while losing -> the reason broke
    stcg_rate: float = 0.20                 # R-6: short-term gains tax, used in the after-tax break-even shown in traces
    one_swap_per_day: bool = True           # R-12
    min_hold_days: int = 5                  # R-7: no "reason broke" exit before this many trading days (review H2)
    bounce_days: int = 10                   # R-7 amended: a bounce trade that hasn't bounced in this many days exits
    bounce_take_profit_pct: float = 1.0     # R-7 amended: take a bounce at the 20-day average if at least this % up
    rebuy_cooldown_days: int = 10           # no re-buy of a name TOM sold within this many trading days (no churn)
    max_rejustify_exits_per_day: int = 2    # R-7 review M2: never dump the whole book in one day
    entry_margin: float = 0.05              # S-5 hysteresis: a NEW name needs the Coach's bar + this to be bought
    minds_min_agree: int = 4                # S-6 (Akshar, 15 Dec 2026): 4 of 7 in the same direction is enough ...
    minds_max_spread: float = 1.0           # ... whatever their confidences (the 10-point condition is off)
    case_book: bool = True                  # S-7 / S-9 / S-11 / S-12 records (no trading effect)
    # Akshar's order, 15 Dec 2026: from 72 hours after the buy, check his reasons at each closing look; when more than 75% of
    # them are gone, sell the next morning. Only stocks that are in minus. reason_exit=False switches it off.
    reason_exit: bool = True
    reason_exit_days: int = 3               # calendar days since the buy (72 hours; the check is the day's last look)
    reason_exit_share: float = 0.75         # must be MORE than this share gone (3 of 4 is not enough; 4 of 4 is)
    # Built 15 Dec 2026, OFF until a lab result and Akshar's go-ahead:
    sell_needs_reason_gone: bool = False    # R-11 for sells: a signal sell waits while every written reason still holds
    lessons_act: bool = False               # R-9: raise the entry bar for kinds of ideas his graded record shows losing
    lesson_min_cases: int = 30              # ...only with at least this many graded ideas of that kind
    lesson_max_bar: float = 0.05            # ...and by at most this much


# ------------------------------------------------------------------ small maths helpers
def _returns(closes) -> list[float]:
    cl = [c for c in closes if c and c > 0]
    return [cl[i] / cl[i - 1] - 1.0 for i in range(1, len(cl))]


def daily_swing_pct(closes, days: int = 20) -> Optional[float]:
    """Average absolute daily move over the last ``days`` closes, in percent (None if under 10 moves)."""
    r = _returns(list(closes)[-(days + 1):])
    return sum(abs(x) for x in r) / len(r) * 100.0 if len(r) >= 10 else None


def momentum_pct(closes, price: float, days: int = 20) -> Optional[float]:
    """Percent change from the close ``days`` sessions ago to ``price`` (None if the history is too short)."""
    cl = list(closes)
    if len(cl) < days or not cl[-days]:
        return None
    return (price / cl[-days] - 1.0) * 100.0


def moving_average(closes, days: int) -> Optional[float]:
    """Simple average of the last ``days`` closes (None if the history is too short)."""
    cl = list(closes)
    return sum(cl[-days:]) / days if len(cl) >= days else None


def correlation(a: list[float], b: list[float]) -> Optional[float]:
    """Pearson correlation of two return series on their common recent tail (None under 20 points)."""
    n = min(len(a), len(b))
    if n < 20:
        return None
    a, b = a[-n:], b[-n:]
    ma, mb = sum(a) / n, sum(b) / n
    va = sum((x - ma) ** 2 for x in a); vb = sum((y - mb) ** 2 for y in b)
    if va <= 0 or vb <= 0:
        return None
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / math.sqrt(va * vb)


def classify_entry(closes, price: float) -> str:
    """R-7 amended: 'bounce' (bought below its 20-day average after a 5-day drop of 5%+) or 'trend' (everything else)."""
    cl = list(closes)
    ma20 = moving_average(cl, 20)
    if ma20 and len(cl) >= 5 and price < ma20 and cl[-5] and price / cl[-5] - 1.0 <= -0.05:
        return "bounce"
    return "trend"


def load_sectors(path: str) -> dict:
    """Optional sector map {symbol: sector}; 'solo:' / unknown sectors carry no cap. Missing file = no sector data."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return {k: v for k, v in data.items() if v and not str(v).startswith("solo:")}
    except (OSError, ValueError):
        return {}


# ------------------------------------------------------------------ the brain
@dataclass
class PortfolioBrain:
    """TOM's reasoning about his whole book: the checks and reviews behind rules R-4 to R-12."""
    rules: HoleRules = field(default_factory=HoleRules)
    sectors: dict = field(default_factory=dict)

    # ---- R-8: self-report ------------------------------------------------------------------
    def self_report(self, view, closes_by_symbol: dict) -> dict:
        """What TOM knows about his own book this cycle (R-8): saved for the cockpit; ``book_line`` goes into every note."""
        sats = view.satellite_positions
        total = view.value or 1.0
        rows, rets = [], {}
        for sym, pos in sats.items():
            price = view.prices.get(sym, pos.average_cost)
            cl = closes_by_symbol.get(sym, ())
            rets[sym] = _returns(list(cl)[-(self.rules.corr_lookback + 1):])
            rows.append({"symbol": sym, "weight_pct": round(pos.quantity * price / total * 100, 2),
                         "return_pct": round((price / pos.average_cost - 1) * 100, 2) if pos.average_cost else None,
                         "momentum_pct": _r(momentum_pct(cl, price, self.rules.momentum_days)),
                         "sector": self.sectors.get(sym, "unknown")})
        pairs = [correlation(rets[a], rets[b]) for i, a in enumerate(rets) for b in list(rets)[i + 1:]]
        pairs = [p for p in pairs if p is not None]
        by_sector: dict = {}
        for r in rows:
            by_sector[r["sector"]] = round(by_sector.get(r["sector"], 0.0) + r["weight_pct"], 2)
        rows.sort(key=lambda r: (r["return_pct"] is None, -(r["return_pct"] or 0)))
        return {"holdings": len(rows), "satellite_pct": round(view.satellite_value / total * 100, 2),
                "cash_pct": round(view.cash / total * 100, 2), "sector_weights": by_sector,
                "avg_pair_corr": round(sum(pairs) / len(pairs), 3) if pairs else None,
                "best": rows[:2], "worst": rows[-2:] if len(rows) > 2 else [], "rows": rows}

    def book_line(self, view) -> str:
        """R-8 in one line, written into every buy and sell note."""
        sats = view.satellite_positions
        rets = {s: (view.prices.get(s, p.average_cost) / p.average_cost - 1) * 100 for s, p in sats.items() if p.average_cost}
        worst = min(rets, key=rets.get) if rets else None
        total = view.value or 1.0
        return (f"book: {len(sats)} stocks, {view.satellite_value / total:.0%} in stocks, {view.cash / total:.0%} cash"
                + (f", weakest {worst} {rets[worst]:+.1f}%" if worst else ""))

    def sell_note(self, symbol: str, quantity: float, view, why: Optional[dict], gone: list) -> str:
        """R-11 for a signal sell: what TOM checked about his own book before selling."""
        pos = view.positions[symbol]; price = view.prices.get(symbol, pos.average_cost)
        cost = trade_costs(symbol, "SELL", quantity, price)["total"]
        ret = (price / pos.average_cost - 1) * 100 if pos.average_cost else 0.0
        return (f"R-11 checks: {in_words((why or {}).get('names', []), gone)}; {ret:+.1f}% since bought; "
                f"selling costs Rs {cost:,.0f}; {self.book_line(view)}")

    # ---- R-4 / R-5 / R-6 / R-11: the buy check -----------------------------------------------
    def check_buy(self, symbol: str, price: float, quantity: int, view, closes_by_symbol: dict,
                  is_top_up: bool = False, days_since_exit: Optional[int] = None) -> tuple[bool, str]:
        """(ok, trace). Blocks a structurally bad buy; the trace is written into the decision (R-11)."""
        if not self.rules.enabled or quantity <= 0:
            return True, ""
        R = self.rules
        notes = []
        if days_since_exit is not None and days_since_exit < R.rebuy_cooldown_days:
            return False, (f"cooldown: TOM sold {symbol} {days_since_exit} trading day(s) ago; no re-buy for "
                           f"{R.rebuy_cooldown_days} days (no churn)")
        value = quantity * price
        rt = trade_costs(symbol, "BUY", quantity, price)["total"] + trade_costs(symbol, "SELL", quantity, price)["total"]
        rt_pct = rt / value * 100.0 if value > 0 else 100.0
        if rt_pct > R.max_roundtrip_cost_pct:                                           # R-4
            return False, (f"R-4 cost check: {quantity} sh = Rs {value:,.0f}; buying and selling would cost Rs {rt:,.0f} "
                           f"({rt_pct:.2f}% > {R.max_roundtrip_cost_pct:g}%) -- too small to clear its own costs")
        be_gross = rt_pct
        notes.append(f"round trip {rt_pct:.2f}% (needs +{be_gross:.2f}% to break even, "
                     f"+{be_gross / (1 - R.stcg_rate):.2f}% before {R.stcg_rate:.0%} STCG)")
        cl = closes_by_symbol.get(symbol, ())
        swing = daily_swing_pct(cl)
        if swing is not None and swing > R.max_daily_swing_pct:                         # R-6
            return False, (f"R-6 stop check: average daily swing {swing:.2f}% > {R.max_daily_swing_pct:g}% -- "
                           f"too jumpy for this account")
        if swing is not None:
            notes.append(f"daily swing {swing:.2f}%")
        if is_top_up:
            return True, "R-11 checks: " + "; ".join(notes)
        sats = {s: p for s, p in view.satellite_positions.items() if s != symbol}
        sec = self.sectors.get(symbol)                                                  # R-5 sector
        if sec:
            same = [s for s in sats if self.sectors.get(s) == sec]
            if len(same) >= R.max_per_sector:
                return False, f"R-5 sector check: already {len(same)} holdings in {sec} ({', '.join(same)})"
            notes.append(f"sector {sec} ({len(same)} held)")
        mine = _returns(list(cl)[-(R.corr_lookback + 1):])                              # R-5 correlation
        cors = [correlation(mine, _returns(list(closes_by_symbol.get(s, ()))[-(R.corr_lookback + 1):])) for s in sats]
        cors = [c for c in cors if c is not None]
        if cors:
            avg = sum(cors) / len(cors)
            if avg > R.max_avg_corr:
                return False, f"R-5 book check: moves with the book (average correlation {avg:.2f} > {R.max_avg_corr:g})"
            notes.append(f"correlation with book {avg:.2f}")
        mom = momentum_pct(cl, price, R.momentum_days)                                  # R-5 vs weakest
        if mom is not None and sats:
            held_mom = {s: momentum_pct(closes_by_symbol.get(s, ()), view.prices.get(s, p.average_cost), R.momentum_days)
                        for s, p in sats.items()}
            held_mom = {s: m for s, m in held_mom.items() if m is not None}
            if held_mom:
                weakest = min(held_mom, key=held_mom.get)
                if mom < held_mom[weakest]:
                    return False, (f"R-5 alternatives check: 20-day momentum {mom:+.1f}% is weaker than my weakest "
                                   f"holding {weakest} ({held_mom[weakest]:+.1f}%)")
                notes.append(f"20-day momentum {mom:+.1f}% vs weakest holding {weakest} {held_mom[weakest]:+.1f}%")
        return True, "R-11 checks: " + "; ".join(notes)

    # ---- R-7: re-justify every holding -----------------------------------------------------
    def rejustify(self, view, closes_by_symbol: dict, meta: dict, today: date, trading_days_between,
                  max_exits: Optional[int] = None) -> list[tuple[str, str, str]]:
        """Holdings whose reason no longer holds: [(symbol, reason, root_cause)]. Never touches anchors.

        R-7 amended: the exit fits the kind of trade, judged on CLOSES (not one live tick) and never in the first
        ``min_hold_days`` trading days. Bounce trades: take the profit back at the 20-day average, or exit after
        ``bounce_days`` if it hasn't bounced. Trend trades (and holdings of unknown kind): exit when the last close is
        under the 50-day average while losing, or after ``time_stop_days`` with less than +1%.
        """
        if not self.rules.enabled:
            return []
        R = self.rules
        out = []
        for sym, pos in sorted(view.satellite_positions.items()):
            price = view.prices.get(sym)
            if price is None or pos.average_cost <= 0:
                continue
            ret = (price / pos.average_cost - 1.0) * 100.0
            cl = list(closes_by_symbol.get(sym, ()))
            rec = meta.get(sym) or {}
            held = None
            if rec.get("entered"):
                try:
                    held = trading_days_between(date.fromisoformat(rec["entered"]), today)
                except Exception:
                    held = None
            if held is None or held < R.min_hold_days:
                continue                                         # too early to judge (review H2)
            last = cl[-1] if cl else None
            if rec.get("kind") == "bounce":
                ma20 = moving_average(cl, 20)
                if ma20 and last and last >= ma20 and ret >= R.bounce_take_profit_pct:
                    out.append((sym, f"R-7 bounce done: closed at {last:.2f}, back at its 20-day average {ma20:.2f}; "
                                     f"taking the profit ({ret:+.1f}%)", "bounce done"))
                elif held >= R.bounce_days and (not ma20 or (last and last < ma20)):
                    out.append((sym, f"R-7 time stop (bounce): {held} trading days and no bounce back to the 20-day "
                                     f"average ({ret:+.1f}%)", "time stop"))
                elif held >= R.bounce_days and ma20 and last and last >= ma20:
                    out.append((sym, f"R-7 bounce over: back at its 20-day average {ma20:.2f} after {held} trading days "
                                     f"but only {ret:+.1f}%; the bounce is done (evening review: was never sold)", "bounce over"))
                continue
            if held >= R.time_stop_days and ret < R.time_stop_min_gain_pct:
                out.append((sym, f"R-7 time stop: held {held} trading days and still {ret:+.1f}% "
                                 f"(< +{R.time_stop_min_gain_pct:g}%) -- the idea has not worked", "time stop"))
                continue
            ma = moving_average(cl, R.thesis_ma_days)
            if ma and last and last < ma and ret < 0:
                out.append((sym, f"R-7 reason broke: last close {last:.2f} is below its {R.thesis_ma_days}-day "
                                 f"average {ma:.2f} while the position is {ret:+.1f}%", "thesis broke"))
        if max_exits is not None:
            out = out[:max(0, max_exits)]
        return out

    # ---- R-12: digestive rotation target ---------------------------------------------------
    def rotation_target(self, view, closes_by_symbol: dict, keep_winner_pct: float) -> Optional[str]:
        """The holding that has 'given what it had': not rising over 20 days and not a winner; the weakest one."""
        best, best_m = None, None
        for sym, pos in view.satellite_positions.items():
            price = view.prices.get(sym)
            if price is None or pos.average_cost <= 0:
                continue
            if (price / pos.average_cost - 1.0) * 100.0 > keep_winner_pct:
                continue                                     # a winner: let it run
            m = momentum_pct(closes_by_symbol.get(sym, ()), price, self.rules.momentum_days)
            if m is None or m > 0:
                continue                                     # still rising: still being digested
            if best_m is None or m < best_m:
                best, best_m = sym, m
        return best


def root_cause(path: str, reason: str) -> str:
    """R-9: one root-cause word for a closed trade."""
    p = (path or "").upper(); r = (reason or "").lower()
    if "STOP_LOSS" in p:
        return "stop hit"
    if "TRAILING" in p:
        return ("profit protected" if "net gain" in r else "break-even floor (R-13)" if "r-13" in r
                else "trailing stop, gain given back")
    if "ROTATION" in p:
        return "rotated out"
    if "time stop" in r:
        return "time stop"
    if "theory is dead" in r:
        return "theory dead"
    if "reason broke" in r:
        return "thesis broke"
    if "bounce done" in r:
        return "bounce done (profit)"
    if "bounce over" in r:
        return "bounce over (no profit)"
    return "TOM sold on his signals"


def write_postmortem(data_dir: str, record: dict) -> None:
    """R-9: append one post-mortem line (why bought, what happened, root cause)."""
    os.makedirs(data_dir, exist_ok=True)
    with open(os.path.join(data_dir, "postmortems.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def _r(x):
    return None if x is None else round(x, 2)
