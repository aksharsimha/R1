"""HAIRLINE (Akshar's ok, 23 Dec 2026): a BUY at exactly the entry bar is not 'below' it. Run in ~/tom: python -m unittest tests.test_hairline"""
import inspect
import unittest

from tom import engine


class Hairline(unittest.TestCase):
    def test_float_noise_is_real(self):
        self.assertTrue(0.6 < 0.55 + 0.05)                     # the bug: 0.6 looked below 0.55 + 0.05
        self.assertFalse(round(0.6, 4) < round(0.55 + 0.05, 4))

    def test_the_entry_bar_compares_rounded_values(self):
        self.assertIn("round(decision.confidence, 4) < round(settings.min_confidence + self.brain.rules.entry_margin, 4)",
                      inspect.getsource(engine))


if __name__ == "__main__":
    unittest.main()
