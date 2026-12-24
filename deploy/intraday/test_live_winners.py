"""Live winners + save-a-slot (Akshar, 23 Dec 2026). Run inside Intraday TOM's folder: python -m unittest test_live_winners"""
import json
import os
import tempfile
import unittest
from datetime import datetime

import tom.intraday as I
from tom.risk_guard import PortfolioView, Position


def at(hhmm, day="2026-12-24"):
    return datetime.fromisoformat(f"{day}T{hhmm}:00+05:30")


class Clock:
    def __init__(self, hhmm):
        self.t = at(hhmm)

    def __call__(self):
        return self.t


class Broker:
    def __init__(self, holdings=None):
        self.h = holdings or {}

    def load(self):
        return {"holdings": self.h}


class Src:
    def __init__(self, known, risky=()):
        self.k, self.r = known, set(risky)

    def latest_rows(self):
        return {s: (100.0, 1.0, 1.0) for s in self.k}

    def restricted(self):
        return self.r


class FakeEng:
    def __init__(self, d, known=None, risky=()):
        self._state_path = os.path.join(d, "state.json")
        self.broker = Broker()
        self.universe_source = Src(known, risky) if known is not None else None

    def load_state(self):
        try:
            return json.load(open(self._state_path, encoding="utf-8"))
        except OSError:
            return {}

    def put(self, state):
        json.dump(state, open(self._state_path, "w", encoding="utf-8"))


def row(sym, chp, ltp=200.0, turnover="100.00 Cr", ca="-", series="EQ", op=None, hi=None):
    prev = ltp / (1 + chp / 100.0)
    return {"symbol": sym, "series": series, "ltp": ltp, "prev_price": prev, "perChange": chp,
            "open_price": op if op is not None else prev, "high_price": hi if hi is not None else ltp,
            "turnover": turnover, "ca_ex_dt": ca}


def nse(*rows, lst="allSec"):
    return {lst: {"data": list(rows)}}


class SaveASlot(unittest.TestCase):
    def guard(self, hhmm, bought=()):
        return I.IntradayGuard(I.LIMITS, None, lambda: at(hhmm), lambda: list(bought))

    def view(self):
        return PortfolioView(100_000.0, {}, {}, 100_000.0)

    def test_ladder(self):
        from datetime import time
        self.assertEqual([I.buys_allowed_by(time(*t)) for t in ((9, 45), (10, 30), (10, 31), (12, 0), (12, 1), (14, 30))],
                         [2, 2, 4, 4, 5, 5])

    def test_23_dec_would_have_kept_three_slots(self):
        # 23 Dec: five buys at 09:48. Now the third is refused before 10:30 and allowed later.
        self.assertTrue(self.guard("09:58", "AB").check_buy("C", 100, 1, self.view()).approved is False)
        self.assertIn("saving a slot", self.guard("09:58", "AB").check_buy("C", 100, 1, self.view()).reason)
        self.assertTrue(self.guard("10:58", "AB").check_buy("KMEW", 100, 1, self.view()).approved)
        self.assertFalse(self.guard("11:30", "ABCD").check_buy("E", 100, 1, self.view()).approved)
        self.assertTrue(self.guard("12:05", "ABCD").check_buy("E", 100, 1, self.view()).approved)

    def test_five_is_still_the_most(self):
        self.assertFalse(self.guard("13:00", "ABCDE").check_buy("F", 100, 1, self.view()).approved)


class Winners(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def make(self, hhmm="10:03", known=("KMEW", "ETERNAL", "BOSCHLTD", "THIN", "PENNY", "JUMP", "ODD", "X1", "X2", "X3",
                                         "X4", "X5", "X6", "R0", "FLAG"), risky=(), pool=("R0",), answer=None, fail=False):
        eng = FakeEng(self.d, None if known is None else set(known), risky)
        eng.put({"watchlist": {"date": "2026-12-24", "symbols": ["T0", "T1"]},
                 "reveal": {"date": "2026-12-24", "pool": list(pool), "revealed": [], "streak": {}, "bars": {}}})
        clock = Clock(hhmm)
        reveal = I.RevealList(eng, clock)

        def fetch():
            if fail:
                raise ConnectionError("nse down")
            return answer or {}
        return eng, clock, I.LiveWinners(eng, reveal, fetch=fetch, clock=clock)

    def test_adds_strong_liquid_names_with_their_real_open_and_high(self):
        eng, _, w = self.make(answer=nse(row("ETERNAL", 4.2, op=190.0, hi=201.0), row("KMEW", 2.5)))
        self.assertEqual(w.scan(), ["ETERNAL", "KMEW"])
        r = eng.load_state()["reveal"]
        self.assertEqual(r["pool"], ["R0", "ETERNAL", "KMEW"])
        self.assertEqual(r["bars"]["ETERNAL"], {"open": 190.0, "high": 201.0})
        self.assertEqual(r["source"]["ETERNAL"], "live winners")

    def test_traps_are_refused(self):
        ans = nse(row("BOSCHLTD", -94.03, ltp=3270, ca="24-Dec-2026"),        # split day: the % is false
                  row("THIN", 5.0, turnover="48.63 L"),                       # Rs 0.49 crore traded
                  row("PENNY", 5.0, ltp=4.98),
                  row("JUMP", 20.0),                                          # circuit-sized
                  {**row("ODD", 3.0), "perChange": 9.0},                      # % disagrees with its own prices
                  row("NOTKNOWN", 3.0),
                  row("FLAG", 3.0),
                  row("KMEW", 0.5),                                           # not up enough
                  row("ETERNAL", 3.0, series="BE"))
        eng, _, w = self.make(answer=ans, risky=("FLAG",))
        self.assertEqual(w.scan(), [])
        self.assertEqual(eng.load_state()["reveal"]["pool"], ["R0"])

    def test_split_on_a_later_day_is_judged_normally(self):
        _, _, w = self.make(answer=nse(row("BOSCHLTD", 3.0, ca="05-Jun-2026")))
        self.assertEqual(w.scan(), ["BOSCHLTD"])

    def test_names_already_watched_held_or_waiting_are_skipped(self):
        eng, _, w = self.make(answer=nse(row("R0", 3.0), row("T0", 3.0), row("KMEW", 3.0), row("ETERNAL", 2.0)),
                              known=("R0", "T0", "KMEW", "ETERNAL"))
        eng.broker = Broker({"KMEW": {}})
        self.assertEqual(w.scan(), ["ETERNAL"])

    def test_at_most_five_a_scan_strongest_first_and_a_cap_on_the_reserve(self):
        ans = nse(*[row(f"X{i}", 1.5 + i) for i in range(1, 7)])
        _, _, w = self.make(answer=ans)
        self.assertEqual(w.scan(), ["X6", "X5", "X4", "X3", "X2"])
        eng, _, w = self.make(answer=ans, pool=[f"P{i}" for i in range(I.RESERVE_MAX - 2)])
        s = eng.load_state(); s["reveal"]["streak"] = {f"P{i}": 1 for i in range(I.RESERVE_MAX - 2)}; eng.put(s)
        self.assertEqual(len(w.scan()), 2)                     # everyone waiting is on a streak: nobody is pushed out

    def test_a_full_reserve_makes_room_from_the_cold_names(self):
        ans = nse(*[row(f"X{i}", 1.5 + i) for i in range(1, 7)])
        pool = [f"P{i}" for i in range(I.RESERVE_MAX)]
        eng, _, w = self.make(answer=ans, pool=pool)
        s = eng.load_state(); s["reveal"]["streak"] = {"P23": 1}; eng.put(s)   # the bottom name is hot: it stays
        self.assertEqual(len(w.scan()), 5)
        left = eng.load_state()["reveal"]["pool"]
        self.assertEqual(len(left), I.RESERVE_MAX)
        self.assertIn("P23", left)
        self.assertNotIn("P22", left)                          # the coldest from the bottom of the morning ranking go first
        self.assertIn("P0", left)

    def test_old_live_winners_leave_before_morning_names(self):
        eng, clock, w = self.make(answer=nse(*[row(f"X{i}", 1.5 + i) for i in range(1, 6)]),
                                  pool=[f"P{i}" for i in range(I.RESERVE_MAX - 5)])
        self.assertEqual(len(w.scan()), 5)                     # reserve now full
        w.fetch = lambda: nse(row("ETERNAL", 3.0))
        clock.t = at("10:20")
        self.assertEqual(w.scan(), ["ETERNAL"])
        left = eng.load_state()["reveal"]["pool"]
        self.assertNotIn("X5", left)                           # the oldest added, strongest-first = X5 went first
        self.assertIn("P18", left)

    def test_a_restart_keeps_live_winner_names(self):
        eng, clock, w = self.make(answer=nse(row("KMEW", 3.0)))
        w.scan()
        s = eng.load_state(); s["reveal"]["revealed"] = ["KMEW"]
        s["watchlist"] = {"date": "2026-12-24", "symbols": ["T0", "T1"] + ["R0"]}; eng.put(s)
        s = eng.load_state(); s["watchlist"] = {"date": "2026-12-24", "symbols": ["T0", "T1", "R0"]}; eng.put(s)
        I.RevealList(eng, clock).start()                       # restart: the morning ranking is rebuilt
        r = eng.load_state()["reveal"]
        self.assertIn("KMEW", r["pool"]); self.assertEqual(r["revealed"], ["KMEW"])

    def test_two_nse_failures_in_a_row_stop_scans_for_the_day(self):
        eng, clock, w = self.make(fail=True)
        with self.assertLogs("tom", "WARNING"):
            w.scan()
        clock.t = at("10:20")
        with self.assertLogs("tom", "WARNING"):
            w.scan()
        clock.t = at("10:40")
        self.assertFalse(w.due())

    def test_a_missing_nifty_price_keeps_the_streaks(self):
        eng, clock, w = self.make(answer=nse(row("KMEW", 3.0, ltp=750.0, op=740.0, hi=752.0)))
        w.scan()
        r = I.RevealList(eng, clock)
        good = {"^NSEI": {"ltp": 1, "chp": -0.3}, "KMEW": {"ltp": 751.0, "chp": 3.0}}
        r.update(good)
        clock.t = at("10:08")
        with self.assertLogs("tom", "WARNING"):
            self.assertEqual(r.update({"KMEW": {"ltp": 751.0, "chp": 3.0}}), [])
        self.assertEqual(eng.load_state()["reveal"]["streak"]["KMEW"], 1)
        clock.t = at("10:13")
        self.assertEqual(r.update(good), ["KMEW"])

    def test_a_restart_never_overfills_the_reserve_or_doubles_a_name(self):
        eng, clock, _ = self.make()
        morning = ["T0", "T1"] + [f"M{i}" for i in range(28)]
        added = [f"A{i}" for i in range(10)]
        eng.put({"watchlist": {"date": "2026-12-24", "symbols": morning},
                 "reveal": {"date": "2026-12-24", "pool": [f"M{i}" for i in range(8, 28)] + added,
                            "revealed": ["A0", "A0", "M8"], "source": {a: "live winners" for a in added},
                            "added_at": {a: f"2026-12-24T10:{i:02d}" for i, a in enumerate(added)}, "streak": {}, "bars": {}}})
        I.RevealList(eng, clock).start()
        st = eng.load_state()
        waiting = [s for s in st["reveal"]["pool"] if s not in st["reveal"]["revealed"]]
        self.assertLessEqual(len(waiting), I.RESERVE_MAX)
        self.assertEqual(st["reveal"]["revealed"].count("A0"), 1)
        self.assertEqual(len(st["watchlist"]["symbols"]), len(set(st["watchlist"]["symbols"])))
        self.assertIn("A0", st["reveal"]["pool"])              # a revealed name is never dropped
        self.assertNotIn("A1", st["reveal"]["pool"])           # the oldest waiting added names go first

    def test_a_refused_nse_request_is_retried_once_with_a_fresh_session(self):
        class Resp:
            def __init__(self, code):
                self.status_code = code
            def raise_for_status(self):
                if self.status_code >= 400:
                    raise ConnectionError(self.status_code)
            def json(self):
                return {"allSec": {"data": []}}
        calls = []
        class Sess:
            def __init__(self):
                self.headers = {}
            def get(self, url, params=None, timeout=None):
                calls.append(url)
                return Resp(403 if len([c for c in calls if "api" in c]) == 1 and "api" in url else 200)
        import requests
        real = requests.Session
        requests.Session = Sess
        try:
            I.LiveWinners._session = None
            self.assertEqual(I.LiveWinners._nse(), {"allSec": {"data": []}})
        finally:
            requests.Session = real
            I.LiveWinners._session = None
        self.assertEqual(len([c for c in calls if "api" in c]), 2)          # refused, then retried once
        self.assertIn("https://www.nseindia.com", calls)                     # home page visited before the retry

    def test_bars_still_move_on_a_look_without_nifty(self):
        eng, clock, w = self.make(answer=nse(row("KMEW", 3.0, ltp=750.0, op=740.0, hi=752.0)))
        w.scan()
        with self.assertLogs("tom", "WARNING"):
            I.RevealList(eng, clock).update({"KMEW": {"ltp": 760.0, "chp": 4.0}})
        self.assertEqual(eng.load_state()["reveal"]["bars"]["KMEW"]["high"], 760.0)

    def test_split_date_check_needs_no_locale(self):
        _, _, w = self.make(answer=nse(row("BOSCHLTD", 3.0, ca="24-DEC-2026")))
        self.assertEqual(w.scan(), [])
        self.assertEqual(w.cuts["action today"], 1)

    def test_every_15_minutes_inside_the_window_only(self):
        eng, clock, w = self.make("09:35", answer=nse(row("KMEW", 3.0)))
        self.assertEqual(w.scan(), [])                         # before 09:40
        clock.t = at("09:43"); self.assertEqual(w.scan(), ["KMEW"])
        clock.t = at("09:48"); self.assertFalse(w.due())
        clock.t = at("09:58"); self.assertTrue(w.due())
        clock.t = at("13:48"); w.last_scan = None; self.assertFalse(w.due())

    def test_nse_down_changes_nothing(self):
        eng, _, w = self.make(fail=True)
        with self.assertLogs("tom", "WARNING"):
            self.assertEqual(w.scan(), [])
        self.assertEqual(eng.load_state()["reveal"]["pool"], ["R0"])

    def test_no_reveal_list_today_no_scan(self):
        eng, _, w = self.make(answer=nse(row("KMEW", 3.0)))
        s = eng.load_state(); s["reveal"]["date"] = "2026-12-23"; eng.put(s)
        self.assertEqual(w.scan(), [])

    def test_an_added_name_still_must_prove_itself_before_it_is_traded(self):
        eng, clock, w = self.make(answer=nse(row("KMEW", 3.0, ltp=750.0, op=740.0, hi=752.0)))
        w.scan()
        r = I.RevealList(eng, clock)
        quotes = {"^NSEI": {"ltp": 1, "chp": -0.3}, "KMEW": {"ltp": 751.0, "chp": 3.0}, "R0": {"ltp": 1, "chp": 0}}
        self.assertEqual(r.update(quotes), [])                 # one strong look is not enough
        clock.t = at("10:08")
        self.assertEqual(r.update(quotes), ["KMEW"])           # two in a row: revealed, and now on his list
        self.assertIn("KMEW", eng.load_state()["watchlist"]["symbols"])
        self.assertEqual(eng.load_state()["intraday"]["bars"]["KMEW"]["open"], 740.0)

    def test_turnover_reader(self):
        self.assertEqual((I._crore("373.63 Cr"), I._crore("1,921.10 Cr"), I._crore("48.63 L"), I._crore("?")),
                         (373.63, 1921.10, 0.4863, 0.0))

    def test_no_universe_store_still_filters_the_traps(self):
        _, _, w = self.make(known=None, answer=nse(row("ANY", 3.0), row("THIN", 3.0, turnover="2.00 Cr")))
        self.assertEqual(w.scan(), ["ANY"])


if __name__ == "__main__":
    unittest.main()
