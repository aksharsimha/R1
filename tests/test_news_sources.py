"""
Unit tests for news_sources.py (the Google News / Yahoo news chain).

Run with:
    python -m unittest tests.test_news_sources -v

No network: feeds are canned XML and sources are patched.
"""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import news_sources
from news_sources import NewsSourceError, fetch_news, google_news_items, short_company_name

RSS = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
  <item>
    <title>Infosys beats estimates, raises guidance - Economic Times</title>
    <link>https://news.google.com/rss/articles/abc</link>
    <pubDate>Wed, 02 Dec 2026 09:28:29 GMT</pubDate>
    <source url="https://economictimes.indiatimes.com">Economic Times</source>
  </item>
  <item>
    <title>Infosys shares slip in early trade - Mint</title>
    <link>https://news.google.com/rss/articles/def</link>
    <pubDate>Tue, 01 Dec 2026 15:18:44 GMT</pubDate>
    <source url="https://www.livemint.com">Mint</source>
  </item>
</channel></rss>"""


class ShortNameTests(unittest.TestCase):
    def test_suffixes_are_removed(self):
        self.assertEqual(short_company_name("Reliance Industries Ltd"), "Reliance Industries")
        self.assertEqual(short_company_name("Titan Company Ltd"), "Titan")
        self.assertEqual(short_company_name("Infosys Limited"), "Infosys")
        self.assertEqual(short_company_name("State Bank of India"), "State Bank of India")


class GoogleNewsTests(unittest.TestCase):
    def test_items_are_converted_to_the_yfinance_shape(self):
        seen = {}

        def fake_fetch(url):
            seen["url"] = url
            return RSS

        items = google_news_items("Infosys", limit=5, fetch=fake_fetch)
        self.assertEqual(len(items), 2)
        first = items[0]["content"]
        self.assertEqual(first["title"], "Infosys beats estimates, raises guidance")   # " - Source" removed
        self.assertEqual(first["provider"]["displayName"], "Economic Times")
        self.assertEqual(first["pubDate"], "2026-12-02T09:28:29Z")
        self.assertIn("hl=en-IN", seen["url"])
        self.assertIn("%22Infosys%22", seen["url"])

    def test_duplicates_and_quote_pages_are_dropped(self):
        rss = RSS.replace(b"</channel>", b"""
  <item><title>Infosys beats estimates, raises guidance - Mint</title><source>Mint</source>
    <pubDate>Wed, 02 Dec 2026 10:00:00 GMT</pubDate></item>
  <item><title>Infosys Limited (INFY.NS) Stock Price, News, Quote &amp; History - Yahoo Finance</title>
    <source>Yahoo Finance</source><pubDate>Wed, 02 Dec 2026 11:00:00 GMT</pubDate></item>
</channel>""")
        titles = [i["content"]["title"] for i in google_news_items("Infosys", limit=10, fetch=lambda _u: rss)]
        self.assertEqual(titles, ["Infosys beats estimates, raises guidance", "Infosys shares slip in early trade"])

    def test_bare_share_price_pages_are_dropped(self):
        listing = news_sources._NOT_NEWS
        self.assertTrue(listing.search("Maruti Suzuki Share Price"))
        self.assertTrue(listing.search("Reliance Industries Share Price - Live NSE: RELIANCE Stock Price & Chart"))
        self.assertFalse(listing.search("RIL Share Price Recovers From October Low as Promoters Buy"))
        self.assertFalse(listing.search("HDFC Bank shares gain 0.22% as Bank Nifty struggles"))

    def test_limit_is_respected(self):
        self.assertEqual(len(google_news_items("Infosys", limit=1, fetch=lambda _u: RSS)), 1)

    def test_network_failure_is_a_source_error(self):
        def boom(_url):
            raise OSError("timed out")
        with self.assertRaises(NewsSourceError):
            google_news_items("Infosys", limit=5, fetch=boom)

    def test_garbage_is_a_source_error(self):
        with self.assertRaises(NewsSourceError):
            google_news_items("Infosys", limit=5, fetch=lambda _u: b"<html>not rss")


class FetchNewsOrderTests(unittest.TestCase):
    def test_indian_ticker_uses_google_first(self):
        with mock.patch.object(news_sources, "google_news_items", return_value=["g"]), \
             mock.patch.object(news_sources, "yahoo_news_items", return_value=["y"]):
            self.assertEqual(fetch_news("INFY.NS", "Infosys", 5), (["g"], "Google News"))

    def test_us_ticker_uses_yahoo_first(self):
        with mock.patch.object(news_sources, "google_news_items", return_value=["g"]), \
             mock.patch.object(news_sources, "yahoo_news_items", return_value=["y"]):
            self.assertEqual(fetch_news("AAPL", "Apple", 5), (["y"], "Yahoo Finance"))

    def test_falls_back_when_the_first_source_fails(self):
        with mock.patch.object(news_sources, "google_news_items", side_effect=NewsSourceError("down")), \
             mock.patch.object(news_sources, "yahoo_news_items", return_value=["y"]):
            self.assertEqual(fetch_news("INFY.NS", "Infosys", 5), (["y"], "Yahoo Finance"))

    def test_falls_back_when_the_first_source_is_empty(self):
        with mock.patch.object(news_sources, "google_news_items", return_value=[]), \
             mock.patch.object(news_sources, "yahoo_news_items", return_value=["y"]):
            self.assertEqual(fetch_news("INFY.NS", "Infosys", 5), (["y"], "Yahoo Finance"))

    def test_quiet_news_is_not_an_error(self):
        with mock.patch.object(news_sources, "google_news_items", return_value=[]), \
             mock.patch.object(news_sources, "yahoo_news_items", side_effect=NewsSourceError("404")):
            self.assertEqual(fetch_news("INFY.NS", "Infosys", 5), ([], "Google News"))

    def test_every_source_failing_raises(self):
        with mock.patch.object(news_sources, "google_news_items", side_effect=NewsSourceError("a")), \
             mock.patch.object(news_sources, "yahoo_news_items", side_effect=NewsSourceError("b")):
            with self.assertRaises(NewsSourceError):
                fetch_news("INFY.NS", "Infosys", 5)


class NewsArchiveSafetyTests(unittest.TestCase):
    """The 3 Dec 2026 bug: parallel fetches wiped 243 archived articles."""

    def setUp(self):
        import tempfile
        import news_sentiment
        self.ns = news_sentiment
        self.tmp = tempfile.TemporaryDirectory()
        self.saved_path = news_sentiment.NEWS_ARCHIVE_FILE
        news_sentiment.NEWS_ARCHIVE_FILE = os.path.join(self.tmp.name, "news_archive.json")

    def tearDown(self):
        self.ns.NEWS_ARCHIVE_FILE = self.saved_path
        self.tmp.cleanup()

    def test_parallel_appends_keep_every_article(self):
        import threading
        threads = [threading.Thread(target=self.ns._append_to_archive,
                                    args=(f"S{i % 4}.NS", {"url": f"https://x/{i}", "title": f"t{i}"}))
                   for i in range(40)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        archive = self.ns._load_archive()
        self.assertEqual(sum(len(v) for v in archive.values()), 40)
        leftovers = [f for f in os.listdir(self.tmp.name) if f.endswith(".tmp")]
        self.assertEqual(leftovers, [], "temp files must be cleaned up")

    def test_an_unreadable_archive_is_never_overwritten(self):
        with open(self.ns.NEWS_ARCHIVE_FILE, "w", encoding="utf-8") as fh:
            fh.write('{"INFY.NS": [ {"url": "half-written')
        self.ns._append_to_archive("TCS.NS", {"url": "https://x/new", "title": "new"})
        with open(self.ns.NEWS_ARCHIVE_FILE, encoding="utf-8") as fh:
            self.assertIn("half-written", fh.read())


if __name__ == "__main__":
    unittest.main()
