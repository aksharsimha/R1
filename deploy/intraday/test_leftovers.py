"""LEFTOVERS (22 Dec 2026): Intraday TOM's notes speak his own terms; what he trades is unchanged.
Run inside his folder, next to test_intraday.py:  python -m unittest test_leftovers"""
import json
import os
import unittest
from unittest import mock

from tom import casebook
from tom.models import Action, Decision, DecisionPath
import test_intraday as T


class Falsifier(unittest.TestCase):
    def test_note_uses_his_minus_2_stop_and_the_same_day(self):
        f = casebook.falsifier_text(100.0)
        self.assertEqual((f["stop_below"], f["days"]), (98.0, 1))
        self.assertIn("-2%, his stop", f["text"]); self.assertNotIn("-5%", f["text"])

    def test_the_case_book_grades_are_untouched(self):
        self.assertEqual((casebook.STOP, casebook.HORIZON), (0.05, 5))

    def test_verdict_at_sale(self):
        import tempfile
        book = casebook.CaseBook(tempfile.mkdtemp())
        for price, path, want in ((97.9, "TRAILING_STOP", "proved wrong (sold)"), (99.0, "STOP_LOSS", "proved wrong (sold)"),
                                  (101.0, "TRAILING_STOP", "closed before the check")):
            rec = {"entered": "2026-12-22", "falsifier": casebook.falsifier_text(100.0)}
            book.falsifier_on_sale("X", rec, price, "2026-12-22", path)
            self.assertEqual(rec["falsifier"]["verdict"], want, (price, path))


class Engine(T.Stopclock):
    def state(self):
        with open(os.path.join(self.eng.data_dir, "state.json"), encoding="utf-8") as fh:
            return json.load(fh)

    def test_no_sale_dates_kept_when_the_rebuy_block_is_off(self):
        self.see("12:08")
        _, _, rep = self.see("15:13")
        self.assertEqual(len(rep.trades), 2)
        self.assertNotIn("exit_cooldown", self.state())

    def test_a_held_stock_is_not_called_deferred(self):
        buy = Decision(Action.BUY, DecisionPath.AGREED, 0.9, "test buy")
        with mock.patch.object(self.eng.tom, "decide", lambda *a, **k: buy), \
             mock.patch.object(self.eng, "_intraday_entry_ok", lambda *a, **k: (False, "price 1.00 is below today's open 2.00")):
            _, _, rep = self.see("12:08")
        why = {d["symbol"]: d["reason"] for d in rep.decisions}
        self.assertEqual(why["SUNPHARMA"], "Already holds it; he buys a stock at most once a day")
        self.assertEqual(rep.trades, [])
