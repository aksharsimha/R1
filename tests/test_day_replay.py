"""DAY REPLAY (24 Dec 2026): the recorder never raises, asks nothing new and writes the right rows; the replayer is
deterministic, repeats a recorded day exactly, and refuses live folders."""
import gzip
import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from tom import replay, replay_recorder
from tom.engine import PaperBroker, TomEngine
from tom.models import MarketSnapshot, NewsItem

IST = timezone(timedelta(hours=5, minutes=30))
DAY = datetime(2025, 6, 10, 9, 15, tzinfo=IST)            # a Tuesday, no NSE holiday nearby
REPO = os.path.dirname(os.path.dirname(os.path.abspath(replay.__file__)))
CLOSES = tuple(100.0 + 0.3 * i for i in range(70))
DATES = tuple((DAY - timedelta(days=100 - i)).date() for i in range(70))


def snap(sym, price, prev, at, news=()):
    return MarketSnapshot(sym, at, price, prev, CLOSES, tuple(news), 0.4, prior_dates=DATES)


def headline(text, s, at):
    return NewsItem(text, s, 0.8, at - timedelta(hours=2), "ensemble", (("deberta", s), ("finbert", s / 2)), 0.9)


class CountingMarket:
    """A fake market that counts every question it is asked; the look index picks the prices."""

    def __init__(self):
        self.look, self.calls, self.at = 0, {"is_open": 0, "snapshot": 0, "price": 0, "daily_closes": 0}, DAY

    def is_open(self, now):
        self.calls["is_open"] += 1
        return True

    def snapshot(self, symbol, now):
        self.calls["snapshot"] += 1
        if symbol == "BROKEN":
            raise ValueError("feed down")
        base = {"INFY": 100.0, "TCS": 300.0, "LOSER": 100.0}.get(symbol)
        if base is None:
            return None
        drop = 0.78 if symbol == "LOSER" else 1.0 + 0.004 * self.look       # LOSER sits far below its cost: stop-loss
        return snap(symbol, round(base * drop, 2), base, now, (headline(f"{symbol} wins order", 0.7, now),))

    def price(self, symbol):
        self.calls["price"] += 1
        return {"NIFTYBEES": 290.0 + self.look, "MON100": 300.0 - self.look}.get(symbol)

    def daily_closes(self, symbol):
        self.calls["daily_closes"] += 1
        return list(zip(DATES, CLOSES))


def make_live_dir(tmp):
    """A small TOM data folder: an account holding LOSER (bought at 100) and a watchlist."""
    data = os.path.join(tmp, "live", "data")
    os.makedirs(os.path.join(data, "users", "tom"))
    acct = {"cash": 60000.0, "starting_capital": 100000.0, "holdings": {
        "LOSER": {"quantity": 50.0, "average_cost": 100.0, "total_invested": 5000.0},
        "NIFTYBEES": {"quantity": 60.0, "average_cost": 290.0, "total_invested": 17400.0},
        "MON100": {"quantity": 60.0, "average_cost": 300.0, "total_invested": 18000.0}},
        "transactions": [], "watchlist": [], "sim_state": {"next_sip_date": None}, "metrics": {}}
    with open(os.path.join(data, "users", "tom", "virtual_trading.json"), "w") as fh:
        json.dump(acct, fh)
    with open(os.path.join(data, "state.json"), "w") as fh:
        json.dump({"watchlist": {"date": DAY.date().isoformat(), "symbols": ["INFY", "TCS", "BROKEN", "GONE"]}}, fh)
    return data


def run_live_day(data, record=True, looks=3):
    """Run a fake 3-look session the way the session loop does, optionally with the recorder."""
    market = CountingMarket()
    clock = {"t": DAY}
    engine = TomEngine(market, data_dir=data, clock=lambda: clock["t"], max_workers=4)
    rec = replay_recorder.install(engine) if record else None
    reports = []
    for i in range(looks):
        market.look, clock["t"] = i, DAY + timedelta(minutes=15 * i)
        report = engine.run_cycle()
        replay_recorder.end_look(rec, report)
        reports.append(report)
    return market, rec, reports


class RecorderTests(unittest.TestCase):
    def test_rows_are_written_and_snapshots_rebuild_exactly(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = make_live_dir(tmp)
            _m, rec, _r = run_live_day(data)
            self.assertIsNotNone(rec)
            path = os.path.join(data, "replay", DAY.date().isoformat() + ".jsonl.gz")
            rows, bad = replay.read_rows(path)
            self.assertEqual(bad, 0)
            kinds = {r["k"] for r in rows}
            self.assertTrue({"start", "look", "watch", "snap", "hist", "news", "price", "report"} <= kinds, kinds)
            start = [r for r in rows if r["k"] == "start"]
            self.assertEqual(len(start), 1)
            self.assertIn("users/tom/virtual_trading.json", start[0]["files"])
            self.assertEqual(sum(1 for r in rows if r["k"] == "hist"), 1)      # one history, stored once
            self.assertEqual(sum(1 for r in rows if r["k"] == "report"), 3)
            day = replay.load_day(path)
            self.assertIn("feed down", day["snaps"][(DAY.isoformat(), "BROKEN")]["error"])
            m = replay.ReplayMarket(day, MarketSnapshot, NewsItem)
            m.look = (DAY + timedelta(minutes=15)).isoformat()
            market = CountingMarket()
            market.look = 1
            original = market.snapshot("INFY", DAY + timedelta(minutes=15))
            self.assertEqual(m.snapshot("INFY", None), original)              # every field, news included
            self.assertLess(os.path.getsize(path), 20000)

    def test_recorder_asks_nothing_new_and_changes_no_decision(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = make_live_dir(os.path.join(tmp, "a")), make_live_dir(os.path.join(tmp, "b"))
            m1, _rec, r1 = run_live_day(a, record=True)
            m2, none, r2 = run_live_day(b, record=False)
            self.assertIsNone(none)
            self.assertEqual(m1.calls, m2.calls)                               # zero extra feed requests
            strip = lambda reps: [[{k: v for k, v in d.items()} for d in r.decisions] for r in reps]
            self.assertEqual(strip(r1), strip(r2))
            self.assertTrue(any(d["executed_quantity"] for r in r1 for d in r.decisions))   # the stop-loss sold

    def test_no_network_during_a_recorded_session(self):
        def boom(*_a, **_k):
            raise AssertionError("the recorder touched the network")
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(socket.socket, "connect", boom), mock.patch.object(socket, "create_connection", boom):
            data = make_live_dir(tmp)
            _m, rec, _r = run_live_day(data, looks=1)
            self.assertEqual(rec.errors, 0)

    def test_recorder_errors_are_swallowed(self):
        with tempfile.TemporaryDirectory() as tmp:
            blocker = os.path.join(tmp, "not_a_dir")
            with open(blocker, "w") as fh:
                fh.write("x")
            rec = replay_recorder.DayRecorder(blocker)                        # tom_data is a file: every write fails
            inner = CountingMarket()
            market = replay_recorder.RecordingMarket(inner, rec)
            self.assertTrue(market.is_open(DAY))
            s = market.snapshot("INFY", DAY)
            self.assertEqual(s, inner.snapshot("INFY", DAY))
            with self.assertRaises(ValueError):                               # the feed's own error still reaches the engine
                market.snapshot("BROKEN", DAY)
            rec.on_snapshot("X", DAY, object())                               # garbage in: logged, not raised
            rec.end_look(None)
            self.assertGreater(rec.errors, 0)
            self.assertEqual(market.price("NIFTYBEES"), 290.0)

    def test_off_switches(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = make_live_dir(tmp)
            os.makedirs(os.path.join(data, "replay"))
            open(os.path.join(data, "replay", "OFF"), "w").close()
            _m, rec, _r = run_live_day(data, looks=1)
            self.assertIsNone(rec)
            with mock.patch.dict(os.environ, {"TOM_REPLAY_RECORD": "0"}):
                self.assertFalse(replay_recorder.recording_enabled(tmp))
            self.assertTrue(replay_recorder.recording_enabled(tmp))

    def test_a_block_cut_off_by_a_crash_keeps_the_earlier_looks(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = make_live_dir(tmp)
            run_live_day(data, looks=2)
            path = os.path.join(data, "replay", DAY.date().isoformat() + ".jsonl.gz")
            with open(path, "ab") as fh:
                fh.write(gzip.compress(b'{"k":"look","t":"x"}\n' * 50)[:40])  # half a block
            rows, _bad = replay.read_rows(path)
            self.assertEqual(sum(1 for r in rows if r["k"] == "report"), 2)

    def test_a_broken_block_in_the_middle_keeps_the_later_looks(self):
        """REVIEW 24 Dec: a half-written block (full disk, crash) must not hide the looks the recorder appended after it."""
        with tempfile.TemporaryDirectory() as tmp:
            data = make_live_dir(tmp)
            run_live_day(data, looks=2)
            path = os.path.join(data, "replay", DAY.date().isoformat() + ".jsonl.gz")
            with open(path, "ab") as fh:
                fh.write(gzip.compress(b'{"k":"look","t":"x"}\n' * 50)[:40])  # half a block
                fh.write(gzip.compress(b'{"k":"report","t":"later","decisions":[]}\n'))
            rows, bad = replay.read_rows(path)
            self.assertEqual(sum(1 for r in rows if r["k"] == "report"), 3)
            self.assertGreaterEqual(bad, 1)


class ReplayerTests(unittest.TestCase):
    def _day_file(self, tmp):
        data = make_live_dir(tmp)
        run_live_day(data)
        return os.path.join(data, "replay", DAY.date().isoformat() + ".jsonl.gz")

    def test_same_day_same_code_twice_gives_the_same_report_and_matches_live(self):
        with tempfile.TemporaryDirectory() as tmp:
            day = self._day_file(tmp)
            r1 = replay.run(day, [("A", REPO)], out=os.path.join(tmp, "out1"))
            r2 = replay.run(day, [("A", REPO)], out=os.path.join(tmp, "out2"))
            with open(os.path.join(r1["out"], "report.json"), "rb") as f1, open(os.path.join(r2["out"], "report.json"), "rb") as f2:
                self.assertEqual(f1.read(), f2.read())
            v = r1["codes"][0]["vs_live"]
            self.assertGreater(v["compared"], 0)
            self.assertEqual(v["differ"], 0, v["rows"])
            self.assertEqual(v["compared"], v["same_action"])
            self.assertTrue(r1["codes"][0]["trades"])                          # the stop-loss sale is replayed
            self.assertIsNotNone(r1["codes"][0]["money"]["end"]["after_sale_costs_and_tax"])

    def test_two_code_folders_give_a_diff(self):
        with tempfile.TemporaryDirectory() as tmp:
            day = self._day_file(tmp)
            rep = replay.run(day, [("A", REPO), ("B", REPO)], out=os.path.join(tmp, "out"))
            self.assertEqual(rep["a_vs_b"]["differ"], 0)
            self.assertEqual(rep["a_vs_b"]["money_effect"]["after_sale_costs_and_tax"], 0.0)
            self.assertTrue(os.path.exists(os.path.join(rep["out"], "report.md")))

    def test_refuses_live_folders(self):
        with tempfile.TemporaryDirectory() as tmp:
            for bad in (os.path.join(tmp, "tom_data", "x"), os.path.join(tmp, "tom_backups", "y"),
                        os.path.join(os.path.expanduser("~"), "tom", "anything"),
                        os.path.join(os.path.expanduser("~"), "tom_intraday", "z"),
                        os.path.join(REPO, "replay_out")):
                with self.assertRaises(PermissionError, msg=bad):
                    replay.assert_safe_out(bad, [REPO])
            busy = os.path.join(tmp, "busy")
            os.makedirs(busy)
            open(os.path.join(busy, "f"), "w").close()
            with self.assertRaises(PermissionError):
                replay.assert_safe_out(busy)
            with self.assertRaises(PermissionError):
                replay.assert_safe_file(os.path.join(tmp, "tom_data", "day.jsonl.gz"))
            self.assertTrue(replay.assert_safe_out(os.path.join(tmp, "fresh")))

    def test_worker_switches_the_network_off(self):
        code = ("import importlib.util,socket,sys;"
                "s=importlib.util.spec_from_file_location('r',sys.argv[1]);m=importlib.util.module_from_spec(s);"
                "s.loader.exec_module(m);m._block_network()\n"
                "try:\n socket.create_connection(('127.0.0.1',9));print('OPEN')\n"
                "except OSError as e:\n print('BLOCKED' if 'switched off' in str(e) else 'OTHER')")
        out = subprocess.run([sys.executable, "-c", code, replay.__file__], capture_output=True, text=True)
        self.assertEqual(out.stdout.strip(), "BLOCKED", out.stderr)


if __name__ == "__main__":
    unittest.main()
