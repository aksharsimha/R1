"""python tom_eyes/test_eyes.py   (no internet)"""
import os, sys, tempfile, unittest
from datetime import datetime
os.environ["EYES_HOME"] = tempfile.mkdtemp(); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import eyes as e
open(os.path.join(e.HOME, "EQUITY_L.csv"), "w").write("SYMBOL,NAME OF COMPANY, SERIES\nTITAN,Titan Company Limited,EQ\nM&M,Mahindra & Mahindra Limited,EQ\nBSE,BSE Limited,EQ\nAAA,Twin Limited,EQ\nBBB,Twin Ltd,EQ\n")
def item(co, text, subj, at="21-Dec-2026 10:00:00", link="https://x/corporate/xbrl/A.xml"): return f"<item><title>{co}</title><link>{link}</link><description>{text} |SUBJECT: {subj}</description><pubDate>{at}</pubDate></item>"
def feed(*i): return ("<rss><channel>" + "".join(i) + "</channel></rss>").encode()
NOW = datetime(2026, 12, 21, 10, 5, tzinfo=e.IST)


class T(unittest.TestCase):
    def setUp(self):
        for f in os.listdir(e.HOME):
            if f != "EQUITY_L.csv": os.remove(os.path.join(e.HOME, f))
    def test_saved_once_and_only_once(self):
        a, b = item("Titan Company Limited", "won an order", "Bagging/Receiving of orders/contracts"), item("BSE Limited", "x", "Trading Window", "21-Dec-2026 10:04:00")
        self.assertEqual(len(e.look(NOW, lambda u, t: (feed(a), "1"))), 1); self.assertEqual([r["symbol"] for r in e.look(NOW, lambda u, t: (feed(b, a), "2"))], ["BSE"]); self.assertEqual(e.look(NOW, lambda u, t: (b"", "2")), []); self.assertEqual(len(e.saved("2026-12-21")), 2)
    def test_names_and_symbols(self):
        r = e.look(NOW, lambda u, t: (feed(item("Mahindra &amp; Mahindra Limited", "a", "Press Release"), item("Twin Limited", "b", "Press Release"), item("Whoever", "c", "Press Release", link="https://x/corporate/TITAN_21122026100000_a.pdf"), item("Some Mutual Fund", "d", "Declaration of NAV")), "1"))
        self.assertEqual([x["symbol"] for x in r], ["M&M", "", "TITAN", ""]); self.assertFalse(r[1]["matters"])      # two companies with one name: never guess
    def test_kinds(self):
        for s, t, want in (("Spurt in Volume", "", ("strange move", True)), ("Trading Window-XBRL", "for the quarter's unaudited results", ("paperwork", False)), ("Declaration of NAV", "", ("fund price", False)), ("Bagging/Receiving of orders/contracts", "", ("order won", True)), ("General Updates", "has received a penalty order", ("trouble", True)), ("Copy of Newspaper Publication", "financial results", ("paperwork", False)), ("Acquisition", "", ("deal", True)), ("Updates", "hello", ("other", False))): self.assertEqual(e.kind(s, t), want, s)
    def test_broken_feed_saves_nothing_and_is_tried_again(self):
        with self.assertRaises(e.ET.ParseError): e.look(NOW, lambda u, t: (b"<html>sorry", "9"))
        self.assertFalse(os.path.exists(os.path.join(e.HOME, "etag.txt"))); self.assertEqual(len(e.look(NOW, lambda u, t: (feed(item("BSE Limited", "x", "Acquisition")), "9"))), 1)
    def test_why_moved(self):
        e.look(NOW, lambda u, t: (feed(item("BSE Limited", "x", "Acquisition", "18-Dec-2026 15:00:00"), item("BSE Limited", "x", "Acquisition", "18-Dec-2026 18:00:00"), item("BSE Limited", "y", "Trading Window"), item("BSE Limited", "z", "Press Release", "21-Dec-2026 09:00:00"), item("BSE Limited", "late", "Press Release", "21-Dec-2026 16:37:00")), "1")); self.assertEqual([r["text"] for r in e.why_moved("BSE", "2026-12-21")], ["x", "z"])


unittest.main()
