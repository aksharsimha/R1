"""BANDBLIND (23 Dec 2026): a stock stuck on its NSE circuit limit can't really be bought (upper) or sold (lower),
so the paper account must not fill it there either. Offline: fake market, fake broker, temp folders.

Run (next to a copy of the live tom/ package):  python -W ignore -m unittest -v test_bandblind"""
import os
import sys
import tempfile
import unittest
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tom.engine import IST, TomEngine
from tom.models import Action, DecisionPath, MarketSnapshot, NewsItem
from tom.portfolio_brain import HoleRules
from tom.reviewer import Reviewer
from tom.settings import RiskLimits, write_json_atomic

NOW = datetime(2025, 6, 10, 11, 0, tzinfo=IST)     # a Tuesday, the same fixed day the live tests use
OFF = HoleRules(enabled=False)
RISING = [90 + i * 0.4 for i in range(25)]


def snap(symbol, price, previous_close, closes=None, good_news=False):
    items = (NewsItem("headline", 0.9, 1.0, NOW), NewsItem("headline", 0.8, 1.0, NOW)) if good_news else ()
    closes = tuple(closes) if closes is not None else tuple(100.0 for _ in range(25))
    return MarketSnapshot(symbol, NOW, price, previous_close, closes, items, 0.0)


class FakeMarket:
    def __init__(self, snapshots):
        self.snapshots = snapshots

    def is_open(self, now):
        return True

    def snapshot(self, symbol, now):
        return self.snapshots.get(symbol)

    def daily_closes(self, symbol):
        return []

    def price(self, symbol):
        s = self.snapshots.get(symbol)
        return s.price if s else None


class FakeBroker:
    def __init__(self, cash=15_000.0, holdings=None):
        self.account = {"cash": cash, "holdings": holdings or {}, "transactions": []}

    def load(self):
        return self.account

    def save(self, account):
        pass

    def buy(self, account, symbol, quantity, price):
        account["cash"] -= quantity * price
        held = account["holdings"].setdefault(symbol, {"quantity": 0, "average_cost": price})
        held["quantity"] += quantity

    def sell(self, account, symbol, quantity, price):
        account["cash"] += quantity * price
        account["holdings"][symbol]["quantity"] -= quantity
        if account["holdings"][symbol]["quantity"] <= 0:
            del account["holdings"][symbol]


def run(snaps, broker, universe=("INFY",), **kw):
    with tempfile.TemporaryDirectory() as tmp:
        if "watchlist" in kw:
            write_json_atomic(os.path.join(tmp, "state.json"),
                              {"watchlist": {"date": NOW.date().isoformat(), "symbols": kw.pop("watchlist")}})
        engine = TomEngine(FakeMarket(snaps), data_dir=tmp, broker=broker, universe=universe,
                           clock=lambda: NOW, plan=None, **kw)
        report = engine.run_cycle()
        return report, [(r["symbol"], r["decision"]["action"], r["decision"]["path"]) for r in Reviewer(tmp).records()]


class CircuitBandRule(unittest.TestCase):
    """The rule itself: which side of which band blocks which order."""

    def test_bands(self):
        from tom.engine import _circuit_band     # not in the old engine: this test fails there
        self.assertEqual(_circuit_band(105.0, 100.0, Action.BUY), 5.0)
        self.assertEqual(_circuit_band(102.0, 100.0, Action.BUY), 2.0)
        self.assertEqual(_circuit_band(120.0, 100.0, Action.BUY), 20.0)
        self.assertEqual(_circuit_band(90.0, 100.0, Action.SELL), 10.0)
        self.assertEqual(_circuit_band(1104.95, 1052.35, Action.BUY), 5.0)   # one tick off the exact limit
        self.assertIsNone(_circuit_band(105.0, 100.0, Action.SELL))          # upper limit: selling is easy
        self.assertIsNone(_circuit_band(95.0, 100.0, Action.BUY))            # lower limit: buying is easy
        self.assertIsNone(_circuit_band(104.5, 100.0, Action.BUY))           # near but not on a band
        self.assertIsNone(_circuit_band(100.0, None, Action.BUY))            # no previous close: no check
        self.assertIsNone(_circuit_band(105.0, 100.0, Action.HOLD))


class PaperFills(unittest.TestCase):
    """End to end through run_cycle, as on the server."""

    def test_no_buy_on_the_upper_limit(self):
        broker = FakeBroker()
        report, _ = run({"INFY": snap("INFY", 102.0, 100.0, RISING, True)}, broker, holes=OFF)
        self.assertNotIn("INFY", broker.account["holdings"])
        self.assertTrue(any("BANDBLIND" in e for e in report.errors), report.errors)

    def test_buy_just_below_the_limit_still_fills(self):         # control: passes on old and live
        broker = FakeBroker()
        run({"INFY": snap("INFY", 101.9, 100.0, RISING, True)}, broker, holes=OFF)
        self.assertIn("INFY", broker.account["holdings"])

    def test_no_stop_loss_sale_on_the_lower_limit(self):
        broker = FakeBroker(holdings={"INFY": {"quantity": 10, "average_cost": 120.0}})
        report, _ = run({"INFY": snap("INFY", 98.0, 100.0)}, broker, holes=OFF)   # -18%: stop-loss wants out
        self.assertIn("INFY", broker.account["holdings"])
        self.assertTrue(any("BANDBLIND" in e and "lower" in e for e in report.errors), report.errors)

    def test_stop_loss_off_the_limit_still_sells(self):          # control: passes on old and live
        broker = FakeBroker(holdings={"INFY": {"quantity": 10, "average_cost": 120.0}})
        run({"INFY": snap("INFY", 97.9, 100.0)}, broker, holes=OFF)
        self.assertNotIn("INFY", broker.account["holdings"])

    def test_no_rotation_sale_for_a_newcomer_on_its_upper_limit(self):
        snaps = {"NEWX": snap("NEWX", 102.0, 100.0, RISING, True),
                 "OLDA": snap("OLDA", 99.0, 100.0), "OLDB": snap("OLDB", 100.0, 100.0)}
        broker = FakeBroker(holdings={"OLDA": {"quantity": 10, "average_cost": 100.0},
                                      "OLDB": {"quantity": 400, "average_cost": 100.0}})
        _, paths = run(snaps, broker, universe=("NEWX",), watchlist=["NEWX"], limits=RiskLimits(max_open_positions=2))
        self.assertIn("OLDA", broker.account["holdings"])          # the laggard is NOT sold for nothing
        self.assertNotIn("NEWX", broker.account["holdings"])
        self.assertNotIn(("OLDA", "SELL", DecisionPath.ROTATION.value), paths)

    def test_rotation_off_the_limit_still_happens(self):         # control: same set-up as the live rotation test
        snaps = {"NEWX": snap("NEWX", 100.3, 100.0, RISING, True),
                 "OLDA": snap("OLDA", 99.0, 100.0), "OLDB": snap("OLDB", 100.0, 100.0)}
        broker = FakeBroker(holdings={"OLDA": {"quantity": 10, "average_cost": 100.0},
                                      "OLDB": {"quantity": 400, "average_cost": 100.0}})
        run(snaps, broker, universe=("NEWX",), watchlist=["NEWX"], limits=RiskLimits(max_open_positions=2))
        self.assertNotIn("OLDA", broker.account["holdings"])
        self.assertIn("NEWX", broker.account["holdings"])


if __name__ == "__main__":
    unittest.main()
