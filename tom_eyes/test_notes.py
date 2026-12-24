"""python tom_eyes/test_notes.py   (no internet)"""
import os, sys, tempfile, unittest
from datetime import date, datetime, timedelta
os.environ["EYES_HOME"] = tempfile.mkdtemp(); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import json, numpy as np, eyes as E, notes as N
def sessions(end, n=70):
    d, out = date.fromisoformat(end), []
    while len(out) < n:
        if d.weekday() < 5: out.append(d.isoformat())
        d -= timedelta(1)
    return out[::-1]
g = np.random.default_rng(1); SES = sessions("2026-12-22"); UNI = {"sessions": SES, "symbols": {f"S{i}": {s: [100 + float(x), 1e5, 900.0 + i] for s, x in zip(SES, np.cumsum(g.normal(0, .5, 70)))} for i in range(40)}}
MEM = (g.normal(size=(300, 6)) * .02, g.normal(.01, .1, 300)); AT = "2026-12-22T10:03:01+05:30"
def buy(s="S1", at=AT): return {"type": "BUY", "timestamp": at, "symbol": s, "price": 100.0}
def rec(up=0.5, s="S1", buys=None): return {"live": dict(buys=buys or [buy(s)], uni=UNI, journal={(s, AT[:16]): {"snapshot": {"day_change_pct": up, "market_change_pct": 0.0}}})}
LOOKS = {"2026-12-21": "2026-12-21T21:00:00+05:30", "2026-12-22": "2026-12-22T18:00:00+05:30"}; NOW = datetime(2026, 12, 22, 18, 0, tzinfo=E.IST)
def one(up=.5, flags=None, looks=LOOKS, mem=MEM): return N.note("live", buy(), rec(up)["live"], looks, lambda d: flags, mem, NOW)


class T(unittest.TestCase):
    def setUp(self):
        for f in os.listdir(E.HOME):
            if os.path.isfile(os.path.join(E.HOME, f)): os.remove(os.path.join(E.HOME, f))
    def say(self, at, matters=True):
        with open(E.book(at[:10]), "a") as fh: fh.write(json.dumps(dict(id=at, at=at, symbol="S1", kind="order won", matters=matters)) + "\n")
    def test_no_reason(self):
        self.assertTrue(one(8, {})["signs"]["no_reason"]); self.say("2026-12-22T10:30:00+05:30"); self.say("2026-12-22T09:30:00+05:30", False); self.assertTrue(one(8, {})["signs"]["no_reason"])       # after the buy, or paperwork: no excuse
        self.say("2026-12-21T18:00:00+05:30"); n = one(8, {}); self.assertFalse(n["signs"]["no_reason"]); self.assertIn("official reason: order won", n["text"])
    def test_not_sure_when_the_eyes_were_closed(self):
        for L in ({"2026-12-22": LOOKS["2026-12-22"]}, {**LOOKS, "2026-12-22": "2026-12-22T09:00:00+05:30"}, {**LOOKS, "2026-12-21": "2026-12-21T16:00:00+05:30"}): self.assertIsNone(one(8, {}, L)["signs"]["no_reason"])
        self.assertFalse(one(.5, {}, {})["signs"]["no_reason"])
    def test_calls(self):
        bad, good = (MEM[0], np.where(np.arange(300) >= 0, -.1, 0.) + np.where(((MEM[0] - np.array(N.signs(UNI, "S1", "2026-12-22"))) ** 2).sum(1) > np.quantile(((MEM[0] - np.array(N.signs(UNI, "S1", "2026-12-22"))) ** 2).sum(1), .5), .5, 0)), (MEM[0], np.full(300, .02))
        self.assertEqual(one(8, {"S1": ["ASM"]}, mem=good)["call"], "TRAP"); self.assertEqual(one(.5, {"S1": ["ASM"]}, mem=good)["call"], "CLEAN"); self.assertEqual(one(.5, None, mem=good)["call"], "CLEAN"); self.assertEqual(one(8, None, mem=good)["call"], "UNSURE"); self.assertTrue(one(.5, {}, mem=bad)["signs"]["memory"])
    def test_uses_only_the_evening_before(self):
        a = N.signs(UNI, "S1", "2026-12-22"); u = json.loads(json.dumps(UNI)); u["symbols"]["S1"]["2026-12-22"] = [999, 9e9, 9e9]; self.assertEqual(a, N.signs(u, "S1", "2026-12-22")); asked = []; N.note("live", buy(), rec()["live"], LOOKS, lambda d: asked.append(d) or {}, MEM, NOW); self.assertEqual(asked, ["2026-12-21"])
    def test_written_once_and_marked_late(self):
        E.looked(NOW); r = rec(buys=[buy(), buy("S2", "2026-12-21T10:03:00+05:30"), buy("NIFTYBEES")]); a = N.write(r, lambda d: {}, MEM, NOW); self.assertEqual([(n["symbol"], n["on_time"]) for n in a], [("S1", True), ("S2", False)]); self.assertEqual(N.write(r, lambda d: {}, MEM, NOW), []); self.assertEqual(len(N.notes()), 2)


unittest.main()
