"""TOM-BV1's scribe. Run: python -m unittest tom_bv1/test_scribe.py (from R1)."""
import io, json, os, sys, tarfile, tempfile, unittest

HOME = tempfile.mkdtemp(); os.environ["EYES_HOME"] = HOME; os.environ["BV1_HOME"] = HOME
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scribe as S


def copy(journal, minds, sessions):
    """A fake hourly copy holding only what the scribe reads."""
    path = os.path.join(tempfile.mkdtemp(), "x.tgz")
    with tarfile.open(path, "w:gz") as t:
        for name, body in (("journal.jsonl", "\n".join(map(json.dumps, journal))), ("minds.jsonl", "\n".join(map(json.dumps, minds))),
                           ("nse_universe.json", json.dumps({"sessions": sessions, "symbols": {}}))):
            b = body.encode(); i = tarfile.TarInfo(f"tom/tom_data/{name}"); i.size = len(b); t.addfile(i, io.BytesIO(b))
    return path


ROW = {"id": "a1", "decided_at": "2026-12-22T10:45:00+05:30", "symbol": "PARAS", "price": 1642.0,
       "snapshot": {"day_change_pct": 1.7, "market_change_pct": -0.5, "news_available": True,
                    "news": [{"sentiment": 0.8, "relevance": 0.5}, {"sentiment": -0.4, "relevance": 0.0}]},
       "classical": {"action": "BUY", "score": 1.0, "confidence": 0.9, "reasons": ["Price +9.5% vs 20-day average"]},
       "behavioural": {"action": "SELL", "score": -1, "confidence": 0.75, "reasons": ["RSI 79: overbought"]},
       "decision": {"action": "BUY", "path": "DEBATE", "confidence": 0.78}, "debate": {"action": "BUY", "confidence": 0.78},
       "guard": {"reason": "Blocked: no room left under the cash limit"}, "execution": None, "outcomes": {"1": 0.012}}
MINDS = [{"decided_at": "2026-12-22T08:50:00+05:30", "symbol": "PARAS", "mind": "Toto", "direction": "UP", "confidence": 0.3, "reason": "2-day forecast +1.5%"},
         {"decided_at": "2026-12-22T13:00:00+05:30", "symbol": "PARAS", "mind": "Toto", "direction": "DOWN", "confidence": 0.4, "reason": "2-day forecast -2.0%"},
         {"decided_at": "2026-12-22T08:50:00+05:30", "symbol": "PARAS", "mind": "Sundial", "direction": "DOWN", "confidence": 0.2, "reason": "2-day forecast -0.9%"}]


class Scribe(unittest.TestCase):
    def run_once(self, rows, lists=lambda d: {"PARAS": ["ASM"]}):
        out = os.path.join(tempfile.mkdtemp(), "m.jsonl")
        n = S.write(copy(rows, MINDS, ["2026-12-19", "2026-12-21", "2026-12-22"]), lists=lists, out=out)
        return n, [json.loads(x) for x in open(out, encoding="utf-8")]

    def test_every_voice_on_one_line(self):
        n, (x,) = self.run_once([ROW])
        self.assertEqual(n, 1)
        self.assertEqual((x["classical"]["a"], x["mood"]["a"], x["judge"]["a"], x["tom"]["a"]), ("BUY", "SELL", "BUY", "BUY"))
        self.assertEqual((x["rsi"], x["vs20_pct"], x["news"]["n"], x["news"]["sentiment"]), (79.0, 9.5, 1, 0.8))
        self.assertEqual(x["guard"], "Blocked: no room left under the cash limit"); self.assertEqual(x["bought"], 0)
        self.assertEqual(x["watch_list"], ["ASM"]); self.assertEqual(x["result"], {"1": 0.012})

    def test_minds_seen_only_if_made_before_the_look(self):
        _, (x,) = self.run_once([ROW])
        self.assertEqual(x["minds"]["Toto"], ["UP", 0.3, 1.5])           # the 13:00 view came after the 10:45 look
        self.assertEqual((x["minds_up"], x["minds_down"]), (1, 1))

    def test_watch_list_is_the_evening_before(self):
        asked = []
        self.run_once([ROW], lists=lambda d: asked.append(d) or {})
        self.assertEqual(asked, ["2026-12-21"])

    def test_unknown_stays_unknown(self):
        old = dict(ROW, id="a0", decided_at="2026-12-10T10:45:00+05:30", outcomes={})
        _, (x,) = self.run_once([old], lists=lambda d: None)
        self.assertIsNone(x["official_news"]); self.assertIsNone(x["watch_list"]); self.assertEqual(x["result"], {})

    def test_official_news_counted_from_the_last_close(self):
        with open(os.path.join(HOME, "ann_2026-12-22.jsonl"), "w") as fh:
            for at, sym, matters in (("2026-12-22T09:00:00+05:30", "PARAS", True), ("2026-12-22T11:00:00+05:30", "PARAS", True),
                                     ("2026-12-22T09:10:00+05:30", "PARAS", False), ("2026-12-22T09:20:00+05:30", "HAL", True)):
                fh.write(json.dumps({"id": at + sym + str(matters), "at": at, "symbol": sym, "matters": matters}) + "\n")
        _, (x,) = self.run_once([ROW])
        self.assertEqual(x["official_news"], 1)                           # 11:00 is after the look; the rest don't matter or aren't his

    def test_rebuild_is_the_same_every_time(self):
        a = self.run_once([ROW])[1]; b = self.run_once([ROW])[1]
        self.assertEqual(a, b)


if __name__ == "__main__":
    unittest.main()
