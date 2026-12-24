"""The Coach: grades TOM's record and nudges his settings to fix him.

Weekly rhythm (Akshar, 2026-12-03):
* **Every trading day after the close** the Coach grades the record and writes
  what it *would* change in its notepad (``coach_notepad.jsonl``). Nothing changes.
* **On Saturday** (Sunday as catch-up, if Saturday's run was missed) it reviews
  the week, Monday to Friday, makes the changes and saves a new settings version.
  The reason names how many days of notes backed it.

Rules (unchanged):
* Changes apply automatically, with no human approval step.
* Only the tunable settings change (lens trust, confidence bar, the news models'
  80/10/10 split), in small steps, inside ``TUNABLE_BOUNDS``. Never code, never
  the risk limits.
* Each change is a new settings version with its reason, so it can be rolled back.
* With too little evidence, the Coach changes nothing.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from statistics import fmean
from typing import Optional

from tom import goals
from tom.market_calendar import trading_days_between
from tom.reviewer import GRADING_HORIZON, direction_return
from tom.settings import SENTIMENT_WEIGHT_FIELDS, SettingsStore, TomSettings, clamp_to_bounds

WEEKLY_REVIEW_DAYS = (5, 6)         # Saturday, or Sunday if Saturday's run was missed
GRADING_WINDOW_TRADING_DAYS = 20    # only recent calls count; old market regimes fade out
MIN_LENS_CALLS = 20                 # graded BUY/SELL calls needed per lens before reweighting
MIN_EXECUTED_TRADES = 5             # graded trades needed before moving TOM's confidence bar
WEIGHT_STEP = 0.05
WEIGHT_MIN_GAP = 0.05               # hit rates closer than this are treated as a tie
CONFIDENCE_STEP = 0.02
LOW_HIT_RATE = 0.45
HIGH_HIT_RATE = 0.60
INDEX_FUNDS = frozenset({"NIFTYBEES", "MON100", "MAFANG", "MASPTOP50", "MONQ50"})     # never part of the day's average
MIN_GRADED_DAYS = 10                # every kind of call must come from at least this many different days
MIN_SENTIMENT_CALLS = 20            # graded calls needed per news model before the 80/10/10 split moves
MIN_DAY_STOCKS = 10                 # the day's average needs at least this many stocks; with fewer, the raw move is used
SENTIMENT_MIN_SIGNAL = 0.2          # a model's score must be at least this strong to count as a call


@dataclass
class CoachReport:
    """What the Coach graded and what it changed, or would change."""
    ran: bool
    reason: str
    hit_rates: dict[str, Optional[float]] = field(default_factory=dict)
    sample_sizes: dict[str, int] = field(default_factory=dict)
    changes: list[str] = field(default_factory=list)
    new_version: Optional[int] = None
    scorecard: list = field(default_factory=list)   # goals TOM is measured against (report-only)


def _hit_rate(calls: list[tuple[str, float]]) -> Optional[float]:
    if not calls:
        return None
    return sum(1 for action, ret in calls if direction_return(action, ret) > 0) / len(calls)


def _one_a_day(records: list[dict], action_of) -> list[dict]:
    """ONEDAY: 25 looks at one stock are one call. The first per stock, day and direction; none until 10 different days exist."""
    first: dict = {}
    for r in records:
        action = action_of(r)
        if action in ("BUY", "SELL"):
            first.setdefault((r.get("symbol"), str(r["decided_at"])[:10], action), r)
    return list(first.values()) if len({day for _s, day, _a in first}) >= MIN_GRADED_DAYS else []


def _against_the_day(records: list[dict]) -> list[dict]:
    """The same records with each move measured against the average stock TOM looked at that day (index funds left out).

    In a rising week every BUY looks clever and in a falling week every SELL does. What the Coach needs to know is
    whether the call beat the other stocks TOM could have picked. One stock counts once, however often he looked at it.
    """
    key = str(GRADING_HORIZON)
    moves: dict = {}
    for r in records:
        if r.get("symbol") not in INDEX_FUNDS:
            moves.setdefault(str(r["decided_at"])[:10], {}).setdefault(r.get("symbol"), []).append(r["outcomes"][key])
    average = {day: fmean(fmean(v) for v in by.values()) for day, by in moves.items() if len(by) >= MIN_DAY_STOCKS}
    return [{**r, "outcomes": {**r["outcomes"], key: r["outcomes"][key] - average.get(str(r["decided_at"])[:10], 0.0)}}
            for r in records]


def week_key(day: date) -> str:
    """ISO week label, e.g. '2026-W49'. A Saturday belongs to the Mon-Fri before it."""
    year, week, _ = day.isocalendar()
    return f"{year}-W{week:02d}"


class Coach:
    """Grades TOM daily into a notepad and changes his settings on Saturday."""
    NOTEPAD_FILE = "coach_notepad.jsonl"
    SCORECARD_FILE = "coach_scorecard.jsonl"

    def __init__(self, store: SettingsStore, data_dir: Optional[str] = None):
        self.store = store
        self.data_dir = data_dir
        self.notepad_path = os.path.join(data_dir, self.NOTEPAD_FILE) if data_dir else None
        self.scorecard_path = os.path.join(data_dir, self.SCORECARD_FILE) if data_dir else None

    # ── daily ─────────────────────────────────────────────────────────────

    def write_note(self, records: list[dict], now: datetime) -> CoachReport:
        """After the close on a trading day: grade, and write down what to change. Changes nothing."""
        report = self._grade(records, now.date())
        self._propose(report)
        report.scorecard = goals.scorecard(records, self.data_dir)
        entry = {
            "date": now.date().isoformat(),
            "week": week_key(now.date()),
            "hit_rates": report.hit_rates,
            "sample_sizes": report.sample_sizes,
            "would_change": report.changes,
            "scorecard": [g.to_dict() for g in report.scorecard],
        }
        if self.notepad_path:
            os.makedirs(os.path.dirname(self.notepad_path), exist_ok=True)
            with open(self.notepad_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry) + "\n")
        report.ran = True
        report.reason = (f"Notepad: {len(report.changes)} change(s) proposed today; applied on Saturday"
                         if report.changes else "Notepad: nothing to change yet")
        return report

    def notes(self, week: Optional[str] = None) -> list[dict]:
        """The notepad entries, optionally only for one week."""
        if not self.notepad_path or not os.path.exists(self.notepad_path):
            return []
        out = []
        with open(self.notepad_path, "r", encoding="utf-8") as fh:
            for line in fh:
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if week is None or entry.get("week") == week:
                    out.append(entry)
        return out

    # ── weekly ────────────────────────────────────────────────────────────

    def weekly_review(self, records: list[dict], now: datetime) -> CoachReport:
        """Saturday: review the week and apply the changes (saved as a new settings version)."""
        week = week_key(now.date())
        days_noted = len(self.notes(week))
        report = self._grade(records, now.date())
        settings = self._propose(report)
        report.scorecard = goals.scorecard(records, self.data_dir)
        self._write_scorecard(week, now, report.scorecard)
        tally = goals.summary_line(report.scorecard)

        if not report.changes:
            report.reason = (f"Weekly review ({days_noted} day(s) of notes): not enough evidence or "
                             f"no clear winner, so nothing changed. {tally}")
            return report

        reason = f"Weekly review {week}, {days_noted} day(s) of notes: " + "; ".join(report.changes)
        saved = self.store.save(settings, now=now, changed_by="coach", reason=reason)
        report.new_version = saved.version
        report.reason = f"Weekly review saved settings version {saved.version}. {tally}"
        return report

    def _write_scorecard(self, week: str, now: datetime, results: list) -> None:
        """Append this review's goal scorecard to its own log (report-only, one line a week)."""
        if not self.scorecard_path or not results:
            return
        entry = {"date": now.date().isoformat(), "week": week,
                 "goals": [g.to_dict() for g in results]}
        os.makedirs(os.path.dirname(self.scorecard_path), exist_ok=True)
        with open(self.scorecard_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")

    def scorecards(self) -> list[dict]:
        """Every weekly scorecard written so far (oldest first)."""
        if not self.scorecard_path or not os.path.exists(self.scorecard_path):
            return []
        out = []
        with open(self.scorecard_path, "r", encoding="utf-8") as fh:
            for line in fh:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return out

    # ── shared ────────────────────────────────────────────────────────────

    def _propose(self, report: CoachReport) -> TomSettings:
        """Work out the new settings from a graded report; fills ``report.changes``. Saves nothing."""
        settings = self.store.current().settings.normalised()
        settings = self._reweight_lenses(settings, report)
        settings = self._adjust_confidence_bar(settings, report)
        settings = self._reweight_sentiment_models(settings, report)
        return clamp_to_bounds(settings)

    def _grade(self, records: list[dict], today: date) -> CoachReport:
        graded = [
            r for r in records
            if str(GRADING_HORIZON) in r.get("outcomes", {})
            and trading_days_between(datetime.fromisoformat(r["decided_at"]).date(), today) <= GRADING_WINDOW_TRADING_DAYS
        ]
        graded = _against_the_day(graded)           # judged against the other stocks of that day, not up or down
        lens_calls = {name: self._lens_calls(_one_a_day(graded, lambda r, n=name: (r.get(n) or {}).get("action")), name)
                      for name in ("classical", "behavioural")}
        trade_calls = [
            (r["decision"]["action"], r["outcomes"][str(GRADING_HORIZON)])
            for r in _one_a_day(graded, lambda r: r["decision"]["action"] if r.get("execution") and r["decision"]["path"]
                                not in ("STOP_LOSS", "TRAILING_STOP", "CORE_REBALANCE") else None)
        ]

        sentiment_calls = {key: (calls if len(days) >= MIN_GRADED_DAYS else [])
                           for key, (calls, days) in self._sentiment_calls(graded).items()}

        return CoachReport(
            ran=True,
            reason="",
            hit_rates={
                "classical": _hit_rate(lens_calls["classical"]),
                "behavioural": _hit_rate(lens_calls["behavioural"]),
                "tom_trades": _hit_rate(trade_calls),
                **{f"sentiment_{k}": _hit_rate(v) for k, v in sentiment_calls.items()},
            },
            sample_sizes={
                "classical": len(lens_calls["classical"]),
                "behavioural": len(lens_calls["behavioural"]),
                "tom_trades": len(trade_calls),
                **{f"sentiment_{k}": len(v) for k, v in sentiment_calls.items()},
            },
        )

    @staticmethod
    def _sentiment_calls(records: list[dict]) -> dict[str, tuple[list[tuple[str, float]], set]]:
        """Each sentiment model's implied call per graded decision.

        A model "called" BUY when its relevance-weighted score on that stock's
        news was at least +SENTIMENT_MIN_SIGNAL, SELL when at most -SENTIMENT_MIN_SIGNAL.
        Scores in between are no call and aren't graded. One call per model, stock, day and direction.
        Returns each model's calls and the days they came from.
        """
        calls: dict[str, list[tuple[str, float]]] = {key: [] for key in SENTIMENT_WEIGHT_FIELDS}
        days: dict[str, set] = {key: set() for key in SENTIMENT_WEIGHT_FIELDS}
        counted: set = set()
        for r in records:
            outcome = r["outcomes"][str(GRADING_HORIZON)]
            totals: dict[str, list[float]] = {}
            for item in (r.get("snapshot") or {}).get("news", []):
                relevance = float(item.get("relevance") or 0.0)
                for key, value in (item.get("model_scores") or {}).items():
                    acc = totals.setdefault(key, [0.0, 0.0])
                    acc[0] += relevance * float(value)
                    acc[1] += relevance
            for key, (weighted, weight) in totals.items():
                if key not in calls or weight <= 0:
                    continue
                signal = weighted / weight
                if abs(signal) >= SENTIMENT_MIN_SIGNAL:
                    side, day = "BUY" if signal > 0 else "SELL", str(r["decided_at"])[:10]
                    if (key, r.get("symbol"), day, side) in counted:
                        continue
                    counted.add((key, r.get("symbol"), day, side))
                    calls[key].append((side, outcome)); days[key].add(day)
        return {key: (calls[key], days[key]) for key in calls}

    @staticmethod
    def _reweight_sentiment_models(settings: TomSettings, report: CoachReport) -> TomSettings:
        """Move WEIGHT_STEP of the 80/10/10 split from the least to the most accurate model."""
        rates = {key: report.hit_rates.get(f"sentiment_{key}") for key in SENTIMENT_WEIGHT_FIELDS}
        if any(rate is None or report.sample_sizes.get(f"sentiment_{key}", 0) < MIN_SENTIMENT_CALLS
               for key, rate in rates.items()):
            return settings
        best = max(rates, key=rates.get)
        worst = min(rates, key=rates.get)
        if rates[best] - rates[worst] < WEIGHT_MIN_GAP:
            return settings
        before = settings.sentiment_weights
        updated = clamp_to_bounds(replace(settings, **{
            SENTIMENT_WEIGHT_FIELDS[best]: before[best] + WEIGHT_STEP,
            SENTIMENT_WEIGHT_FIELDS[worst]: before[worst] - WEIGHT_STEP,
        }))
        after = updated.sentiment_weights
        if any(abs(after[k] - before[k]) > 1e-9 for k in before):
            split = " / ".join(f"{k} {before[k]:.2f}->{after[k]:.2f}" for k in before)
            report.changes.append(
                f"News models: {best} was most accurate ({rates[best]:.0%}), {worst} least "
                f"({rates[worst]:.0%}); weights {split}"
            )
        return updated

    @staticmethod
    def _lens_calls(records: list[dict], lens: str) -> list[tuple[str, float]]:
        calls = []
        for r in records:
            view = r.get(lens)
            if view and view["action"] in ("BUY", "SELL"):
                calls.append((view["action"], r["outcomes"][str(GRADING_HORIZON)]))
        return calls

    @staticmethod
    def _reweight_lenses(settings: TomSettings, report: CoachReport) -> TomSettings:
        c_rate, b_rate = report.hit_rates["classical"], report.hit_rates["behavioural"]
        if (c_rate is None or b_rate is None
                or report.sample_sizes["classical"] < MIN_LENS_CALLS
                or report.sample_sizes["behavioural"] < MIN_LENS_CALLS
                or abs(c_rate - b_rate) < WEIGHT_MIN_GAP):
            return settings
        shift = WEIGHT_STEP if c_rate > b_rate else -WEIGHT_STEP
        before = settings.classical_weight
        updated = clamp_to_bounds(replace(
            settings,
            classical_weight=settings.classical_weight + shift,
            behavioural_weight=settings.behavioural_weight - shift,
        ))
        if abs(updated.classical_weight - before) > 1e-9:
            better = "classical" if shift > 0 else "behavioural"
            report.changes.append(
                f"Trust the {better} lens more: classical weight {before:.2f} -> {updated.classical_weight:.2f} "
                f"(hit rates classical {c_rate:.0%}, behavioural {b_rate:.0%})"
            )
        return updated

    @staticmethod
    def _adjust_confidence_bar(settings: TomSettings, report: CoachReport) -> TomSettings:
        rate = report.hit_rates["tom_trades"]
        if rate is None or report.sample_sizes["tom_trades"] < MIN_EXECUTED_TRADES:
            return settings
        if rate < LOW_HIT_RATE:
            step, why = CONFIDENCE_STEP, "be pickier"
        elif rate > HIGH_HIT_RATE:
            step, why = -CONFIDENCE_STEP, "act a little more often"
        else:
            return settings
        before = settings.min_confidence
        updated = clamp_to_bounds(replace(settings, min_confidence=before + step))
        if abs(updated.min_confidence - before) > 1e-9:
            report.changes.append(
                f"TOM's trades hit {rate:.0%}, so {why}: confidence bar {before:.2f} -> {updated.min_confidence:.2f}"
            )
        return updated
