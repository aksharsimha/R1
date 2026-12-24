"""CRASHMUTE + WIDETICK (Akshar's ok, 23 Dec 2026). Run in ~/tom: python -m unittest tests.test_crashmute_widetick"""
import unittest

from tom import engine as e
from tom.models import Action


class CrashMute(unittest.TestCase):
    def test_real_split_and_bonus_ratios_still_count(self):
        for r in (0.5, 0.495, 0.4, 1 / 3, 0.25, 0.2, 0.1, 0.51):
            self.assertTrue(e._looks_like_split(r), r)

    def test_a_crash_to_another_level_is_not_a_split(self):
        for r in (0.55, 0.45, 0.58, 0.3, 0.15):
            self.assertFalse(e._looks_like_split(r), r)


class WideTick(unittest.TestCase):
    def test_cheap_stock_uses_a_one_paisa_zone(self):
        self.assertEqual(e._circuit_band(12.0, 10.0, Action.BUY), 20.0)            # exactly on the 20% band
        self.assertIsNone(e._circuit_band(11.96, 10.0, Action.BUY))                # 4 paise short: tradable (was "on the band")
        self.assertEqual(e._circuit_band(11.99, 10.0, Action.BUY), 20.0)           # 1 paisa: rounding, still the band

    def test_dear_stock_keeps_the_five_paise_zone(self):
        self.assertEqual(e._circuit_band(1199.95, 1000.0, Action.SELL), None)
        self.assertEqual(e._circuit_band(800.04, 1000.0, Action.SELL), 20.0)


if __name__ == "__main__":
    unittest.main()
