"""Intraday rules A and B (Akshar, 24 Dec 2026). Run inside Intraday TOM's folder: python -m unittest test_rules_ab"""
import types
import unittest
from datetime import datetime

import tom.intraday as I
from tom.models import Action, LensView
from tom.risk_guard import PortfolioView


def snap(day, mkt, sym="BLS"):
    return types.SimpleNamespace(symbol=sym, day_change_pct=day, market_change_pct=mkt)


def mood(action):
    return lambda s, settings: LensView("behavioural", action, -0.5 if action is Action.SELL else 0.3, 0.7, ("RSI 78: crowd extreme",))


class RuleA(unittest.TestCase):
    def test_no_buy_at_the_0948_look(self):
        g = I.IntradayGuard(I.LIMITS, None, lambda: datetime.fromisoformat("2026-12-24T09:48:00+05:30"), lambda: [])
        v = g.check_buy("A", 100, 1, PortfolioView(100_000.0, {}, {}, 100_000.0))
        self.assertFalse(v.approved); self.assertIn("09:50", v.reason)
        g = I.IntradayGuard(I.LIMITS, None, lambda: datetime.fromisoformat("2026-12-24T09:53:00+05:30"), lambda: [])
        self.assertTrue(g.check_buy("A", 100, 1, PortfolioView(100_000.0, {}, {}, 100_000.0)).approved)


class RuleB(unittest.TestCase):
    def test_mood_sell_on_a_winner_is_no_view(self):
        v = I._mood_spares_winners(mood(Action.SELL))(snap(13.4, -0.1), None)
        self.assertIs(v.action, Action.HOLD); self.assertEqual(v.score, 0.0)
        self.assertIn("MOODFIGHT", v.reasons[0]); self.assertIn("RSI 78", v.reasons[1])

    def test_mood_sell_still_counts_on_a_stock_that_is_not_winning(self):
        for day, mkt in ((0.8, -0.5), (1.2, 0.5), (-2.0, -0.5)):      # up < 1%, or not 1 point better than NIFTY, or falling
            self.assertIs(I._mood_spares_winners(mood(Action.SELL))(snap(day, mkt), None).action, Action.SELL)

    def test_mood_buy_and_hold_are_untouched(self):
        self.assertIs(I._mood_spares_winners(mood(Action.BUY))(snap(5.0, 0.0), None).action, Action.BUY)
        self.assertIs(I._mood_spares_winners(mood(Action.HOLD))(snap(5.0, 0.0), None).action, Action.HOLD)

    def test_the_engine_uses_the_wrapped_lens(self):
        eng = types.SimpleNamespace(behavioural=types.SimpleNamespace(evaluate=mood(Action.SELL)))
        eng.behavioural.evaluate = I._mood_spares_winners(eng.behavioural.evaluate)
        self.assertIs(eng.behavioural.evaluate(snap(4.0, 0.2), None).action, Action.HOLD)
        import inspect
        self.assertIn("eng.behavioural.evaluate = _mood_spares_winners(eng.behavioural.evaluate)", inspect.getsource(I.build))


if __name__ == "__main__":
    unittest.main()
