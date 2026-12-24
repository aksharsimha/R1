"""SQUAREOFFLABEL (Akshar ok, 23 Dec 2026). Run inside Intraday TOM's folder: python -m unittest test_squareofflabel"""
import types
import unittest

import tom.intraday as I


class SquareOffLabel(unittest.TestCase):
    def rep(self, *decisions):
        return types.SimpleNamespace(decisions=[dict(d) for d in decisions])

    def test_square_off_is_named_on_the_log_line(self):
        r = I.screen_labels(self.rep({"symbol": "A", "price": 1.0, "path": "TRAILING_STOP",
                                      "reason": "Intraday square-off at 15:10: nothing is held overnight"}))
        self.assertEqual(r.decisions[0]["path"], "SQUARE_OFF")

    def test_a_real_trailing_stop_and_others_keep_their_label(self):
        r = I.screen_labels(self.rep({"symbol": "A", "price": 1.0, "path": "TRAILING_STOP", "reason": "Intraday target: up 3.1%"},
                                     {"symbol": "B", "price": 1.0, "path": "STOP_LOSS", "reason": "Stop-loss"}))
        self.assertEqual([d["path"] for d in r.decisions], ["TRAILING_STOP", "STOP_LOSS"])

    def test_look_uses_it(self):
        import inspect
        self.assertIn("rep = screen_labels(eng.run_cycle())", inspect.getsource(I.look))


if __name__ == "__main__":
    unittest.main()
