"""TOM's Minds: pre-trained market models that each give an opinion per stock.

The Minds sit *beside* the two lenses, not inside them. They run once each
morning on the server. Each Mind returns an :class:`Opinion`: a direction
(UP, DOWN or UNSURE) with a confidence and a short reason.

Stage 1 (this file): the Minds are **observers only**. Their opinions are
recorded and graded from day one, and shown in the TOM tab, but they carry no
weight in any trade. TOM always has the final say, and the risk guard still
checks every order. Voting comes later, and only after a Mind proves itself in
the arena (see tom/TODO.md and DECISIONS.md).

A Mind that can't run — its model library or weights aren't installed — returns
UNSURE with the reason, so the laptop and the offline tests never need the
downloads. The real models light up on the server, where the libraries live.
"""

from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Callable, Optional, Protocol

from tom.market_calendar import add_trading_days, trading_days_between
from tom.models import MarketSnapshot, clamp

UP, DOWN, UNSURE = "UP", "DOWN", "UNSURE"
DIRECTIONS = (UP, DOWN, UNSURE)

DEFAULT_HORIZON = 2          # trading days each Mind forecasts over (5→2 on 7 Dec: faster grading, in step with the daily lenses)
FLAT_BAND = 0.003            # a 2-day move smaller than this (±0.3%) is UNSURE
FULL_CONFIDENCE_MOVE = 0.03  # a 2-day move of 3% counts as full confidence

DailyCloses = Callable[[str], list[tuple[date, float]]]


@dataclass(frozen=True)
class Opinion:
    """One Mind's view on one stock: a direction, a confidence and why."""
    mind: str
    symbol: str
    direction: str            # UP / DOWN / UNSURE
    confidence: float         # 0..1 (0 when UNSURE)
    reason: str
    horizon_days: int = DEFAULT_HORIZON
    family: str = "forecaster"   # "forecaster" (the 4 price models) or "predictor" (the 3 market models)

    @property
    def signed(self) -> float:
        """+confidence for UP, −confidence for DOWN, 0 for UNSURE (for later voting)."""
        if self.direction == UP:
            return self.confidence
        if self.direction == DOWN:
            return -self.confidence
        return 0.0

    def to_dict(self) -> dict:
        """The opinion as a plain dict, for the Minds journal and the tab."""
        return {
            "mind": self.mind, "symbol": self.symbol, "direction": self.direction,
            "confidence": round(self.confidence, 4), "reason": self.reason,
            "horizon_days": self.horizon_days, "family": self.family,
        }


def opinion_from_forecast(mind: str, snapshot: MarketSnapshot, predicted_price: float,
                          horizon: int = DEFAULT_HORIZON, family: str = "forecaster") -> Opinion:
    """Turn a model's predicted future price into an Opinion with a confidence."""
    if snapshot.price <= 0:
        return Opinion(mind, snapshot.symbol, UNSURE, 0.0, "no current price", horizon, family)
    change = predicted_price / snapshot.price - 1.0
    if abs(change) < FLAT_BAND:
        return Opinion(mind, snapshot.symbol, UNSURE, 0.0,
                       f"{horizon}-day forecast is flat ({change:+.1%})", horizon, family)
    direction = UP if change > 0 else DOWN
    confidence = round(clamp(abs(change) / FULL_CONFIDENCE_MOVE, 0.1, 1.0), 4)
    return Opinion(mind, snapshot.symbol, direction, confidence,
                   f"{horizon}-day forecast {change:+.1%}", horizon, family)


class Mind(Protocol):
    """Anything that can give an opinion on a stock (a real model, or a fake in tests)."""
    name: str

    def opine(self, snapshot: MarketSnapshot) -> Opinion:
        """Return this Mind's Opinion for the stock in the snapshot."""


class ForecastMind:
    """Base for a Mind that forecasts a future price and reads a direction from it.

    Subclasses load their model lazily in :meth:`predict_price` and return the
    predicted price ``horizon`` trading days ahead, or ``None`` if they can't.
    Any failure (library missing, weights missing, inference error) becomes an
    UNSURE opinion, so a missing model never breaks a cycle.
    """
    name = "forecast"
    family = "forecaster"
    horizon = DEFAULT_HORIZON

    def predict_price(self, snapshot: MarketSnapshot) -> Optional[float]:
        """The model's predicted price ``self.horizon`` trading days ahead."""
        raise NotImplementedError

    def opine(self, snapshot: MarketSnapshot) -> Opinion:
        """Forecast, then read a direction from the forecast (UNSURE on any problem)."""
        try:
            predicted = self.predict_price(snapshot)
        except Exception as exc:  # a missing model must never stop TOM
            return Opinion(self.name, snapshot.symbol, UNSURE, 0.0,
                           f"unavailable: {str(exc)[:80]}", self.horizon, self.family)
        if predicted is None:
            return Opinion(self.name, snapshot.symbol, UNSURE, 0.0,
                           "not enough history to forecast", self.horizon, self.family)
        return opinion_from_forecast(self.name, snapshot, float(predicted), self.horizon, self.family)


class MindsPanel:
    """The row of Minds that each give an opinion, run together once a morning."""
    def __init__(self, minds: tuple[Mind, ...]):
        self.minds = tuple(minds)

    def opine(self, snapshot: MarketSnapshot) -> list[Opinion]:
        """Every Mind's opinion on one stock."""
        return [mind.opine(snapshot) for mind in self.minds]

    @property
    def names(self) -> list[str]:
        """The names of the Minds, in order."""
        return [m.name for m in self.minds]

    @property
    def families(self) -> dict[str, list[str]]:
        """Mind names grouped by family: 'forecaster' and 'predictor'."""
        out: dict[str, list[str]] = {}
        for m in self.minds:
            out.setdefault(getattr(m, "family", "forecaster"), []).append(m.name)
        return out

    @classmethod
    def default(cls) -> "MindsPanel":
        """All seven Minds: four price forecasters and three market predictors.

        Each degrades to UNSURE until its model is installed on the server, so the
        laptop and the offline tests never need the downloads. The two families run
        side by side and are graded the same way; only their later voting differs
        (the predictors get half weight with an agreement bonus, and never overrule).
        """
        from tom.mind_models import (Chronos2Mind, GraniteTTMMind, KronosSmallMind,
                                      SundialMind, TimeMoEMind, TimesFM25Mind, TotoMind)
        return cls((
            KronosSmallMind(), Chronos2Mind(), TimesFM25Mind(), TotoMind(),   # forecasters
            TimeMoEMind(), GraniteTTMMind(), SundialMind(),                    # market predictors
        ))


# ── the Minds journal: opinions in, graded later ───────────────────────────────

class MindsBook:
    """Records every morning opinion and fills in later whether it was right.

    One JSON line per opinion in ``<data_dir>/minds.jsonl``. An opinion is graded
    once its horizon has passed: UP is right when the price rose over the horizon,
    DOWN when it fell. UNSURE opinions are recorded but never scored.
    """
    FILE_NAME = "minds.jsonl"

    def __init__(self, data_dir: str):
        self.path = os.path.join(data_dir, self.FILE_NAME)

    def record(self, opinion: Opinion, *, decided_at: datetime, base_price: float) -> dict:
        """Add one opinion to the book."""
        entry = {
            "id": uuid.uuid4().hex,
            "decided_at": decided_at.isoformat(),
            "base_price": base_price,
            **opinion.to_dict(),
            "outcome": None,     # the horizon return, filled in later
            "correct": None,     # True/False once graded; None for UNSURE or not-yet-graded
        }
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
        return entry

    def records(self) -> list[dict]:
        """Every opinion, oldest first (a damaged line is skipped)."""
        if not os.path.exists(self.path):
            return []
        out = []
        with open(self.path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return out

    def fill_outcomes(self, daily_closes: DailyCloses, today: date) -> int:
        """Grade every opinion whose horizon has passed. Returns how many were graded."""
        records = self.records()
        pending = [r for r in records if r.get("outcome") is None and self._matured(r, today)]
        if not pending:
            return 0
        closes_cache: dict[str, dict[date, float]] = {}
        graded = 0
        for record in pending:
            symbol = record["symbol"]
            if symbol not in closes_cache:
                try:
                    closes_cache[symbol] = dict(daily_closes(symbol))
                except Exception:
                    closes_cache[symbol] = {}
            decided_on = datetime.fromisoformat(record["decided_at"]).date()
            target = add_trading_days(decided_on, int(record.get("horizon_days", DEFAULT_HORIZON)))
            close = _close_on_or_after(closes_cache[symbol], target, today)
            if close is None or not record.get("base_price"):
                continue
            ret = close / record["base_price"] - 1.0
            record["outcome"] = round(ret, 6)
            record["correct"] = _is_correct(record["direction"], ret)
            if record["correct"] is not None:      # UNSURE gets an outcome but isn't scored
                graded += 1
        if any(r.get("outcome") is not None for r in pending):
            self._rewrite(records)
        return graded

    def regrade(self, daily_closes: DailyCloses, today: date) -> int:
        """One-off repair after EARLYBELL: grade every opinion again from finished days. Back the file up first."""
        records = self.records()
        for record in records:
            record["outcome"], record["correct"] = None, None
        self._rewrite(records)
        return self.fill_outcomes(daily_closes, today)

    @staticmethod
    def _matured(record: dict, today: date) -> bool:
        decided_on = datetime.fromisoformat(record["decided_at"]).date()
        horizon = int(record.get("horizon_days", DEFAULT_HORIZON))
        return add_trading_days(decided_on, horizon) < today          # the day itself must be over

    def _rewrite(self, records: list[dict]) -> None:
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            for record in records:
                fh.write(json.dumps(record) + "\n")
        os.replace(tmp, self.path)


def _is_correct(direction: str, ret: float) -> Optional[bool]:
    """Was the direction right? UP wants a rise, DOWN a fall. UNSURE is never graded."""
    if direction == UP:
        return ret > 0
    if direction == DOWN:
        return ret < 0
    return None


def _close_on_or_after(closes: dict[date, float], target: date, today: date) -> Optional[float]:
    day = target
    while day < today:                    # EARLYBELL: finished days only; today's bar still holds an earlier price
        if day in closes:
            return closes[day]
        day = date.fromordinal(day.toordinal() + 1)
    return None


@dataclass(frozen=True)
class MindScore:
    """One Mind's record so far: how often its graded calls were right."""
    mind: str
    opinions: int        # opinions recorded
    graded: int          # opinions with an outcome
    hits: int            # graded opinions that were right
    unsure: int          # opinions where it had no view
    family: str = "forecaster"   # which bloc this Mind belongs to

    @property
    def hit_rate(self) -> Optional[float]:
        """Share of graded calls that were right, or None if nothing is graded yet."""
        return round(self.hits / self.graded, 4) if self.graded else None

    def to_dict(self) -> dict:
        """The score as a plain dict, for the tab."""
        return {"mind": self.mind, "family": self.family, "opinions": self.opinions,
                "graded": self.graded, "hits": self.hits, "unsure": self.unsure,
                "hit_rate": self.hit_rate}


def score_minds(records: list[dict]) -> dict[str, MindScore]:
    """Each Mind's hit rate so far, from the Minds journal."""
    tally: dict[str, dict[str, int]] = {}
    family: dict[str, str] = {}
    for record in records:
        name = record.get("mind", "?")
        family.setdefault(name, record.get("family", "forecaster"))
        t = tally.setdefault(name, {"opinions": 0, "graded": 0, "hits": 0, "unsure": 0})
        t["opinions"] += 1
        if record.get("direction") == UNSURE:
            t["unsure"] += 1
        if record.get("correct") is not None:
            t["graded"] += 1
            if record["correct"]:
                t["hits"] += 1
    return {name: MindScore(name, t["opinions"], t["graded"], t["hits"], t["unsure"],
                            family.get(name, "forecaster"))
            for name, t in tally.items()}


# ── the vote: the 7 Minds decide among themselves, then report to TOM ───────────
#
# Advisory only. The combined vote nudges TOM's confidence and can break a lens
# tie, but it never overrules him and never trades on its own (DECISIONS #46).
# Forecasters carry one vote each; the three predictors carry half a vote each,
# rising toward a vote and a half each the more they agree with one another — so a
# united predictor bloc can out-shout the forecasters, but still only as advice.

VOTE_FORECASTER_WEIGHT = 1.0
VOTE_PREDICTOR_BASE = 0.5
VOTE_PREDICTOR_MAX = 1.5     # each predictor's weight when the three fully agree


@dataclass(frozen=True)
class MindsVote:
    """The seven Minds' combined view on one stock, after they vote among themselves."""
    direction: str          # UP / DOWN / UNSURE
    strength: float         # 0..1: how one-sided the weighted vote was
    forecasters: str        # the forecaster bloc's lean (up/down/unsure), for the journal
    predictors: str         # the predictor bloc's lean
    detail: str             # one-line human summary

    @property
    def signed(self) -> float:
        """+strength for UP, −strength for DOWN, 0 for UNSURE."""
        if self.direction == UP:
            return self.strength
        if self.direction == DOWN:
            return -self.strength
        return 0.0


def _signed(opinion: dict) -> float:
    direction, confidence = opinion.get("direction"), float(opinion.get("confidence", 0.0))
    return confidence if direction == UP else -confidence if direction == DOWN else 0.0


def _lean(opinions: list[dict]) -> str:
    total = sum(_signed(o) for o in opinions)
    return UP if total > 0 else DOWN if total < 0 else UNSURE


def _predictor_weight(predictors: list[dict]) -> float:
    """Each predictor's weight, scaled up from the base as the bloc agrees more."""
    sure = [o["direction"] for o in predictors if o.get("direction") in (UP, DOWN)]
    if len(sure) < 2:
        return VOTE_PREDICTOR_BASE
    agree = max(sure.count(UP), sure.count(DOWN)) / len(sure)     # 0.5 (split) .. 1.0 (unanimous)
    return VOTE_PREDICTOR_BASE + (VOTE_PREDICTOR_MAX - VOTE_PREDICTOR_BASE) * clamp((agree - 0.5) / 0.5, 0.0, 1.0)


def tally_votes(opinions: list[dict]) -> MindsVote:
    """Combine one stock's Mind opinions into a single advisory vote."""
    forecasters = [o for o in opinions if o.get("family", "forecaster") == "forecaster"]
    predictors = [o for o in opinions if o.get("family") == "predictor"]
    pw = _predictor_weight(predictors)
    net = (sum(VOTE_FORECASTER_WEIGHT * _signed(o) for o in forecasters)
           + sum(pw * _signed(o) for o in predictors))
    weight = (sum(VOTE_FORECASTER_WEIGHT for o in forecasters if o.get("direction") in (UP, DOWN))
              + sum(pw for o in predictors if o.get("direction") in (UP, DOWN)))
    fore_lean, pred_lean = _lean(forecasters), _lean(predictors)
    if weight <= 0:
        return MindsVote(UNSURE, 0.0, fore_lean, pred_lean, "all seven Minds unsure")
    strength = round(clamp(abs(net) / weight, 0.0, 1.0), 4)
    direction = UP if net > 0 else DOWN if net < 0 else UNSURE
    detail = (f"{direction.lower()} at {strength:.0%} "
              f"(forecasters {fore_lean}, predictors {pred_lean} ×{pw:.2g})")
    return MindsVote(direction, strength, fore_lean, pred_lean, detail)


def _latest_per_mind(opinions: list[dict]) -> list[dict]:
    """One opinion per Mind (its latest that day), so a second same-day run never counts twice (review must-fix 4)."""
    latest: dict = {}
    for o in sorted(opinions, key=lambda o: str(o.get("decided_at", ""))):
        latest[o.get("mind", id(o))] = o
    return list(latest.values())


def strong_agreement(opinions: list[dict], min_agree: int = 5, max_spread: float = 0.10) -> Optional[str]:
    """S-6: the Minds may pressure TOM only when at least ``min_agree`` of them point the same way AND the agreeing
    Minds' confidence readings are within ``max_spread`` (10 points) of each other. Returns that direction, or None."""
    min_agree = max(1, int(min_agree))
    opinions = _latest_per_mind(opinions)
    for direction in (UP, DOWN):
        agree = [o for o in opinions if o.get("direction") == direction]
        if len(agree) >= min_agree:
            confs = [float(o.get("confidence") or 0.0) for o in agree]
            if max(confs) - min(confs) <= max_spread:
                return direction
    return None


def gated_votes_by_symbol(records: list[dict], day: str, min_agree: int = 5,
                          max_spread: float = 0.10) -> dict[str, MindsVote]:
    """S-6: like ``votes_by_symbol``, but only stocks where the Minds strongly agree get a vote at all."""
    today: dict[str, list[dict]] = {}
    for record in records:
        if str(record.get("decided_at", ""))[:10] == day:
            today.setdefault(record["symbol"], []).append(record)
    out = {}
    for symbol, ops in today.items():
        direction = strong_agreement(ops, min_agree, max_spread)
        if direction is None:
            continue
        vote = tally_votes(_latest_per_mind(ops))
        if vote.direction == direction:                 # the nudge must point the way the agreeing Minds point
            out[symbol] = vote
    return out


def votes_by_symbol(records: list[dict], day: str) -> dict[str, MindsVote]:
    """One combined vote per stock from a given day's opinions (``day`` = YYYY-MM-DD)."""
    today: dict[str, list[dict]] = {}
    for record in records:
        if str(record.get("decided_at", ""))[:10] == day:
            today.setdefault(record["symbol"], []).append(record)
    return {symbol: tally_votes(ops) for symbol, ops in today.items()}
