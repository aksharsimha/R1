"""The case book: S-11 (every idea is a case), S-12 (code grades every case), S-9 (calibration table) and S-7
(a falsifier on every buy). See tom/RULES.md, "The learning loop".

* S-11: every BUY idea TOM raises is stored once per stock per day in ``cases.jsonl`` -- bought or not.
* S-12: each case is graded by code with a triple barrier: within 5 trading days, a 5% stop below the idea price,
  a take-profit at 2x the stock's recent average daily move, else the 5th day's close. The result is taken net of
  round-trip costs and measured against NIFTY over the same days. TOM's own words never set the grade.
* S-9: a nightly table (``calibration.json``) of how often TOM's ideas were right at each confidence band, split by
  trade size.
* S-7: every executed buy carries a falsifier ("proved wrong if ...") that is checked after 5 trading days and logged
  to ``falsifiers.jsonl``.

Graded on daily closes only (the barriers are checked at each close, not intraday) -- an honest simplification.
Records only; nothing here places or blocks a trade.
"""

from __future__ import annotations

import json
import os
from datetime import date
from typing import Callable, Optional

from tom.costs import trade_costs
from tom.market_calendar import trading_days_between

HORIZON = 5                 # trading days (S-12)
STOP = 0.05                 # the same 5% as the live stop-loss (S-12)
TP_MULT = 2.0               # take-profit = 2x the average daily move (S-12)
FALSIFY_LAG_PCT = 2.0       # S-7: proved wrong if more than this far behind NIFTY after HORIZON days
NOMINAL_VALUE = 4000.0      # cost basis for ideas that were not executed (about one position)
CONF_BANDS = [(0.0, 0.55), (0.55, 0.65), (0.65, 0.75), (0.75, 0.85), (0.85, 1.01)]
SIZE_BANDS = [(0, 2000), (2000, 4000), (4000, 8000), (8000, 10 ** 12)]


def _band(x, bands):
    for lo, hi in bands:
        if lo <= x < hi:
            return f"{lo:g}-{hi:g}" if hi < 10 ** 11 else f"{lo:g}+"
    return "other"


SAME_DAY_STOP = 0.02        # INTRADAY COPY (LEFTOVERS, 22 Dec 2026): his stop is -2% and he sells the same day


def falsifier_text(price: float) -> dict:
    """S-7, Intraday TOM: the test that would prove a buy wrong, in his own terms (-2% stop, sold the same day).
    STOP and HORIZON above stay as they are: they grade the case book, not this note."""
    stop = price * (1 - SAME_DAY_STOP)
    return {"stop_below": round(stop, 2), "days": 1, "max_lag_vs_nifty_pct": FALSIFY_LAG_PCT,
            "text": (f"Proved wrong if he sells it at or below {stop:.2f} (-2%, his stop) today; if it is still held, "
                     f"a close below {stop:.2f} or more than {FALSIFY_LAG_PCT:g}% behind NIFTY the next trading day")}


class CaseBook:
    """S-11 cases, S-12 grades, S-9 calibration and S-7 falsifier checks, stored in the data folder."""

    def __init__(self, data_dir: str):
        self.path = os.path.join(data_dir, "cases.jsonl")
        self.calib_path = os.path.join(data_dir, "calibration.json")
        self.fals_path = os.path.join(data_dir, "falsifiers.jsonl")

    # ---- storage
    def records(self) -> list[dict]:
        """Every stored case (oldest first)."""
        if not os.path.exists(self.path):
            return []
        out = []
        with open(self.path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and row.get("key") and row.get("symbol"):   # review: ignore damaged lines
                    out.append(row)
        return out

    def _rewrite(self, rows: list[dict]) -> None:
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
        os.replace(tmp, self.path)

    # ---- S-11
    def record(self, *, symbol: str, day: str, price: float, confidence: float, path: str, executed_qty: float,
               intended_value: float, reason: str) -> bool:
        """Store a BUY idea once per stock per day. Returns True if it was new."""
        key = f"{symbol}|{day}"
        rows = self.records()
        for r in rows:
            if r.get("key") == key:
                if executed_qty and not r.get("executed"):     # review: a later executed idea upgrades the case
                    r["executed"] = True; r["value"] = round(intended_value or r.get("value") or NOMINAL_VALUE, 2)
                    self._rewrite(rows)
                return False
        if not price or price <= 0:
            return False
        value = intended_value if intended_value and intended_value > 0 else NOMINAL_VALUE
        row = {"key": key, "symbol": symbol, "day": day, "price": price, "confidence": round(confidence, 4),
               "path": path, "executed": bool(executed_qty), "value": round(value, 2),
               "value_estimated": not (intended_value and intended_value > 0),
               "reason": (reason or "")[:300], "grade": None}
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        return True

    # ---- S-12
    def grade(self, daily_closes: Callable[[str], list], today: date, benchmark: Optional[str]) -> int:
        """Grade every matured case with the triple barrier; returns how many were graded now."""
        rows = self.records(); n = 0
        bench_cache: dict = {}
        for r in rows:
            if r.get("grade") is not None:
                continue
            try:
                n += self._grade_one(r, daily_closes, today, benchmark, bench_cache)
            except Exception:                                   # review: one bad case never stops the rest
                continue
        if n:
            self._rewrite(rows)
        return n

    def _grade_one(self, r: dict, daily_closes, today: date, benchmark, bench_cache: dict) -> int:
        """Grade one case if it has matured; returns 1 if graded."""
        if True:
            try:
                start = date.fromisoformat(r["day"])
            except ValueError:
                return 0
            if trading_days_between(start, today) < HORIZON:
                return 0
            closes = [(d, c) for d, c in daily_closes(r["symbol"]) if c]
            before = [c for d, c in closes if d < start]
            after = [(d, c) for d, c in closes if start < d < today][:HORIZON]   # review: finished days only
            if len(after) < HORIZON or len(before) < 21 or float(r["price"]) <= 0:
                return 0
            moves = [abs(before[i] / before[i - 1] - 1) for i in range(len(before) - 20, len(before))]
            tp = TP_MULT * (sum(moves) / len(moves))
            entry = float(r["price"]); exit_px, exit_day, barrier = after[-1][1], after[-1][0], "time"
            for d, c in after:
                if c <= entry * (1 - STOP):
                    exit_px, exit_day, barrier = c, d, "stop"; break
                if c >= entry * (1 + tp):
                    exit_px, exit_day, barrier = c, d, "take-profit"; break
            value = r.get("value") or NOMINAL_VALUE
            qty = max(1, int(value // entry))
            cost = (trade_costs(r["symbol"], "BUY", qty, entry)["total"]
                    + trade_costs(r["symbol"], "SELL", qty, exit_px)["total"]) / (qty * entry)
            gross = exit_px / entry - 1
            rel = None
            if benchmark:
                if "b" not in bench_cache:
                    try:
                        bench_cache["b"] = dict(daily_closes(benchmark))
                    except Exception:
                        bench_cache["b"] = {}
                bench = bench_cache["b"]
                b0 = [c for d, c in sorted(bench.items()) if d <= start]
                b1 = bench.get(exit_day)
                if b0 and b1:
                    rel = b1 / b0[-1] - 1
            net = gross - cost
            excess = net - (rel or 0.0)
            r["grade"] = {"barrier": barrier, "exit_day": str(exit_day), "gross_pct": round(gross * 100, 3),
                          "cost_pct": round(cost * 100, 3), "nifty_pct": None if rel is None else round(rel * 100, 3),
                          "excess_pct": round(excess * 100, 3), "right": excess > 0, "tp_pct": round(tp * 100, 3),
                          "benchmark": benchmark if rel is not None else None}
            return 1

    # ---- S-9
    def calibration(self, today: date) -> dict:
        """Nightly table: share of graded ideas that were right, by confidence band and by trade size."""
        graded = [r for r in self.records() if r.get("grade")]
        table: dict = {"date": today.isoformat(), "graded_cases": len(graded), "by_confidence": {}, "by_size": {},
                       "by_confidence_and_size": {}}
        for r in graded:
            cb = _band(r["confidence"], CONF_BANDS); sb = _band(r.get("value") or 0, SIZE_BANDS)
            for key, b in (("by_confidence", cb), ("by_size", sb), ("by_confidence_and_size", f"{cb} | {sb}")):
                cell = table[key].setdefault(b, {"n": 0, "right": 0, "avg_excess_pct": 0.0})
                cell["n"] += 1; cell["right"] += int(r["grade"]["right"])
                cell["avg_excess_pct"] += r["grade"]["excess_pct"]
        for key in ("by_confidence", "by_size", "by_confidence_and_size"):
            for cell in table[key].values():
                cell["hit_rate"] = round(cell["right"] / cell["n"], 3)
                cell["avg_excess_pct"] = round(cell["avg_excess_pct"] / cell["n"], 3)
        tmp = self.calib_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(table, fh, indent=1)
        os.replace(tmp, self.calib_path)
        return table

    # ---- S-7
    def check_falsifiers(self, meta: dict, daily_closes: Callable[[str], list], today: date,
                         benchmark: Optional[str]) -> int:
        """Check each holding's falsifier once its window has passed; log the verdict. Returns checks made."""
        n = 0
        for sym, rec in meta.items():
            try:
                n += self._check_one(sym, rec, daily_closes, today, benchmark)
            except Exception:                                   # review: one bad holding never stops the rest
                continue
        return n

    def falsifier_on_sale(self, sym: str, rec: dict, price: float, day: str, path: str) -> None:
        """S-7: a holding sold before its falsifier window ends still gets a verdict (stop-outs are the clearest)."""
        f = (rec or {}).get("falsifier")
        if not f or f.get("verdict"):
            return
        wrong = price <= f["stop_below"] or path == "STOP_LOSS"
        f["verdict"] = "proved wrong (sold)" if wrong else "closed before the check"
        f["checked"] = day
        with open(self.fals_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"symbol": sym, "entered": rec.get("entered"), "falsifier": f["text"],
                                 "verdict": f["verdict"], "sold_at": price, "exit_path": path, "checked": day},
                                ensure_ascii=False) + "\n")

    def _check_one(self, sym, rec, daily_closes, today, benchmark) -> int:
        """Check one holding's falsifier; returns 1 if a verdict was written."""
        if True:
            f = rec.get("falsifier")
            if not f or f.get("verdict") or not rec.get("entered"):
                return 0
            start = date.fromisoformat(rec["entered"])
            if trading_days_between(start, today) < f["days"]:
                return 0
            closes = [(d, c) for d, c in daily_closes(sym) if c]
            after = [(d, c) for d, c in closes if start < d < today][:f["days"]]   # review: finished days only
            if len(after) < f["days"]:
                return 0
            broke = next((d for d, c in after if c <= f["stop_below"]), None)
            lag = None
            if benchmark:
                try:
                    bench = dict(daily_closes(benchmark))
                    b0 = [c for d, c in sorted(bench.items()) if d <= start]; b1 = bench.get(after[-1][0])
                    entry = float(rec.get("price") or 0)
                    if b0 and b1 and entry:
                        lag = (after[-1][1] / entry - 1 - (b1 / b0[-1] - 1)) * 100
                except Exception:
                    lag = None
            wrong = broke is not None or (lag is not None and lag < -f["max_lag_vs_nifty_pct"])
            f["verdict"] = "proved wrong" if wrong else "held up"
            f["checked"] = today.isoformat()
            with open(self.fals_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"symbol": sym, "entered": rec["entered"], "falsifier": f["text"],
                                     "verdict": f["verdict"], "stop_hit_on": None if broke is None else str(broke),
                                     "vs_nifty_pct": None if lag is None else round(lag, 2), "checked": f["checked"]},
                                    ensure_ascii=False) + "\n")
            return 1
