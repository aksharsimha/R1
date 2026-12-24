"""The Coach's goals: a weekly scorecard TOM is measured against.

Report-only on purpose. These goals are **measured and reported, never fed back
into how TOM trades** — if "I'm behind my return goal" ever nudged his sizing or
risk he'd turn into a goal-chaser, the exact habit that wrecks an account. So the
scorecard reads the record and says met / missed / not-enough-data; it changes
nothing. (Only a person changes the risk limits; these are not limits.)

The goals are **process/quality**, not short-term P&L — over a week or two, return
is mostly luck, so judging TOM on "beat NIFTY this week" would teach from noise.
These reward skill that shows over a meaningful sample:

1. **Beat NIFTY after costs** — TOM's return vs the benchmark over the equity curve.
2. **Keep the drawdown small** — worst peak-to-trough stays under a cap.
3. **Be right more often than not** — decision hit rate over a 5-day grade, once
   there are enough graded calls to mean something.
4. **Few losses from bad overrides** — of the losing trades, not too many came from
   TOM overruling a lens (a tie-break or debate that went wrong).

A goal with too little data yet reads "pending", not "missed" — we don't fail TOM
on evidence that doesn't exist.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from tom.performance import Performance
from tom.reviewer import GRADING_HORIZON, direction_return

# Thresholds (sensible defaults; targets, not risk limits).
MAX_DRAWDOWN = 0.08          # worst peak-to-trough drop we want TOM to stay under
MIN_HIT_RATE = 0.50          # decisions should be right at least half the time
MIN_HIT_SAMPLE = 20          # ...but only judged once this many graded calls exist
MAX_BAD_JUDGEMENT = 0.40     # at most this share of losing trades from bad overrides
MIN_JUDGEMENT_SAMPLE = 5     # ...once this many graded losing trades exist

MET, MISSED, PENDING = "met", "missed", "pending"


@dataclass(frozen=True)
class GoalResult:
    """One goal, its target, where TOM actually is, and whether he's met it."""
    key: str
    label: str
    target: str
    actual: str
    status: str                 # MET / MISSED / PENDING (not enough data yet)

    def to_dict(self) -> dict:
        """The goal result as a plain dict, for the scorecard log and the tab."""
        return {"key": self.key, "label": self.label, "target": self.target,
                "actual": self.actual, "status": self.status}


def _graded(records: list[dict]) -> list[dict]:
    """Records whose 5-day outcome has been filled in."""
    h = str(GRADING_HORIZON)
    return [r for r in records if r.get("outcomes", {}).get(h) is not None]


def _hit_rate(records: list[dict]) -> tuple[Optional[float], int]:
    """Share of graded BUY/SELL decisions that were right (price moved TOM's way)."""
    h = str(GRADING_HORIZON)
    calls = [(r["decision"]["action"], r["outcomes"][h]) for r in _graded(records)
             if r["decision"]["action"] in ("BUY", "SELL")]
    if not calls:
        return None, 0
    hits = sum(1 for action, ret in calls if direction_return(action, ret) > 0)
    return hits / len(calls), len(calls)


def _bad_judgement_share(records: list[dict]) -> tuple[Optional[float], int]:
    """Of graded losing trades, the share categorised as a bad override (tie-break/debate)."""
    losers = [r for r in records if r.get("loss_category")]
    if not losers:
        return None, 0
    bad = sum(1 for r in losers if r.get("loss_category") == "bad_judgement")
    return bad / len(losers), len(losers)


def scorecard(records: list[dict], data_dir: Optional[str] = None,
              starting_capital: float = 100_000.0,
              start_benchmark: Optional[float] = None) -> list[GoalResult]:
    """Grade TOM against every goal. Pure measurement — nothing here changes TOM."""
    results: list[GoalResult] = []
    summary = Performance(data_dir).summary(starting_capital, start_benchmark) if data_dir else None

    # 1. Beat NIFTY after costs.
    if summary is not None:
        diff = summary["difference"]
        results.append(GoalResult("beat_nifty", "Beat NIFTY after costs", "ahead of NIFTY",
                                   f"{diff:+.2%} vs NIFTY", MET if diff >= 0 else MISSED))
    else:
        results.append(GoalResult("beat_nifty", "Beat NIFTY after costs", "ahead of NIFTY",
                                   "no equity history yet", PENDING))

    # 2. Keep the drawdown small.
    if summary is not None:
        dd = summary["tom_max_drawdown"]
        results.append(GoalResult("drawdown", "Keep the worst drop small", f"<= {MAX_DRAWDOWN:.0%}",
                                   f"{dd:.2%}", MET if dd <= MAX_DRAWDOWN else MISSED))
    else:
        results.append(GoalResult("drawdown", "Keep the worst drop small", f"<= {MAX_DRAWDOWN:.0%}",
                                   "no equity history yet", PENDING))

    # 3. Be right more often than not (needs a real sample).
    rate, n = _hit_rate(records)
    target = f">= {MIN_HIT_RATE:.0%} on {MIN_HIT_SAMPLE}+ calls"
    if rate is None or n < MIN_HIT_SAMPLE:
        shown = "no graded calls yet" if rate is None else f"{rate:.0%} on {n} (need {MIN_HIT_SAMPLE})"
        results.append(GoalResult("hit_rate", "Right more often than not", target, shown, PENDING))
    else:
        results.append(GoalResult("hit_rate", "Right more often than not", target,
                                   f"{rate:.0%} on {n} calls", MET if rate >= MIN_HIT_RATE else MISSED))

    # 4. Few losses from bad overrides.
    share, m = _bad_judgement_share(records)
    target = f"<= {MAX_BAD_JUDGEMENT:.0%} of losses"
    if share is None or m < MIN_JUDGEMENT_SAMPLE:
        shown = "no graded losses yet" if share is None else f"{share:.0%} on {m} (need {MIN_JUDGEMENT_SAMPLE})"
        results.append(GoalResult("judgement", "Few losses from bad overrides", target, shown, PENDING))
    else:
        results.append(GoalResult("judgement", "Few losses from bad overrides", target,
                                   f"{share:.0%} on {m} losses", MET if share <= MAX_BAD_JUDGEMENT else MISSED))

    return results


def summary_line(results: list[GoalResult]) -> str:
    """A one-line tally for the log, e.g. 'goals: 1 met, 1 missed, 2 pending'."""
    met = sum(1 for g in results if g.status == MET)
    missed = sum(1 for g in results if g.status == MISSED)
    pending = sum(1 for g in results if g.status == PENDING)
    return f"goals: {met} met, {missed} missed, {pending} pending"
