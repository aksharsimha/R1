"""Check a machine can run TOM before its schedules are switched on.

    python deploy/server/preflight.py               # includes one real Groq debate
    python deploy/server/preflight.py --no-debate   # spends no Groq calls

It runs one full cycle on live data, pretending the market is open, with TOM's
account and journal in a temporary folder. TOM's real data isn't touched.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time

APP_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, APP_DIR)


def report(ok: bool, name: str, detail: str = "") -> bool:
    """Print one check result and pass it through."""
    print(f"{'OK  ' if ok else 'FAIL'}  {name}" + (f": {detail}" if detail else ""))
    return ok


def main(argv: list[str]) -> int:
    """Run every check; exit code 0 only if all required ones pass."""
    from tom.data import LiveMarketData
    from tom.debate import Debate
    from tom.engine import IST, TomEngine, now_ist
    from tom.reviewer import Reviewer

    results = []
    offset = time.localtime().tm_gmtoff
    results.append(report(offset == int(IST.utcoffset(None).total_seconds()), "clock is India time",
                          f"{now_ist():%a %d %b %H:%M} IST"))

    class ForcedOpen(LiveMarketData):
        def is_open(self, now):
            return True

    debate_on = "--no-debate" not in argv
    debater = Debate.from_environment() if debate_on else None
    if not debate_on:
        print("SKIP  Groq debate (--no-debate)")
    elif debater is None:
        results.append(report(False, "Groq key", "GROQ_API_KEY not in this window; run  export $(sudo cat /etc/tom.env)  and try again"))
    else:
        try:
            reply = debater.client.complete("Reply with the single word ready.", "Are you there?", max_tokens=200)
            results.append(report(True, "Groq answers", reply[:40]))
        except Exception as exc:
            results.append(report(False, "Groq", str(exc)[:200]))

    market = ForcedOpen()
    with tempfile.TemporaryDirectory() as tmp:
        started = time.time()
        cycle = TomEngine(market, data_dir=tmp, debater=debater).run_cycle()
        seconds = time.time() - started
        records = Reviewer(tmp).records()

    stocks = [r for r in records if r["symbol"] != "NIFTYBEES"]
    with_news = sum(1 for r in stocks if r["snapshot"]["news"])
    core = any(r["symbol"] == "NIFTYBEES" for r in records)
    results.append(report(len(stocks) >= 12, "prices", f"{len(stocks)} of 17 stocks"))
    results.append(report(core, "core fund price (NIFTYBEES)"))
    results.append(report(with_news >= 10, "news", f"{with_news} stocks with headlines"))
    status = market.scorer.status
    results.append(report(status.count("loaded") == 3 and "unavailable" not in status, "three news models",
                          status[:200]))
    results.append(report(seconds < 600, "cycle time", f"{seconds:.0f}s (a cycle must fit well inside 15 minutes)"))
    for error in cycle.errors[:6]:
        print("      note:", error[:160])

    passed = all(results)
    print("\nAll checks passed." if passed else "\nSome checks failed. Don't switch the schedules on yet.")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
