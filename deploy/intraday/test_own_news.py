"""Intraday's own news (NEWSBLACKOUT fix). Run inside his folder: python -m unittest test_own_news
No network: every fetch here is a fake."""
import os
import tempfile
import types
import unittest
from datetime import datetime, timedelta, timezone

from tom import own_news as N

RSS = b"""<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>t</title>
<item><title>Shares of GMDC rally over 10% on MoU news</title><link>https://x.example/1</link>
<description>&lt;p&gt;Gujarat Mineral Development Corporation &lt;b&gt;jumped&lt;/b&gt;.&lt;/p&gt;</description>
<pubDate>Thu, 24 Dec 2026 11:30:00 +0530</pubDate></item>
<item><title>Clean energy stocks in focus as rates ease</title><link>https://x.example/2</link>
<description>Solar names rose.</description><pubDate>Thu, 24 Dec 2026 11:00:00 +0530</pubDate></item>
<item><title>Clean Science shares slip after block deal</title><link>https://x.example/3</link>
<description></description><pubDate>Thu, 24 Dec 2026 10:00:00 +0530</pubDate></item>
<item><title>Top gainers today</title><link>https://x.example/4</link>
<description>Manappuram Finance and NRAIL led the pack.</description><pubDate>24 Dec 2026 09:40:00</pubDate></item>
</channel></rss>"""

NOW = datetime(2026, 12, 24, 6, 30, tzinfo=timezone.utc)          # 12:00 IST


def names_company(text, company, _t):
    """The scorer's rule, simplified for tests: the full name as a phrase."""
    import re
    flat = " " + re.sub(r"[^a-z0-9]+", " ", text) + " "
    return bool(company) and f" {company.lower()} " in flat


class Fake:
    def __init__(self, status=200, body=RSS, headers=None):
        self.status, self.body, self.headers, self.calls = status, body, headers or {"ETag": "e1"}, []

    def __call__(self, url, headers):
        self.calls.append((url, dict(headers)))
        if isinstance(self.status, Exception):
            raise self.status
        return self.status, self.body, self.headers


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.now = [NOW]
        self.fake = Fake()
        self.feeds = (("Paper A", "https://a.example/rss"), ("Paper B", "https://b.example/rss"))

    def make(self, feeds=None):
        return N.OwnNews(self.dir, feeds=feeds or self.feeds, fetch=self.fake, clock=lambda: self.now[0],
                         sleep=lambda s: None, names_company=names_company)


class TestHosts(Base):
    def test_chosen_feeds_share_no_host_with_live_tom(self):
        N.check_feeds(N.FEEDS)                                   # does not raise
        for _p, url in N.FEEDS:
            self.assertFalse(any(f in url for f in ("google", "yahoo", "nseindia", "bseindia", "fyers", "feedburner")))

    def test_shared_hosts_are_refused(self):
        for url in ("https://news.google.com/rss/search?q=x", "https://feeds.feedburner.com/x",
                    "https://query2.finance.yahoo.com/x", "https://nsearchives.nseindia.com/content/RSS/x.xml",
                    "https://api.bseindia.com/x", "http://plain.example/rss"):
            self.assertRaises(ValueError, N.check_feeds, (("x", url),))
            self.assertRaises(ValueError, N.OwnNews, self.dir, feeds=(("x", url),))


class TestParse(Base):
    def test_items_are_clean_and_dated(self):
        got = N.parse_feed(RSS, "Paper", NOW)
        self.assertEqual(len(got), 4)
        self.assertEqual(got[0]["summary"], "Gujarat Mineral Development Corporation jumped .")
        self.assertEqual(got[0]["published"], "2026-12-24T06:00:00Z")
        self.assertEqual(got[3]["published"], "2026-12-24T04:10:00Z")    # no zone written: read as IST

    def test_broken_feed_is_skipped_not_fatal(self):
        self.fake.body = b"<html>not a feed"
        own = self.make()
        self.assertEqual(own.refresh(), 0)


class TestBatches(Base):
    def test_one_batch_every_ten_minutes_for_all_stocks(self):
        own = self.make()
        for sym in ("GMDCLTD", "CLEAN", "MANAPPURAM", "BBL"):
            own.fetch_news(sym + ".NS", sym, 8)
        self.assertEqual(len(self.fake.calls), 2)                # one request per feed, not per stock
        self.now[0] += timedelta(minutes=9)
        own.fetch_news("GMDCLTD.NS", "x", 8)
        self.assertEqual(len(self.fake.calls), 2)
        self.now[0] += timedelta(minutes=1)
        own.fetch_news("GMDCLTD.NS", "x", 8)
        self.assertEqual(len(self.fake.calls), 4)

    def test_asks_only_what_changed(self):
        own = self.make()
        own.refresh()
        self.now[0] += timedelta(minutes=10)
        self.fake.status = 304
        own.refresh()
        self.assertEqual(self.fake.calls[-1][1].get("If-None-Match"), "e1")
        self.assertTrue(own.healthy())

    def test_refusal_rests_then_stops_for_the_day(self):
        self.fake.status = 429
        own = self.make(feeds=self.feeds[:1])
        sent = []
        for _ in range(60):                                      # ten hours of looks, one every 10 minutes
            own.refresh()
            sent.append(len(self.fake.calls))
            self.now[0] += timedelta(minutes=10)
        self.assertEqual(sent[-1], 3)                            # 1st, after 60 min, after 120 more: then off
        self.assertEqual(sent[5], 1)
        self.assertEqual(sent[6], 2)

    def test_daily_cap(self):
        own = self.make(feeds=self.feeds[:1])
        for _ in range(N.MAX_PER_FEED_A_DAY + 20):
            own.refresh(force=True)
        self.assertEqual(len(self.fake.calls), N.MAX_PER_FEED_A_DAY)
        self.now[0] += timedelta(days=1)
        own.refresh(force=True)
        self.assertEqual(len(self.fake.calls), N.MAX_PER_FEED_A_DAY + 1)

    def test_a_dead_site_never_crashes_the_look(self):
        self.fake.status = TimeoutError("timed out")
        own = self.make()
        self.assertEqual(own.refresh(), 0)
        with self.assertRaises(Exception) as ctx:
            own.fetch_news("GMDCLTD.NS", "GMDC", 8)
        self.assertIn("own feeds", str(ctx.exception))          # honest 'news unavailable', not a silent 'no news'

    def test_slow_batch_has_a_time_budget(self):
        old = N.BATCH_BUDGET_S
        N.BATCH_BUDGET_S = -1
        try:
            own = self.make()
            own.refresh()
            self.assertEqual(len(self.fake.calls), 1)            # the second feed waits for the next batch
        finally:
            N.BATCH_BUDGET_S = old

    def test_files_stay_in_his_own_folder_and_survive_a_restart(self):
        own = self.make()
        own.refresh()
        self.assertEqual(sorted(os.listdir(self.dir)), ["own_news"])
        self.assertEqual(sorted(os.listdir(os.path.join(self.dir, "own_news"))), ["items.json", "state.json"])
        again = self.make()
        self.assertEqual(len(again.items), 4)
        again.refresh()
        self.assertEqual(self.fake.calls[-1][1].get("If-None-Match"), "e1")

    def test_old_stories_are_dropped(self):
        own = self.make()
        own.refresh()
        self.now[0] += timedelta(days=N.LOOKBACK_DAYS, minutes=1)
        self.fake.status = 304
        own.refresh()
        self.assertEqual(own.items, {})


class TestMatching(Base):
    def setUp(self):
        super().setUp()
        self.own = self.make()
        self.own.refresh()

    def titles(self, ticker, company):
        return [i["title"] for i in self.own.stories_for(ticker, company, 8)]

    def test_ticker_without_ltd_in_capitals(self):
        self.assertEqual(self.titles("GMDCLTD.NS", "Gujarat Mineral Development"),
                         ["Shares of GMDC rally over 10% on MoU news"])

    def test_plain_words_do_not_match_a_ticker(self):
        self.assertEqual(self.titles("CLEAN.NS", "Clean Science and Technology"), [])
        self.assertEqual(self.titles("CLEAN.NS", "Clean Science"), ["Clean Science shares slip after block deal"])

    def test_initials_need_the_whole_name(self):
        self.assertFalse(N.names_stock("L&T to buy Mitsubishi stakes", "L&T Technology Services", "LTTS.NS",
                                       lambda *_a: True))
        self.assertTrue(N.names_stock("L&T Technology Services wins deal", "L&T Technology Services", "LTTS.NS",
                                      lambda *_a: True))
        self.assertTrue(N.names_stock("LTTS wins deal", "L&T Technology Services", "LTTS.NS", lambda *_a: False))

    def test_summary_only_counts_after_headlines(self):
        self.assertEqual(self.titles("NRAIL.NS", "N R Agarwal"), ["Top gainers today"])
        self.assertEqual(self.titles("MANAPPURAM.NS", "Manappuram Finance"), ["Top gainers today"])

    def test_same_story_twice_counts_once(self):
        self.fake.body = RSS.replace(b"https://x.example/1", b"https://y.example/9")
        self.now[0] += timedelta(minutes=10)
        self.own.refresh()
        self.assertEqual(len(self.own.items), 5)
        self.assertEqual(len(self.titles("GMDCLTD.NS", "x")), 1)

    def test_shape_matches_the_old_source(self):
        items, source = self.own.fetch_news("GMDCLTD.NS", "x", 8)
        self.assertEqual(source, N.SOURCE_NAME)
        c = items[0]["content"]
        self.assertEqual(set(c), {"title", "summary", "pubDate", "provider", "clickThroughUrl"})
        self.assertEqual(c["provider"]["displayName"], "Paper A")


class TestInstall(Base):
    def modules(self):
        class Err(RuntimeError):
            pass
        calls = []
        src = types.SimpleNamespace(NewsSourceError=Err, google_news_items=lambda *a: calls.append("google"),
                                    yahoo_news_items=lambda *a: calls.append("yahoo"),
                                    fetch_news=lambda *a: calls.append("old"))
        sen = types.SimpleNamespace(fetch_news=src.fetch_news, ETF_FALLBACK_MAP={"niftybees.ns": "^NSEI"})
        return src, sen, calls, Err

    def test_install_points_news_at_own_feeds_and_shuts_shared_doors(self):
        src, sen, calls, Err = self.modules()
        own = N.install(sen, src, self.dir, feeds=self.feeds, fetch=self.fake, clock=lambda: self.now[0],
                        sleep=lambda s: None, names_company=names_company)
        self.assertIsNotNone(own)
        self.assertEqual(sen.fetch_news, own.fetch_news)
        self.assertRaises(Err, src.google_news_items, "x", 8)
        self.assertRaises(Err, src.yahoo_news_items, "x", 8)
        self.assertEqual(sen.ETF_FALLBACK_MAP, {})
        sen.fetch_news("GMDCLTD.NS", "x", 8)
        self.assertEqual(calls, [])

    def test_off_switch_changes_nothing(self):
        src, sen, calls, _ = self.modules()
        os.makedirs(os.path.join(self.dir, "own_news"), exist_ok=True)
        open(os.path.join(self.dir, "own_news", "OFF"), "w").close()
        old = sen.fetch_news
        self.assertIsNone(N.install(sen, src, self.dir, feeds=self.feeds, fetch=self.fake))
        self.assertIs(sen.fetch_news, old)
        self.assertEqual(self.fake.calls, [])

    def test_intraday_uses_it(self):
        here = os.path.dirname(os.path.abspath(N.__file__))
        text = open(os.path.join(here, "intraday.py"), encoding="utf-8").read()
        self.assertIn("own_news.install(news_sentiment, news_sources, DEFAULT_DATA_DIR)", text)
        self.assertIn("NewsYieldsToTom(news_sentiment)", text)       # still the fallback when OFF


class TestRealScorer(Base):
    """The real news path (news_sentiment.get_asset_sentiment) reads own feeds and finds the company."""

    def test_end_to_end(self):
        try:
            import news_sentiment
            import news_sources
        except Exception as exc:                                     # pragma: no cover
            self.skipTest(f"news_sentiment not importable here: {exc}")
        saved = (news_sentiment.fetch_news, news_sources.fetch_news, news_sources.google_news_items,
                 news_sources.yahoo_news_items, news_sentiment.ETF_FALLBACK_MAP, news_sentiment.NEWS_ARCHIVE_FILE,
                 news_sentiment.calculate_connection_score)
        try:
            news_sentiment.set_data_dir(self.dir)
            N.install(news_sentiment, news_sources, self.dir, feeds=self.feeds, fetch=self.fake,
                      clock=lambda: self.now[0], sleep=lambda s: None)
            got = news_sentiment.get_asset_sentiment("GMDCLTD.NS", stock_name="Gujarat Mineral Development Corporation Ltd",
                                                     limit=8)
            self.assertNotIn("error", got)
            self.assertEqual(got["source"], N.SOURCE_NAME)
            self.assertEqual(len(got["articles"]), 1)
            self.assertGreaterEqual(got["articles"][0]["connection_score"], 50)     # 'GMDC' in the headline = named
            plain = saved[-1]("Clean energy stocks rise", "", "Clean Science", "CLEAN.NS")
            self.assertEqual(news_sentiment.calculate_connection_score("Clean energy stocks rise", "", "Clean Science",
                                                                       "CLEAN.NS"), plain)   # no capitals, no bonus
        finally:
            (news_sentiment.fetch_news, news_sources.fetch_news, news_sources.google_news_items,
             news_sources.yahoo_news_items, news_sentiment.ETF_FALLBACK_MAP, news_sentiment.NEWS_ARCHIVE_FILE,
             news_sentiment.calculate_connection_score) = saved


class TestReviewFixes(unittest.TestCase):
    """Fixes from the review of 24 Dec 2026 (REVIEW.md), measured on the 278 saved stories."""

    def loose(self, text, company, _t):                        # the scorer's loose one-word rule, as the worst case
        return True

    def test_short_cut_aliases_need_four_letters(self):
        self.assertFalse(N.ticker_in_capitals("Intel, AMD shares tumble up to 8%", "AMDIND.NS"))
        self.assertFalse(N.ticker_in_capitals("GIFT Nifty traded at 7:51 a.m. IST", "ISTLTD.NS"))
        self.assertTrue(N.ticker_in_capitals("Shares of GMDC rally", "GMDCLTD.NS"))

    def test_market_words_need_a_company_word(self):
        self.assertFalse(N.ticker_in_capitals("Seven BSE 200 stocks touched lows", "BSE.NS"))
        self.assertFalse(N.ticker_in_capitals("shares closed at 886 on the BSE, down", "BSE.NS"))
        self.assertTrue(N.ticker_in_capitals("BSE shares jump 5% on volumes", "BSE.NS"))
        self.assertTrue(N.ticker_in_capitals("BSE Ltd posts record profit", "BSE.NS"))
        self.assertFalse(N.ticker_in_capitals("GLOBAL-SOFTS/ Arabica coffee surges", "GLOBAL.NS"))

    def test_all_capitals_text_never_matches_a_ticker(self):
        self.assertFalse(N.ticker_in_capitals("MARKETS: SAIL AND OIL SLIP AS RUPEE WEAKENS ON FED", "OIL.NS"))

    def test_ticker_inside_a_word_never_matches(self):
        self.assertFalse(N.ticker_in_capitals("SAILIFE hits high", "SAIL.NS"))
        self.assertFalse(N.ticker_in_capitals("ITIs reopen", "ITI.NS"))
        self.assertTrue(N.ticker_in_capitals("ITI shares surge", "ITI.NS"))

    def test_one_ordinary_word_does_not_name_a_stock(self):
        cases = [("TVS Electronics appoints new CEO", "Bharat Electronics", "BEL.NS"),
                 ("Rupee falls 13 paise against US dollar", "Dollar Industries", "DOLLAR.NS"),
                 ("Stocks to watch: NHPC, BEL, Gujarat Alkalies", "Gujarat Industries Power", "GIPCL.NS"),
                 ("Opens first issue on the NSE Social Stock Exchange", "Indian Energy Exchange", "IEX.NS"),
                 ("Vedanta Aluminium shares surge on buyback", "National Aluminium", "NATIONALUM.NS"),
                 ("Software engineers can earn up to Rs 4 crore", "Engineers India", "ENGINERSIN.NS"),
                 ("Dollar steadies near 21-month high", "Dollar Industries", "DOLLAR.NS"),
                 ("L&T to buy Mitsubishi's 49% stakes", "L&T Finance", "LTF.NS")]
        for text, company, ticker in cases:
            self.assertFalse(N.names_stock(text, company, ticker, self.loose), text)

    def test_real_names_still_match(self):
        cases = [("Poly Medicure rallies 28% in 9 days", "Poly Medicure", "POLYMED.NS"),
                 ("Adani Green targets 30 GW", "Adani Green Energy", "ADANIGREEN.NS"),
                 ("BSE, M&M, Hindalco: bullish on 2 stocks", "Hindalco Industries", "HINDALCO.NS"),
                 ("Cyient, BEML among 4 stocks to buy", "Cyient", "CYIENT.NS"),
                 ("Stocks to buy in 2027: HDFC Bank, Nestle and 4 others", "Nestle India", "NESTLEIND.NS"),
                 ("Dollar Industries shares jump 6%", "Dollar Industries", "DOLLAR.NS"),
                 ("L&T Finance raises Rs 500 crore", "L&T Finance", "LTF.NS")]
        for text, company, ticker in cases:
            self.assertTrue(N.names_stock(text, company, ticker, self.loose), text)

    def test_redirects_leave_neither_the_site_nor_to_a_shared_host(self):
        import urllib.error
        import urllib.request
        h = N._SameSiteRedirects()
        req = urllib.request.Request("https://www.livemint.com/rss/markets")
        for target in ("https://feeds.feedburner.com/x", "https://news.google.com/rss", "http://www.livemint.com/rss",
                       "https://other.example/rss"):
            with self.assertRaises(urllib.error.HTTPError):
                h.redirect_request(req, None, 301, "Moved", {}, target)
        self.assertIsNotNone(h.redirect_request(req, None, 301, "Moved", {}, "https://www.livemint.com/rss/markets2"))


if __name__ == "__main__":
    unittest.main()
