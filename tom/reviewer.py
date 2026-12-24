"""The Reviewer: records why TOM made each decision and how it turned out.

Every decision (including holds and vetoes) is one JSON line in
``<data_dir>/journal.jsonl``. Each line stores a snapshot of exactly what TOM
knew at that moment, so he's judged later on the information he actually had.

Outcomes are filled in once 1, 5 and 20 trading days have passed. Executed
trades that lost money over 5 days get a loss category for the Coach.
"""

from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Callable, Iterable, Optional

from tom.market_calendar import add_trading_days, trading_days_between
from tom.models import Action, Decision, DecisionPath, GuardVerdict, LensView, MarketSnapshot

OUTCOME_HORIZONS = (1, 5, 20)       # trading days
MAX_BELIEVABLE = {1: 0.30, 5: 0.40, 20: 0.60}   # a bigger move is a wrong price or a split: never graded
GRADING_HORIZON = 5                 # the horizon the Coach grades on
CONFIDENT_AGREEMENT = 0.75          # see classify_loss

DailyCloses = Callable[[str], list[tuple[date, float]]]


@dataclass(frozen=True)
class Execution:
    """An order that actually went through: shares and price."""
    quantity: int
    price: float
    costs: float = 0.0


def direction_return(action: str, raw_return: float) -> float:
    """Return from the decision's point of view: a SELL is right when the price falls."""
    if action == Action.SELL.value:
        return -raw_return
    return raw_return


def classify_loss(record: dict) -> Optional[str]:
    """Why did an executed trade lose money over the grading horizon?

    A heuristic, not a verdict. Luck and skill can't be separated from one trade:
    * tie-break went wrong              -> "bad_judgement" (TOM overruled a lens)
    * lenses agreed with high confidence -> "bad_luck"     (the setup looked right)
    * lenses agreed with low confidence  -> "bad_signal"   (the lenses misread it)
    """
    execution = record.get("execution")
    outcome = record.get("outcomes", {}).get(str(GRADING_HORIZON))
    if not execution or outcome is None:
        return None
    if direction_return(record["decision"]["action"], outcome) >= 0:
        return None
    path = record["decision"]["path"]
    if path in (DecisionPath.TIE_BREAK.value, DecisionPath.DEBATE.value):
        return "bad_judgement"
    if path == DecisionPath.AGREED.value:
        return "bad_luck" if record["decision"]["confidence"] >= CONFIDENT_AGREEMENT else "bad_signal"
    return None


class Reviewer:
    """Keeps TOM's journal and fills in how each decision turned out."""
    FILE_NAME = "journal.jsonl"

    def __init__(self, data_dir: str):
        self.path = os.path.join(data_dir, self.FILE_NAME)

    def record(
        self,
        *,
        snapshot: MarketSnapshot,
        classical: Optional[LensView],
        behavioural: Optional[LensView],
        decision: Decision,
        verdict: Optional[GuardVerdict],
        execution: Optional[Execution],
        settings_version: int,
        debate: Optional[dict] = None,
    ) -> dict:
        """Add one decision to the journal, with everything TOM knew at the time."""
        entry = {
            "id": uuid.uuid4().hex,
            "decided_at": snapshot.taken_at.isoformat(),
            "symbol": snapshot.symbol,
            "price": snapshot.price,
            "settings_version": settings_version,
            "snapshot": {
                "day_change_pct": round(snapshot.day_change_pct, 3),
                "market_change_pct": round(snapshot.market_change_pct, 3),
                "market_known": bool(getattr(snapshot, "market_known", True)),   # NIFTYZERO: False = the 0.0 above is a stand-in
                "previous_close": snapshot.previous_close,
                "news_available": snapshot.news_available,
                "news_error": snapshot.news_error,
                "news": [
                    {
                        "title": n.title,
                        "sentiment": round(n.sentiment, 3),
                        "relevance": round(n.relevance, 3),
                        "scored_by": n.scored_by,
                        "model_scores": dict(n.model_scores),
                        "rating_override": n.rating_override,
                        "agreement": round(n.agreement, 3),
                        "published_at": n.published_at.isoformat() if n.published_at else None,
                    }
                    for n in snapshot.news
                ],
            },
            "classical": classical.to_dict() if classical else None,
            "behavioural": behavioural.to_dict() if behavioural else None,
            "decision": decision.to_dict(),
            "debate": debate,
            "guard": verdict.to_dict() if verdict else None,
            "execution": ({"quantity": execution.quantity, "price": execution.price, "costs": execution.costs}
                          if execution else None),
            "outcomes": {},
            "loss_category": None,
        }
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
        return entry

    def records(self) -> list[dict]:
        """Every journal entry, oldest first (a damaged line is skipped)."""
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
                    continue   # one damaged line must not hide the rest of the history
        return out

    def fill_outcomes(self, daily_closes: DailyCloses, today: date) -> int:
        """Fill in every outcome whose horizon has passed. Returns how many were added."""
        records = self.records()
        pending = [r for r in records if self._missing_horizons(r, today)]
        if not pending:
            return 0

        closes_cache: dict[str, dict[date, float]] = {}
        added = 0
        for record in pending:
            symbol = record["symbol"]
            if symbol not in closes_cache:
                try:
                    closes_cache[symbol] = dict(daily_closes(symbol))
                except Exception:
                    closes_cache[symbol] = {}
            closes = closes_cache[symbol]
            decided_on = datetime.fromisoformat(record["decided_at"]).date()
            for horizon in self._missing_horizons(record, today):
                close = _close_on_or_after(closes, add_trading_days(decided_on, horizon), today)
                if close is None or not record.get("price"):
                    continue
                move = close / record["price"] - 1.0
                if abs(move) > MAX_BELIEVABLE[horizon]:
                    continue
                record["outcomes"][str(horizon)] = round(move, 6)
                added += 1
            record["loss_category"] = classify_loss(record)

        if added:
            self._rewrite(records)
        return added

    def regrade(self, daily_closes: DailyCloses, today: date) -> int:
        """One-off repair after EARLYBELL: grade the whole journal again from finished days. Back the file up first.
        A stock whose closes can't be read for a record's day loses its wrong grade and is graded later, when they can."""
        records = self.records()
        for record in records:
            record["outcomes"], record["loss_category"] = {}, None
        self._rewrite(records)
        return self.fill_outcomes(daily_closes, today)

    @staticmethod
    def _missing_horizons(record: dict, today: date) -> list[int]:
        decided_on = datetime.fromisoformat(record["decided_at"]).date()
        if trading_days_between(decided_on, today) < OUTCOME_HORIZONS[0]:
            return []
        return [h for h in OUTCOME_HORIZONS if str(h) not in record.get("outcomes", {})
                and add_trading_days(decided_on, h) < today]      # the day itself must be over, or every look would ask again

    def _rewrite(self, records: Iterable[dict]) -> None:
        tmp_path = self.path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as fh:
            for record in records:
                fh.write(json.dumps(record) + "\n")
        os.replace(tmp_path, self.path)


def _close_on_or_after(closes: dict[date, float], target: date, today: date) -> Optional[float]:
    day = target
    while day < today:                    # EARLYBELL: finished days only; today's bar still holds an earlier price
        if day in closes:
            return closes[day]
        day = date.fromordinal(day.toordinal() + 1)
    return None

