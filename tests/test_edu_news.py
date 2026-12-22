"""
Tests for the Education side's Market News (task T2): the feed, the filter and the daily allowance.

Run with:  python -m unittest tests.test_edu_news -v
The logic tests never touch the network, and neither do the page tests (the feed is faked).
"""

import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock
from xml.sax.saxutils import escape

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import edu_news


def _feed(*items) -> bytes:
    rows = "".join(
        f"<item><title>{escape(title)}</title><link>{escape(link)}</link>"
        f"<pubDate>{date}</pubDate><source>{escape(source)}</source></item>"
        for title, link, date, source in items)
    return f"<rss><channel>{rows}</channel></rss>".encode("utf-8")


OLD = "Mon, 21 Dec 2026 05:00:00 GMT"
NEW = "Tue, 22 Dec 2026 05:00:00 GMT"


class FeedTests(unittest.TestCase):
    def test_cleans_sorts_and_removes_duplicates(self):
        stories = edu_news.parse_feed(_feed(
            ("Inflation eases - Mint", "https://a.example/1", OLD, "Mint"),
            ("Sensex falls - The Hindu", "https://a.example/2", NEW, "The Hindu"),
            ("INFLATION eases! - Mint", "https://a.example/3", OLD, "Mint")))
        self.assertEqual([s["title"] for s in stories], ["Sensex falls", "Inflation eases"])
        self.assertEqual(stories[0]["source"], "The Hindu")

    def test_only_https_links(self):
        self.assertEqual(edu_news.parse_feed(_feed(
            ("Sensex falls", "javascript:alert(1)", NEW, "X"), ("Sensex rises", "", NEW, "X"))), [])

    def test_limit_and_bad_date(self):
        many = [(f"Story number {n}", f"https://a.example/{n}", "not a date", f"Paper {n}") for n in range(30)]
        stories = edu_news.parse_feed(_feed(*many))
        self.assertEqual(len(stories), edu_news.STORIES_PER_TOPIC)
        self.assertEqual(edu_news.time_ago(stories[0]["published"]), "Date not given")

    def test_one_source_cannot_fill_a_topic(self):
        items = [(f"Sensex story {n}", f"https://a.example/{n}", NEW, "Mint") for n in range(5)]
        items.append(("Old results", "https://a.example/old", NEW, "scanx.trade"))
        self.assertEqual([s["source"] for s in edu_news.parse_feed(_feed(*items))], ["Mint", "Mint"])

    def test_bad_feed_and_network_error_are_reported(self):
        def broken(_url):
            raise OSError("offline")
        with self.assertRaises(edu_news.NewsUnavailable):
            edu_news.parse_feed(b"<html>not a feed")
        with self.assertRaises(edu_news.NewsUnavailable):
            edu_news.fetch_topic("Markets", fetch=broken)

    def test_every_topic_is_complete(self):
        for name, topic in edu_news.TOPICS.items():
            self.assertTrue(all(topic[k] for k in ("icon", "query", "why", "ask")), name)


class FilterTests(unittest.TestCase):
    def test_tips_and_price_lists_are_left_out(self):
        for title in (
            "Stocks to buy today: 5 names from experts",
            "Buy or sell: what to do with Infosys",
            "Should you subscribe to the Carlsberg India IPO?",
            "Reliance share price target raised",
            "11 Best Mutual Funds for 2027",
            "Sillverton Industries Limited IPO GMP Points to 78 Listing",
            "Brokerages see multibagger in this small cap",
            "IT stocks drop after CLSA warns; check top picks",
            "Gravity (India) Ltd is Rated Hold by MarketsMOJO",
            "2 Blue-Chip PSU stocks near 52-week lows. One yields 6.83%",
            "Consumption, AI, gold among 6 investment themes to watch in 2027",
            "India's No. 1 mutual fund scheme of 2026: how it delivered over 47% returns",
            "Pharma Fund: 1 Lakh Grew to 31.8 Lakhs in 20 Years",
            "Raja recommends three stocks for 22 December",
            "Disney Stock Is One of Wall Street's Rare 'AI-Safe' Bets",
            "Wall Street Is Piling Into Alphabet Stock",
            "7 Words That Should Have Dividend Investors Looking at Healthcare Stocks",
            "Jefferies upgrades stock to 'BUY'",
            "This AI Stock Could Double",
            "72% Upside for SpaceX Stock",
            "Time to Take Profits?",
            "Analysts recommend buying Infosys",
            "FMCG Stocks Before Budget 2027: 3 Names, Data and Dates",
            "Buy Infosys, target Rs 2000: Motilal Oswal",
            "Motilal Oswal initiates Buy on Tata",
            "Infosys target raised to Rs 2000",
            "Nifty prediction for tomorrow",
            "no 1 " * 5000,
            "Which mutual funds could benefit?",
            "Gold price could hit $5,500",
            "Gold price in Bangalore today, 22 December",
            "Silver Rate Today in Mansa",
            "Carlsberg IPO Allotment Status: Check Online",
        ):
            self.assertFalse(edu_news.is_suitable(title), title)

    def test_real_news_stays(self):
        for title in (
            "Sensex tumbles 1,000 points: Why is stock market down today?",
            "Fitch raises India's FY27 GDP growth projections to 6.9 pc",
            "IRCTC's Q3 net profit rises 15.5 pc to Rs 395 crore",
            "Gold extends losses as dollar firms ahead of US inflation data",
            "RBI holds repo rate, keeps inflation target of 4%",
            "SEBI Cracks Down on IPO Grey Market Premium Publicity",
            "SEBI recommends tighter rules for IPOs",
            "Sebi bans finfluencer for stock tips",
            "Ten companies raise funds for expansion",
            "GST Council recommends rate cut",
            "Acko raises Rs 1,508 crore funds for expansion",
            "Infosys to cut 12k jobs and hire later",
            "Foreign investors sell shares worth Rs 5,000 crore",
            "Carlsberg India IPO subscribed nearly 65 times on final day",
        ):
            self.assertTrue(edu_news.is_suitable(title), title)


class WordTests(unittest.TestCase):
    def words(self, title):
        return [word for word, _ in edu_news.words_to_know(title)]

    def test_finds_words_in_order(self):
        self.assertEqual(self.words("Sensex slips as inflation and crude rise"), ["Sensex", "Inflation", "Crude oil"])

    def test_matches_whole_words_only(self):
        self.assertEqual(self.words("Gossip about a federation of patients"), [])

    def test_lookalikes_get_no_wrong_meaning(self):
        self.assertEqual(self.words("Bank Nifty and Nifty IT slip"), [])
        self.assertEqual(self.words("Pat sips tea, fed up with high dividend yields"), ["Dividend"])
        for title in ("GIFT Nifty and Nifty 500 and Nifty India Defence Index", "Sensex Next 30", "GST rate cuts",
                      "Reverse repo", "Fiscal deficit", "SEBI-like lists", "Profit plunges", "FX reserves"):
            self.assertNotIn(self.words(title)[:1], (["Nifty 50"], ["Sensex"], ["Repo rate"], ["Fiscal year"],
                                                     ["Rate hike or cut"], ["Listing"], ["Sell-off"], ["Rupee"]), title)
        self.assertEqual(self.words("Nifty 50 slips, Nifty below 25,500"), ["Nifty 50"])
        self.assertEqual(self.words("Bond yields climb as Fed waits"), ["Bond yield", "Federal Reserve"])

    def test_at_most_four(self):
        self.assertEqual(len(self.words("Sensex Nifty IPO SEBI RBI GDP inflation")), 4)


class AllowanceTests(unittest.TestCase):
    def test_limit_reopen_pass_and_new_day(self):
        progress = {"total_xp": 70}
        for n in range(edu_news.FREE_STORIES_PER_DAY):
            self.assertTrue(edu_news.can_open(edu_news.reads_today(progress, "2026-12-22"), f"s{n}"))
            self.assertTrue(edu_news.record_read(progress, f"s{n}", "2026-12-22"))
        reads = edu_news.reads_today(progress, "2026-12-22")
        self.assertFalse(edu_news.can_open(reads, "another"))
        self.assertTrue(edu_news.can_open(reads, "s0"))                    # reopening is free
        self.assertFalse(edu_news.record_read(progress, "s0", "2026-12-22"))
        self.assertTrue(edu_news.can_open(reads, "another", has_pass=True))
        self.assertEqual(edu_news.reads_today(progress, "2026-12-23"), [])  # new day
        self.assertEqual(progress["total_xp"], 70)

    def test_damaged_record_counts_as_empty(self):
        for bad in (None, [], "x", {"date": "2026-12-22"}, {"date": "2026-12-22", "ids": 5}):
            self.assertEqual(edu_news.reads_today({edu_news.PROGRESS_KEY: bad}, "2026-12-22"), [])

    def test_the_day_changes_at_midnight_in_india(self):
        with mock.patch.object(edu_news, "datetime") as clock:
            clock.now.side_effect = lambda tz: datetime(2026, 12, 22, 18, 31, tzinfo=timezone.utc).astimezone(tz)
            self.assertEqual(edu_news.today_ist(), "2026-12-23")

    def test_time_ago(self):
        now = datetime(2026, 12, 22, 12, tzinfo=timezone.utc)
        for back, text in ((0, "Just now"), (5, "5 min ago"), (125, "2 h ago"), (1500, "1 day ago"), (3000, "2 days ago")):
            self.assertEqual(edu_news.time_ago(now - timedelta(minutes=back), now), text)


def _page(root, data_dir, username="test_learner"):
    import sys
    sys.path.insert(0, root)
    import streamlit as st
    st.session_state["_quest_data_dir"] = data_dir
    import quest_app.tabs.edu_news as tab
    tab.render({"username": username})


class PageTests(unittest.TestCase):
    """Runs the real page with a fake feed and a throwaway progress folder."""

    def setUp(self):
        import edu_db
        import streamlit as st
        st.cache_data.clear()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder, self.edu_db = folder.name, edu_db
        stories = [{"id": f"id{n}", "title": f"Sensex <b>story</b> {n}", "source": "Mint",
                    "link": f"https://a.example/{n}", "published": None} for n in range(12)]
        self.feed = mock.Mock(return_value=stories)
        self.has_pass = False
        for patcher in (
            mock.patch("edu_news.fetch_topic", self.feed),
            mock.patch("firebase_db.has_entitlement", side_effect=lambda *_: self.has_pass),
            mock.patch("firebase_sync.trigger_sync"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

        edu_db.set_data_dir(self.folder, username="test_learner")

    def run_page(self, folder=None, username="test_learner"):
        from streamlit.testing.v1 import AppTest
        page = AppTest.from_function(_page, args=(ROOT, folder or self.folder, username), default_timeout=30).run()
        self.assertFalse(page.exception)
        return page

    def open(self, page, n):
        page = page.button(key=f"edu_news_open_id{n}").click().run()
        self.assertFalse(page.exception)
        return page

    def test_opening_a_story_uses_one_read_and_is_saved(self):
        page = self.open(self.run_page(), 0)
        self.assertIn("9 of 10", page.caption[0].value)
        self.assertEqual(self.edu_db.load_progress()[edu_news.PROGRESS_KEY]["ids"], ["id0"])
        page = page.button(key="edu_news_close_id0").click().run()
        page = self.open(page, 0)
        self.assertIn("9 of 10", page.caption[0].value)

    def test_the_eleventh_story_is_blocked_but_old_ones_reopen(self):
        page = self.run_page()
        for n in range(10):
            page = self.open(page, n)
        self.assertIn("all 10", page.info[0].value)
        self.assertTrue(page.button(key="edu_news_open_id10").disabled)
        self.assertFalse(page.button(key="edu_news_open_id0").disabled)

    def test_a_stale_tab_cannot_go_over_the_limit(self):
        page = self.run_page()
        progress = self.edu_db.load_progress()
        for n in range(20, 30):
            edu_news.record_read(progress, f"id{n}")
        self.edu_db.save_progress(progress)
        self.open(page, 0)
        self.assertEqual(len(self.edu_db.load_progress()[edu_news.PROGRESS_KEY]["ids"]), 10)

    def test_a_pass_removes_the_limit(self):
        self.has_pass = True
        page = self.run_page()
        for n in range(11):
            page = self.open(page, n)
        self.assertIn("no daily limit", page.caption[0].value)

    def test_other_learners_file_and_pass_are_never_used(self):
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        self.edu_db.set_data_dir(other.name, username="other")
        self.edu_db.save_progress({"total_xp": 999})
        checked = []
        with mock.patch("firebase_db.has_entitlement", side_effect=lambda *_: checked.append(self.edu_db._data_dir)):
            page = self.run_page()
            self.edu_db.set_data_dir(other.name, username="other")      # someone else loads a page now
            self.open(page, 0)
        self.assertEqual(set(checked), {self.folder})
        self.edu_db.set_data_dir(other.name, username="other")
        self.assertNotIn(edu_news.PROGRESS_KEY, self.edu_db.load_progress())
        self.edu_db.set_data_dir(self.folder, username="test_learner")
        self.assertEqual(self.edu_db.load_progress()["total_xp"], 0)

    def test_a_damaged_progress_file_is_never_overwritten(self):
        path = os.path.join(self.folder, "edu_progress.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write('{"total_xp": 500, "bad')
        self.open(self.run_page(), 0)
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read(), '{"total_xp": 500, "bad')

    def test_demo_visitors_do_not_share_an_allowance(self):
        first = self.run_page(username="demo_guest")
        self.assertIn("9 of 10", self.open(first, 0).caption[0].value)
        self.assertIn("10 of 10", self.run_page(username="demo_guest").caption[0].value)

    def test_feed_text_is_escaped(self):
        body = " ".join(str(block.proto) for block in self.run_page().get("html"))
        self.assertIn("&lt;b&gt;story", body)
        self.assertNotIn("<b>story", body)

    def test_feed_down_shows_a_message_and_does_not_hammer_the_feed(self):
        self.feed.side_effect = edu_news.NewsUnavailable("down")
        page = self.run_page()
        self.assertIn("isn't answering", page.warning[0].value)
        page.run()
        self.run_page()                       # another learner, same minute
        self.assertEqual(self.feed.call_count, 1)


if __name__ == "__main__":
    unittest.main()
