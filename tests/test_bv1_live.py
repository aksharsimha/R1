"""TOM-BV1 inside live TOM. Run: python run_all_tests.py test_bv1_live"""
import json, os, tempfile, unittest
from types import SimpleNamespace as NS
from tom import bv1 as V
from tom.models import Action, Decision, DecisionPath


def size(a, c): return round(0.08 * c, 4) if a is Action.BUY else 1.0


def view(action, reasons=()): return NS(action=action, reasons=list(reasons), confidence=0.8, score=1.0)


class BV1Live(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(); self.b = V.BV1(self.d)

    def test_day_one_changes_nothing_but_the_note(self):
        d = Decision(Action.BUY, DecisionPath.AGREED, 0.72, "Both lenses say BUY", size(Action.BUY, 0.72))
        out = self.b.steer(d, "X", {"Classical view": 1}, False, 0.55, size, "2026-12-23T09:15:00+05:30")
        self.assertEqual((out.action, out.confidence, out.size_fraction), (Action.BUY, 0.72, d.size_fraction)); self.assertIn("BV1 50%", out.reason)

    def test_a_learned_brain_can_veto_and_lift(self):
        self.b.avg["Classical view|up"] = -2.0                                  # he has learned the classical BUY is wrong
        d = Decision(Action.BUY, DecisionPath.AGREED, 0.60, "Both lenses say BUY", 0.05)
        self.assertEqual(self.b.steer(d, "X", {"Classical view": 1}, False, 0.55, size, "t").action, Action.HOLD)
        self.b.avg["Classical view|up"] = 2.0
        v = Decision(Action.HOLD, DecisionPath.VETOED, 0.50, "Both lenses say BUY, but 50% confidence is below TOM's 55% bar")
        out = self.b.steer(v, "X", {"Classical view": 1}, False, 0.55, size, "t")
        self.assertEqual(out.action, Action.BUY); self.assertGreater(out.confidence, 0.55)

    def test_never_invents_a_trade_from_nothing(self):
        self.b.avg["Classical view|up"] = 5.0
        d = Decision(Action.HOLD, DecisionPath.NO_SIGNAL, 0.0, "Both lenses say hold")
        self.assertEqual(self.b.steer(d, "X", {"Classical view": 1}, False, 0.55, size, "t").action, Action.HOLD)

    def test_senses(self):
        snap = NS(news=[NS(sentiment=0.8, relevance=0.5), NS(sentiment=-0.9, relevance=0.0)])
        s = V.senses_of(view(Action.BUY), view(Action.SELL, ["RSI 79: overbought, the crowd is likely euphoric"]), snap,
                        {"Toto": "UP", "Sundial": "UNSURE", "Fake": "UP"})
        self.assertEqual(s, {"Classical view": 1, "Mood view": -1, "News readers": 1, "Toto": 1, "Overheated (RSI>70)": -1})

    def test_learns_from_journal_once_a_day_and_only_known_results(self):
        days = ["2026-12-01", "2026-12-02"]
        journal = [{"decided_at": f"{d}T09:15:00+05:30", "symbol": f"S{i}", "outcomes": ({"5": 0.02 if i % 2 else -0.02} if d == days[0] else {})}
                   for d in days for i in range(12)]
        for d in days:
            for i in range(12):
                self.b.steer(Decision(Action.HOLD, DecisionPath.NO_SIGNAL, 0.0, "x"), f"S{i}", {"Classical view": 1 if i % 2 else -1},
                             False, 0.55, size, f"{d}T09:15:00+05:30")
        self.assertEqual(self.b.learn(journal, "2026-12-08"), 12)               # day 2 has no 5-day result yet
        self.assertEqual(self.b.learn(journal, "2026-12-08"), 0)                # once a day
        self.assertGreater(self.b.w["Classical view|up"], 0)
        again = V.BV1(self.d); self.assertEqual(again.lessons, 12); self.assertEqual(again.learn(journal, "2026-12-09"), 0)   # no lesson twice

    def test_engine_falls_back_to_tom_if_bv1_breaks(self):
        from tom import engine as E
        eng = E.TomEngine.__new__(E.TomEngine); eng.bv1 = NS(steer=lambda *a, **k: 1 / 0); eng.tom = NS(_size=size)
        rule = Decision(Action.BUY, DecisionPath.AGREED, 0.7, "r", 0.05)
        snap = NS(news=(), market_change_pct=-0.2, taken_at=NS(isoformat=lambda: "t"))
        st = NS(normalised=lambda: NS(min_confidence=0.55))
        self.assertIs(eng._bv1_steer("X", snap, view(Action.BUY), view(Action.HOLD), rule, st, {}), rule)


if __name__ == "__main__":
    unittest.main()
