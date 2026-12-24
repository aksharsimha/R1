"""TOM-BV1's BRAIN, version 1: a score sheet that rewrites itself, plus a memory of similar moments.
Rules: tom/BV1_BRAIN_V1_DESIGN.md (sealed b8187078). Laptop only; nothing here reaches live TOM.
  brain.py replay     learn day by day from the exam book, guessing each answer before its result (the honest test)
  brain.py sheet      the score sheet after the replay, in plain words"""
import json, math, os, sys
from collections import defaultdict
from statistics import mean, stdev

HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import ranks as RK

HOME = os.environ.get("BV1_HOME", os.path.expanduser("~/TOM_bv1"))
SENSES = ("Classical view", "Mood view", "News readers") + RK.MINDS + ("Judge", "NSE watch list", "Overheated (RSI>70)", "Memory")
RATE, FADE, K, H = 0.05, 0.001, 30, "5"
BUY_AT, SELL_AT = 0.60, 0.40


class Brain:
    """The socket: decide(senses, market_down) -> (action, confidence, reason). Any brain with the same decide fits."""

    def __init__(self, rate=RATE, fade=FADE, k=K, average=False, situations=True):
        """v1: Brain(). v2 (sealed 3094df12): Brain(**V2). v3 (tom/BV1_TESTS_ABCE_DESIGN.md, sealed 3c945e82): Brain(**V3)."""
        self.rate, self.fade, self.k, self.average, self.situations = rate, fade, k, average, situations
        self.w = {"bias": 0.0}
        for s in SENSES:
            self.w[s + "|down"] = 0.0; self.w[s + "|up"] = 0.0
        self.avg, self.lessons = dict(self.w), 0               # running average of every weight (v2 guesses with it)
        self.memory = []                                     # (sense vector, beat 1/0) of graded answers

    # ---- senses -----------------------------------------------------------------------------------
    def recall(self, voices):
        """Share of the 30 most similar graded answers that beat their list, minus 0.5 (0 when nothing is remembered)."""
        if len(self.memory) < self.k:
            return 0.0
        v = [voices.get(s, 0) for s in SENSES[:-1]]
        n = len(self.memory)                                 # ties: the newest lessons first (review fix, 22 Dec)
        near = [m for _d, _i, m in sorted((sum((a - b) ** 2 for a, b in zip(v, m[0])), n - i, m) for i, m in enumerate(self.memory))[:self.k]]
        return mean(b for _v, b in near) - 0.5

    def senses(self, voices):
        return {**{s: voices.get(s, 0) for s in SENSES[:-1]}, "Memory": self.recall(voices)}

    # ---- the score sheet --------------------------------------------------------------------------
    def chance(self, sense, down, live=False):
        side = "|down" if down and self.situations else "|up"; w = self.avg if self.average and not live else self.w
        z = w["bias"] + sum(w[s + side] * v for s, v in sense.items())
        return 1 / (1 + math.exp(-max(-30, min(30, z))))

    def learn(self, sense, down, beat):
        """One nudge: weights that pointed the right way go up, the wrong way go down; everything fades a little."""
        err = beat - self.chance(sense, down, live=True); side = "|down" if down and self.situations else "|up"
        self.w["bias"] += self.rate * err
        for s, v in sense.items():
            self.w[s + side] += self.rate * err * v
        self.lessons += 1
        for k in self.w:
            self.w[k] *= 1 - self.fade
            self.avg[k] += (self.w[k] - self.avg[k]) / self.lessons
        self.memory.append(([sense[s] for s in SENSES[:-1]], beat))

    def decide(self, voices, market_down):
        p = self.chance(self.senses(voices), market_down)
        side = "|down" if market_down and self.situations else "|up"; w = self.avg if self.average else self.w
        top = sorted(((w[s + side] * v, s) for s, v in self.senses(voices).items() if v), key=lambda t: -abs(t[0]))[:3]
        why = ", ".join(f"{s} {'for' if c > 0 else 'against'}" for c, s in top) or "no advisor has a view"
        return ("BUY" if p >= BUY_AT else "SELL" if p <= SELL_AT else "HOLD"), p, f"{p:.0%} chance to beat the list: {why}"


def load_exam():
    return [json.loads(x) for x in open(os.path.join(HOME, "exam.jsonl"), encoding="utf-8")]


V2 = dict(rate=0.01, fade=0.0002, k=100, average=True)
V3 = dict(V2, situations=False)                              # one weight per advisor: 15, not 29


def replay(rows, sessions, make=Brain, h=H):
    """Guess every answer with only what was known that day, then learn it once its 5-day result is out.
    Returns (brain, guesses [(day, chance, edge, tom_buy or None)])."""
    n = int(h)
    nxt = {d: sessions[i + n] for i, d in enumerate(sessions) if i + n < len(sessions)}
    rows = sorted((r for r in rows if h in r.get("edge", {}) and r["ask_day"] in nxt), key=lambda r: (r["ask_day"], r["sitting"], r["symbol"]))
    b, waiting, out = make(), defaultdict(list), []
    in_day = lambda r: r["sitting"] in ("morning", "afternoon")    # asked before today's close is known
    for day in sorted({r["ask_day"] for r in rows} | set(nxt.values())):
        todays = [r for r in rows if r["ask_day"] == day]
        for r in [r for r in todays if in_day(r)] + [None] + [r for r in todays if not in_day(r)]:
            if r is None:                                    # today's close: results that came out today are learned now
                for sense, down, beat in waiting.pop(day, []):
                    b.learn(sense, down, beat)
                continue
            down = (r.get("market_pct") or 0) < 0
            sense = b.senses(r["voices"]); p = b.chance(sense, down)
            tom = r["voices"].get("TOM today (adding-up)")
            out.append((day, p, r["edge"][h], None if tom is None else tom > 0))
            waiting[nxt[day]].append((sense, down, 1 if r["edge"][h] > 0 else 0))
    return b, out


def judge(guesses):
    """The sealed test: daily top third minus bottom third (edge points) with day-t, and log loss against a coin flip."""
    by = defaultdict(list)
    for d, p, e, _t in guesses:
        by[d].append((p, e))
    gaps = []
    for d, xs in sorted(by.items()):
        if len(xs) >= 10 and max(p for p, _e in xs) - min(p for p, _e in xs) > 1e-9:   # TIEORDER fix: a day of equal guesses isn't judged
            xs.sort(key=lambda t: t[0]); n = len(xs) // 3
            gaps.append(mean(e for _p, e in xs[-n:]) - mean(e for _p, e in xs[:n]))
    t = RK.nw_t(gaps)                                        # OVERLAP fix: 5-day results on nearby days overlap
    ll = mean(-math.log(p if e > 0 else 1 - p) for _d, p, e, _t in guesses) if guesses else None
    tom = [(t_, e) for _d, _p, e, t_ in guesses if t_ is not None]
    tom_gap = (mean(e for t_, e in tom if t_) - mean(e for t_, e in tom if not t_)) if any(t_ for t_, _ in tom) and any(not t_ for t_, _ in tom) else None
    passed = bool(gaps) and len(gaps) >= 5 and t is not None and mean(gaps) > 0 and t >= 2.4 and ll is not None and ll < math.log(2)
    return {"days": len(gaps), "gap": mean(gaps) if gaps else None, "t": t, "log_loss": ll, "coin": math.log(2),
            "guesses": len(guesses), "tom_gap": tom_gap, "pass": passed}


def sheet(b):
    """The score sheet in plain words: biggest weights first, per situation."""
    lines = []; W = b.avg if b.average else b.w
    for side, label in (("|down", "market DOWN"), ("|up", "market UP or flat")):
        ws = sorted(((W[s + side], s) for s in SENSES), key=lambda t: -abs(t[0]))
        lines.append(f"{label}: " + ", ".join(f"{s} {w:+.2f}" for w, s in ws if abs(w) >= 0.005) or f"{label}: nothing learned")
    return lines


def main(a):
    import exam as X
    _c, sessions, _s = X.read_extra()
    make = (lambda: Brain(**V2)) if "v2" in a else Brain
    b, g = replay(load_exam(), sessions, make)
    j = judge(g)
    with open(os.path.join(HOME, "brain_v2.json" if "v2" in a else "brain_v1.json"), "w", encoding="utf-8") as fh:
        json.dump({"weights": b.avg if b.average else b.w, "judged": j}, fh, indent=1)
    f = lambda v, p: "-" if v is None else p.format(v)
    print(f"guesses {j['guesses']} over {j['days']} judged days | top third minus bottom third {f(j['gap'], '{:+.2f}')} points, "
          f"t {f(j['t'], '{:.1f}')} | log loss {f(j['log_loss'], '{:.3f}')} (coin {j['coin']:.3f}) | "
          f"TOM's adding-up gap {f(j['tom_gap'], '{:+.2f}')} | {'PASS' if j['pass'] else 'NOT SHOWN'}")
    for ln in sheet(b):
        print(ln)


if __name__ == "__main__":
    main(sys.argv[1:])
