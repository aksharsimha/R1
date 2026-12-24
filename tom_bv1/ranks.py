"""TOM-BV1 step 2: every advisor's earned rank, from the scribe's minutes. Rules: tom/BV1_RANKS_DESIGN.md (sealed 80e4350b).
  ranks.py [1|5]    print the ranks (5-day result decides; 1 is a side look)"""
import json, os, sys
from collections import defaultdict
from statistics import mean, stdev

HOME = os.environ.get("BV1_HOME", os.path.expanduser("~/TOM_bv1")); BOOK = os.path.join(HOME, "minutes.jsonl")
FUNDS = {"NIFTYBEES", "MON100", "MAFANG", "MASPTOP50", "MONQ50"}
MINDS = ("Chronos-2", "Granite TTM", "Kronos-small", "Sundial", "Time-MoE", "TimesFM 2.5", "Toto")


def calls(x):
    """{advisor: +1 better / -1 worse} for one meeting; an advisor with no view is left out."""
    out = {}
    side = lambda a, good, bad: 1 if a in good else -1 if a in bad else None
    for name, key in (("Classical view", "classical"), ("Mood view", "mood")):
        if x.get(key):
            out[name] = side(x[key]["a"], ("BUY",), ("SELL",))
    s = (x.get("news") or {}).get("sentiment")
    if s is not None:
        out["News readers"] = 1 if s >= 0.2 else -1 if s <= -0.2 else None
    for m in MINDS:
        v = (x.get("minds") or {}).get(m)
        if v:
            out[m] = side(v[0], ("UP",), ("DOWN",))
    if x.get("judge"):
        out["Judge"] = side(x["judge"]["a"], ("BUY",), ("HOLD", "SELL"))
    if x.get("tom"):
        out["TOM today (adding-up)"] = side(x["tom"]["a"], ("BUY",), ("HOLD", "SELL"))
    if x.get("watch_list") is not None:
        out["NSE watch list"] = -1 if x["watch_list"] else 1
    if x.get("hot") is not None:                             # ROUNDRSI fix: the mood view's own "overbought" call
        out["Overheated (RSI>70)"] = -1 if x["hot"] else 1
    elif x.get("rsi") is not None:
        out["Overheated (RSI>70)"] = -1 if x["rsi"] > 70 else 1
    return {k: v for k, v in out.items() if v is not None}


def edges(rows, h="5"):
    """First look of each stock each day, with its edge over that day's average stock: [(day, meeting, edge)]."""
    first = {}
    for x in rows:
        k = (x["at"][:10], x["symbol"])
        if x["symbol"] not in FUNDS and k not in first:
            first[k] = x
    by_day = defaultdict(list)
    for (d, _s), x in first.items():
        if h in (x.get("result") or {}):
            by_day[d].append(x)
    out = []
    for d, xs in by_day.items():
        if len(xs) < 10:
            continue
        avg = mean(x["result"][h] for x in xs)
        out += [(d, x, (x["result"][h] - avg) * 100) for x in xs]
    return out


def rank_of(gap, t, n_good, n_bad, days):
    if n_good < 30 or n_bad < 30 or days < 5 or gap is None:
        return "unranked"
    if gap >= 1.0 and t is not None and t >= 2.4:
        return "S"
    if gap > 0 and t is not None and t >= 1.5:
        return "A"
    return "B" if gap > 0 else "C"


MIN_T_DAYS = 20


def nw_t(xs, lag=4):
    """OVERLAP fix: t of the mean of a day-ordered series whose 5-day results overlap (Newey-West, lag 4)."""
    n = len(xs)
    if n < MIN_T_DAYS:                                       # with a handful of days the correction itself is unreliable
        return None
    m = mean(xs); d = [x - m for x in xs]
    var = sum(v * v for v in d) / n
    for l in range(1, min(lag, n - 1) + 1):
        var += 2 * (1 - l / (lag + 1)) * sum(d[i] * d[i - l] for i in range(l, n)) / n
    return m / (var / n) ** 0.5 if var > 0 else None


def score(items):
    """items: [(day, call, edge)] -> gap, t over days, hit rate, counts, days, rank."""
    good = [e for _d, c, e in items if c > 0]; bad = [e for _d, c, e in items if c < 0]
    per = defaultdict(lambda: ([], []))
    for d, c, e in items:
        per[d][0 if c > 0 else 1].append(e)
    daily = [mean(g) - mean(b) for _d, (g, b) in sorted(per.items()) if g and b]
    gap = mean(good) - mean(bad) if good and bad else None
    t = nw_t(daily)
    hit = sum(1 for _d, c, e in items if (e > 0) == (c > 0)) / len(items) if items else None
    return {"gap": gap, "t": t, "hit": hit, "better": len(good), "worse": len(bad), "days": len(daily),
            "rank": rank_of(gap, t, len(good), len(bad), len(daily))}


def ranks(rows, h="5", when=None):
    """{advisor: score}; `when` keeps only some meetings (the situations look)."""
    items = defaultdict(list)
    for d, x, e in edges(rows, h):
        if when is None or when(x):
            for name, c in calls(x).items():
                items[name].append((d, c, e))
    return {k: score(v) for k, v in items.items()}


def show(h="5"):
    rows = [json.loads(x) for x in open(BOOK, encoding="utf-8")]
    E = edges(rows, h)
    print(f"{len(E)} stock-days with a {h}-day result over {len({d for d, _x, _e in E})} days (first look a day, funds left out)")
    order = {"S": 0, "A": 1, "B": 2, "C": 3, "unranked": 4}
    f = lambda v, p: "  -  " if v is None else p.format(v)
    print(f"{'advisor':24} rank  gap pts   t    hit   better/worse days")
    for k, s in sorted(ranks(rows, h).items(), key=lambda kv: (order[kv[1]["rank"]], -(kv[1]["gap"] or -99))):
        print(f"{k:24} {s['rank']:9} {f(s['gap'], '{:+6.2f}')} {f(s['t'], '{:5.1f}')} {f(s['hit'], '{:5.0%}')}  {s['better']:5}/{s['worse']:<5} {s['days']}")
    for label, when in (("market down at the look", lambda x: (x.get("market_pct") or 0) < 0),
                        ("market up at the look", lambda x: (x.get("market_pct") or 0) >= 0)):
        R = ranks(rows, h, when)
        print(f"\n{label} (a look, not a rank): " + ", ".join(f"{k} {s['gap']:+.2f}" for k, s in sorted(R.items()) if s["gap"] is not None))


if __name__ == "__main__":
    show(sys.argv[1] if len(sys.argv) > 1 else "5")
