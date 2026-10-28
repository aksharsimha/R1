"""prediction_engine.adjust_forecast — bias and sentiment are applied after the
(cached) model fit, so they must reproduce what live_forecast computes."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import prediction_engine as pe

BASE = {"base": 100000.0, "pred_ret": 0.002, "dvol_port": 0.01, "p_big_move_pct": 5,
        "var95": 1645.0, "per_stock": []}


class TestAdjustForecast(unittest.TestCase):
    def test_no_adjustment(self):
        fc = pe.adjust_forecast(BASE)
        self.assertAlmostEqual(fc["center"], 100200.0)
        self.assertAlmostEqual(fc["range1_low"], 99200.0)
        self.assertAlmostEqual(fc["range2_high"], 100200.0 + 1960.0)

    def test_bias_and_capped_sentiment(self):
        fc = pe.adjust_forecast(BASE, bias=-150.0, sentiment=0.9)  # tilt caps at 0.4%
        self.assertAlmostEqual(fc["center"], 100000 * (1 + 0.002 + 0.004) - 150.0)
        self.assertEqual(fc["bias_applied"], -150.0)

    def test_does_not_mutate_cached_base(self):
        pe.adjust_forecast(BASE, bias=500.0)
        self.assertNotIn("center", BASE)

    def test_errors_pass_through(self):
        self.assertEqual(pe.adjust_forecast({"error": "x"}), {"error": "x"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
