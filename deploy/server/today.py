"""What TOM looked at today: the funnel watchlist, every stock he weighed in the
latest cycle (with his reason), and the full Bull/Bear/Judge debate talk. Read-only.

    .venv/bin/python deploy/server/today.py            # latest cycle
    .venv/bin/python deploy/server/today.py --debates   # only the debated stocks, full talk
"""

from __future__ import annotations

import json
import os
import sys

APP_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA = os.path.join(APP_DIR, "tom_data")


def _load_rows(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []
    out = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    return out


def _watchlist():
    try:
        state = json.load(open(os.path.join(DATA, "state.json"), encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None, []
    wl = state.get("watchlist") or {}
    return wl.get("date"), (wl.get("symbols") or [])


def _print_debate(deb: dict):
    print("        ─ BULL ─")
    print("        " + (deb.get("bull") or "").replace("\n", "\n        "))
    print("        ─ BEAR ─")
    print("        " + (deb.get("bear") or "").replace("\n", "\n        "))
    print(f"        ─ JUDGE ─ {deb.get('action','?')} ({deb.get('confidence','?')}): {deb.get('reason','')}")


def main(argv: list[str]) -> int:
    debates_only = "--debates" in argv

    date, syms = _watchlist()
    print(f"TODAY'S WATCHLIST ({date or '?'}) — {len(syms)} stocks the funnel chose:")
    for i, s in enumerate(syms, 1):
        print(f"  {i:>2}. {s}")

    rows = _load_rows(os.path.join(DATA, "journal.jsonl"))
    if not rows:
        print("\nNo decisions journalled yet (wait for the first cycle after 9:15).")
        return 0

    last = max(r["decided_at"] for r in rows)
    cur = [r for r in rows if r["decided_at"] == last]
    print(f"\nLATEST CYCLE {last[:16].replace('T', ' ')} — {len(cur)} stocks considered:")

    def sort_key(r):
        act = (r.get("decision") or {}).get("action", "HOLD")
        return (act == "HOLD", r.get("symbol", ""))

    for r in sorted(cur, key=sort_key):
        d = r.get("decision") or {}
        deb = r.get("debate")
        if debates_only and not deb:
            continue
        cl = (r.get("classical") or {}).get("action", "-")
        bh = (r.get("behavioural") or {}).get("action", "-")
        conf = d.get("confidence", "")
        print(f"\n  {r.get('symbol',''):<12} {d.get('action','?'):<5} [{d.get('path','')}]  "
              f"conf {conf}   (lenses  classical:{cl}  behavioural:{bh})")
        if d.get("reason"):
            print(f"        why: {d['reason']}")
        news = (r.get("snapshot") or {}).get("news") or []
        if news:
            print(f"        news: {len(news)} headline(s), top: {news[0].get('title','')[:90]}")
        if deb:
            _print_debate(deb)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
