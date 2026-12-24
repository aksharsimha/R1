"""Group 1 of the 15 Dec 2026 review: honest grades, honest counting, ratings, Minds gate (EARLYBELL, ONEDAY)."""
import os, sys, tempfile, unittest
from datetime import date, datetime, timedelta, timezone
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_gapfix import Fixed, Market, UP, engine, own
from tom.minds import MindsBook, gated_votes_by_symbol
from tom.portfolio_brain import HoleRules, root_cause
from tom.ratings import rating_phrase_sentiment as rate
from tom.reviewer import Reviewer
from tom.risk_guard import Position, RiskGuard
from tom.settings import RiskLimits
IST = timezone(timedelta(hours=5, minutes=30))
MON, TUE, WED, NEXT_MON = date(2026, 12, 7), date(2026, 12, 8), date(2026, 12, 9), date(2026, 12, 14)


def rec(sym="A", day=MON, price=100.0, **k):
    return {"id": sym, "symbol": sym, "decided_at": f"{day}T09:15:00+05:30", "price": price, "outcomes": {}, "loss_category": None,
            "decision": {"action": "BUY", "path": "AGREED", "confidence": .7}, "execution": None, **k}


class HonestGrades(unittest.TestCase):
    def book(self, tmp, *records):
        r = Reviewer(tmp); r._rewrite(records); return r

    def test_todays_unfinished_bar_is_never_the_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = self.book(tmp, rec()); early = [(MON, 101.0), (TUE, 90.0)]                  # Tuesday 09:15: "today" is still moving
            self.assertEqual(r.fill_outcomes(lambda s: early, TUE), 0)
            done = [(MON, 101.0), (TUE, 104.0), (WED, 80.0)]
            self.assertEqual(r.fill_outcomes(lambda s: done, WED), 1)
            self.assertEqual(r.records()[0]["outcomes"], {"1": 0.04})

    def test_no_history_is_fetched_for_a_day_that_is_not_over(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = self.book(tmp, rec()); asked = []
            r.fill_outcomes(lambda s: asked.append(s) or [], TUE); self.assertEqual(asked, [])

    def test_weekend_review_sees_fridays_close(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = self.book(tmp, rec(day=date(2026, 12, 4)))                                    # 5 sessions later: Fri 11 Dec
            r.fill_outcomes(lambda s: [(date(2026, 12, 7), 101.0), (date(2026, 12, 11), 110.0)], date(2026, 12, 12))
            self.assertEqual(r.records()[0]["outcomes"], {"1": 0.01, "5": 0.1})

    def test_unbelievable_move_is_not_graded(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = self.book(tmp, rec(price=2830.79)); r.fill_outcomes(lambda s: [(TUE, 1060.0)], WED); self.assertEqual(r.records()[0]["outcomes"], {})

    def test_regrade_replaces_wrong_grades_and_touches_nothing_else(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = rec(outcomes={"1": -0.05}, loss_category="bad_luck", note="keep me"); gone = rec("B", outcomes={"1": 0.5})
            r = self.book(tmp, old, gone); r.regrade(lambda s: [(TUE, 102.0)] if s == "A" else [], WED); a, b = r.records()
            self.assertEqual(a["outcomes"], {"1": 0.02}); self.assertEqual(b["outcomes"], {})           # unreadable: no grade, not a wrong one
            same = lambda x: {k: v for k, v in x.items() if k not in ("outcomes", "loss_category")}
            self.assertEqual((same(a), same(b)), (same(old), same(gone)))

    def test_minds_the_same(self):
        with tempfile.TemporaryDirectory() as tmp:
            b = MindsBook(tmp); m = {"mind": "M", "symbol": "A", "decided_at": f"{MON}T08:50:00+05:30", "base_price": 100.0, "direction": "UP",
                                     "confidence": .6, "horizon_days": 1, "outcome": -0.1, "correct": False}
            b._rewrite([m]); b.regrade(lambda s: [(MON, 90.0), (TUE, 103.0)], TUE); self.assertIsNone(b.records()[0]["outcome"])
            b.fill_outcomes(lambda s: [(MON, 90.0), (TUE, 103.0)], WED); self.assertEqual((b.records()[0]["outcome"], b.records()[0]["correct"]), (0.03, True))

    def test_grading_waits_until_the_market_is_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            e, m, _ = engine(tmp, "2026-12-15T10:00:00"); calls = []
            e.reviewer.fill_outcomes = e.casebook.grade = lambda *a: calls.append(1) or 0
            e.run_cycle(); self.assertEqual(calls, []); m.is_open = lambda now: False; e.run_cycle(); self.assertEqual(calls, [1, 1])


class Ratings(unittest.TestCase):
    def test_price_recaps_are_not_ratings(self):
        for t in ("Bajaj Finance falls Wednesday, still outperforms market", "Bharti Airtel rises Thursday, underperforms market",
                  "Stock surges 8% on Monday, outperforms sector"):
            self.assertEqual(rate(t), 0.0, t)                       # counts as no news, not handed to the models
        for t in ("Strong buying in IT stocks lifts Nifty", "Infosys completes IT system upgrade"):
            self.assertIsNone(rate(t), t)

    def test_real_ratings_still_count(self):
        for t, sign in (("Kitex Garments Ltd is Rated Strong Sell", -1), ("CLSA maintains Outperform on ITC", 1), ("Downgraded from Strong Buy to Hold", -1),
                        ("Brokerage downgrades Infosys to Underperform", -1), ("Infosys upgraded to Strong Buy", 1), ("Jefferies: Underperform, target cut", -1)):
            self.assertGreater((rate(t) or 0) * sign, 0, t)


class MindsGate(unittest.TestCase):
    def vote(self, ups, downs):
        ops = [{"mind": f"M{i}", "symbol": "A", "decided_at": "2026-12-16T08:55", "direction": "UP" if i < ups else "DOWN", "confidence": .2 + .1 * i} for i in range(ups + downs)]
        R = HoleRules(); return gated_votes_by_symbol(ops, "2026-12-16", R.minds_min_agree, R.minds_max_spread)

    def test_four_of_seven_is_enough(self):
        self.assertIn("A", self.vote(4, 0)); self.assertNotIn("A", self.vote(3, 3)); self.assertIn("A", self.vote(0, 4))


class Notes(unittest.TestCase):
    def test_trailing_stop_note_tells_the_truth(self):
        pos = Position(10, 100.0, 120.0); g = RiskGuard(RiskLimits())
        why = g.trailing_reason("A", 95.0, pos); self.assertNotIn("R-13", why); self.assertIn("-5.0%", why)
        self.assertEqual(root_cause("TRAILING_STOP", why), "trailing stop, gain given back")
        self.assertEqual(root_cause("TRAILING_STOP", g.trailing_reason("A", 112.0, Position(10, 100.0, 141.0))), "profit protected")


if __name__ == "__main__":
    unittest.main()
