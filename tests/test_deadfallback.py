"""DEADFALLBACK (23 Dec 2026): when FYERS gives NIFTY with no % change and no previous close, the change is unknown.
It must stay unknown (None), so TOM's Yahoo backup runs, instead of a fake 0% (a "calm" day).
Offline: FYERS, Google and Yahoo are all faked.

Run (next to a copy of the live tom/ package and nse_live.py):  python -W ignore -m unittest -v test_deadfallback"""
import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import nse_live
from tom.data import LiveMarketData


def fyers(nifty, sensex=None):
    """A fake FYERS answer for the two indices."""
    sensex = sensex or {"ltp": 80000.0, "prev_close": 79600.0, "chp": 0.5}
    return lambda tickers: {"^NSEI": nifty, "^BSESN": sensex}


class FakeYahoo:
    """yfinance stand-in: NIFTY fell from 24,000 to 23,000 (-4.17%)."""
    asked = []

    @classmethod
    def Ticker(cls, symbol):
        cls.asked.append(symbol)
        return SimpleNamespace(fast_info=SimpleNamespace(last_price=23000.0, previous_close=24000.0))


class Base(unittest.TestCase):
    def setUp(self):
        FakeYahoo.asked = []
        no_net = SimpleNamespace(get=mock.Mock(side_effect=AssertionError("no network in tests")))
        for target, name, value in ((nse_live, "requests", no_net), (nse_live, "yf", FakeYahoo)):
            p = mock.patch.object(target, name, value); p.start(); self.addCleanup(p.stop)
        p = mock.patch.dict(sys.modules, {"yfinance": FakeYahoo}); p.start(); self.addCleanup(p.stop)

    def mood(self, nifty):
        with mock.patch.object(nse_live, "_fyers_quotes", fyers(nifty)):
            return LiveMarketData(scorer=object())._market_change_pct()


class IndexQuotes(Base):
    def test_unknown_change_stays_unknown(self):
        with mock.patch.object(nse_live, "_fyers_quotes", fyers({"ltp": 23000.0, "prev_close": None, "chp": None})):
            q = nse_live.get_realtime_index_quotes()
        self.assertEqual(q["NIFTY 50"]["last"], 23000.0)
        self.assertIsNone(q["NIFTY 50"]["chg"])                    # old code: 0.0 (a made-up calm day)

    def test_a_real_flat_day_stays_zero(self):                   # control: a true 0% is kept as 0%
        with mock.patch.object(nse_live, "_fyers_quotes", fyers({"ltp": 24000.0, "prev_close": 24000.0, "chp": 0.0})):
            self.assertEqual(nse_live.get_realtime_index_quotes()["NIFTY 50"]["chg"], 0.0)


class TomMood(Base):
    def test_yahoo_backup_runs_when_fyers_has_no_change(self):
        change = self.mood({"ltp": 23000.0, "prev_close": None, "chp": None})
        self.assertIn("^NSEI", FakeYahoo.asked)
        self.assertAlmostEqual(change, -4.1667, places=3)           # old code: 0.0, the herding check misses it

    def test_fyers_change_used_when_given(self):                 # control: passes on old and live
        self.assertAlmostEqual(self.mood({"ltp": 23000.0, "prev_close": 24000.0, "chp": -4.17}), -4.17)
        self.assertEqual(FakeYahoo.asked, [])

    def test_change_worked_out_from_previous_close(self):         # control: passes on old and live
        self.assertAlmostEqual(self.mood({"ltp": 23000.0, "prev_close": 24000.0, "chp": None}), -4.1667, places=3)
        self.assertEqual(FakeYahoo.asked, [])


if __name__ == "__main__":
    unittest.main()
