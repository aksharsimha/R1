"""TOM-BV1's daily exam. Run: python tom_bv1/test_exam.py"""
import os, sys, tempfile, unittest
os.environ["BV1_HOME"] = tempfile.mkdtemp(); os.environ["EYES_HOME"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import exam as X
from tom.settings import TomSettings

SES = [f"2026-{m:02d}-{d:02d}" for m in (10, 11, 12) for d in range(1, 29)]          # 84 made-up trading days
LIST_DAY = SES[60]


def m(sym, hhmm, day=LIST_DAY, cls="BUY", price=100.0):
    return {"at": f"{day}T{hhmm}:00+05:30", "symbol": sym, "price": price, "classical": {"a": cls}, "mood": None,
            "news": {"sentiment": None}, "minds": {}, "judge": None, "tom": {"a": "HOLD"}, "watch_list": [], "rsi": None, "result": {}}


def closes(n_syms=12, rise=0.0):
    """Stock k rises k*rise a day (so later stocks beat earlier ones)."""
    return {f"S{k}": {d: 100.0 * (1 + k * rise) ** i for i, d in enumerate(SES)} for k in range(n_syms)}


class Exam(unittest.TestCase):
    def test_the_list_is_the_first_look_without_funds(self):
        mins = [m("S0", "09:15"), m("NIFTYBEES", "09:15"), m("S1", "09:15"), m("S2", "09:30")]
        self.assertEqual(X.lists_from(mins), {LIST_DAY: ["S0", "S1"]})

    def test_morning_and_afternoon_sittings(self):
        mins = [m("S0", "09:15", cls="BUY"), m("S0", "12:45", cls="SELL"), m("S0", "13:00", cls="SELL"), m("S0", "13:15", cls="BUY")]
        self.assertEqual(X.sitting(mins, LIST_DAY, {"S0"}, "13:00")["S0"]["classical"]["a"], "SELL")
        self.assertEqual(X.sitting(mins, LIST_DAY, {"S0"}, "09:15")["S0"]["at"][11:16], "09:15")

    def test_results_count_trading_days_and_skip_unknown(self):
        c = {"A": {d: 100.0 + i for i, d in enumerate(SES)}}
        r = X.results("A", SES[-3], c["A"][SES[-3]], c, SES)
        self.assertEqual(set(r), {"1", "2"}); self.assertAlmostEqual(r["1"], (100.0 + 82) / (100.0 + 81) - 1, 6)

    def test_old_list_followed_for_10_days_with_fresh_answers(self):
        mins = [m(f"S{k}", "09:15") for k in range(12)]
        _L, rows = X.build(mins, closes(rise=0.001), SES, TomSettings())
        ages = sorted({r["age"] for r in rows if r["sitting"] == "close"})
        self.assertEqual(ages, list(range(11)))
        self.assertTrue(all(set(r["voices"]) <= {"Classical view", "Mood view", "Overheated (RSI>70)"} for r in rows if r["sitting"] == "close"))

    def test_edge_is_against_the_rest_of_the_list(self):
        mins = [m(f"S{k}", "09:15", price=100.0 * (1.001 * k + 1) ** 0) for k in range(12)]
        _L, rows = X.build(mins, closes(rise=0.001), SES, TomSettings())
        morning = {r["symbol"]: r["edge"]["5"] for r in rows if r["sitting"] == "morning"}
        self.assertLess(morning["S0"], 0); self.assertGreater(morning["S11"], 0)
        self.assertAlmostEqual(sum(morning.values()), 0, 2)      # edges are rounded to 4 places

    def test_too_short_a_history_gives_no_close_answer(self):
        c = {"A": {d: 100.0 for d in SES[:40]}}
        self.assertIsNone(X.close_view("A", SES[39], c, SES, TomSettings()))


class Fixes(unittest.TestCase):
    def test_split_is_not_a_crash(self):
        row = {SES[0]: 100.0, SES[1]: 102.0, SES[2]: 51.5, SES[3]: 52.0}
        adj = X.adjust_splits(row, SES)
        self.assertAlmostEqual(adj[SES[1]], 51.5, 3); self.assertEqual(adj[SES[3]], 52.0)   # the split day itself counts as flat

    def test_one_close_answer_per_stock_per_day(self):
        mins = [m(f"S{k}", "09:15") for k in range(12)] + [m(f"S{k}", "09:15", day=SES[61]) for k in range(12)]
        _L, rows = X.build(mins, closes(rise=0.001), SES, TomSettings())
        keys = [(r["ask_day"], r["symbol"]) for r in rows if r["sitting"] == "close"]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertTrue(any(len(r["lists"]) == 2 for r in rows if r["sitting"] == "close"))

    def test_settings_as_they_were_that_day(self):
        at = X.settings_by_day([{"changed_at": "", "settings": vars(TomSettings())},
                                {"changed_at": "2026-12-20T10:00", "settings": dict(vars(TomSettings()), min_confidence=0.6)}])
        self.assertEqual(at("2026-12-19").min_confidence, TomSettings().min_confidence); self.assertEqual(at("2026-12-21").min_confidence, 0.6)


if __name__ == "__main__":
    unittest.main()
