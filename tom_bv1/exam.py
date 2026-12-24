"""TOM-BV1's DAILY EXAM (scribe version 2, Akshar 22 Dec 2026): every advisor answers on the whole list, and old lists stay on
the board for 10 trading days with fresh answers and that day's results. Design: tom/TOM_BV1_DESIGN.md, section 10.
Reads the laptop's hourly copy and the scribe's minutes; TOM never sees this.
  exam.py write      rebuild the exam book (the hourly job runs this after the scribe)
  exam.py show       what the exam book holds"""
import io, json, os, sys, tarfile, glob
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from statistics import mean

HERE = os.path.dirname(os.path.abspath(__file__)); R1 = os.path.dirname(HERE)
sys.path.insert(0, HERE); sys.path.insert(1, R1)
import ranks as RK
import scribe as SC
from tom.lenses import BehaviouralLens, ClassicalLens
from tom.models import MarketSnapshot
from tom.settings import TomSettings

IST = timezone(timedelta(hours=5, minutes=30))
BOOK = os.path.join(SC.HOME, "exam.jsonl"); LISTS = os.path.join(SC.HOME, "exam_lists.json")
HORIZONS = (1, 2, 5, 10); FOLLOW = 10; AFTERNOON = "13:00"


SPLIT = 0.6          # SPLITDROP fix: a one-day fall below 60% of yesterday is taken as a split or bonus, not a crash


def adjust_splits(row, sessions):
    """{day: close} with earlier closes scaled down at every one-day fall below SPLIT (the raw NSE file isn't adjusted)."""
    days = [d for d in sessions if d in row]; out = dict(row)
    for a, b in zip(days, days[1:]):
        r = row[b] / row[a]
        if r < SPLIT:
            for d in days:
                if d <= a:
                    out[d] *= r
    return out


def settings_by_day(versions):
    """SETTINGSDRIFT fix: TOM's settings as they were on a given day (the first version counts from the start)."""
    v = sorted(versions, key=lambda x: x.get("changed_at") or "")
    def at(day):
        cur = v[0]
        for x in v:
            if (x.get("changed_at") or "")[:10] <= day:
                cur = x
        return TomSettings(**cur["settings"])
    return at


def read_extra(path=None):
    """(daily closes {symbol: {day: close}}, split-adjusted; sessions; TOM's settings by day) from the newest hourly copy."""
    path = path or max(glob.glob(SC.PULLS + "/20*/*.tgz"))
    with tarfile.open(path) as t:
        rd = lambda n: json.loads(t.extractfile(f"tom/tom_data/{n}").read())
        uni, versions = rd("nse_universe.json"), rd("settings.json")
    S = uni["sessions"]
    closes = {s: adjust_splits({d: v[0] for d, v in rows.items() if v and v[0]}, S) for s, rows in uni["symbols"].items()}
    return closes, S, settings_by_day(versions)


def lists_from(minutes):
    """Each day's list: every stock TOM studied at his first look of the day (watchlist + holdings), funds left out."""
    first = {}
    for x in minutes:
        d = x["at"][:10]; first.setdefault(d, x["at"][:16])
    out = defaultdict(list)
    for x in minutes:
        if x["at"][:16] == first[x["at"][:10]] and x["symbol"] not in RK.FUNDS and x["symbol"] not in out[x["at"][:10]]:
            out[x["at"][:10]].append(x["symbol"])
    return dict(out)


def sitting(minutes, day, symbols, after):
    """{symbol: meeting} at the first look at or after `after` (HH:MM) on `day`."""
    got = {}
    for x in minutes:
        if x["at"][:10] == day and x["at"][11:16] >= after and x["symbol"] in symbols and x["symbol"] not in got:
            got[x["symbol"]] = x
    return got


def close_view(sym, day, closes, sessions, settings):
    """The price-only advisors' answer at `day`'s close, from daily closes (no news): {advisor: call}, or None."""
    row = closes.get(sym, {}); ses = [s for s in sessions if s <= day and s in row][-52:]       # HISTLEN fix: 51 closes + the day
    if len(ses) < 52 or ses[-1] != day:
        return None
    px = [row[s] for s in ses]
    settings = settings(day) if callable(settings) else settings
    snap = MarketSnapshot(symbol=sym, taken_at=datetime.fromisoformat(day + "T15:30:00").replace(tzinfo=IST), price=px[-1],
                          previous_close=px[-2], prior_closes=tuple(px[:-1]), news=(), market_change_pct=0.0, news_available=False)
    out = {}
    for name, lens in (("Classical view", ClassicalLens()), ("Mood view", BehaviouralLens())):
        view = lens.evaluate(snap, settings); a = view.action.value
        if a in ("BUY", "SELL"):                             # HOLD = no call, as in the ranks
            out[name] = 1 if a == "BUY" else -1
        if name == "Mood view" and any(x.startswith("RSI ") for x in view.reasons):      # CLOSEBLIND fix + ROUNDRSI
            out["Overheated (RSI>70)"] = -1 if any("overbought" in x for x in view.reasons) else 1
    return out


def results(sym, day, price, closes, sessions):
    """{h: move from `price` to the close h trading days after `day`}, only for horizons already known."""
    row = closes.get(sym, {}); later = [s for s in sessions if s > day]
    return {str(h): round(row[later[h - 1]] / price - 1, 6) for h in HORIZONS if len(later) >= h and later[h - 1] in row and price}


def build(minutes, closes, sessions, settings):
    """All exam lines: list day x stock x (morning, afternoon, then each close for 10 trading days)."""
    L = lists_from(minutes); rows = []
    for lday, syms in sorted(L.items()):
        for name, when in (("morning", "09:15"), ("afternoon", AFTERNOON)):
            for sym, x in sitting(minutes, lday, set(syms), when).items():
                rows.append({"list_day": lday, "symbol": sym, "ask_day": lday, "sitting": name, "age": 0, "price": x["price"],
                             "market_pct": x.get("market_pct"), "voices": RK.calls(x), "result": results(sym, lday, x["price"], closes, sessions)})
    close = {}                                               # CLONES fix: one close answer per stock per day, with the lists it is on
    for lday, syms in sorted(L.items()):
        follow = [s for s in sessions if s >= lday][:FOLLOW + 1]
        for age, aday in enumerate(follow):
            for sym in syms:
                if (aday, sym) in close:
                    close[(aday, sym)]["lists"].append(lday); continue
                v = close_view(sym, aday, closes, sessions, settings)
                if v is not None:
                    p = closes[sym][aday]
                    close[(aday, sym)] = {"list_day": lday, "lists": [lday], "symbol": sym, "ask_day": aday, "sitting": "close",
                                          "age": age, "price": p, "voices": v, "result": results(sym, aday, p, closes, sessions)}
    rows += list(close.values())
    groups = defaultdict(list)                               # edge: against the other stocks asked in the same sitting
    for r in rows:
        groups[(r["list_day"], r["ask_day"], r["sitting"]) if r["sitting"] != "close" else (r["ask_day"], "close")].append(r)
    for g in groups.values():
        for h in map(str, HORIZONS):
            have = [r["result"][h] for r in g if h in r["result"]]
            if len(have) >= 10:
                avg = mean(have)
                for r in g:
                    if h in r["result"]:
                        r.setdefault("edge", {})[h] = round((r["result"][h] - avg) * 100, 4)
    return L, rows


def write(copy=None, minutes_path=SC.BOOK, out=BOOK, lists_out=LISTS):
    minutes = [json.loads(x) for x in open(minutes_path, encoding="utf-8")]
    closes, sessions, settings = read_extra(copy)
    L, rows = build(minutes, closes, sessions, settings)
    with open(out + ".new", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    os.replace(out + ".new", out)
    with open(lists_out + ".new", "w", encoding="utf-8") as fh:
        json.dump(L, fh)
    os.replace(lists_out + ".new", lists_out)
    return len(L), len(rows)


def show(out=BOOK):
    rows = [json.loads(x) for x in open(out, encoding="utf-8")]
    by = defaultdict(int)
    for r in rows:
        by[r["sitting"]] += 1
    lists = sorted({r["list_day"] for r in rows})
    print(f"{len(lists)} lists ({lists[0]} to {lists[-1]}), {len(rows)} answers: " + ", ".join(f"{k} {v}" for k, v in sorted(by.items())))
    for h in map(str, HORIZONS):
        print(f"  graded at {h:>2} days: {sum(1 for r in rows if h in r.get('edge', {}))}")
    old = [r for r in rows if r["sitting"] == "close" and r["age"] > 0]
    print(f"old lists re-asked at later closes: {len(old)} answers (ages 1-{FOLLOW})")


def main(a):
    if a[:1] == ["write"]:
        n, m = write(); print(f"exam: {n} lists, {m} answers")
    else:
        show()


if __name__ == "__main__":
    main(sys.argv[1:])
