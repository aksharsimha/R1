"""Group 2 (review of 15 Dec 2026, built 23 Dec): SPLITSTOP (a split must not fire the stop) and HISTGAP (no decision on a broken history).
The first test of each class fails on today's live engine and passes with the fix; the 'still' tests pass on both (nothing safe was lost)."""
import json, os, sys, tempfile, unittest
from datetime import date, datetime, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_gapfix import Market, days_before, engine, own
from tom.models import MarketSnapshot
from tom.portfolio_brain import HoleRules

RULES = HoleRules(max_daily_swing_pct=99, max_avg_corr=9)
FLAT = (100.0,) * 80
BUY = ("BUY", 0.7, 0.8)


class SplitMarket(Market):
    """Like the test market, but the exchange's previous close and the history's last day can be set per stock."""
    def __init__(self):
        super().__init__(); self.prev, self.lag = {}, {}
    def snapshot(self, s, now):
        if s not in self.px: return None
        c = self.closes.get(s, FLAT)
        end = now.date() - timedelta(days=self.lag.get(s, 0))
        return MarketSnapshot(s, now, self.px[s], self.prev.get(s, c[-1]), c, (), 0.0, prior_dates=days_before(end, len(c)))


class Desk(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        self.e, _, self.clock = engine(t.name, "2026-12-21T10:00:00", RULES, universe=("AAA", "BBB", "CCC"))
        self.m = self.e.market = SplitMarket()

    def look(self, when):
        self.clock["now"] = datetime.fromisoformat(when + "+05:30")
        return self.e.run_cycle()

    def held(self): return {s: h["quantity"] for s, h in self.e.broker.load()["holdings"].items()}


class SplitStop(Desk):
    def test_a_split_does_not_fire_the_stop(self):
        own(self.e, "AAA", 10, 100.0, "2026-12-14"); self.m.px["AAA"] = 100.0
        self.look("2026-12-21T10:00:00")                                  # he sees it at 100
        self.m.px["AAA"], self.m.prev["AAA"], self.m.closes["AAA"] = 50.5, 50.0, (50.0,) * 80   # 1:2 split: the exchange restated yesterday
        r = self.look("2026-12-22T10:00:00")
        self.assertEqual(self.held(), {"AAA": 10.0})                      # not sold at "-49%"
        self.assertTrue(any(x.startswith("ALARM: AAA is FROZEN") for x in r.errors), r.errors)
        self.assertEqual([d for d in r.decisions if d["symbol"] == "AAA"], [])
        r = self.look("2026-12-22T10:15:00")                              # still frozen, still loud
        self.assertTrue(any("AAA is FROZEN" in x for x in r.errors)); self.assertEqual(self.held(), {"AAA": 10.0})

    def test_a_split_the_exchange_did_not_restate_is_caught_the_next_day(self):
        # NSE's own daily file keeps the OLD previous close on the ex-date (BAJFINANCE 16 Jun 2025: previous close 9,331, close 938).
        # Then the 20% price guard gives no price that day, and the next day the previous close is the new low price.
        own(self.e, "AAA", 10, 100.0, "2026-12-14"); self.m.px["AAA"] = 100.0
        self.look("2026-12-18T10:00:00")
        del self.m.px["AAA"]; self.look("2026-12-21T10:00:00")              # ex-date: no price (the guard)
        self.m.px["AAA"], self.m.prev["AAA"], self.m.closes["AAA"] = 50.5, 50.0, (100.0,) * 79 + (50.0,)
        r = self.look("2026-12-22T10:00:00")
        self.assertEqual(self.held(), {"AAA": 10.0}); self.assertTrue(any("AAA is FROZEN" in x for x in r.errors))

    def test_a_person_fixing_the_shares_ends_the_freeze(self):
        self.test_a_split_does_not_fire_the_stop()
        a = self.e.broker.load(); a["holdings"]["AAA"].update(quantity=20.0, average_cost=50.0); self.e.broker.save(a)
        r = self.look("2026-12-22T10:30:00")
        self.assertFalse(any("FROZEN" in x for x in r.errors)); self.assertTrue(any("no longer frozen" in x for x in r.notices))
        self.assertEqual(self.held(), {"AAA": 20.0})

    def test_frozen_stock_keeps_its_value_so_other_buys_still_happen(self):
        own(self.e, "AAA", 400, 100.0, "2026-12-14"); self.m.px["AAA"] = 100.0
        self.look("2026-12-21T10:00:00")
        self.m.px.update(AAA=50.5, BBB=100.0); self.m.prev["AAA"], self.m.closes["AAA"] = 50.0, (50.0,) * 80
        self.e.classical.say["BBB"] = BUY
        self.look("2026-12-22T10:00:00")
        self.assertIn("BBB", self.held())                                 # the 2% brake didn't see a fake 20% loss

    def test_still_a_real_crash_fires_the_stop(self):
        own(self.e, "AAA", 10, 100.0, "2026-12-14"); self.m.px["AAA"] = 100.0
        self.look("2026-12-21T10:00:00")
        self.m.px["AAA"] = 84.0                                           # the exchange's previous close is still 100: a real fall (84, not 80: 80 is the 20% lower circuit, where BANDBLIND rightly refuses a fill)
        r = self.look("2026-12-22T10:00:00")
        self.assertEqual(self.held(), {}); self.assertFalse(any("FROZEN" in x for x in r.errors))

    def test_still_a_crash_seen_long_ago_is_not_frozen(self):
        own(self.e, "AAA", 10, 100.0, "2026-12-01"); self.m.px["AAA"] = 100.0
        self.look("2026-12-07T10:00:00")
        self.m.px["AAA"], self.m.prev["AAA"] = 50.0, 52.0                # 11 trading days later: too old to call it a split
        self.look("2026-12-22T10:00:00")
        self.assertEqual(self.held(), {})


class HistGap(Desk):
    def test_no_buy_on_a_history_missing_its_last_day(self):
        self.m.px.update(AAA=100.0, BBB=100.0, CCC=100.0); self.m.lag["BBB"] = 1       # BBB's bars end a day early
        for s in ("AAA", "BBB", "CCC"): self.e.classical.say[s] = BUY
        r = self.look("2026-12-22T10:00:00")
        self.assertNotIn("BBB", self.held()); self.assertIn("AAA", self.held())
        self.assertTrue(any("No decision on BBB" in n for n in r.notices), r.notices)

    def test_no_decision_while_the_history_does_not_know_about_a_split(self):
        self.m.px.update(AAA=100.0, BBB=50.5, CCC=100.0); self.m.prev["BBB"] = 50.0      # restated by the exchange, history still at 100
        for s in ("AAA", "BBB", "CCC"): self.e.classical.say[s] = BUY
        r = self.look("2026-12-22T10:00:00")
        self.assertNotIn("BBB", self.held()); self.assertTrue(any("a split or bonus the history doesn't know" in n for n in r.notices))

    def test_no_decision_while_the_history_holds_an_unadjusted_split(self):
        self.m.px.update(AAA=100.0, BBB=50.5, CCC=100.0); self.m.closes["BBB"] = (100.0,) * 70 + (50.0,) * 10
        self.e.classical.say["BBB"] = BUY                                  # alone, so no other check happens to stop it
        self.look("2026-12-22T10:00:00")
        self.assertNotIn("BBB", self.held())

    def test_still_the_stop_watches_a_stock_with_a_broken_history(self):
        own(self.e, "BBB", 10, 100.0, "2026-12-14")
        self.m.px.update(AAA=100.0, BBB=84.0, CCC=100.0); self.m.lag["BBB"] = 1
        self.look("2026-12-22T10:00:00")
        self.assertNotIn("BBB", self.held())

    def test_still_one_odd_bar_does_not_stall_everyone(self):
        self.m.px.update(AAA=100.0, BBB=100.0, CCC=100.0); self.m.lag.update(AAA=1, BBB=1)   # CCC alone is a day ahead
        for s in ("AAA", "BBB", "CCC"): self.e.classical.say[s] = BUY
        self.look("2026-12-22T10:00:00")
        self.assertIn("AAA", self.held())


if __name__ == "__main__":
    unittest.main()
