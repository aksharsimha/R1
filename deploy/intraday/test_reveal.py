"""The reveal list (Akshar, 22 Dec 2026). Run inside Intraday TOM's folder: python -m unittest test_reveal"""
import json
import os
import tempfile
import unittest
from datetime import datetime

import tom.intraday as I

TOP = [f"T{i}" for i in range(10)]
RES = [f"R{i}" for i in range(20)]


class FakeEng:
    def __init__(self, d):
        self._state_path = os.path.join(d, "state.json")

    def load_state(self):
        try:
            return json.load(open(self._state_path, encoding="utf-8"))
        except OSError:
            return {}

    def put(self, state):
        json.dump(state, open(self._state_path, "w", encoding="utf-8"))


class Clock:
    def __init__(self, hhmm):
        self.set(hhmm)

    def set(self, hhmm):
        self.t = datetime.fromisoformat(f"2026-12-23T{hhmm}:00+05:30")

    def __call__(self):
        return self.t


def q(price, chp, mkt=-0.5, **more):
    out = {"^NSEI": {"ltp": 1, "chp": mkt}}
    for s, (p, c) in more.items():
        out[s] = {"ltp": p, "chp": c}
    out.update({s: {"ltp": price, "chp": chp} for s in RES if s not in out})
    return out


class Reveal(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.eng = FakeEng(self.d)
        self.eng.put({"watchlist": {"date": "2026-12-23", "symbols": TOP + RES}})
        self.clock = Clock("09:28")
        self.r = I.RevealList(self.eng, self.clock)
        self.r.start()

    def wl(self):
        return self.eng.load_state()["watchlist"]["symbols"]

    def test_starts_with_ten_and_a_reserve_of_twenty(self):
        self.assertEqual(self.wl(), TOP)
        self.assertEqual(self.r.reserve(), RES)

    def test_nothing_revealed_before_0945_or_after_1400(self):
        for t in ("09:28", "09:33", "09:38"):
            self.clock.set(t); self.assertEqual(self.r.update(q(100, 0.0, R1=(105, 3.0))), [])
        self.clock.set("14:03")
        self.assertEqual(self.r.update(q(100, 0.0, R1=(105, 3.0))), [])

    def test_one_spike_is_not_enough(self):
        self.clock.set("09:28"); self.r.update(q(100, 0.0, R1=(100, 0.0)))
        self.clock.set("09:48"); self.assertEqual(self.r.update(q(100, 0.0, R1=(103, 3.0))), [])
        self.clock.set("09:53"); self.assertEqual(self.r.update(q(100, 0.0, R1=(103.5, 3.5))), ["R1"])
        self.assertEqual(self.wl(), TOP + ["R1"])
        self.assertNotIn("R1", self.r.reserve())

    def test_at_most_two_a_look_strongest_first(self):
        hot = {f"R{i}": (100 + i, 1.0 + i) for i in range(1, 6)}
        self.clock.set("09:48"); self.r.update(q(100, 0.0, **hot))
        self.clock.set("09:53"); self.assertEqual(self.r.update(q(100, 0.0, **hot)), ["R5", "R4"])

    def test_ladder_three_by_1030(self):
        hot = {f"R{i}": (100, 2.0 + i) for i in range(1, 8)}
        got = []
        for t in ("09:48", "09:53", "09:58", "10:03", "10:08"):
            self.clock.set(t); got += self.r.update(q(100, 0.0, **hot))
        self.assertEqual(len(got), 3)
        self.clock.set("10:33"); got += self.r.update(q(100, 0.0, **hot))
        self.assertEqual(len(got), 5)

    def test_weak_names_stay_hidden(self):
        cases = {"R1": (100, 0.8),       # up only 0.8%
                 "R2": (100, 1.2)}       # up 1.2% but NIFTY is up 0.5: only 0.7 better
        self.clock.set("09:48"); self.r.update(q(100, 0.0, mkt=0.5, **cases))
        self.clock.set("09:53"); self.assertEqual(self.r.update(q(100, 0.0, mkt=0.5, **cases)), [])
        # R3: strong on the day, but well off its high today
        self.clock.set("09:58"); self.r.update(q(100, 0.0, R3=(110, 5.0)))
        self.clock.set("10:03"); self.r.update(q(100, 0.0, R3=(108, 3.0)))
        self.clock.set("10:08"); self.assertEqual(self.r.update(q(100, 0.0, R3=(108, 3.0))), [])

    def test_below_first_price_today_is_hidden(self):
        self.clock.set("09:28"); self.r.update(q(100, 0.0, R1=(200, 4.0)))
        self.clock.set("09:48"); self.r.update(q(100, 0.0, R1=(190, 1.5)))
        self.clock.set("09:53"); self.assertEqual(self.r.update(q(100, 0.0, R1=(190, 1.5))), [])

    def test_engine_gets_the_whole_days_open_and_high(self):
        self.clock.set("09:28"); self.r.update(q(100, 0.0, R1=(100, 0.5)))
        self.clock.set("09:48"); self.r.update(q(100, 0.0, R1=(103, 2.0)))
        self.clock.set("09:53"); self.r.update(q(100, 0.0, R1=(103.2, 2.2)))
        bar = self.eng.load_state()["intraday"]["bars"]["R1"]
        self.assertEqual(bar, {"open": 100, "high": 103.2})

    def test_missing_price_breaks_the_streak(self):
        self.clock.set("09:48"); self.r.update(q(100, 0.0, R1=(103, 3.0)))
        self.clock.set("09:53"); self.r.update(q(100, 0.0, R1=(None, None)))
        self.clock.set("09:58"); self.assertEqual(self.r.update(q(100, 0.0, R1=(103, 3.0))), [])

    def test_restart_keeps_what_was_revealed(self):
        self.clock.set("09:48"); self.r.update(q(100, 0.0, R1=(103, 3.0)))
        self.clock.set("09:53"); self.r.update(q(100, 0.0, R1=(103, 3.0)))
        s = self.eng.load_state(); s["watchlist"] = {"date": "2026-12-23", "symbols": TOP + RES}; self.eng.put(s)
        self.r.start()                                     # the morning filter ran again after a restart
        self.assertEqual(self.wl(), TOP + ["R1"])

    def test_old_ranking_means_no_reserve(self):
        self.eng.put({"watchlist": {"date": "2026-12-22", "symbols": TOP + RES}})
        self.r.start()
        self.assertEqual(self.r.reserve(), [])
        self.assertEqual(self.r.update(q(100, 3.0)), [])

    def test_reserve_rides_in_the_same_single_request(self):
        import time, types
        sent = []
        feed = types.SimpleNamespace(data_ws=None, REST_QUOTE_TTL=5, ticks={})

        def rest(cfg, token, syms):
            sent.append(list(syms)); feed.ticks.update({x: time.time() for x in syms})
        feed._rest_quotes = rest

        def get_quotes(ts):
            ts = list(ts)
            for i in range(0, len(ts), 50):
                feed._rest_quotes(None, None, ts[i:i + 50])
            return {t: {"ts": feed.ticks[t], "ltp": 1.0, "chp": 0.0} for t in ts}
        feed.get_quotes = get_quotes
        f = I.SharedFyers(feed)
        f.refresh(TOP + ["H1", "H2", "H3", "H4", "H5"] + self.r.reserve())
        self.assertEqual((len(sent), f.sent), (1, 1))
        self.assertIn("R0", f.last); self.assertIn("^NSEI", f.last)

    def test_settings_are_as_agreed(self):
        self.assertEqual((I.WATCH, I.POOL, I.REVEAL_LADDER[-1][1], I.REVEAL_PER_LOOK, I.REVEAL_STREAK), (10, 30, 10, 2, 2))
        self.assertEqual((I.MAX_BUYS_A_DAY, I.POSITION_PCT, I.TARGET_PCT), (5, 18.0, 3.0))     # trading rules untouched


if __name__ == "__main__":
    unittest.main()
