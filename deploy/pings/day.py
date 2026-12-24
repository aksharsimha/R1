"""One TOM's day as facts, from his own files and his own tax sums.   day.py <his folder>   Reads only; uses saved prices, never the internet."""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

FUNDS = {"NIFTYBEES", "MON100", "MAFANG", "MASPTOP50", "MONQ50"}       # his index funds: not counted as stocks
IST = timezone(timedelta(hours=5, minutes=30))


def facts(cockpit, who, files, sums, rules, now):
    today = now.date().isoformat()

    def saved(sym):
        p = files["saved_prices"].get(sym)
        return p if p and p.get("ts") and datetime.fromtimestamp(p["ts"], IST).date() == now.date() else None
    s = cockpit.build(who, files, saved, sums, rules, now, False, {})
    mine = [t for t in s["trades"] if t["timestamp"][:10] == today]
    names = lambda side: list(dict.fromkeys(t["symbol"] for t in mine if t["type"] == side))
    pct = lambda v: None if v is None else (v / s["start"] - 1) * 100
    if who == "intraday":
        nifty = cockpit.nifty_total(s, [d for d, _ in s["days"]]) if s.get("days") else None
        note = " before costs"
    else:
        nifty, note = pct(s.get("nifty")), ""
    return {"ran": s["is_today"], "gain": s.get("day_gain"), "gain_after_tax": who == "intraday", "total": pct(s.get("after")), "nifty": nifty, "nifty_note": note, "bought": names("BUY"), "sold": names("SELL"),
            "holds": [[h["sym"], round(h["pct"], 1)] for h in s["rows"] if h.get("pct") is not None and h["sym"] not in FUNDS], "looked": str(files["state"].get("last_cycle_at") or "")}


def main():
    root = os.path.abspath(sys.argv[1])
    who = "intraday" if os.path.basename(root) == "tom_intraday" else "live"
    sys.dont_write_bytecode = True
    sys.path.insert(0, root)
    os.chdir(root)
    import cockpit
    files = cockpit.read_files(os.path.join(root, "tom_data"), root, *((600_000,) if who == "live" else (3_000_000, {})))
    print(json.dumps(facts(cockpit, who, files, cockpit.real_sums(who), cockpit.real_rules(who), datetime.now(IST))))


if __name__ == "__main__":
    main()
