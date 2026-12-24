"""TOM-BV1 test D, step 2: tonight's Minds back-fill, run ON THE SERVER after the close (Akshar: "Yes, send tonight").
Reads the price pack, asks all 7 Minds about each past stock-day (newest first), and appends one line per answer to
~/bv1_backfill/minds_night.jsonl. Resumable: stock-days already answered are skipped. Stops by itself at the deadline
(07:45 India time) so it is long gone before the 08:30 FYERS login and the 08:50 Minds. Uses TOM's code read-only;
never opens TOM's records, uses no FYERS, news or Groq.
  python minds_night.py <pack.json.gz> <out.jsonl> [HH:MM deadline] [max stock-days]"""
import gzip, json, os, sys, time
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))


def deadline_at(hhmm, now=None):
    now = now or datetime.now(IST); h, m = map(int, hhmm.split(":"))
    d = now.replace(hour=h, minute=m, second=0, microsecond=0)
    return d if d > now else d + timedelta(days=1)


def in_market_window(now=None):
    """DAYRUN fix: never run between 07:45 and 15:45 India time (logins, Minds and both TOMs' day)."""
    t = (now or datetime.now(IST)).strftime("%H:%M")
    return "07:45" <= t < "15:45"


def main(a):
    if in_market_window():
        print("REFUSED: 07:45-15:45 India time is TOM's; run after 15:45", flush=True); return 2
    sys.path.insert(0, os.path.expanduser("~/tom"))
    from tom.minds import MindsPanel
    from tom.models import MarketSnapshot
    pack_path, out = a[0], a[1]; stop = deadline_at(a[2] if len(a) > 2 else "07:45"); cap = int(a[3]) if len(a) > 3 else 10 ** 9
    with gzip.open(pack_path, "rt", encoding="utf-8") as fh:
        pack = json.load(fh)
    closes = {s: (dict(rows), [d for d, _c in rows]) for s, rows in pack["closes"].items()}
    done = set()
    if os.path.exists(out):
        for ln in open(out, encoding="utf-8"):
            try:
                x = json.loads(ln); done.add((x["day"], x["symbol"]))
            except ValueError:                               # a half-written last line: redone this run
                pass
        with open(out, "rb+") as fh:                         # LEAKYBOX nit: end the file on a full line before appending
            fh.seek(0, 2)
            if fh.tell():
                fh.seek(-1, 2)
                if fh.read(1) != b"\n":
                    fh.write(b"\n")
    panel = MindsPanel.default(); n = 0; t0 = time.time(); broken = 0
    print(f"start {datetime.now(IST):%H:%M}, stop at {stop:%d %b %H:%M}, {len(pack['jobs'])} stock-days, {len(done)} already done", flush=True)
    with open(out, "a", encoding="utf-8") as fh:
        for day, sym in pack["jobs"]:
            if datetime.now(IST) >= stop or n >= cap or in_market_window():
                break
            if (day, sym) in done or sym not in closes:
                continue
            px, dates = closes[sym]; k = dates.index(day) if day in px else -1
            if k < 64:
                continue
            hist = [px[d] for d in dates[max(0, k - pack["keep"]):k]]
            snap = MarketSnapshot(symbol=sym, taken_at=datetime.fromisoformat(day + "T15:30:00").replace(tzinfo=IST),
                                  price=px[day], previous_close=hist[-1], prior_closes=tuple(hist), news=(),
                                  market_change_pct=0.0, news_available=False)
            ops = [o.to_dict() for o in panel.opine(snap)]
            if any(str(o["reason"]).startswith("unavailable") for o in ops):     # SILENTUNSURE fix: a failed Mind is not an answer
                broken += 1
                if broken >= 20:
                    print(f"STOPPED: 20 stock-days in a row with a failed Mind (last: {ops})", flush=True); break
                continue
            broken = 0
            fh.write(json.dumps({"day": day, "symbol": sym, "price": px[day], "minds": ops}) + "\n"); fh.flush()
            n += 1
            if n % 50 == 0:
                print(f"  {n} stock-days, {(time.time() - t0) / n:.1f} s each, last {day}", flush=True)
    print(f"end {datetime.now(IST):%H:%M}: {n} new stock-days this run ({time.time() - t0:.0f} s)", flush=True)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]) or 0)
