"""SIGNFLIP and MIXEDCLOCK (Akshar's yes, 23 Dec 2026). Run in ~/tom: python -m unittest tests.test_signflip_mixedclock"""
import json
import os
import sys
import tempfile
import types
import unittest
from datetime import date, datetime, timedelta, timezone

from tom import bv1 as bv1mod
from tom import casebook as cb
from tom import engine
from tom.data import LiveMarketData
from tom.models import Action, Decision, DecisionPath


class FakeNse(types.ModuleType):
    def __init__(self, chg=None, fail=False):
        super().__init__("nse_live")
        self.chg, self.fail = chg, fail

    def get_realtime_index_quotes(self):
        if self.fail:
            raise ConnectionError("no NSE")
        return {"NIFTY 50": {"chg": self.chg}} if self.chg is not None else {}


class FakeYf(types.ModuleType):
    def __init__(self, fail=True):
        super().__init__("yfinance")
        self.fail = fail

    def Ticker(self, _t):
        if self.fail:
            raise ConnectionError("no Yahoo")
        return types.SimpleNamespace(fast_info=types.SimpleNamespace(last_price=101.0, previous_close=100.0))


def mood(nse, yf):
    keep = {k: sys.modules.get(k) for k in ("nse_live", "yfinance")}
    sys.modules["nse_live"], sys.modules["yfinance"] = nse, yf
    try:
        d = LiveMarketData.__new__(LiveMarketData)
        d._mood = None
        return d._market_mood()
    finally:
        for k, v in keep.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v


class SignFlip(unittest.TestCase):
    def test_nifty_read_is_known(self):
        self.assertEqual(mood(FakeNse(chg=0.24), FakeYf()), (0.24, True))

    def test_yahoo_fallback_is_known(self):
        c, k = mood(FakeNse(), FakeYf(fail=False))
        self.assertAlmostEqual(c, 1.0, places=6); self.assertTrue(k)

    def test_nothing_read_is_unknown_not_an_up_day(self):
        self.assertEqual(mood(FakeNse(fail=True), FakeYf(fail=True)), (0.0, False))
        self.assertEqual(mood(FakeNse(), FakeYf(fail=True)), (0.0, False))

    def test_cached_mood_keeps_its_known_flag(self):
        d = LiveMarketData.__new__(LiveMarketData)
        import time
        d._mood = (time.time(), 0.0, False)
        self.assertEqual(d._market_mood(), (0.0, False))
        d._mood = (time.time(), -0.3, True)
        self.assertEqual(d._market_mood(), (-0.3, True)); self.assertEqual(d._market_change_pct(), -0.3)

    def test_bv1_is_silent_and_learns_nothing_when_nifty_is_unknown(self):
        d = tempfile.mkdtemp()
        b = bv1mod.BV1(d)
        dec = Decision(Action.BUY, DecisionPath.TIE_BREAK, 0.55, "rule", 0.1)
        out = b.steer(dec, "AAA", {"Classical view": 1}, None, 0.55, lambda a, c: 0.1, "2026-12-24T10:00:00+05:30")
        self.assertEqual((out.action, out.confidence, out.size_fraction), (Action.BUY, 0.55, 0.1))
        self.assertIn("BV1 silent", out.reason)
        rows = [json.loads(l) for l in open(b.log_path, encoding="utf-8")]
        self.assertIsNone(rows[-1]["down"])
        # a stock-day whose first meeting was unknown teaches nothing, even if a later one is known; another stock does
        b.steer(dec, "AAA", {"Classical view": 1}, True, 0.55, lambda a, c: 0.1, "2026-12-24T10:15:00+05:30")
        b.steer(dec, "BBB", {"Classical view": 1}, True, 0.55, lambda a, c: 0.1, "2026-12-24T10:00:00+05:30")
        journal = [{"decided_at": f"2026-12-24T09:30:00+05:30", "symbol": f"S{i}", "outcomes": {"5": i / 10}} for i in range(10)]
        journal.append({"decided_at": "2026-12-24T09:30:00+05:30", "symbol": "AAA", "outcomes": {"5": 9.0}})
        journal.append({"decided_at": "2026-12-24T09:30:00+05:30", "symbol": "BBB", "outcomes": {"5": 9.0}})
        before = b.lessons
        self.assertEqual(b.learn(journal, "2027-01-01"), 1)          # BBB only
        self.assertEqual(b.lessons, before + 1)

    def test_bv1_skips_a_day_with_only_unknown_meetings(self):
        d = tempfile.mkdtemp()
        b = bv1mod.BV1(d)
        dec = Decision(Action.HOLD, DecisionPath.NO_SIGNAL, 0.5, "rule", 0.0)
        b.steer(dec, "AAA", {}, None, 0.55, lambda a, c: 0.0, "2026-12-24T10:00:00+05:30")
        journal = [{"decided_at": "2026-12-24T09:30:00+05:30", "symbol": f"S{i}", "outcomes": {"5": i / 10}} for i in range(10)]
        journal.append({"decided_at": "2026-12-24T09:30:00+05:30", "symbol": "AAA", "outcomes": {"5": 9.0}})
        self.assertEqual(b.learn(journal, "2027-01-01"), 0)

    def test_engine_passes_none_when_unknown(self):
        snap = types.SimpleNamespace(market_change_pct=0.0, market_known=False)
        self.assertIsNone(engine._nifty_now(snap))
        self.assertEqual(engine._nifty_now(types.SimpleNamespace(market_change_pct=-0.4567, market_known=True)), -0.4567)


class MixedClock(unittest.TestCase):
    BENCH = {date(2026, 12, 22): 290.0, date(2026, 12, 23): 290.7}      # 23 Dec closed +0.24%

    def test_base_is_nifty_at_the_moment_of_the_decision(self):
        # a 10:30 buy on 23 Dec, when NIFTY was -0.47%: NIFTY is measured from 290 x (1 - 0.47%), not from 290.7
        self.assertAlmostEqual(cb.nifty_base(self.BENCH, date(2026, 12, 23), -0.47), 290.0 * (1 - 0.0047), places=6)

    def test_old_cases_and_unknown_nifty_keep_the_close(self):
        self.assertEqual(cb.nifty_base(self.BENCH, date(2026, 12, 23), None), 290.7)
        self.assertEqual(cb.nifty_base({date(2026, 12, 23): 290.7}, date(2026, 12, 23), -0.47), 290.7)   # no earlier close
        self.assertIsNone(cb.nifty_base({}, date(2026, 12, 23), 0.1))
        self.assertEqual(cb.nifty_base({date(2026, 12, 10): 280.0, date(2026, 12, 23): 290.7}, date(2026, 12, 23), -0.47),
                         290.7)                                    # last earlier close too old: the day's close, as before

    def test_grade_uses_the_decision_time_base(self):
        d = tempfile.mkdtemp()
        book = cb.CaseBook(d)
        start = date(2026, 12, 1)
        days = [start - timedelta(days=i) for i in range(40, 0, -1)] + [start] + [start + timedelta(days=i) for i in range(1, 9)]
        closes = {x: 100.0 for x in days}
        bench = {x: 200.0 for x in days}
        bench[start - timedelta(days=1)] = 200.0
        bench[start] = 202.0                                    # a closing rally on the buy day
        for x in days:
            if x > start:
                bench[x] = 202.0
        book.record(symbol="AAA", day=start.isoformat(), price=100.0, confidence=0.6, path="AGREED", executed_qty=0,
                    intended_value=0.0, reason="t", nifty_chg=0.0)        # NIFTY was flat when TOM decided
        book.record(symbol="BBB", day=start.isoformat(), price=100.0, confidence=0.6, path="AGREED", executed_qty=0,
                    intended_value=0.0, reason="t")                       # an old-style case: no NIFTY at decision
        dc = lambda s: sorted((bench if s == "NIFTYBEES" else closes).items())
        n = book.grade(dc, start + timedelta(days=20), "NIFTYBEES")
        self.assertEqual(n, 2)
        g = {r["symbol"]: r["grade"] for r in book.records()}
        self.assertAlmostEqual(g["AAA"]["nifty_pct"], 1.0, places=3)        # the rally counts against him now
        self.assertEqual(g["AAA"]["nifty_from"], "decision")
        self.assertAlmostEqual(g["BBB"]["nifty_pct"], 0.0, places=3)        # old cases: unchanged
        self.assertEqual(g["BBB"]["nifty_from"], "close")


if __name__ == "__main__":
    unittest.main()
