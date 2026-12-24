"""Run inside his folder: python -m unittest test_day_tax"""
import unittest
from day_tax import summary

T = lambda day, kind, pnl, cost: {"timestamp": day + "T10:00:00+05:30", "type": kind, "realized_pnl": pnl, "costs": cost}


class DayTax(unittest.TestCase):
    def test_profit_pays_312_after_costs(self):
        s = summary({"transactions": [T("2026-12-16", "BUY", None, 20), T("2026-12-16", "SELL", 120, 20), T("2026-12-17", "BUY", None, 10), T("2026-12-17", "SELL", 130, 20)]}, "2026-12-17")
        self.assertAlmostEqual(s["net"], 180); self.assertAlmostEqual(s["after"], 180 * .688); self.assertAlmostEqual(s["day_net"], 100); self.assertAlmostEqual(s["day_after"], 68.8)

    def test_a_loss_pays_nothing_and_cancels_gains_of_the_same_year_only(self):
        a = {"transactions": [T("2027-03-30", "SELL", -100, 0), T("2027-04-02", "SELL", 100, 0)]}
        self.assertAlmostEqual(summary(a, "2027-04-02")["after"], -100 + 68.8)
        a["transactions"][0]["timestamp"] = "2027-04-01T10:00:00+05:30"
        self.assertAlmostEqual(summary(a, "2027-04-02")["after"], 0)

    def test_empty_account(self):
        self.assertEqual(summary({}, "2026-12-17")["after"], 0)
