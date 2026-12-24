"""TOM'S TRAP NOTES: one line beside every real buy. Rules: NOTES_DESIGN.md (sealed). Reads the laptop's copy of TOM's records; the TOMs never see this.
  notes.py write        notes for buys that have none yet (the hourly job runs this)
  notes.py show [n]     the latest notes"""
import csv, glob, io, json, os, sys, tarfile, urllib.error, urllib.request
from datetime import datetime, timedelta
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
import eyes as E
HERE = os.path.dirname(os.path.abspath(__file__)); PULLS = os.environ.get("NOTES_PULLS", os.path.expanduser("~/TOM_vault_backup/pulls")); BOOK = os.path.join(E.HOME, "notes.jsonl"); WHO = {"live": "tom", "intraday": "tom_intraday"}
FLAGS = {"GSM": "GSM", "ASM": "Long_Term_Additional_Surveillance_Measure (Long Term ASM)", "short-term ASM": "Short_Term_Additional_Surveillance_Measure (Short Term ASM)", "ESM": "ESM"}


def records(path=None):
    """{who: buys, journal, daily prices} from the newest copy."""
    path = path or max(glob.glob(PULLS + "/20*/*.tgz")); out = {}
    with tarfile.open(path) as t:
        for who, d in WHO.items():
            rd = lambda n: t.extractfile(f"{d}/tom_data/{n}").read()
            J = {}
            for ln in rd("journal.jsonl").splitlines():
                if b'"execution": {' in ln:
                    e = json.loads(ln); J.setdefault((e["symbol"], e["decided_at"][:16]), e)
            out[who] = dict(buys=[x for x in json.loads(rd("users/tom/virtual_trading.json"))["transactions"] if x["type"] == "BUY"], journal=J, uni=json.loads(rd("nse_universe.json")))
    return out


def watch_list(day):
    """NSE's flags of one evening: {symbol: [flags]}, or None if NSE has no file."""
    d = os.path.join(E.HOME, "risky"); p = os.path.join(d, f"flags_{day}.json"); os.makedirs(d, exist_ok=True)
    if os.path.exists(p):
        with open(p) as fh: return json.load(fh)
    try: raw = E.ask(f"https://nsearchives.nseindia.com/content/cm/REG1_IND{day[8:]}{day[5:7]}{day[2:4]}.csv")[0].decode("utf-8", "replace")
    except OSError: return None
    rows = list(csv.DictReader(io.StringIO(raw)))
    if len(rows) < 1000 or any(c not in rows[0] for c in FLAGS.values()): return None      # not the file we know: say "not sure", don't guess
    out = {r["Symbol"].strip(): f for r in rows if r["Series"].strip() in ("EQ", "BE", "BZ") for f in [[k for k, c in FLAGS.items() if r[c].strip() not in ("100", "")]] if f}
    with open(p, "w") as fh: json.dump(out, fh)
    return out


def signs(uni, sym, day):
    """The six trap signs at the last close before `day`, as in sage_lab/memory_test.py; plus the day-before jump beyond the market."""
    ses = [s for s in uni["sessions"] if s < day][-61:]; rows = uni["symbols"].get(sym, {})
    if len(ses) < 61 or any(s not in rows for s in ses): return None
    a = np.array([rows[s] for s in ses], float); c, v = a[:, 0], a[:, 2] * 1e5; r = np.clip(c[1:] / c[:-1] - 1, -.5, .5); top = sorted(((np.median([x[s][2] for s in ses[-20:]]), k) for k, x in uni["symbols"].items() if all(s in x for s in ses[-20:])), reverse=True)[:300]
    mk = np.mean([np.clip(uni["symbols"][k][ses[-1]][0] / uni["symbols"][k][ses[-2]][0] - 1, -.2, .2) for _, k in top]); r5, r20 = c[-1] / c[-6] - 1, c[-1] / c[-21] - 1
    return [r[-1], r[-1] - mk, np.log((v[-5:].mean() + 1) / (v[-60:].mean() + 1)), r5 - r20 / 4, r[-20:].std(), r[-20:].std() / r[-60:].std()]


def remember(x, mem=None, k=30):
    """(average of the 30 most similar trades, average of all, how many of the 30 lost)."""
    if mem is None: z = np.load(os.path.join(HERE, "memory.npz")); mem = (z["F"], z["ret"])
    F, ret = mem; mu, sd = F.mean(0), F.std(0) + 1e-9; d = ((np.clip((F - mu) / sd, -4, 4) - np.clip((np.array(x) - mu) / sd, -4, 4)) ** 2).sum(1); n = ret[np.argsort(d, kind="stable")[:k]]; return float(n.mean()), float(ret.mean()), int((n < 0).sum())


def reason(sym, at, before, looks):
    """(announcements that matter between the last close and the buy, did the eyes cover all of it?)."""
    a = datetime.fromisoformat(before + "T15:30:00+05:30"); day = a.date(); found, covered = [], True
    while day <= at.date():
        d = day.isoformat(); found += [r for r in E.saved(d) if r["symbol"] == sym and r["matters"] and a <= datetime.fromisoformat(r["at"]) <= at]; need = min(at, datetime.fromisoformat(d + "T20:00:00+05:30"))
        if day.weekday() < 5 and (d not in looks or datetime.fromisoformat(looks[d]) < need): covered = False
        day += timedelta(days=1)
    return found, covered


def note(who, t, rec, looks, lists=watch_list, mem=None, now=None):
    at = datetime.fromisoformat(t["timestamp"]); day, sym = t["timestamp"][:10], t["symbol"]; before = [s for s in rec["uni"]["sessions"] if s < day]; before = before[-1] if before else None; say, sign = [], {}
    f = lists(before) if before else None; sign["watch"] = None if f is None else bool(f.get(sym)); say.append("NSE's list not found" if f is None else f"on NSE's watch list ({', '.join(f[sym])})" if f.get(sym) else "not on NSE's watch list")
    e = next((rec["journal"][k] for m in range(3) for k in [(sym, (at - timedelta(minutes=m)).isoformat()[:16])] if k in rec["journal"]), None); x = signs(rec["uni"], sym, day); jump = []
    if e and e["snapshot"].get("day_change_pct") is not None: jump.append(e["snapshot"]["day_change_pct"] - (e["snapshot"].get("market_change_pct") or 0))
    if x: jump.append(x[1] * 100)
    if not jump or not before: sign["no_reason"] = None; say.append("jump not known")
    elif max(jump) < 3: sign["no_reason"] = False; say.append("no big jump")
    else:
        found, covered = reason(sym, at, before, looks); sign["no_reason"] = False if found else True if covered else None; say.append(f"jumped {max(jump):+.1f}% beyond the market, " + (f"official reason: {found[-1]['kind']}" if found else "NO official reason" if covered else "reason not sure (the eyes missed part of that time)"))
    if who == "live":
        if x: m, al, lost = remember(x, mem); sign["memory"] = m < al; say.append(f"30 similar trades: {lost} lost, average {m * 100:+.1f}% (all trades {al * 100:+.1f}%)")
        else: sign["memory"] = None; say.append("memory: not enough history")
    yes, unknown = sum(v is True for v in sign.values()), sum(v is None for v in sign.values()); now = now or datetime.now(E.IST)
    return dict(id=f"{who}|{t['timestamp']}|{sym}", who=who, symbol=sym, at=t["timestamp"], price=t["price"], call="TRAP" if yes >= 2 else "UNSURE" if yes + unknown >= 2 else "CLEAN", signs=sign, text="; ".join(say), written=now.isoformat(timespec="seconds"), on_time=now.date().isoformat() == day)


def notes():
    try:
        with open(BOOK, encoding="utf-8") as fh: return [json.loads(l) for l in fh]
    except FileNotFoundError: return []


def write(rec=None, lists=watch_list, mem=None, now=None, funds=("NIFTYBEES", "MON100", "MAFANG", "MASPTOP50", "MONQ50")):
    rec = rec or records(); have = {n["id"] for n in notes()}; looks = E.looked(); new = [note(w, t, r, looks, lists, mem, now) for w, r in rec.items() for t in r["buys"] if t["symbol"] not in funds and f"{w}|{t['timestamp']}|{t['symbol']}" not in have]
    if new:
        with open(BOOK, "a", encoding="utf-8") as fh: fh.write("".join(json.dumps(n) + "\n" for n in new))
    return new


def main(a):
    if hasattr(sys.stdout, "reconfigure"): sys.stdout.reconfigure(encoding="utf-8")
    if a[:1] == ["show"]:
        for n in sorted(notes(), key=lambda n: n["at"])[-int(a[1]) if len(a) > 1 else -12:]: print(f"{n['at'][:16].replace('T', ' ')} {'Live' if n['who'] == 'live' else 'Intraday':8} {n['symbol']:11} {n['call']:6} {n['text']}" + ("" if n["on_time"] else "  [written later]"))
        return
    new = write(); print(f"notes: {len(new)} new" + (": " + ", ".join(f"{n['symbol']} {n['call']}" for n in new[-6:]) if new else ""))


if __name__ == "__main__": main(sys.argv[1:] or ["write"])
