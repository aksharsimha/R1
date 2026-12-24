"""TOM-BV1 test D, step 1: the price pack for tonight's Minds back-fill (Akshar: "Yes, send tonight").
Every 5th trading day going back from the newest, the 30 most traded stocks of that month's top 300 that have 64 earlier
closes and 5 later ones. Only closes go in (no volumes, no names beyond the symbol). Laptop builds it; the server reads it.
  minds_pack.py <out.json.gz>"""
import gzip, json, os, pickle, sys
from statistics import median

TR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "sage_lab", "data", "nse_exam_tr")
PER_DAY, STEP, NEED, KEEP, MAX_DAYS = 30, 5, 64, 120, 600


def build():
    pool = json.load(open(os.path.join(TR, "pool_nse.json"))); uni = pickle.load(open(os.path.join(TR, "universe.pkl"), "rb"))
    C = {s: {r[0]: r[4] for r in rows if r[4]} for s, rows in pool.items()}
    V = {s: {r[0]: r[4] * r[5] for r in rows if r[4] and r[5]} for s, rows in pool.items()}
    dates = sorted({d for c in C.values() for d in c}); idx = {d: i for i, d in enumerate(dates)}
    hist = {s: sorted(c) for s, c in C.items()}; pos = {s: {d: i for i, d in enumerate(h)} for s, h in hist.items()}
    jobs, need = [], {}
    sample = [x for x in dates if x >= "2005-06-01"][:-5][::-1][::STEP][:MAX_DAYS]      # newest first
    for d in sample:
        i = idx[d]; d5 = dates[i + 5]; past = dates[i - 20:i]
        mem = [s for s in uni.get(d[:7], ()) if s in C and d in C[s] and d5 in C[s] and pos[s][d] >= NEED]
        mem = sorted(mem, key=lambda s: -median([V[s].get(x, 0) for x in past]))[:PER_DAY]
        for s in mem:
            jobs.append([d, s]); k = pos[s][d]
            lo = hist[s][max(0, k - KEEP)]; need[s] = min(need.get(s, lo), lo)
    closes = {s: [[d, round(C[s][d], 4)] for d in hist[s] if d >= lo] for s, lo in need.items()}
    return {"jobs": jobs, "closes": closes, "per_day": PER_DAY, "step": STEP, "keep": KEEP}


if __name__ == "__main__":
    out = sys.argv[1]; pack = build()
    with gzip.open(out, "wt", encoding="utf-8") as fh:
        json.dump(pack, fh)
    days = sorted({j[0] for j in pack["jobs"]})
    print(f"pack: {len(pack['jobs'])} stock-days over {len(days)} days ({days[0]} to {days[-1]}), {len(pack['closes'])} stocks, "
          f"{os.path.getsize(out) / 1e6:.1f} MB")
