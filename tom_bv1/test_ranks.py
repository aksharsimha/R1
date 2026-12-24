"""TOM-BV1 step 2 ranks. Run: python tom_bv1/test_ranks.py"""
import os, random, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ranks as R


def meeting(day, sym, r5, cls="HOLD", hhmm="09:15", minds=None, watch=None, rsi=None):
    return {"at": f"{day}T{hhmm}:00+05:30", "symbol": sym, "result": {"5": r5}, "classical": {"a": cls}, "mood": None,
            "news": {"sentiment": None}, "minds": minds or {}, "judge": None, "tom": None, "watch_list": watch, "rsi": rsi}


def days(n=25, per=40, seed=1, skill=0.02):
    """Fake meetings where the classical view's BUYs beat the day by `skill` (as a fraction)."""
    rnd = random.Random(seed); rows = []
    for d in range(n):
        for i in range(per):
            buy = i % 2 == 0
            rows.append(meeting(f"2026-12-{d + 1:02d}", f"S{i}", rnd.gauss(0, 0.01) + (skill if buy else 0), "BUY" if buy else "SELL"))
    return rows


class Ranks(unittest.TestCase):
    def test_edge_is_against_the_days_average_stock(self):
        rows = [meeting("2026-12-01", f"S{i}", 0.05 + i / 1000) for i in range(10)]
        e = {x["symbol"]: round(v, 6) for _d, x, v in R.edges(rows)}
        self.assertAlmostEqual(e["S0"], -0.45); self.assertAlmostEqual(e["S9"], 0.45)

    def test_first_look_a_day_and_no_funds(self):
        rows = [meeting("2026-12-01", f"S{i}", 0.0) for i in range(10)]
        rows += [meeting("2026-12-01", "S0", 0.9, hhmm="11:00"), meeting("2026-12-01", "NIFTYBEES", 0.9)]
        E = R.edges(rows); self.assertEqual(len(E), 10); self.assertTrue(all(v == 0 for _d, _x, v in E))

    def test_small_days_are_skipped(self):
        self.assertEqual(R.edges([meeting("2026-12-01", f"S{i}", 0.01) for i in range(9)]), [])

    def test_a_real_edge_earns_S_and_none_earns_nothing(self):
        self.assertEqual(R.ranks(days(skill=0.02))["Classical view"]["rank"], "S")
        self.assertNotEqual(R.ranks(days(skill=0.0))["Classical view"]["rank"], "S")   # no skill never reaches the house bar
        self.assertIn(R.ranks(days(n=30, skill=0.0))["Classical view"]["rank"], ("A", "B", "C"))
        self.assertEqual(R.ranks(days(skill=-0.02))["Classical view"]["rank"], "C")

    def test_too_little_is_unranked(self):
        self.assertEqual(R.ranks(days(n=4, skill=0.05))["Classical view"]["rank"], "unranked")

    def test_calls(self):
        c = R.calls(meeting("d", "X", 0, "BUY", minds={"Toto": ["UP", 0.3, 1], "Sundial": ["UNSURE", 0, None]}, watch=["ASM"], rsi=75))
        self.assertEqual(c, {"Classical view": 1, "Toto": 1, "NSE watch list": -1, "Overheated (RSI>70)": -1})


if __name__ == "__main__":
    unittest.main()
