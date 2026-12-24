"""Final-review follow-ups to MIXEDCLOCK / NIFTYZERO (23 Dec 2026). Run in ~/tom: python -m unittest tests.test_mixedclock_followup"""
import unittest
from datetime import date

from tom import casebook as cb


class Followup(unittest.TestCase):
    def test_base_says_which_one_it_used(self):
        bench = {date(2026, 12, 22): 290.0, date(2026, 12, 23): 290.7}
        self.assertEqual(cb.nifty_base_from(bench, date(2026, 12, 23), 0.0), (290.0, "decision"))
        self.assertEqual(cb.nifty_base_from(bench, date(2026, 12, 23), None), (290.7, "close"))
        gap = {date(2026, 12, 10): 280.0, date(2026, 12, 23): 290.7}
        self.assertEqual(cb.nifty_base_from(gap, date(2026, 12, 23), -0.4), (290.7, "close"))   # gap: the close, and says so
        self.assertEqual(cb.nifty_base_from({}, date(2026, 12, 23), 0.1), (None, None))


if __name__ == "__main__":
    unittest.main()
