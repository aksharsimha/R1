"""TOM-BV1: live TOM's learning brain (Akshar, 22 Dec 2026: "make him the chip ... be his brain").

BV1 sits on top of TOM's old adding-up (tom/agent.py). For every stock he reads every voice of the meeting (classical and mood
view, the news readers, each of the 7 Minds, the overheated sign), turns them into one chance that the stock beats the day's
other stocks over 5 days, and moves TOM's confidence by what he has learned:  new confidence = old + FULL x 2 x (chance - 0.5).
No cap beyond FULL: on day one his weights are near 0, so TOM trades as before; as real results come in, his say grows or
shrinks by itself. A BUY pushed below TOM's bar becomes a HOLD; a BUY both lenses wanted but TOM's bar refused (VETOED) can
become a BUY again if BV1 lifts it over the bar. He never touches the guards (stop, sizes, cash floor, R-rules), which stay outside.

He learns once a day from the journal: each stock-day's first look, once its 5-day result is filled, against the average of that
day's first looks (index funds left out, at least 10 stocks). Lab history: tom_bv1/ (scribe, exam, brain v1-v3, 20-year test).
Design: tom/BV1_LIVE_DESIGN.md. Any fault inside BV1 leaves TOM's own decision untouched."""
from __future__ import annotations

import json
import math
import os
from collections import defaultdict
from statistics import mean

from tom.models import Action, Decision, DecisionPath
from tom.settings import write_json_atomic

MINDS = ("Chronos-2", "Granite TTM", "Kronos-small", "Sundial", "Time-MoE", "TimesFM 2.5", "Toto")
SENSES = ("Classical view", "Mood view", "News readers") + MINDS + ("Overheated (RSI>70)", "Memory")
RATE, FADE, K, KEEP_MEMORY, KEEP_LEARNED = 0.01, 0.0002, 100, 3000, 20000
FULL = 0.5                     # "full drive": at a 75% chance he adds 0.25 to TOM's confidence
FUNDS = {"NIFTYBEES", "MON100", "MAFANG", "MASPTOP50", "MONQ50"}
STATE_NAME, LOG_NAME = "bv1_brain.json", "bv1_meetings.jsonl"


def senses_of(classical, behavioural, snapshot, minds_today) -> dict:
    """Every voice of one meeting as +1 (better) / -1 (worse); an advisor with no view is left out."""
    out = {}
    for name, view in (("Classical view", classical), ("Mood view", behavioural)):
        if view is not None and view.action in (Action.BUY, Action.SELL):
            out[name] = 1 if view.action is Action.BUY else -1
    news = [n for n in (snapshot.news or ()) if (getattr(n, "relevance", 0) or 0) > 0]
    if news:
        s = sum(n.sentiment * n.relevance for n in news) / sum(n.relevance for n in news)
        if abs(s) >= 0.2:
            out["News readers"] = 1 if s > 0 else -1
    for mind, direction in (minds_today or {}).items():
        if mind in MINDS and direction in ("UP", "DOWN"):
            out[mind] = 1 if direction == "UP" else -1
    reasons = getattr(behavioural, "reasons", ()) or ()
    if any(str(r).startswith("RSI ") for r in reasons):
        out["Overheated (RSI>70)"] = -1 if any("overbought" in str(r) for r in reasons) else 1
    return out


class BV1:
    """TOM's learning brain: corrects each rule call by what real results have taught him, and learns once a day."""

    def __init__(self, data_dir: str):
        self.data_dir = data_dir
        self.path, self.log_path = os.path.join(data_dir, STATE_NAME), os.path.join(data_dir, LOG_NAME)
        st = {}
        if os.path.exists(self.path):
            try:
                with open(self.path, encoding="utf-8") as fh:
                    st = json.load(fh)
            except (OSError, ValueError):
                st = {}
        blank = {"bias": 0.0, **{s + side: 0.0 for s in SENSES for side in ("|down", "|up")}}
        self.w = {**blank, **st.get("w", {})}; self.avg = {**blank, **st.get("avg", {})}
        self.lessons = int(st.get("lessons", 0)); self.memory = [tuple(m) for m in st.get("memory", [])]
        self.learned = set(st.get("learned", [])); self.learned_on = st.get("learned_on", "")

    # ---- thinking --------------------------------------------------------------------------------
    def recall(self, sense: dict) -> float:
        """Share of the 100 most similar past lessons that beat their day, minus 0.5 (newest win ties)."""
        if len(self.memory) < K:
            return 0.0
        v = [sense.get(s, 0) for s in SENSES[:-1]]; n = len(self.memory)
        near = sorted((sum((a - b) ** 2 for a, b in zip(v, m[0])), n - i, m[1]) for i, m in enumerate(self.memory))[:K]
        return mean(b for _d, _i, b in near) - 0.5

    def full(self, voices: dict) -> dict:
        """Every sense for one meeting, the memory sense included."""
        s = {k: voices.get(k, 0) for k in SENSES[:-1]}; s["Memory"] = self.recall(s); return s

    def chance(self, sense: dict, down: bool, w: dict | None = None) -> float:
        """His chance (0-1) that this stock beats the day's other stocks over 5 days."""
        w = w or self.avg; side = "|down" if down else "|up"
        z = w["bias"] + sum(w[k + side] * v for k, v in sense.items())
        return 1 / (1 + math.exp(-max(-30.0, min(30.0, z))))

    def steer(self, decision: Decision, symbol: str, voices: dict, down: bool, min_confidence: float, size_of, at: str) -> Decision:
        """TOM's old call, corrected by what BV1 has learned. Logged for tomorrow's lessons."""
        if down is None:                       # SIGNFLIP: NIFTY unknown, so he cannot pick his up or down half: no push, no lesson
            self._log({"at": at, "symbol": symbol, "voices": voices, "down": None, "chance": None,
                       "tom_action": decision.action.value, "tom_confidence": decision.confidence})
            return Decision(decision.action, decision.path, decision.confidence,
                            decision.reason + "; BV1 silent (NIFTY unknown)", decision.size_fraction)
        sense = self.full(voices); p = self.chance(sense, down); shift = FULL * 2 * (p - 0.5)
        self._log({"at": at, "symbol": symbol, "voices": voices, "down": down, "chance": round(p, 4),
                   "tom_action": decision.action.value, "tom_confidence": decision.confidence})
        note = f"; BV1 {p:.0%} ({shift:+.2f})"
        if decision.action is Action.BUY:
            c = round(max(0.0, min(1.0, decision.confidence + shift)), 4)
            if c < min_confidence:
                return Decision(Action.HOLD, decision.path, c, f"{decision.reason}{note}: below the bar, BV1 holds")
            return Decision(Action.BUY, decision.path, c, decision.reason + note, size_of(Action.BUY, c))
        if decision.action is Action.SELL:
            c = round(max(0.0, min(1.0, decision.confidence - shift)), 4)       # a high chance argues against selling
            if c < min_confidence:
                return Decision(Action.HOLD, decision.path, c, f"{decision.reason}{note}: BV1 keeps it")
            return Decision(Action.SELL, decision.path, c, decision.reason + note, decision.size_fraction)
        if decision.path is DecisionPath.VETOED and "say BUY" in decision.reason:
            c = round(max(0.0, min(1.0, decision.confidence + shift)), 4)
            if c >= min_confidence:
                return Decision(Action.BUY, DecisionPath.VETOED, c, f"{decision.reason}{note}: BV1 lifts it over the bar",
                                size_of(Action.BUY, c))
        return Decision(decision.action, decision.path, decision.confidence, decision.reason + note, decision.size_fraction)

    # ---- learning ----------------------------------------------------------------------------------
    def nudge(self, sense: dict, down: bool, beat: int) -> None:
        """One lesson: weights that pointed the right way go up a little, the wrong way down; all fade slightly."""
        err = beat - self.chance(sense, down, self.w); side = "|down" if down else "|up"
        self.w["bias"] += RATE * err
        for k, v in sense.items():
            self.w[k + side] += RATE * err * v
        self.lessons += 1
        for k in self.w:
            self.w[k] *= 1 - FADE
            self.avg[k] += (self.w[k] - self.avg[k]) / self.lessons
        self.memory.append(([sense.get(s, 0) for s in SENSES[:-1]], beat)); self.memory = self.memory[-KEEP_MEMORY:]

    def learn(self, journal: list, today: str) -> int:
        """Lessons from every stock-day whose 5-day result is now known (once a day). Returns lessons learned."""
        if self.learned_on == today:
            return 0
        first, outcome = {}, {}
        for r in journal:                                    # first look of each stock each day, with its 5-day result
            day, sym = str(r.get("decided_at", ""))[:10], r.get("symbol")
            if not sym or sym in FUNDS or (day, sym) in first:
                continue
            first[(day, sym)] = r
            o = (r.get("outcomes") or {}).get("5")
            if o is not None:
                outcome[(day, sym)] = float(o)
        by_day = defaultdict(list)
        for (day, sym), o in outcome.items():
            by_day[day].append(o)
        avg = {d: mean(v) for d, v in by_day.items() if len(v) >= 10}
        mine = {}
        if os.path.exists(self.log_path):
            with open(self.log_path, encoding="utf-8") as fh:
                for ln in fh:
                    try:
                        x = json.loads(ln)
                    except ValueError:
                        continue
                    mine.setdefault((x["at"][:10], x["symbol"]), x)
        n = 0
        for key in sorted(mine):
            day, sym = key; k = f"{day}|{sym}"
            if k in self.learned or key not in outcome or day not in avg:
                continue
            x = mine[key]
            if x.get("down") is None:              # SIGNFLIP: its first meeting had no NIFTY side: no lesson from this stock-day
                continue
            self.nudge(self.full(x["voices"]), bool(x["down"]), 1 if outcome[key] > avg[day] else 0)
            self.learned.add(k); n += 1
        self.learned_on = today
        self.save()
        return n

    def save(self) -> None:
        """Keep the brain on disk (weights, memory, lessons already learned)."""
        keep = sorted(self.learned)[-KEEP_LEARNED:]
        write_json_atomic(self.path, {"w": self.w, "avg": self.avg, "lessons": self.lessons, "memory": [list(m) for m in self.memory],
                                      "learned": keep, "learned_on": self.learned_on})

    def _log(self, row: dict) -> None:
        try:
            with open(self.log_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row) + "\n")
        except OSError:
            pass
