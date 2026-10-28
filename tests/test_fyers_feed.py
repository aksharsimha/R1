"""
Unit tests for fyers_feed.py — the FYERS live-data tier.

Run with:
    python -m unittest tests.test_fyers_feed -v

These tests use mocks and temp files; they never hit the network or touch
the real token file.
"""

import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import fyers_feed

# Rows shaped like FYERS' public NSE_CM / BSE_CM symbol master
NSE_ROWS = "\n".join([
    "1,STATE BANK OF INDIA,0,1,0.05,INE062A01020,x,2026-10-23,,NSE:SBIN-EQ,10,10,3045,SBIN,3045",
    "2,SOME CO BE,0,1,0.05,INE000000000,x,2026-10-23,,NSE:SOMECO-BE,10,10,9,SOMECO,9",
    "3,SOME CO EQ,0,1,0.05,INE000000000,x,2026-10-23,,NSE:SOMECO-EQ,10,10,9,SOMECO,9",
    "4,NEXUS SELECT TRUST,0,1,0.01,INE0NDH25011,x,2026-10-23,,NSE:NXST-RR,10,10,15815,NXST,15815",
    "5,NIFTY50-INDEX,10,0,0.05,,x,2026-10-23,,NSE:NIFTY50-INDEX,10,10,26000,NIFTY,26000",
])
BSE_ROWS = "\n".join([
    "1,BSE ONLY LTD,0,1,0.05,INE111111111,x,2026-10-23,,BSE:BSEONLY-A,12,10,500001,BSEONLY,500001",
])


class TestSymbolMaster(unittest.TestCase):
    def setUp(self):
        master = fyers_feed._SymbolMaster()
        master._maps = {"NSE": fyers_feed._SymbolMaster._parse("NSE", NSE_ROWS),
                        "BSE": fyers_feed._SymbolMaster._parse("BSE", BSE_ROWS)}
        master._loaded = True
        master._day = fyers_feed.datetime.now(fyers_feed.IST).strftime("%Y-%m-%d")
        patcher = mock.patch.object(fyers_feed, "_symbol_master", master)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_equity(self):
        self.assertEqual(fyers_feed.to_fyers_symbol("SBIN.NS"), "NSE:SBIN-EQ")

    def test_prefers_eq_series(self):
        self.assertEqual(fyers_feed.to_fyers_symbol("SOMECO.NS"), "NSE:SOMECO-EQ")

    def test_reit_series(self):
        self.assertEqual(fyers_feed.to_fyers_symbol("NXST.NS"), "NSE:NXST-RR")

    def test_index_rows_not_mapped_as_stocks(self):
        self.assertIsNone(fyers_feed.to_fyers_symbol("NIFTY.NS"))

    def test_yahoo_index(self):
        self.assertEqual(fyers_feed.to_fyers_symbol("^NSEI"), "NSE:NIFTY50-INDEX")

    def test_bo_prefers_nse_then_bse(self):
        self.assertEqual(fyers_feed.to_fyers_symbol("SBIN.BO"), "NSE:SBIN-EQ")
        self.assertEqual(fyers_feed.to_fyers_symbol("BSEONLY.BO"), "BSE:BSEONLY-A")

    def test_us_ticker_ignored(self):
        self.assertIsNone(fyers_feed.to_fyers_symbol("AAPL"))


class TestSymbolMasterRefresh(unittest.TestCase):
    def test_failed_download_not_retried_on_every_call(self):
        master = fyers_feed._SymbolMaster()
        master._loaded, master._maps, master._day = True, {}, "2000-01-01"
        with mock.patch.object(master, "_download", return_value=False) as dl:
            for _ in range(5):
                master.lookup("NSE", "SBIN")
        self.assertEqual(dl.call_count, 1)

    def test_stale_map_refreshes_in_background(self):
        master = fyers_feed._SymbolMaster()
        master._loaded, master._day = True, "2000-01-01"
        master._maps = {"NSE": {"SBIN": "NSE:SBIN-EQ"}}
        started = []
        with mock.patch.object(fyers_feed.threading, "Thread",
                               side_effect=lambda **kw: started.append(kw) or mock.Mock()):
            self.assertEqual(master.lookup("NSE", "SBIN"), "NSE:SBIN-EQ")  # served at once
        self.assertEqual(len(started), 1)


class TestTokenStore(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        os.remove(self.path)

    def tearDown(self):
        for p in (self.path, self.path + ".tmp"):
            if os.path.exists(p):
                os.remove(p)

    def test_missing_file(self):
        self.assertIsNone(fyers_feed._TokenStore(self.path).access_token())

    def test_fresh_token_valid(self):
        store = fyers_feed._TokenStore(self.path)
        store.save("tok", "ref")
        self.assertEqual(store.access_token(), "tok")
        self.assertEqual(store.refresh_token(), "ref")

    def test_token_from_before_rollover_expired(self):
        with open(self.path, "w") as f:
            json.dump({"access_token": "old",
                       "issued_at": fyers_feed._last_rollover_ts() - 60}, f)
        self.assertIsNone(fyers_feed._TokenStore(self.path).access_token())

    def test_refresh_token_expires_after_15_days(self):
        with open(self.path, "w") as f:
            json.dump({"refresh_token": "ref",
                       "refresh_issued_at": time.time() - 16 * 86400}, f)
        self.assertIsNone(fyers_feed._TokenStore(self.path).refresh_token())

    def test_rejected_token_until_file_changes(self):
        store = fyers_feed._TokenStore(self.path)
        store.save("tok")
        store.mark_rejected()
        self.assertIsNone(store.access_token())
        store.save("new")
        self.assertEqual(store.access_token(), "new")


class TestGetQuotes(unittest.TestCase):
    CFG = {"app_id": "APP-100", "secret_key": "s", "redirect_uri": "http://127.0.0.1:8501/"}

    def setUp(self):
        fyers_feed._ticks.clear()
        fyers_feed._rest_breaker_reset()
        for target, kw in [
            ("load_config", {"return_value": self.CFG}),
            ("get_access_token", {"return_value": "tok"}),
            ("to_fyers_symbol", {"side_effect": lambda t: {"SBIN.NS": "NSE:SBIN-EQ"}.get(t)}),
        ]:
            p = mock.patch.object(fyers_feed, target, **kw)
            p.start()
            self.addCleanup(p.stop)
        for method in ("ensure", "want"):
            p = mock.patch.object(fyers_feed._live_socket, method)
            p.start()
            self.addCleanup(p.stop)

    def _rest_response(self, body):
        resp = mock.Mock()
        resp.json.return_value = body
        return mock.patch.object(fyers_feed.requests, "get", return_value=resp)

    def test_no_token_returns_empty(self):
        with mock.patch.object(fyers_feed, "get_access_token", return_value=None):
            self.assertEqual(fyers_feed.get_quotes(["SBIN.NS"]), {})

    def test_rest_quote_parsed(self):
        body = {"s": "ok", "d": [{"n": "NSE:SBIN-EQ", "s": "ok",
                                  "v": {"lp": 590.5, "prev_close_price": 598.45, "chp": -1.33}}]}
        with self._rest_response(body) as get:
            q = fyers_feed.get_quote("SBIN.NS")
        self.assertEqual((q["ltp"], q["prev_close"], q["via"]), (590.5, 598.45, "rest"))
        self.assertEqual(get.call_args.kwargs["headers"]["Authorization"], "APP-100:tok")

    def test_fresh_rest_tick_reused(self):
        body = {"s": "ok", "d": [{"n": "NSE:SBIN-EQ", "s": "ok", "v": {"lp": 590.5}}]}
        with self._rest_response(body) as get:
            fyers_feed.get_quote("SBIN.NS")
            fyers_feed.get_quote("SBIN.NS")
        self.assertEqual(get.call_count, 1)

    def test_non_indian_ticker_skips_network(self):
        with self._rest_response({}) as get:
            self.assertEqual(fyers_feed.get_quotes(["AAPL"]), {})
        get.assert_not_called()

    def test_token_error_marks_rejected(self):
        with self._rest_response({"s": "error", "code": -16}), \
             mock.patch.object(fyers_feed._token_store, "mark_rejected") as rejected:
            self.assertIsNone(fyers_feed.get_quote("SBIN.NS"))
        rejected.assert_called_once()

    def test_socket_tick_keeps_prev_close(self):
        fyers_feed._store_tick("NSE:SBIN-EQ", 590.0, 598.45, -1.4, "socket")
        fyers_feed._store_tick("NSE:SBIN-EQ", 591.0, None, None, "socket")
        self.assertEqual(fyers_feed._ticks["NSE:SBIN-EQ"]["prev_close"], 598.45)


if __name__ == "__main__":
    unittest.main(verbosity=2)
