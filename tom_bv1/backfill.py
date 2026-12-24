"""TOM-BV1 back-fill (light part): past answers of the price-only advisors, so the brain doesn't wait weeks for lessons.
Rules: tom/BV1_BRAIN_V1_DESIGN.md, add-on (sealed be55e101). Laptop, seconds; reads the hourly copy's daily price file.
  backfill.py write     rebuild backfill.jsonl
  backfill.py replay    train the brain on back-fill + exam book and judge it (the add-on reading)"""
import json, os, re, sys
from datetime import datetime
from statistics import mean, median

HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE); sys.path.insert(1, os.path.dirname(HERE))
import brain as BR
import exam as X
from tom.lenses import BehaviouralLens, ClassicalLens
from tom.models import MarketSnapshot

OUT = os.path.join(BR.HOME, "backfill.jsonl"); TOP = 300; NEED = 51
RSI = re.compile(r"RSI (\d+(?:\.\d+)?)")


def daily(copy=None):
    """({symbol: {day: [close, ..., value]}}, sessions, settings) from the newest hourly copy."""
    import glob, tarfile
    path = copy or max(glob.glob(X.SC.PULLS + "/20*/*.tgz"))
    with tarfile.open(path) as t:
        uni = json.loads(t.extractfile("tom/tom_data/nse_universe.json").read())
        settings = X.settings_by_day(json.loads(t.extractfile("tom/tom_data/settings.json").read()))   # SETTINGSDRIFT fix
    S, out = uni["sessions"], {}
    for s, rows in uni["symbols"].items():                   # SPLITDROP fix: closes adjusted for splits and bonuses
        adj = X.adjust_splits({d: v[0] for d, v in rows.items() if v and v[0]}, S)
        out[s] = {d: [adj[d]] + list(v[1:]) for d, v in rows.items() if d in adj}
    return out, S, settings


def answers(symbols, sessions, settings, top=TOP):
    """Back-filled answers in exam format, one per stock per usable day."""
    cl, be, rows = ClassicalLens(), BehaviouralLens(), []
    for i in range(NEED, len(sessions)):
        day, past20 = sessions[i], sessions[i - 20:i]
        live = [s for s, r in symbols.items() if day in r and all(d in r for d in sessions[i - NEED:i + 1])]
        live = sorted(live, key=lambda s: -median(symbols[s][d][2] for d in past20))[:top]
        if len(live) < 10:
            continue
        moves = [symbols[s][day][0] / symbols[s][sessions[i - 1]][0] - 1 for s in live]
        mkt = mean(moves) * 100
        group = []
        for s in live:
            px = [symbols[s][d][0] for d in sessions[i - NEED:i + 1]]
            snap = MarketSnapshot(symbol=s, taken_at=datetime.fromisoformat(day + "T15:30:00+05:30"), price=px[-1],
                                  previous_close=px[-2], prior_closes=tuple(px[:-1]), news=(), market_change_pct=0.0,
                                  news_available=False)
            st = settings(day) if callable(settings) else settings
            c, b = cl.evaluate(snap, st), be.evaluate(snap, st)
            v = {}
            for name, view in (("Classical view", c), ("Mood view", b)):
                if view.action.value in ("BUY", "SELL"):
                    v[name] = 1 if view.action.value == "BUY" else -1
            if any(x.startswith("RSI ") for x in b.reasons):          # ROUNDRSI fix: the mood view's own "overbought" call
                v["Overheated (RSI>70)"] = -1 if any("overbought" in x for x in b.reasons) else 1
            res = X.results(s, day, px[-1], {s: {d: r[0] for d, r in symbols[s].items()}}, sessions)
            group.append({"list_day": day, "symbol": s, "ask_day": day, "sitting": "backfill", "age": 0, "price": px[-1],
                          "market_pct": round(mkt, 3), "voices": v, "result": res})
        for h in map(str, X.HORIZONS):
            have = [g["result"][h] for g in group if h in g["result"]]
            if len(have) >= 10:
                avg = mean(have)
                for g in group:
                    if h in g["result"]:
                        g.setdefault("edge", {})[h] = round((g["result"][h] - avg) * 100, 4)
        rows += group
    return rows


def write(copy=None, out=OUT):
    symbols, sessions, settings = daily(copy)
    rows = answers(symbols, sessions, settings)
    with open(out + ".new", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")
    os.replace(out + ".new", out)
    return rows, sessions


def main(a):
    if a[:1] == ["write"]:
        rows, _s = write()
        print(f"backfill: {len(rows)} answers over {len({r['ask_day'] for r in rows})} days, "
              f"{sum(1 for r in rows if '5' in r.get('edge', {}))} with a 5-day edge")
    else:
        _c, sessions, _st = X.read_extra()
        back = [json.loads(x) for x in open(OUT, encoding="utf-8")]
        make = (lambda: BR.Brain(**BR.V2)) if "v2" in a else BR.Brain
        seen = {(r["ask_day"], r["symbol"]) for r in back}         # review fix: an exam close answer already in the back-fill counts once
        ex = [r for r in BR.load_exam() if not (r["sitting"] == "close" and (r["ask_day"], r["symbol"]) in seen)]
        b, g = BR.replay(back + ex, sessions, make)
        j = BR.judge(g); f = lambda v, p: "-" if v is None else p.format(v)
        print(f"ADD-ON READING (back-fill + exam): guesses {j['guesses']} over {j['days']} days | top minus bottom third "
              f"{f(j['gap'], '{:+.2f}')} points, t {f(j['t'], '{:.1f}')} | log loss {f(j['log_loss'], '{:.3f}')} (coin 0.693) | "
              f"{'PASS' if j['pass'] else 'NOT SHOWN'}")
        for ln in BR.sheet(b):
            print(ln)


if __name__ == "__main__":
    main(sys.argv[1:])
