"""TOM-BV1 brain v1. Run: python tom_bv1/test_brain.py"""
import os, random, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import brain as B

SES = [f"2026-{m:02d}-{d:02d}" for m in (9, 10, 11, 12) for d in range(1, 29)]


def rows(days=40, per=30, seed=3, rule=lambda v, down: v.get("Classical view", 0) > 0, noise=0.0):
    """Fake exam answers: a stock beats its list when `rule` says so (flipped with chance `noise`)."""
    rnd = random.Random(seed); out = []
    for d in SES[:days]:
        down = rnd.random() < 0.5
        for i in range(per):
            v = {"Classical view": rnd.choice((1, -1)), "Mood view": rnd.choice((1, -1)), "Toto": rnd.choice((1, -1, 0))}
            beat = rule(v, down) != (rnd.random() < noise)
            out.append({"ask_day": d, "sitting": "morning", "symbol": f"S{i}", "market_pct": -0.5 if down else 0.5,
                        "voices": v, "edge": {"5": (1.0 if beat else -1.0) + rnd.gauss(0, 0.1)}})
    return out


class Brain(unittest.TestCase):
    def test_knows_nothing_at_birth(self):
        self.assertEqual(B.Brain().decide({"Classical view": 1}, False)[0:2], ("HOLD", 0.5))

    def test_learns_who_is_right(self):
        b, _g = B.replay(rows(noise=0.2), SES)
        self.assertGreater(b.w["Classical view|up"], 0.3); self.assertGreater(b.w["Classical view|down"], 0.3)
        self.assertLess(abs(b.w["Toto|up"]), 0.15)                    # a voice with no skill stays near zero

    def test_learns_situations(self):
        rule = lambda v, down: (v["Mood view"] > 0) == down                # mood right on down days, backwards on up days
        b, _g = B.replay(rows(rule=rule, noise=0.1), SES)
        self.assertGreater(b.w["Mood view|down"], 0.3); self.assertLess(b.w["Mood view|up"], -0.3)

    def test_no_peeking(self):
        _b, g = B.replay(rows(), SES)
        first_five = [p for d, p, _e, _t in g if d in SES[:5]]
        self.assertTrue(first_five and all(p == 0.5 for p in first_five))   # nothing graded yet in the first 5 days

    def test_the_sealed_judge(self):
        self.assertTrue(B.judge(B.replay(rows(noise=0.2), SES)[1])["pass"])
        self.assertFalse(B.judge(B.replay(rows(rule=lambda v, d: random.random() < 0.5), SES)[1])["pass"])

    def test_memory_needs_30_graded(self):
        b = B.Brain(); self.assertEqual(b.recall({"Classical view": 1}), 0.0)
        for i in range(30):
            b.learn(b.senses({"Classical view": 1}), False, 1)
        self.assertAlmostEqual(b.recall({"Classical view": 1}), 0.5)

    def test_socket(self):
        b = B.Brain(); b.w["Classical view|up"] = 3.0
        act, p, why = b.decide({"Classical view": 1}, False)
        self.assertEqual(act, "BUY"); self.assertGreater(p, 0.9); self.assertIn("Classical view for", why)
        self.assertEqual(b.decide({"Classical view": -1}, False)[0], "SELL")


class BrainV2(unittest.TestCase):
    def test_v2_still_learns_a_real_skill_and_passes(self):
        make = lambda: B.Brain(**B.V2)
        b, g = B.replay(rows(days=60, noise=0.2), SES, make)
        self.assertGreater(b.avg["Classical view|up"], 0.1); self.assertTrue(B.judge(g)["pass"])

    def test_v2_one_odd_week_moves_it_less_than_v1(self):
        flip = lambda v, down: v["Classical view"] > 0
        data = rows(days=40, rule=flip, noise=0.1)
        late = [dict(r, edge={"5": -r["edge"]["5"]}) for r in rows(days=45, rule=flip, noise=0.1, seed=9) if r["ask_day"] in SES[40:45]]
        v1 = B.replay(data + late, SES)[0]; v2 = B.replay(data + late, SES, lambda: B.Brain(**B.V2))[0]
        drop = lambda b, before: before - (b.avg if b.average else b.w)["Classical view|up"]
        v1b = B.replay(data, SES)[0].w["Classical view|up"]; v2b = B.replay(data, SES, lambda: B.Brain(**B.V2))[0].avg["Classical view|up"]
        self.assertLess(drop(v2, v2b) / max(v2b, 1e-9), drop(v1, v1b) / max(v1b, 1e-9))


class Fixes(unittest.TestCase):
    def test_days_of_equal_guesses_are_not_judged(self):
        g = [("d1", 0.5, float(i), None) for i in range(12)] + [("d2", i / 20, float(i), None) for i in range(12)]
        self.assertEqual(B.judge(g)["days"], 1)


if __name__ == "__main__":
    unittest.main()
