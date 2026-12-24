"""TOM-BV1's SCRIBE: the minutes of every meeting. One line per stock per look of live TOM, with every voice side by side
and the result once it is known. Design: tom/TOM_BV1_DESIGN.md (step 1). Reads the laptop's hourly copy; TOM never sees this.
  scribe.py write      rebuild the minutes from the newest copy (the hourly job runs this)
  scribe.py show [n]   what the minutes hold, and the last n meetings in plain words"""
import glob, json, os, re, sys, tarfile
from collections import defaultdict
from datetime import datetime, timedelta
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tom_eyes"))
import eyes as E
import notes as N

PULLS = os.environ.get("SCRIBE_PULLS", os.path.expanduser("~/TOM_vault_backup/pulls"))
HOME = os.environ.get("BV1_HOME", os.path.expanduser("~/TOM_bv1")); BOOK = os.path.join(HOME, "minutes.jsonl")
EYES_FROM = "2026-12-21T20:24:00+05:30"          # the first look of the 500 eyes: before this nobody can say if there was news
RSI = re.compile(r"RSI (\d+(?:\.\d+)?)"); VS20 = re.compile(r"Price ([+-]?\d+(?:\.\d+)?)% vs 20-day average")
FORECAST = re.compile(r"forecast ([+-]?\d+(?:\.\d+)?)%")


def read_copy(path=None):
    """(journal rows, minds rows, trading sessions) of live TOM from the newest hourly copy."""
    path = path or max(glob.glob(PULLS + "/20*/*.tgz"))
    with tarfile.open(path) as t:
        rd = lambda n: t.extractfile(f"tom/tom_data/{n}").read().decode("utf-8")
        journal = [json.loads(x) for x in rd("journal.jsonl").splitlines() if x.strip()]
        minds = [json.loads(x) for x in rd("minds.jsonl").splitlines() if x.strip()]
        sessions = json.loads(rd("nse_universe.json"))["sessions"]
    return journal, minds, sessions


def lens(v):
    return None if not v else {"a": v.get("action"), "s": v.get("score"), "c": v.get("confidence")}


def first(rx, texts):
    for t in texts or []:
        m = rx.search(t)
        if m:
            return float(m.group(1))
    return None


def minds_by(minds):
    """{(symbol, day): [(time, mind, direction, confidence, forecast %)]}, oldest first."""
    out = defaultdict(list)
    for m in minds:
        out[(m["symbol"], m["decided_at"][:10])].append((m["decided_at"], m["mind"], m["direction"], m.get("confidence"), first(FORECAST, [m.get("reason") or ""])))
    for v in out.values():
        v.sort()
    return out


def minds_at(book, sym, at):
    """Each Mind's latest view of `sym` that day, made before the look."""
    seen = {}
    for t, mind, d, c, f in book.get((sym, at[:10]), []):
        if t <= at:
            seen[mind] = [d, c, f]
    return seen


def official(sym, at, before):
    """Announcements that matter for `sym` from the last close to the look; None when the eyes weren't watching yet."""
    if at < EYES_FROM:
        return None
    start = datetime.fromisoformat(before + "T15:30:00+05:30"); t = datetime.fromisoformat(at)
    days = [(start.date() + timedelta(days=i)).isoformat() for i in range((t.date() - start.date()).days + 1)]   # WEEKENDNEWS fix
    return sum(1 for d in days for r in E.saved(d) if r["symbol"] == sym and r["matters"] and start <= datetime.fromisoformat(r["at"]) <= t)


def minute(r, mbook, sessions, lists):
    """One meeting: every voice, TOM's call, the guards and the result."""
    sn, cl, be, de, db = r.get("snapshot") or {}, r.get("classical") or {}, r.get("behavioural") or {}, r.get("decision") or {}, r.get("debate")
    at, sym = r["decided_at"], r["symbol"]; reasons = (cl.get("reasons") or []) + (be.get("reasons") or [])
    news = [n for n in sn.get("news") or [] if (n.get("relevance") or 0) > 0]
    before = next((s for s in reversed(sessions) if s < at[:10]), None)
    md = minds_at(mbook, sym, at); ex = r.get("execution") or {}
    flags = lists(before) if before else None
    return {
        "id": r["id"], "at": at, "symbol": sym, "price": r.get("price"),
        "day_pct": sn.get("day_change_pct"), "market_pct": sn.get("market_change_pct"),
        "classical": lens(cl), "mood": lens(be), "rsi": first(RSI, reasons), "hot": any("overbought" in t for t in be.get("reasons") or []) if any(t.startswith("RSI ") for t in be.get("reasons") or []) else None, "vs20_pct": first(VS20, reasons),
        "news": {"on": bool(sn.get("news_available")), "n": len(news),
                 "sentiment": round(sum(n["sentiment"] * n["relevance"] for n in news) / sum(n["relevance"] for n in news), 3) if news else None},
        "minds": md, "minds_up": sum(1 for v in md.values() if v[0] == "UP"), "minds_down": sum(1 for v in md.values() if v[0] == "DOWN"),
        "judge": None if not db else {"a": db.get("action"), "c": db.get("confidence")},
        "tom": {"a": de.get("action"), "path": de.get("path"), "c": de.get("confidence")},
        "guard": (r.get("guard") or {}).get("reason"), "bought": ex.get("quantity") if de.get("action") == "BUY" and ex else 0,
        "sold": ex.get("quantity") if de.get("action") == "SELL" and ex else 0,
        "official_news": official(sym, at, before) if before else None,
        "watch_list": None if flags is None else flags.get(sym, []),
        "result": {k: v for k, v in (r.get("outcomes") or {}).items()},
    }


def write(path=None, lists=N.watch_list, out=BOOK):
    """Rebuild the minutes from the newest copy (results arrive days later, so every line is rewritten). Returns lines written."""
    journal, minds, sessions = read_copy(path)
    mbook = minds_by(minds); cache = {}
    look = lambda d: cache[d] if d in cache else cache.setdefault(d, lists(d))
    rows = [minute(r, mbook, sessions, look) for r in journal if r.get("decided_at") and r.get("symbol")]
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out + ".new", "w", encoding="utf-8") as fh:
        for x in rows:
            fh.write(json.dumps(x, ensure_ascii=False) + "\n")
    os.replace(out + ".new", out)
    return len(rows)


def plain(x):
    """One meeting in plain words."""
    v = lambda d: "-" if not d else f"{d['a']} {d['c'] or 0:.0%}"
    m = f"Minds {x['minds_up']} up / {x['minds_down']} down" if x["minds"] else "no Minds"
    j = f"judge {v(x['judge'])}" if x["judge"] else "no debate"
    o = "eyes not open yet" if x["official_news"] is None else f"{x['official_news']} official news"
    w = "watch list ?" if x["watch_list"] is None else ("on NSE's watch list" if x["watch_list"] else "not on the watch list")
    res = ", ".join(f"{k}d {v * 100:+.2f}%" for k, v in sorted(x["result"].items())) or "result not known yet"
    return (f"{x['at'][:16]} {x['symbol']:11} classical {v(x['classical'])} | mood {v(x['mood'])} | {m} | {j} | {o} | {w}"
            f" => TOM {x['tom']['a']} {x['tom']['c'] or 0:.0%} | {res}")


def show(n=10, out=BOOK):
    rows = [json.loads(x) for x in open(out, encoding="utf-8")]
    k = lambda f: sum(1 for x in rows if f(x))
    print(f"{len(rows)} meetings, {rows[0]['at'][:10]} to {rows[-1]['at'][:10]}")
    print(f"with a result: 1 day {k(lambda x: '1' in x['result'])}, 5 days {k(lambda x: '5' in x['result'])}")
    print(f"Minds present {k(lambda x: x['minds'])}, debates {k(lambda x: x['judge'])}, news read {k(lambda x: x['news']['n'])}, "
          f"eyes open {k(lambda x: x['official_news'] is not None)}, watch list known {k(lambda x: x['watch_list'] is not None)}, "
          f"bought {k(lambda x: x['bought'])}, sold {k(lambda x: x['sold'])}")
    for x in rows[-n:]:
        print(plain(x))


def main(a):
    if a[:1] == ["write"]:
        print(f"minutes: {write()} meetings")
    else:
        show(int(a[1]) if len(a) > 1 else 10)


if __name__ == "__main__":
    main(sys.argv[1:])
