"""
Unit tests for nse_live.py — the live-price resolution layer.

Run with:
    python -m unittest tests.test_nse_live -v
    # or, from the project root:
    python -m pytest tests/test_nse_live.py

These tests use mocks and never hit the network.
"""

import os
import sys
import tempfile
import time
import unittest
from datetime import date, datetime
from unittest import mock

import pandas as pd

# Make the project root importable when run directly
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import nse_live


def _use_temp_price_store(test: unittest.TestCase):
    """Point nse_live's disk cache at a throwaway file for this test, so test
    prices never land in the real price_cache.json the app reads."""
    fd, path = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    os.remove(path)
    patcher = mock.patch.object(nse_live, "_persistent_store",
                                nse_live._PersistentPriceStore(path=path))
    patcher.start()
    test.addCleanup(patcher.stop)
    test.addCleanup(lambda: [os.remove(p) for p in (path, path + ".tmp") if os.path.exists(p)])


class TestYahooToNSE(unittest.TestCase):
    def test_strips_ns_suffix(self):
        self.assertEqual(nse_live._yahoo_to_nse("TATASTEEL.NS"), "TATASTEEL")

    def test_strips_bo_suffix(self):
        self.assertEqual(nse_live._yahoo_to_nse("RECLTD.BO"), "RECLTD")

    def test_plain_symbol_unchanged(self):
        self.assertEqual(nse_live._yahoo_to_nse("IRCTC"), "IRCTC")

    def test_index_returns_empty(self):
        self.assertEqual(nse_live._yahoo_to_nse("^NSEI"), "")


class TestHolidayDetection(unittest.TestCase):
    def test_known_holiday(self):
        self.assertTrue(nse_live.is_nse_holiday(date(2026, 1, 26)))  # Republic Day

    def test_regular_weekday_not_holiday(self):
        self.assertFalse(nse_live.is_nse_holiday(date(2026, 6, 23)))  # a Tuesday

    def test_unknown_year_degrades_gracefully(self):
        # Year not in table → False, never crashes
        self.assertFalse(nse_live.is_nse_holiday(date(1999, 1, 1)))


class TestCircuitBreaker(unittest.TestCase):
    def test_allows_until_threshold(self):
        cb = nse_live._CircuitBreaker(threshold=3, cooldown=60)
        self.assertTrue(cb.allow())
        cb.record_failure()
        cb.record_failure()
        self.assertTrue(cb.allow())  # 2 failures < 3
        cb.record_failure()
        self.assertFalse(cb.allow())  # 3 failures → open

    def test_success_resets(self):
        cb = nse_live._CircuitBreaker(threshold=2, cooldown=60)
        cb.record_failure()
        cb.record_failure()
        self.assertTrue(cb.is_open)
        cb.record_success()
        self.assertFalse(cb.is_open)
        self.assertTrue(cb.allow())

    def test_half_open_after_cooldown(self):
        cb = nse_live._CircuitBreaker(threshold=1, cooldown=0)  # instant cooldown
        cb.record_failure()
        self.assertTrue(cb.is_open)
        # cooldown=0 means the next allow() should let a trial through
        self.assertTrue(cb.allow())


class TestPersistentStore(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(os.path.dirname(__file__), "_test_price_cache.json")
        if os.path.exists(self.path):
            os.remove(self.path)

    def tearDown(self):
        if os.path.exists(self.path):
            os.remove(self.path)

    def test_set_and_get(self):
        store = nse_live._PersistentPriceStore(path=self.path, max_age=3600)
        store.set("TATASTEEL", 142.5)
        self.assertEqual(store.get("TATASTEEL"), 142.5)

    def test_survives_reload(self):
        store = nse_live._PersistentPriceStore(path=self.path, max_age=3600)
        store.set("IRCTC", 780.0)
        store2 = nse_live._PersistentPriceStore(path=self.path, max_age=3600)
        self.assertEqual(store2.get("IRCTC"), 780.0)

    def test_expiry(self):
        store = nse_live._PersistentPriceStore(path=self.path, max_age=1)
        store.set("BEL", 400.0)
        with mock.patch("nse_live.time.time", return_value=time.time() + 10):
            self.assertIsNone(store.get("BEL"))

    def test_missing_symbol(self):
        store = nse_live._PersistentPriceStore(path=self.path, max_age=3600)
        self.assertIsNone(store.get("NOPE"))

    def test_disk_writes_throttled(self):
        store = nse_live._PersistentPriceStore(path=self.path, max_age=3600)
        with mock.patch.object(store, "_flush", wraps=store._flush) as flush:
            for i in range(20):
                store.set("TATASTEEL", 100.0 + i)
        self.assertEqual(flush.call_count, 1)          # not once per price
        self.assertEqual(store.get("TATASTEEL"), 119.0)  # memory always current


class TestGetLivePriceFallbackChain(unittest.TestCase):
    """The core resolution order: NSE → yfinance → cached → historical."""

    def setUp(self):
        # Keep the FYERS tier out of these (it has its own tests below)
        # This chain is the in-hours one; pin the clock so the after-hours
        # settlement path (a real yfinance call) never runs here.
        for target, value in (("_fyers_quotes", {}), ("is_market_open", True)):
            patcher = mock.patch.object(nse_live, target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        nse_live._price_cache.clear()
        _use_temp_price_store(self)

    def test_nse_success(self):
        with mock.patch.object(nse_live, "get_nse_live_price", return_value=100.0):
            price, src = nse_live.get_live_price("TATASTEEL.NS")
        self.assertEqual((price, src), (100.0, "nse_live"))

    def test_falls_back_to_yfinance(self):
        with mock.patch.object(nse_live, "get_nse_live_price", return_value=None), \
             mock.patch.object(nse_live, "_yf_fast_price", return_value=99.0):
            price, src = nse_live.get_live_price("TATASTEEL.NS")
        self.assertEqual((price, src), (99.0, "yfinance"))

    def test_falls_back_to_cached(self):
        # STOPCLOCK (16 Dec 2026): the stored price counts only after hours; in market hours an old price is no price
        nse_live._persistent_store.set("TATASTEEL", 88.0)
        for is_open, expected in ((False, (88.0, "cached")), (True, (None, "historical"))):
            with mock.patch.object(nse_live, "get_nse_live_price", return_value=None), \
                 mock.patch.object(nse_live, "_yf_fast_price", return_value=None), \
                 mock.patch.object(nse_live, "_yf_closing_price", return_value=None), \
                 mock.patch.object(nse_live, "is_market_open", return_value=is_open):
                self.assertEqual(nse_live.get_live_price("TATASTEEL.NS"), expected)

    def test_all_fail_returns_historical(self):
        with mock.patch.object(nse_live, "get_nse_live_price", return_value=None), \
             mock.patch.object(nse_live, "_yf_fast_price", return_value=None), \
             mock.patch.object(nse_live._persistent_store, "get", return_value=None):
            price, src = nse_live.get_live_price("ZZZZ.NS")
        self.assertEqual((price, src), (None, "historical"))

    def test_yf_fallback_disabled(self):
        with mock.patch.object(nse_live, "get_nse_live_price", return_value=None), \
             mock.patch.object(nse_live, "_yf_fast_price", return_value=99.0) as yf_mock, \
             mock.patch.object(nse_live._persistent_store, "get", return_value=None):
            price, src = nse_live.get_live_price("TATASTEEL.NS", allow_yf_fallback=False)
        self.assertEqual((price, src), (None, "historical"))
        yf_mock.assert_not_called()


class TestFyersTier(unittest.TestCase):
    """FYERS is tier 0 while the market is open, and supplies prev close."""

    QUOTE = {"TATASTEEL.NS": {"ltp": 150.0, "prev_close": 148.0, "chp": 1.35,
                              "via": "socket", "fyers_symbol": "NSE:TATASTEEL-EQ"}}

    def setUp(self):
        nse_live._price_cache.clear()
        self.addCleanup(nse_live._price_cache.clear)
        _use_temp_price_store(self)

    def test_used_first_when_market_open(self):
        with mock.patch.object(nse_live, "is_market_open", return_value=True), \
             mock.patch.object(nse_live, "_fyers_quotes", return_value=self.QUOTE), \
             mock.patch.object(nse_live, "get_nse_live_price") as scraper:
            price, src = nse_live.get_live_price("TATASTEEL.NS")
        self.assertEqual((price, src), (150.0, "fyers"))
        scraper.assert_not_called()

    def test_fyers_close_used_after_hours(self):
        with mock.patch.object(nse_live, "is_market_open", return_value=False), \
             mock.patch.object(nse_live, "_fyers_quotes", return_value=self.QUOTE), \
             mock.patch.object(nse_live, "_yf_closing_price", return_value=149.5) as yf_close:
            price, src = nse_live.get_live_price("TATASTEEL.NS")
        self.assertEqual((price, src), (150.0, "fyers"))
        yf_close.assert_not_called()

    def test_yfinance_close_after_hours_without_fyers(self):
        with mock.patch.object(nse_live, "is_market_open", return_value=False), \
             mock.patch.object(nse_live, "_fyers_quotes", return_value={}), \
             mock.patch.object(nse_live, "_yf_closing_price", return_value=149.5):
            price, src = nse_live.get_live_price("TATASTEEL.NS")
        self.assertEqual((price, src), (149.5, "yfinance"))

    def test_quote_prev_close_from_fyers(self):
        with mock.patch.object(nse_live, "is_market_open", return_value=True), \
             mock.patch.object(nse_live, "_fyers_quotes", return_value=self.QUOTE):
            price, prev, src = nse_live.get_live_quote("TATASTEEL.NS")
        self.assertEqual((price, prev, src), (150.0, 148.0, "fyers"))

    def test_scrapers_used_when_fyers_unavailable(self):
        with mock.patch.object(nse_live, "is_market_open", return_value=True), \
             mock.patch.object(nse_live, "_fyers_quotes", return_value={}), \
             mock.patch.object(nse_live, "get_nse_live_price", return_value=151.0):
            nse_live._price_cache.clear()
            price, src = nse_live.get_live_price("TATASTEEL.NS")
        self.assertEqual((price, src), (151.0, "nse_live"))


class TestStaleYahooBars(unittest.TestCase):
    """A daily close older than the latest session must never pass as today's."""

    MON_EVENING = nse_live.IST.localize(datetime(2026, 10, 26, 16, 0))   # Monday, after close
    MON_EARLY = nse_live.IST.localize(datetime(2026, 10, 26, 8, 0))      # Monday, before open
    SAT = nse_live.IST.localize(datetime(2026, 10, 24, 12, 0))

    @staticmethod
    def _bars(*days_and_closes):
        idx = pd.DatetimeIndex([nse_live.IST.localize(datetime.strptime(d, "%Y-%m-%d"))
                                for d, _ in days_and_closes])
        return pd.DataFrame({"Close": [c for _, c in days_and_closes]}, index=idx)

    def _yf_history(self, df):
        ticker = mock.Mock()
        ticker.history.return_value = df
        return mock.patch.object(nse_live.yf, "Ticker", return_value=ticker)

    def test_session_date(self):
        self.assertEqual(nse_live.latest_session_date(self.MON_EVENING), date(2026, 10, 26))
        self.assertEqual(nse_live.latest_session_date(self.MON_EARLY), date(2026, 10, 23))
        self.assertEqual(nse_live.latest_session_date(self.SAT), date(2026, 10, 23))

    def test_session_date_skips_holiday(self):
        # 20 Oct 2026 is Dussehra; the morning of the 21st looks back to the 19th
        early_wed = nse_live.IST.localize(datetime(2026, 10, 21, 8, 0))
        with mock.patch.object(nse_live, "is_nse_holiday",
                               side_effect=lambda d: d == date(2026, 10, 20)):
            self.assertEqual(nse_live.latest_session_date(early_wed), date(2026, 10, 19))

    def test_stale_bar_rejected(self):
        # NXST.NS on the evening of 26 Oct 2026: Yahoo's last bar was the 23rd
        bars = self._bars(("2026-10-22", 159.07), ("2026-10-23", 157.66))
        with self._yf_history(bars), \
             mock.patch.object(nse_live, "latest_session_date", return_value=date(2026, 10, 26)):
            self.assertIsNone(nse_live._yf_closing_price("NXST.NS"))

    def test_current_bar_accepted(self):
        bars = self._bars(("2026-10-23", 167.67), ("2026-10-26", 169.94))
        with self._yf_history(bars), \
             mock.patch.object(nse_live, "latest_session_date", return_value=date(2026, 10, 26)):
            self.assertEqual(nse_live._yf_closing_price("TATASTEEL.NS"), 169.94)

    def test_prev_close_is_day_before_session(self):
        # Whether or not Yahoo has posted today's bar, prev close is the 23rd's
        with mock.patch.object(nse_live, "latest_session_date", return_value=date(2026, 10, 26)):
            with self._yf_history(self._bars(("2026-10-22", 159.07), ("2026-10-23", 157.66))):
                self.assertEqual(nse_live._yf_prev_close("NXST.NS"), 157.66)
            with self._yf_history(self._bars(("2026-10-23", 157.66), ("2026-10-26", 158.48))):
                self.assertEqual(nse_live._yf_prev_close("NXST.NS"), 157.66)

    def test_stale_close_falls_through_to_scrapers(self):
        _use_temp_price_store(self)
        nse_live._price_cache.clear()
        self.addCleanup(nse_live._price_cache.clear)
        with mock.patch.object(nse_live, "is_market_open", return_value=False), \
             mock.patch.object(nse_live, "_fyers_quotes", return_value={}), \
             mock.patch.object(nse_live, "_yf_closing_price", return_value=None), \
             mock.patch.object(nse_live, "get_nse_live_price", return_value=158.43):
            price, src = nse_live.get_live_price("NXST.NS")
        self.assertEqual((price, src), (158.43, "nse_live"))


class TestGoogleFinanceExtractor(unittest.TestCase):
    """The scraper must read the instrument's own price element, never a stray
    price elsewhere on the page (the cross-symbol leak that showed 2830.79)."""

    def test_reads_primary_price_element(self):
        html = '<div class="YMlKec fxKbKc">₹1,664.20</div>'
        self.assertEqual(nse_live._extract_google_finance_price(html), 1664.20)

    def test_no_price_element_returns_none_even_with_stray_rupee_price(self):
        # Main selectors absent (Google rotated its class names); a related/most-active
        # stock's price sits in a sidebar. The old regex fallback grabbed it -> wrong
        # stock's price. Now we return None and let BSE/NSE fallbacks run.
        html = ('<section class="related"><span>WIDGETCO</span>'
                '<div class="SomeOtherClass">₹2,830.79</div></section>')
        self.assertIsNone(nse_live._extract_google_finance_price(html))


class TestPriceSanityBand(unittest.TestCase):
    """A live price more than 20% from the trusted previous close is bad data."""

    def setUp(self):
        nse_live._price_cache.clear()
        self.addCleanup(nse_live._price_cache.clear)
        _use_temp_price_store(self)
        for target in ("_fyers_quotes",):
            patcher = mock.patch.object(nse_live, target, return_value={})
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_absurd_jump_rejected_and_no_price_returned(self):
        with mock.patch.object(nse_live, "get_live_price", return_value=(2830.79, "nse_live")), \
             mock.patch.object(nse_live, "_yf_prev_close", return_value=1664.0):
            price, prev, src = nse_live.get_live_quote("ICICIBANK.NS")
        self.assertEqual((price, prev, src), (None, 1664.0, "prev_close_guard"))     # not yesterday's close as if it were now
        # the poisoned value must not linger in either cache
        self.assertIsNone(nse_live._price_cache.get("ICICIBANK"))
        self.assertIsNone(nse_live._persistent_store.get("ICICIBANK"))

    def test_normal_move_passes_through(self):
        with mock.patch.object(nse_live, "get_live_price", return_value=(1700.0, "nse_live")), \
             mock.patch.object(nse_live, "_yf_prev_close", return_value=1664.0):
            price, prev, src = nse_live.get_live_quote("ICICIBANK.NS")
        self.assertEqual((price, prev, src), (1700.0, 1664.0, "nse_live"))

    def test_no_prev_close_leaves_price_untouched(self):
        with mock.patch.object(nse_live, "get_live_price", return_value=(2830.79, "nse_live")), \
             mock.patch.object(nse_live, "_yf_prev_close", return_value=None):
            price, prev, src = nse_live.get_live_quote("ICICIBANK.NS")
        self.assertEqual((price, prev, src), (2830.79, None, "nse_live"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
