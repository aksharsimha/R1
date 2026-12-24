"""The 15 Dec 2026 review fixes: Minds' stocks, written reasons, sell checks, lessons, tax, stop in the case book."""
import json, os, sys, tempfile, unittest
from datetime import date, datetime, timedelta, timezone
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tom import reasons, tax
from tom.casebook import CaseBook, falsifier_text
from tom.engine import DEFAULT_UNIVERSE, PaperBroker, TomEngine
from tom.models import Action, LensView, MarketSnapshot, NewsItem
from tom.portfolio_brain import HoleRules
from tom.settings import RiskLimits
from tom.costs import trade_costs
IST = timezone(timedelta(hours=5, minutes=30))
UP = tuple(100 * 1.002 ** i for i in range(80))


def days_before(d, n):
    out = []
    while len(out) < n:
        d -= timedelta(days=1)
        if d.weekday() < 5: out.append(d)
    return tuple(reversed(out))


class Market:
    def __init__(self): self.px, self.closes, self.news = {}, {}, {}
    def is_open(self, now): return True
    def price(self, s): return self.px.get(s)
    def daily_closes(self, s): return []
    def snapshot(self, s, now):
        if s not in self.px: return None
        c = self.closes.get(s, UP)
        return MarketSnapshot(s, now, self.px[s], c[-1], c, tuple(self.news.get(s, ())), 0.0, prior_dates=days_before(now.date(), len(c)))


class Fixed:
    def __init__(self, name): self.name, self.say = name, {}
    def evaluate(self, snap, settings):
        a, score, conf = self.say.get(snap.symbol, ("HOLD", 0.0, 0.0))
        return LensView(self.name, Action(a), score, conf, ("test",))


def engine(tmp, t, holes=None, **kw):
    m = Market(); clock = {"now": datetime.fromisoformat(t + "+05:30")}
    e = TomEngine(m, data_dir=tmp, plan=None, clock=lambda: clock["now"], max_workers=1, holes=holes, **kw)
    e.classical, e.behavioural = Fixed("classical"), Fixed("behavioural")
    return e, m, clock


def own(e, sym, qty, price, day, **meta):
    a = e.broker.load(); e.broker.buy(a, sym, qty, price); a["transactions"][-1]["timestamp"] = day + "T10:00:00+05:30"; e.broker.save(a)
    st = e.load_state(); st.setdefault("holdings_meta", {})[sym] = {"entered": day, "price": price, "kind": "trend", "reason": "t", **meta}
    json.dump(st, open(e._state_path, "w"))


class MindsStudyHisStocks(unittest.TestCase):
    def test_holdings_first_then_todays_watchlist_in_rank_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            e, m, _ = engine(tmp, "2026-12-16T08:50:00"); own(e, "CUPID", 5, 100.0, "2026-12-10")
            st = e.load_state(); st["watchlist"] = {"date": "2026-12-16", "symbols": ["ZZZ", "CUPID", "AAA"]}; json.dump(st, open(e._state_path, "w"))
            self.assertEqual(e._minds_symbols(e.clock()), ["CUPID", "ZZZ", "AAA"])
            st["watchlist"]["date"] = "2026-12-15"; json.dump(st, open(e._state_path, "w"))
            self.assertEqual(e._minds_symbols(e.clock()), ["CUPID", *DEFAULT_UNIVERSE])          # no list this morning

    def test_anchors_are_not_studied(self):
        with tempfile.TemporaryDirectory() as tmp:
            e = TomEngine(Market(), data_dir=tmp, clock=lambda: datetime(2026, 12, 16, 8, 50, tzinfo=IST))
            own(e, "MON100", 5, 100.0, "2026-12-10"); own(e, "NIFTYBEES", 5, 100.0, "2026-12-10")
            self.assertEqual(e._minds_symbols(e.clock()), list(DEFAULT_UNIVERSE))


class Reasons(unittest.TestCase):
    def test_write_down_and_check(self):
        why = reasons.write_down(UP[-1] * 1.02, UP, news=0.47)
        self.assertEqual(why["names"], ["TREND", "AVERAGES", "BREAKOUT", "NEWS"])
        self.assertEqual(reasons.check(why, UP[-1] * 1.02, UP, 0.1), [])
        self.assertEqual(reasons.check(why, why["level"] * 0.999, UP, -0.19), ["BREAKOUT", "NEWS"])
        self.assertEqual(reasons.check(why, why["level"], UP, None), [])                       # no news is not bad news

    def test_one_damaged_record_does_not_stop_the_others(self):
        with tempfile.TemporaryDirectory() as tmp:
            e, m, _ = engine(tmp, "2026-12-15T15:15:00"); own(e, "AAA", 50, 110.0, "2026-12-10"); own(e, "BBB", 50, 110.0, "2026-12-10")
            st = e.load_state(); st["holdings_meta"]["AAA"]["entered"] = "bad"; json.dump(st, open(e._state_path, "w"))
            m.px.update(AAA=110.0, BBB=110.0); e.run_cycle(); self.assertIn("reason_check", e.load_state()["holdings_meta"]["BBB"])

    def test_more_than_75_percent(self):
        for n, g, dead in ((4, 4, True), (4, 3, False), (3, 3, True), (3, 2, False), (2, 1, False), (1, 1, True), (0, 0, False)):
            self.assertEqual(reasons.theory_is_dead(list(range(n)), list(range(g)), 0.75), dead, (n, g))
        self.assertEqual(reasons.checkable({"names": ["TREND", "NEWS"]}, None), ["TREND"])     # no news: left out, not "gone"
        self.assertEqual(reasons.checkable({"names": ["TREND", "NEWS"]}, -0.3), ["TREND", "NEWS"])

    def _evening_then_morning(self, on=True, entered="2026-12-10", names=("TREND", "BREAKOUT"), morning="2026-12-16T09:15:00", **meta):
        with tempfile.TemporaryDirectory() as tmp:
            e, m, clock = engine(tmp, "2026-12-15T15:15:00", HoleRules(reason_exit=on))
            own(e, "AAA", 50, 118.0, entered, why={"names": list(names), "level": 118.0}, **meta); m.px["AAA"] = 110.0
            e.run_cycle(); chk = e.load_state()["holdings_meta"]["AAA"]["reason_check"]
            self.assertIn("AAA", e.broker.load()["holdings"])                                  # never sold at the check itself
            clock["now"] = datetime.fromisoformat(morning + "+05:30"); e.run_cycle(); j = e.reviewer.records()
            return chk, "AAA" in e.broker.load()["holdings"], j[-1]["decision"]["reason"] if j else ""

    def test_sells_the_next_morning_when_the_theory_is_dead(self):
        chk, still, why = self._evening_then_morning()
        self.assertEqual(chk["gone"], ["TREND", "BREAKOUT"]); self.assertFalse(still); self.assertIn("My theory is dead after 5 days and I'm -6.8%", why)

    def test_waits_72_hours(self):
        self.assertFalse(self._evening_then_morning(entered="2026-12-12")[1])                   # 3 days
        self.assertTrue(self._evening_then_morning(entered="2026-12-13")[1])                    # 2 days

    def test_keeps_it_when_a_reason_still_holds_or_the_rule_is_off(self):
        self.assertTrue(self._evening_then_morning(names=("TREND", "AVERAGES", "BREAKOUT"))[1])  # 2 of 3 gone
        self.assertTrue(self._evening_then_morning(on=False)[1])
        self.assertTrue(self._evening_then_morning(kind="bounce")[1])

    def test_a_stock_in_plus_is_never_sold_by_this_rule(self):
        for morning_price, kept in ((117.9, False), (118.0, True), (121.0, True)):            # bought at 118
            with tempfile.TemporaryDirectory() as tmp:
                e, m, clock = engine(tmp, "2026-12-15T15:15:00"); own(e, "AAA", 50, 118.0, "2026-12-10", why={"names": ["TREND"], "level": 118.0})
                m.px["AAA"] = 110.0; e.run_cycle(); m.px["AAA"] = morning_price
                clock["now"] = datetime(2026, 12, 16, 9, 15, tzinfo=IST); e.run_cycle()
                self.assertEqual("AAA" in e.broker.load()["holdings"], kept, morning_price)

    def test_only_mornings_and_only_a_fresh_check(self):
        self.assertTrue(self._evening_then_morning(morning="2026-12-16T13:00:00")[1])
        self.assertTrue(self._evening_then_morning(morning="2026-12-18T09:15:00")[1])

    def test_missing_price_history_is_never_a_lost_reason(self):
        for closes in ((), UP[:30]):
            with tempfile.TemporaryDirectory() as tmp:
                e, m, clock = engine(tmp, "2026-12-15T15:15:00")
                own(e, "GOOD", 50, 119.0, "2026-12-10", why={"names": ["TREND", "AVERAGES"], "level": 117.0}); own(e, "OLDER", 50, 119.0, "2026-12-10")
                m.px.update(GOOD=118.5, OLDER=118.5); m.closes.update(GOOD=closes, OLDER=closes); e.run_cycle()
                meta = e.load_state()["holdings_meta"]; self.assertNotIn("reason_check", meta["GOOD"]); self.assertNotIn("why", meta["OLDER"])
                m.closes.clear(); clock["now"] = datetime(2026, 12, 16, 9, 15, tzinfo=IST); e.run_cycle()
                self.assertEqual(sorted(e.broker.load()["holdings"]), ["GOOD", "OLDER"])
                clock["now"] = datetime(2026, 12, 16, 15, 15, tzinfo=IST); e.run_cycle()                       # history is back
                self.assertEqual(e.load_state()["holdings_meta"]["OLDER"]["why"]["names"], ["TREND", "AVERAGES", "BREAKOUT"])

    def test_a_buy_without_history_stores_no_half_reasons(self):
        with tempfile.TemporaryDirectory() as tmp:
            e, m, _ = engine(tmp, "2026-12-15T10:00:00", HoleRules(max_daily_swing_pct=99), universe=("NEW",)); m.px["NEW"] = 60.0; m.closes["NEW"] = UP[:30]
            e.classical.say["NEW"] = e.behavioural.say["NEW"] = ("BUY", 0.9, 0.9); e.run_cycle()
            rec = e.load_state()["holdings_meta"].get("NEW"); self.assertIsNotNone(rec, "the buy itself should happen"); self.assertNotIn("why", rec)

    def test_an_unreadable_journal_line_is_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            e, _, _ = engine(tmp, "2026-12-15T15:15:00"); e.reviewer.records = lambda: [{"symbol": "X", "decided_at": "2026-12-10T10:00", "decision": {"action": "BUY"},
                "execution": {"quantity": 1}, "classical": {"reasons": ["weighted sentiment ???"]}}]
            self.assertIsNone(e._news_when_bought("X", "2026-12-10"))

    def test_at_most_two_a_day(self):
        with tempfile.TemporaryDirectory() as tmp:
            e, m, clock = engine(tmp, "2026-12-15T15:15:00")
            for s in "ABCD": own(e, s, 20, 118.0, "2026-12-10", why={"names": ["TREND"], "level": 118.0}); m.px[s] = 110.0
            e.run_cycle(); clock["now"] = datetime(2026, 12, 16, 9, 15, tzinfo=IST); e.run_cycle(); self.assertEqual(len(e.broker.load()["holdings"]), 2)
            clock["now"] = datetime(2026, 12, 16, 9, 30, tzinfo=IST); e.run_cycle(); self.assertEqual(len(e.broker.load()["holdings"]), 2)

    def test_news_reason_of_an_older_holding_comes_from_his_journal(self):
        with tempfile.TemporaryDirectory() as tmp:
            e, m, _ = engine(tmp, "2026-12-15T15:15:00")
            row = {"symbol": "OLD", "decided_at": "2026-12-10T14:30:00+05:30", "decision": {"action": "BUY"}, "execution": {"quantity": 9},
                   "classical": {"reasons": ["3 recent events (6 headlines), weighted sentiment +0.47"]}}
            e.reviewer.records = lambda: [row]
            self.assertEqual(e._news_when_bought("OLD", "2026-12-10"), 0.47); self.assertIsNone(e._news_when_bought("OLD", "2026-12-11"))

    def test_reasons_of_an_older_holding_are_worked_out_from_before_the_buy(self):
        with tempfile.TemporaryDirectory() as tmp:
            e, m, _ = engine(tmp, "2026-12-15T15:15:00"); own(e, "OLD", 50, UP[-4] * 1.02, "2026-12-10"); m.px["OLD"] = 110.0
            e.run_cycle(); rec = e.load_state()["holdings_meta"]["OLD"]
            self.assertEqual(rec["why"]["names"], ["TREND", "AVERAGES", "BREAKOUT"]); self.assertTrue(rec["why"]["worked_out_later"])
            self.assertEqual(rec["reason_check"]["gone"], ["TREND", "BREAKOUT"])

    def test_a_real_buy_writes_its_reasons_down(self):
        with tempfile.TemporaryDirectory() as tmp:
            e, m, _ = engine(tmp, "2026-12-15T10:00:00", universe=("NEW",)); m.px["NEW"] = UP[-1] * 1.01
            e.classical.say["NEW"] = e.behavioural.say["NEW"] = ("BUY", 0.9, 0.9); e.run_cycle()
            self.assertEqual(e.load_state()["holdings_meta"]["NEW"]["why"]["names"], ["TREND", "AVERAGES", "BREAKOUT"])
            self.assertIn("-15%", e.load_state()["holdings_meta"]["NEW"]["falsifier"]["text"])


class SellsCheckTheBook(unittest.TestCase):
    def run_one(self, flag, price):
        with tempfile.TemporaryDirectory() as tmp:
            e, m, _ = engine(tmp, "2026-12-15T10:00:00", HoleRules(sell_needs_reason_gone=flag))
            own(e, "AAA", 50, 117.0, "2026-12-10", why={"names": ["TREND"], "level": 100.0}); m.px["AAA"] = price
            e.classical.say["AAA"] = e.behavioural.say["AAA"] = ("SELL", -0.9, 0.9)
            rep = e.run_cycle(); return rep.decisions[-1], "AAA" in e.broker.load()["holdings"]

    def test_the_note_is_always_written_and_the_gate_is_off_by_default(self):
        self.assertFalse(HoleRules().sell_needs_reason_gone or HoleRules().lessons_act); R = HoleRules()
        self.assertEqual((R.reason_exit, R.reason_exit_days, R.reason_exit_share), (True, 3, 0.75))                  # Akshar, 15 Dec 2026
        d, still = self.run_one(False, 118.0)
        self.assertFalse(still); self.assertIn("R-11 checks: all 1 reasons still hold", d["reason"]); self.assertIn("book: 1 stocks", d["reason"])

    def test_the_gate_waits_while_every_reason_holds(self):
        self.assertTrue(self.run_one(True, 118.0)[1]); self.assertFalse(self.run_one(True, 105.0)[1])


class Lessons(unittest.TestCase):
    def book(self, tmp, n, excess):
        cb = CaseBook(tmp)
        with open(cb.path, "w") as f:
            for i in range(n):
                f.write(json.dumps({"key": f"S{i}|d", "symbol": f"S{i}", "day": "2026-11-02", "price": 100, "confidence": .62, "path": "TIE_BREAK",
                                    "grade": {"right": excess > 0, "excess_pct": excess, "exit_day": "2026-11-10"}}) + "\n")
        return cb

    def test_needs_evidence_and_only_raises_the_bar(self):
        from tom.models import Decision, DecisionPath
        for n, excess, action in ((29, -3.0, "BUY"), (60, -3.0, "HOLD"), (60, 3.0, "BUY")):
            with tempfile.TemporaryDirectory() as tmp:
                e, _, _ = engine(tmp, "2026-12-15T10:00:00", HoleRules(lessons_act=True)); e.casebook = self.book(tmp, n, excess)
                d = e._apply_lesson(Decision(Action.BUY, DecisionPath.TIE_BREAK, 0.62, "x", 0.05), e.store.current().settings, e.clock())
                self.assertEqual(d.action.value, action, (n, excess))

    def test_never_reads_the_future(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self.book(tmp, 40, -1.0).lesson("TIE_BREAK", .62, date(2026, 11, 10))["n"], 0)


class Records(unittest.TestCase):
    def test_case_book_uses_the_live_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(TomEngine(Market(), data_dir=tmp, limits=RiskLimits(stop_loss_pct=12.0)).casebook.stop, 0.12)
        self.assertEqual(falsifier_text(100.0, 0.15)["stop_below"], 85.0)


class Ties(unittest.TestCase):
    def test_equal_points_never_depend_on_chance(self):
        from tom import stock_filter
        names = ["POLARIS", "TULIP", "GVPIL", "ROLTA"]
        for order in (names, names[::-1]):
            self.assertEqual([s.symbol for s in stock_filter.rank_pool({n: list(UP) for n in order}, 0.0)], sorted(names))


class Tax(unittest.TestCase):
    def tx(self, *rows): return [{"type": a, "symbol": s, "quantity": q, "price": p, "costs": 0.0, "timestamp": d + "T10:00:00+05:30"} for a, s, q, p, d in rows]

    def test_short_gain_loss_offset_and_new_year(self):
        t = lambda rows, day=date(2026, 12, 15): tax.estimate({"cash": 0.0, "holdings": {}, "transactions": self.tx(*rows)}, {}, day)["tax"]
        gain = [("BUY", "A", 10, 100, "2026-06-01"), ("SELL", "A", 10, 200, "2026-07-01")]
        self.assertEqual(t(gain), 208.0)
        self.assertEqual(t(gain + [("BUY", "B", 10, 100, "2026-06-01"), ("SELL", "B", 10, 50, "2026-08-01")]), 104.0)
        self.assertEqual(t(gain + [("BUY", "B", 10, 100, "2026-06-01"), ("SELL", "B", 10, 50, "2027-04-02")]), 208.0)
        self.assertEqual(t([("BUY", "A", 10, 100, "2025-01-01"), ("SELL", "A", 10, 200, "2026-07-01")]), 0.0)      # long, under the free limit
        self.assertEqual(t([("BUY", "MON100", 10, 100, "2026-06-01"), ("SELL", "MON100", 10, 200, "2026-07-01")]), 312.0)

    def test_a_damaged_trade_never_breaks_a_display(self):
        self.assertEqual(tax.due_on_sales({"transactions": [{"type": "BUY", "symbol": "A", "quantity": 1, "price": 1}]}, date(2026, 12, 15)), 0.0)

    def test_a_losing_account_owes_nothing_and_holdings_count(self):
        acct = {"cash": 1000.0, "holdings": {"A": {"quantity": 10, "average_cost": 100}}, "transactions": self.tx(("BUY", "A", 10, 100, "2026-12-01"))}
        lose, win = tax.estimate(acct, {"A": 90.0}, date(2026, 12, 15)), tax.estimate(acct, {"A": 150.0}, date(2026, 12, 15))
        self.assertEqual(lose["tax"], 0.0); self.assertEqual(win["value_now"], 2500.0)
        cost = trade_costs("A", "SELL", 10, 150.0)["total"]
        self.assertAlmostEqual(win["after_tax"], 2500 - cost - 0.208 * (500 - cost), places=1)


if __name__ == "__main__":
    unittest.main()
