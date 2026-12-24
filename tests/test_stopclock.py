"""STOPCLOCK (16 Dec 2026): an old price is no price. No network: FYERS, Google, BSE, NSE and Yahoo are all faked.

Run: python -W ignore -m unittest tests.test_stopclock"""
import io
import json
import os
import runpy
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from types import SimpleNamespace
from unittest import mock

import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import fyers_feed
import nse_live
import virtual_trading

IST = nse_live.IST
LIMIT = {"code": -360, "message": "You've reached the Standard plan limit of 5,000 requests/day...", "s": "error"}


class Base(unittest.TestCase):
    """A fake clock and a fake FYERS; every public feed is down unless a test says otherwise."""

    def setUp(self):
        self.now = 0.0
        self.at("12:08")
        case = self

        class Clock(datetime):
            """datetime whose now() follows the fake clock."""
            @classmethod
            def now(cls, tz=None):
                return datetime.fromtimestamp(case.now, tz)

        self.fyers, self.asked = {"SUN": 2057.4}, []     # what FYERS answers: prices, or an error body
        store = nse_live._PersistentPriceStore(path=os.path.join(tempfile.mkdtemp(), "p.json"))
        for target, name, value in (
            (time, "time", lambda: self.now), (time, "sleep", lambda s: None),
            (nse_live, "datetime", Clock), (fyers_feed, "datetime", Clock),
            (nse_live, "is_nse_holiday", lambda d: False), (nse_live, "_persistent_store", store),
            (fyers_feed, "fyersModel", object()), (fyers_feed, "get_access_token", lambda: "tok"),
            (fyers_feed, "load_config", lambda: {"app_id": "A"}), (fyers_feed, "_ticks", {}),
            (fyers_feed, "to_fyers_symbol", lambda t: t[:-3] if t.endswith(".NS") else None),
            (fyers_feed, "_live_socket", fyers_feed._LiveSocket()), (fyers_feed, "requests", SimpleNamespace(get=self._rest)),
            (nse_live, "_fetch_google_finance_price", lambda s: None), (nse_live, "_fetch_bse_live_price", lambda s: None),
            (nse_live, "_fetch_nse_direct_price", lambda s: None), (nse_live, "yf", SimpleNamespace(Ticker=self._yahoo)),
            (virtual_trading, "_get_logo_url", lambda t: ""),
        ):
            p = mock.patch.object(target, name, value); p.start(); self.addCleanup(p.stop)
        self.bars = {}                                    # Yahoo: interval -> DataFrame
        fyers_feed._live_socket.ensure = lambda *a: None
        fyers_feed._limit_logged_on = ""
        for reset in (nse_live._price_cache.clear, virtual_trading._get_quote_cached.cache_clear, fyers_feed._rest_breaker_reset):
            reset(); self.addCleanup(reset)

    def at(self, hhmm, day="2026-12-16"):
        """Set the clock."""
        h, m, s = (hhmm + ":00").split(":")[:3]
        self.now = IST.localize(datetime.fromisoformat(f"{day}T{h}:{m}:{s}")).timestamp()

    def _rest(self, url, params, **kw):
        self.asked.append(self.now)
        body = self.fyers if "s" in self.fyers else {"s": "ok", "d": [
            {"n": s, "s": "ok", "v": {"lp": self.fyers[s], "prev_close_price": 2000.0}}
            for s in params["symbols"].split(",") if s in self.fyers]}
        return SimpleNamespace(json=lambda: body, status_code=429 if "s" in self.fyers else 200)

    def _yahoo(self, ticker):
        last = self.bars.get("1m")
        return SimpleNamespace(history=lambda period, interval: self.bars.get(interval, pd.DataFrame({"Close": []})),
                               fast_info=SimpleNamespace(last_price=float(last["Close"].iloc[-1]) if last is not None else None))

    def bar(self, hhmm, price, day="2026-12-16"):
        """One Yahoo bar at this moment."""
        return pd.DataFrame({"Close": [price]}, index=pd.DatetimeIndex([pd.Timestamp(f"{day} {hhmm}", tz="Asia/Kolkata")]))

    def stream(self, *symbols):
        """The live stream is up and carries these symbols."""
        s = fyers_feed._live_socket
        s._connected, s._last_msg_ts, s._subscribed = True, self.now, set(symbols)


class TodaysFreeze(Base):
    """16 Dec: FYERS answers until 12:08, then the daily limit is used up."""

    def test_replay_the_public_price_is_used_not_the_1208_one(self):
        real = {"12:23": 2053.1, "14:30": 2078.4, "15:13": 2074.6}          # what live TOM's stream saw
        self.assertEqual(nse_live.get_live_price("SUN.NS"), (2057.4, "fyers"))
        self.fyers = LIMIT
        for hhmm, price in real.items():
            self.at(hhmm)
            with mock.patch.object(nse_live, "_fetch_google_finance_price", lambda s: price):
                self.assertEqual(virtual_trading.get_quote("SUN")["price"], price, hhmm)

    def test_every_feed_down_means_no_price_and_the_disk_keeps_the_true_time(self):
        nse_live.get_live_price("SUN.NS"); taken = self.now
        self.fyers = LIMIT
        for hhmm in ("12:13", "13:00", "15:13", "15:28"):
            self.at(hhmm)
            self.assertIsNone(nse_live.get_live_price("SUN.NS")[0], hhmm)
            self.assertIsNone(virtual_trading.get_quote("SUN"), hhmm)
        self.assertEqual(nse_live._persistent_store._data["SUN"]["ts"], taken)
        self.at("15:50")                                                     # 12:08's price is not the close either
        self.assertIsNone(nse_live.get_live_price("SUN.NS")[0])


class Ages(Base):
    def test_a_failed_refresh_is_bridged_for_a_minute_then_dropped(self):
        fyers_feed.get_quote("SUN.NS"); self.fyers = {"s": "error", "code": 500}
        self.now += 59; self.assertEqual(fyers_feed.get_quote("SUN.NS")["ltp"], 2057.4)
        self.now += 2; self.assertIsNone(fyers_feed.get_quote("SUN.NS"))

    def test_quiet_stock_on_a_live_stream(self):
        fyers_feed._store_tick("SUN", 2060.0, 2000.0, None, "socket")
        self.now += 290; self.stream("SUN")
        self.assertEqual((fyers_feed.get_quote("SUN.NS")["ltp"], self.asked), (2060.0, []))     # no request spent
        self.now += 20; self.stream("SUN")
        self.assertEqual((fyers_feed.get_quote("SUN.NS")["ltp"], len(self.asked)), (2057.4, 1))  # FYERS confirms
        self.now += 400; self.stream("SUN"); self.fyers = LIMIT
        self.assertIsNone(fyers_feed.get_quote("SUN.NS"))            # subscribed, others talk, this one is dead

    def test_dead_stream_falls_to_rest(self):
        fyers_feed._store_tick("SUN", 2060.0, 2000.0, None, "socket"); self.stream("SUN")
        self.now += 31
        self.assertEqual(fyers_feed.get_quote("SUN.NS")["via"], "rest")

    def test_the_close_stays_a_price_until_the_next_open(self):
        self.at("15:29:40"); fyers_feed._store_tick("SUN", 2078.0, 2000.0, None, "socket"); self.fyers = LIMIT
        for hhmm, day in (("15:50", 16), ("23:00", 16), ("09:10", 17)):
            self.at(hhmm, f"2026-12-{day}")
            self.assertEqual(nse_live.get_live_price("SUN.NS"), (2078.0, "fyers"), hhmm)
        self.at("09:16", "2026-12-17")
        self.assertIsNone(nse_live.get_live_price("SUN.NS")[0])              # yesterday's close is not today's price
        self.at("12:00", "2026-12-20"); fyers_feed._ticks["SUN"]["ts"] += 2 * 86400     # Friday's close, on Sunday
        self.assertEqual(nse_live.get_live_price("SUN.NS")[0], 2078.0)

    def test_stored_close_is_the_last_resort_only_after_hours(self):
        self.fyers = LIMIT
        self.at("15:27"); nse_live._persistent_store.set("SUN", 2078.0)
        self.at("15:29"); self.assertEqual(nse_live.get_live_price("SUN.NS"), (None, "historical"))
        self.at("18:00"); self.assertEqual(nse_live.get_live_price("SUN.NS"), (2078.0, "cached"))


class OtherFeeds(Base):
    def setUp(self):
        super().setUp(); self.fyers = LIMIT

    def test_yahoo_must_show_a_recent_trade(self):
        self.bars["1m"] = self.bar("11:50", 2050.0)
        self.assertEqual(nse_live.get_live_price("SUN.NS"), (2050.0, "yfinance"))
        self.assertNotIn("SUN", nse_live._persistent_store._data)            # up to 20 minutes old: never stored as now
        self.bars["1m"] = self.bar("11:40", 2050.0)
        self.assertIsNone(nse_live.get_live_price("SUN.NS")[0])
        self.bars["1m"] = self.bar("15:29", 2000.0, "2026-12-15")            # yesterday's close
        self.assertIsNone(nse_live.get_live_price("SUN.NS")[0])
        self.at("16:00"); self.assertIsNone(nse_live.get_live_price("SUN.NS")[0])
        self.bars["1m"] = self.bar("14:50", 2070.0)                          # a thin stock's last trade today is its close
        self.assertEqual(nse_live.get_live_price("SUN.NS")[0], 2070.0)

    def test_an_impossible_price_gives_no_price_not_yesterdays_close(self):
        self.bars["1d"] = self.bar("00:00", 2000.0, "2026-12-15")
        with mock.patch.object(nse_live, "_fetch_google_finance_price", lambda s: 900.0):
            self.assertEqual(nse_live.get_live_quote("SUN.NS"), (None, 2000.0, "prev_close_guard"))
        self.assertIsNone(nse_live._price_cache.get("SUN"))
        self.assertNotIn("SUN", nse_live._persistent_store._data)


class DailyLimit(Base):
    def test_asked_at_most_every_30_minutes_and_logged_once(self):
        self.fyers = LIMIT
        with self.assertLogs("fyers_feed", "ERROR") as logs:
            for _ in range(60):
                fyers_feed.get_quote("SUN.NS"); self.now += 60
        self.assertEqual((len(self.asked), len(logs.output)), (2, 1))
        self.assertIn("daily request limit is used up", logs.output[0])

    def test_asks_again_right_after_midnight(self):
        self.at("23:50"); self.fyers = LIMIT; fyers_feed.get_quote("SUN.NS")
        self.at("23:59"); fyers_feed.get_quote("SUN.NS"); self.assertEqual(len(self.asked), 1)
        self.at("00:01", "2026-12-17"); self.fyers = {"SUN": 2070.0}
        self.assertEqual(fyers_feed.get_quote("SUN.NS")["ltp"], 2070.0)

    def test_other_errors_keep_the_old_breaker(self):
        for body in ({"s": "error", "code": 500}, {"s": "error", "code": 429, "message": "request limit reached"}):
            fyers_feed._rest_breaker_reset(); self.asked.clear(); self.fyers = body
            for _ in range(8): fyers_feed.get_quote("SUN.NS")
            self.assertEqual(len(self.asked), 5)
            self.now += 61; fyers_feed.get_quote("SUN.NS"); self.assertEqual(len(self.asked), 6)


class LeakyTap(Base):
    def test_status_never_asks_fyers(self):
        app = tempfile.mkdtemp(); account = os.path.join(app, "virtual_trading.json")
        with open(account, "w", encoding="utf-8") as fh:
            json.dump({"cash": 1000.0, "holdings": {"SUN": {"quantity": 2, "average_cost": 2000.0}}, "transactions": []}, fh)
        mod = runpy.run_path(os.path.join(ROOT, "deploy", "server", "status.py"))
        main = mod["main"]; main.__globals__.update(ACCOUNT=account, APP_DIR=app)
        out = io.StringIO()
        self.addCleanup(__import__("logging").disable, 0)
        with mock.patch.object(nse_live, "fyers_feed", fyers_feed), mock.patch.dict(os.environ, {"FYERS_APP_ID": "x"}), \
                mock.patch.object(nse_live, "_fetch_google_finance_price", lambda s: 2074.6), redirect_stdout(out):
            self.assertEqual(main(), 0)
        self.assertEqual(self.asked, [])
        self.assertIn("2074.60", out.getvalue())


class HeldWithoutPrice(unittest.TestCase):
    def test_the_log_says_a_held_stock_has_no_price(self):
        from tom.engine import TomEngine
        when = datetime.fromisoformat("2026-12-16T12:15:00+05:30")
        market = SimpleNamespace(is_open=lambda n: True, snapshot=lambda s, n: None, price=lambda s: None, daily_closes=lambda s: [])
        eng = TomEngine(market, data_dir=tempfile.mkdtemp(), plan=None, universe=("AAA",), clock=lambda: when, debater=None, minds=None)
        acc = eng.broker.load(); eng.broker.buy(acc, "HELD", 5, 100.0); eng.broker.save(acc)
        rep = eng.run_cycle()
        self.assertTrue([e for e in rep.errors if "HELD is HELD but has no price" in e], rep.errors)
        self.assertIn("HELD", eng.broker.load()["holdings"])


class GoogleSaysNo(unittest.TestCase):
    """16 Dec 2026: Google Finance answers the server with its robot check. He stops asking; he never works around it."""
    def test_robot_check_stops_the_asking_for_half_an_hour(self):
        from types import SimpleNamespace
        from unittest import mock
        import nse_live as N
        asked, now = [], [1000.0]
        def get(url, **kw):
            asked.append(url); return SimpleNamespace(status_code=200, url="https://www.google.com/sgsync?url=" + url, text="Verifying...")
        with mock.patch.object(N, "requests", SimpleNamespace(get=get)), mock.patch.object(N, "_google_quiet_until", 0.0), \
                mock.patch.object(N.time, "time", lambda: now[0]):
            for s in ("ITC", "WIPRO", "CUPID"): self.assertIsNone(N._fetch_google_finance_price(s))
            self.assertEqual(len(asked), 1)
            now[0] += N.GOOGLE_PAUSE + 1; N._fetch_google_finance_price("ITC"); self.assertEqual(len(asked), 2)

    def test_a_normal_page_is_still_read(self):
        from types import SimpleNamespace
        from unittest import mock
        import nse_live as N
        page = SimpleNamespace(status_code=200, url="https://www.google.com/finance/quote/ITC:NSE", text="x")
        with mock.patch.object(N, "requests", SimpleNamespace(get=lambda *a, **k: page)), mock.patch.object(N, "_google_quiet_until", 0.0), \
                mock.patch.object(N, "_extract_google_finance_price", lambda t: 298.7):
            self.assertEqual(N._fetch_google_finance_price("ITC"), 298.7)


class DayStart(unittest.TestCase):
    """The 2% daily brake measures from the first look where every holding has a real price, not from an average cost."""
    def test_a_missing_price_at_0915_does_not_become_the_days_start(self):
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from test_gapfix import engine, own
        with tempfile.TemporaryDirectory() as tmp:
            e, m, clock = engine(tmp, "2026-12-16T09:15:00")
            own(e, "AAA", 10, 120.0, "2026-12-10"); own(e, "BBB", 10, 120.0, "2026-12-10")
            m.px = {"AAA": 115.0}; e.run_cycle()
            self.assertNotIn("day_start", e.load_state())                        # BBB would have counted at 120
            clock["now"] = datetime.fromisoformat("2026-12-16T09:30:00+05:30"); m.px = {"AAA": 115.0, "BBB": 116.0}; e.run_cycle()
            cash = e.broker.load()["cash"]
            self.assertAlmostEqual(e.load_state()["day_start"]["value"], cash + 1150 + 1160, places=1)
            clock["now"] = datetime.fromisoformat("2026-12-16T09:45:00+05:30"); m.px = {"AAA": 114.0}; e.run_cycle()
            self.assertAlmostEqual(e.load_state()["day_start"]["value"], cash + 1150 + 1160, places=1)      # kept for the day


if __name__ == "__main__":
    unittest.main()
