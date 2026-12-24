"""Rules of Intraday TOM. Run inside his folder: python -m unittest test_intraday"""
import unittest
from datetime import datetime
import tom.intraday as I
from tom.risk_guard import PortfolioView, Position
from tom.costs import trade_costs


def guard(hhmm, bought=()):
    t = datetime.fromisoformat(f"2026-12-16T{hhmm}:00+05:30")
    return I.IntradayGuard(I.LIMITS, None, lambda: t, lambda: list(bought))


def view(pos=None, prices=None, cash=100_000.0, start=100_000.0):
    return PortfolioView(cash, {k: Position(q, c, c) for k, (q, c) in (pos or {}).items()}, prices or {}, start)


class Rules(unittest.TestCase):
    def test_entry_window(self):
        for t, ok in (("09:30", False), ("09:48", False), ("09:53", True), ("14:30", True), ("14:35", False), ("15:12", False)):   # rule A
            self.assertEqual(guard(t).check_buy("A", 100, 5000, view()).approved, ok, t)

    def test_size_is_18_pct(self):
        self.assertEqual(guard("10:00").check_buy("A", 100, 5000, view()).quantity, 180)

    def test_five_buys_a_day_even_within_one_cycle(self):
        self.assertFalse(guard("13:00", "ABCDE").check_buy("F", 100, 1, view()).approved)
        held = {k: (10, 100) for k in "CDE"}                       # three bought this cycle, not yet in the records
        self.assertFalse(guard("13:00", "AB").check_buy("F", 100, 1, view(held)).approved)
        self.assertTrue(guard("13:00", "AB").check_buy("F", 100, 1, view({k: held[k] for k in "CD"})).approved)

    def test_never_the_same_stock_twice(self):
        self.assertFalse(guard("11:00", "A").check_buy("A", 100, 1, view()).approved)

    def test_stop_target_and_square_off(self):
        v = view({"S": (10, 100), "T": (10, 100), "M": (10, 100)}, {"S": 97.9, "T": 103.0, "M": 101.0})
        g = guard("11:00", "STM")
        self.assertEqual(g.stop_loss_exits(v), ["S"]); self.assertEqual(g.trailing_exits(v), ["T"])
        self.assertIn("target", g.trailing_reason("T", 103.0, v.positions["T"]))
        late = guard("15:10", "STM")
        self.assertEqual(sorted(late.stop_loss_exits(v) + late.trailing_exits(v)), ["M", "S", "T"])
        self.assertIn("square-off", late.trailing_reason("M", 101.0, v.positions["M"]))

    def test_leftover_from_yesterday_is_sold_at_once(self):
        self.assertEqual(guard("09:15").trailing_exits(view({"OLD": (10, 100)}, {"OLD": 100.5})), ["OLD"])

    def test_daily_loss_stops_new_buys(self):
        self.assertFalse(guard("11:00").check_buy("A", 100, 1, view(cash=97_900.0)).approved)

    def test_costs_are_intraday(self):
        b, s = trade_costs("A", "BUY", 10, 1000), trade_costs("A", "SELL", 10, 1000)
        self.assertEqual((b["stt"], s["stt"], s["dp"]), (0.0, 2.5, 0.0))


class OneRequestPerCycle(unittest.TestCase):
    def test_fyers_is_asked_once_per_cycle_and_never_outside_it(self):
        import time, types
        sent = []
        feed = types.SimpleNamespace(data_ws=object(), REST_QUOTE_TTL=5, ticks={})
        def rest(cfg, token, syms):
            sent.append(list(syms)); feed.ticks.update({x: time.time() for x in syms if x != "MISSING.NS"})
        feed._rest_quotes = rest
        def get_quotes(ts):
            stale = [t for t in ts if time.time() - feed.ticks.get(t, 0) >= feed.REST_QUOTE_TTL]
            if stale: feed._rest_quotes(None, None, stale)
            return {t: {"ts": feed.ticks[t]} for t in ts if t in feed.ticks}
        feed.get_quotes = get_quotes
        f = I.SharedFyers(feed)
        self.assertIsNone(feed.data_ws)
        self.assertEqual(f.refresh(["A", "B", "MISSING"]), 3)          # A, B and the index
        for t in ("A.NS", "B.NS", "MISSING.NS", "NEW.NS"): feed.get_quotes([t]); feed.get_quotes([t])
        self.assertEqual((len(sent), f.sent), (1, 1))
        f.sent = f.DAILY_MAX; feed.ticks.clear(); f.refresh(["A"])
        self.assertEqual(len(sent), 1)

    def test_only_fresh_prices_are_counted(self):
        import time, types
        feed = types.SimpleNamespace(data_ws=None, REST_QUOTE_TTL=5, _rest_quotes=None)
        feed.get_quotes = lambda ts: {"A.NS": {"ts": time.time()}, "B.NS": {"ts": time.time() - 300}}
        self.assertEqual(I.SharedFyers(feed).refresh(["A", "B"]), 1)


class Stopclock(unittest.TestCase):
    """16 Dec 2026 replayed on the real chain (fyers_feed -> nse_live -> virtual_trading -> engine); every site is faked.
    FYERS answers until 12:08, then its daily limit is used up. Prices are the ones live TOM's stream saw that day."""
    SEEN = {"12:03": (2055.0, 884.15), "12:08": (2057.4, 879.95), "12:13": (2056.0, 879.0), "12:33": (2053.1, 878.3),
            "14:33": (2078.4, 875.25), "15:13": (2074.6, 874.6), "15:18": (2075.0, 874.0), "15:23": (2076.0, 874.1),
            "15:28": (2078.7, 874.2), "15:29": (2078.9, 874.3)}

    def setUp(self):
        import os, tempfile, time, types
        from unittest import mock
        import fyers_feed as F, nse_live as N, news_sentiment as S, virtual_trading as V
        from tom.data import LiveMarketData
        case = self; self.V, self.N = V, N; self.public_up = lambda sym, hhmm: True; self.asked = 0
        self.at("12:03")

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None): return datetime.fromtimestamp(case.now, tz)

        def rest(url, params, **kw):
            case.asked += 1
            if case.hhmm() > "12:08":
                body = {"code": -360, "message": "You've reached the Standard plan limit of 5,000 requests/day", "s": "error"}
            else:
                body = {"s": "ok", "d": [{"n": x, "s": "ok", "v": {"lp": case.price(x), "prev_close_price": case.price(x)}}
                                         for x in params["symbols"].split(",") if x in ("SUNPHARMA", "ASTERDM")]}
            return types.SimpleNamespace(json=lambda: body, status_code=200)

        google = lambda t: case.price(t[:-3]) if case.public_up(t[:-3], case.hhmm()) else None
        none = lambda *a, **k: None
        gone = types.SimpleNamespace(Ticker=lambda t: types.SimpleNamespace())
        store = N._PersistentPriceStore(path=os.path.join(tempfile.mkdtemp(), "p.json"))
        for target, name, value in (
            (time, "time", lambda: self.now), (time, "sleep", none), (N, "datetime", Clock), (F, "datetime", Clock),
            (N, "is_nse_holiday", lambda d: False), (N, "_persistent_store", store), (N, "yf", gone),
            (N, "_fetch_google_finance_price", google), (N, "_fetch_bse_live_price", none), (N, "_fetch_nse_direct_price", none),
            (N, "get_realtime_index_quotes", lambda: {"NIFTY 50": {"last": 1.0, "chg": 0.1}}),
            (F, "fyersModel", object()), (F, "data_ws", None), (F, "REST_QUOTE_TTL", 5), (F, "_rest_quotes", F._rest_quotes),
            (F, "_ticks", {}), (F, "get_access_token", lambda: "tok"), (F, "load_config", lambda: {"app_id": "A"}),
            (F, "to_fyers_symbol", lambda t: t[:-3] if t.endswith(".NS") else None),
            (F, "requests", types.SimpleNamespace(get=rest)),
            (V, "_get_logo_url", lambda t: ""), (V, "get_cached_chart", lambda *a: []),
            (S, "get_asset_sentiment", lambda *a, **k: {"error": "test", "articles": []}),
        ):
            p = mock.patch.object(target, name, value); p.start(); self.addCleanup(p.stop)
        for reset in (N._price_cache.clear, V._get_quote_cached.cache_clear, F._rest_breaker_reset):
            reset(); self.addCleanup(reset)
        self.clock = lambda: datetime.fromtimestamp(self.now, I.IST)
        self.fyers = I.SharedFyers(F)
        self.eng = I.build(LiveMarketData(scorer=object()), data_dir=tempfile.mkdtemp(), clock=self.clock,
                           universe=("SUNPHARMA", "ASTERDM"), max_workers=1)
        acc = self.eng.broker.load()
        for sym, cost in (("SUNPHARMA", 2026.4), ("ASTERDM", 871.15)): self.eng.broker.buy(acc, sym, 8, cost)
        for t in acc["transactions"]: t["timestamp"] = "2026-12-16T09:48:00"
        self.eng.broker.save(acc)

    def at(self, hhmm): self.now = datetime.fromisoformat(f"2026-12-16T{hhmm}:00+05:30").timestamp()
    def hhmm(self): return f"{datetime.fromtimestamp(self.now, I.IST):%H:%M}"
    def price(self, sym): return self.SEEN[self.hhmm()][("SUNPHARMA", "ASTERDM").index(sym)]
    def held(self): return sorted(self.eng.broker.load()["holdings"])

    def see(self, hhmm):
        """One look, the way main() does it: (fresh FYERS prices, {stock: price he used})."""
        self.at(hhmm)
        got = self.fyers.refresh(["SUNPHARMA", "ASTERDM"]); rep = self.eng.run_cycle()
        return got, {d["symbol"]: d["price"] for d in rep.decisions}, rep

    def test_replay_of_the_freeze_he_sees_and_sells_at_real_prices(self):
        self.assertEqual(self.see("12:08")[:2], (2, {"SUNPHARMA": 2057.4, "ASTERDM": 879.95}))
        for t in ("12:13", "12:33", "14:33"):
            got, used, _ = self.see(t)
            self.assertEqual((got, used), (0, dict(zip(("SUNPHARMA", "ASTERDM"), self.SEEN[t]))), t)
        _, used, rep = self.see("15:13")
        self.assertEqual({d["symbol"]: (d["price"], d["executed_quantity"]) for d in rep.trades},
                         {"SUNPHARMA": (2074.6, 8), "ASTERDM": (874.6, 8)})
        self.assertEqual(self.held(), [])

    def test_the_stop_works_while_fyers_is_down(self):
        self.see("12:08")
        self.SEEN = dict(self.SEEN, **{"12:13": (1980.0, 879.0)})               # -2.3% on the public feed
        self.see("12:13"); self.assertEqual(self.held(), ["ASTERDM"])

    def test_a_missing_price_at_square_off_is_tried_at_every_look(self):
        self.see("12:08")
        self.public_up = lambda sym, t: sym == "SUNPHARMA" or t >= "15:23"       # ASTERDM has no price until 15:23
        _, _, rep = self.see("15:13"); self.assertEqual(self.held(), ["ASTERDM"])
        self.assertTrue([e for e in rep.errors if "ASTERDM is HELD but has no price" in e])
        self.see("15:18"); self.assertEqual(self.held(), ["ASTERDM"])
        self.see("15:23"); self.assertEqual(self.held(), [])

    def test_one_more_try_after_1528_and_then_he_stops(self):
        def sleep(s): self.now += s
        self.see("12:08")
        self.public_up = lambda sym, t: t >= "15:29"
        self.see("15:28"); self.assertEqual(len(self.held()), 2)
        I.last_tries(self.eng, self.fyers, self.clock, sleep)
        self.assertEqual((self.held(), self.hhmm()), ([], "15:29"))
        acc = self.eng.broker.load(); self.eng.broker.buy(acc, "SUNPHARMA", 1, 2000.0); self.eng.broker.save(acc)
        self.public_up = lambda sym, t: False; self.V._get_quote_cached.cache_clear(); self.N._price_cache.clear(); self.at("15:28")
        I.last_tries(self.eng, self.fyers, self.clock, sleep)
        self.assertEqual((self.held(), self.hhmm()), (["SUNPHARMA"], "15:29"))     # no price: still held, and it ends

    def test_the_limit_is_asked_about_twice_an_hour_not_every_look(self):
        self.see("12:08"); asked, sent = self.asked, self.fyers.sent
        for t in ("12:13", "12:33", "14:33"): self.see(t)
        self.assertEqual((self.asked - asked, self.fyers.sent - sent), (2, 2))      # 12:13 and 14:33

    def test_frozen_prices_are_shouted_about(self):
        f = self.fyers
        self.assertFalse(f.watch({"A": 1.0, "B": 2.0})); self.assertFalse(f.watch({"A": 1.0, "B": 2.0}))
        with self.assertLogs("tom", "ERROR") as logs: self.assertTrue(f.watch({"A": 1.0, "B": 2.0, "C": 9.0}))
        self.assertIn("ERROR: all 2 prices unchanged for 3 looks", logs.output[0])
        self.assertFalse(f.watch({"A": 1.0, "B": 2.1, "C": 9.0}))                  # one moved: not frozen
        self.assertFalse(f.watch({}))

    def test_look_feeds_the_alarm_with_the_prices_he_used(self):
        self.SEEN = {t: (2057.4, 879.95) for t in ("12:13", "12:18", "12:23")}
        with self.assertLogs("tom", "INFO") as logs:
            for t in self.SEEN: self.at(t); I.look(self.eng, self.fyers)
        text = "\n".join(logs.output)
        self.assertIn("FYERS prices: 0 fresh of 3", text)
        self.assertEqual(text.count("ERROR: all 2 prices unchanged for 3 looks"), 1)


class TomComesFirst(unittest.TestCase):
    def test_never_looks_at_the_same_minute_as_tom(self):
        t = datetime.fromisoformat("2026-12-16T09:26:10+05:30"); seen = []
        while t.hour < 16: t = I.next_look(t); seen.append(t)
        self.assertEqual(f"{seen[0]:%H:%M}", "09:28")
        self.assertFalse([x for x in seen if x.minute % 15 < 3])
        self.assertTrue(any(f"{x:%H:%M}" == "15:13" for x in seen) and any(f"{x:%H:%M}" == "15:28" for x in seen))

    def test_goes_quiet_for_an_hour_when_news_is_refused(self):
        import types
        calls, now = [], [datetime.fromisoformat("2026-12-16T10:03:00+05:30")]
        class Err(Exception): pass
        def fetch(x):
            calls.append(x)
            if x == "bad": raise Err("429")
            return "news"
        m = types.SimpleNamespace(fetch_news=fetch, NewsSourceError=Err)
        I.NewsYieldsToTom(m, lambda: now[0])
        self.assertEqual(m.fetch_news("a"), "news")
        for x in ("bad", "b", "c"): self.assertRaises(Err, m.fetch_news, x)
        self.assertEqual(calls, ["a", "bad"])
        now[0] += I.timedelta(minutes=61); self.assertEqual(m.fetch_news("d"), "news")
