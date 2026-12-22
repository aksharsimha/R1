"""Bugs found in the 22 Dec 2026 review of the whole app, and the loading fixes. No network, no Firebase."""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from streamlit.testing.v1 import AppTest

import edu_db
import firebase_db
import firebase_sync
import nse_live
import portfolio_cache
import portfolio_ledger
import tax_detective_db
from risk_analyzer import Asset


def _asset(name="Tata Steel", amount=100.0, qty=2.0):
    return Asset(name=name, asset_type="equity", identifier=name[:4].upper() + ".NS", amount=amount, quantity=qty)


class Folders(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        patch = mock.patch.object(firebase_sync, "trigger_sync")
        patch.start()
        self.addCleanup(patch.stop)
        for name in ("sync_holdings", "sync_transactions", "sync_predictions"):
            p = mock.patch.object(firebase_sync, name)
            p.start()
            self.addCleanup(p.stop)

    def user(self, name, n_holdings=0):
        d = os.path.join(self.root, name)
        os.makedirs(d, exist_ok=True)
        portfolio_ledger.save_holdings([_asset(f"{name}{i}") for i in range(n_holdings)], os.path.join(d, "holdings.json"))
        return d


class NewUsersStartClean(Folders):
    def test_progress_is_not_shared(self):
        edu_db.set_data_dir(self.user("ann"), username="ann")
        progress = edu_db.load_progress()
        progress["badges"].append("first_lesson")
        progress["completed_articles"].append("a1")
        edu_db.save_progress(progress)
        edu_db.set_data_dir(self.user("bob"), username="bob")
        self.assertEqual(edu_db.load_progress()["badges"], [])
        self.assertEqual(edu_db.load_progress()["completed_articles"], [])

    def test_tax_game_is_not_shared(self):
        tax_detective_db.set_data_dir(self.user("ann"), username="ann")
        tax_detective_db.start_attempt()
        tax_detective_db.set_data_dir(self.user("bob"), username="bob")
        self.assertEqual(tax_detective_db._load_state()["attempts"], {})


class TwoPeopleOnline(Folders):
    def test_each_session_keeps_its_own_folder(self):
        def page():
            import os
            import streamlit as st
            import adaptive_engine, edu_db, portfolio_ledger, tax_detective_db
            if "folder" in st.session_state:
                for m in (portfolio_ledger, adaptive_engine, edu_db, tax_detective_db):
                    m.set_data_dir(st.session_state.pop("folder"), username="x") if m is portfolio_ledger else None
            st.text(portfolio_ledger.holdings_file())
            st.text(edu_db._get_filepath())
            st.text(tax_detective_db._get_filepath())
            st.text(adaptive_engine._state_file())
            st.text(portfolio_ledger._user_file("transactions_log.json"))
        a, b = AppTest.from_function(page), AppTest.from_function(page)
        a.session_state["folder"], b.session_state["folder"] = self.user("ann"), self.user("bob")
        a.run()
        b.run()                                     # Bob loads a page while Ann is still on hers
        a.run()
        self.assertFalse(a.exception)
        for seen, name in ((a, "ann"), (b, "bob")):
            self.assertEqual({os.path.basename(os.path.dirname(t.value)) for t in seen.text}, {name})

    def test_a_slow_save_lands_in_the_right_portfolio(self):
        """Adding a stock checks its price history for seconds; someone else's click must not redirect the save."""
        ann, bob = self.user("ann", 1), self.user("bob", 2)

        def page():
            import streamlit as st
            import portfolio_ledger
            portfolio_ledger.set_data_dir(st.session_state["folder"], username="ann")
            portfolio_ledger.add_asset("New", "equity", "NEW.NS", 100.0, 1.0)

        def slow_history(asset, period):
            threading.Thread(target=portfolio_ledger.set_data_dir, args=(bob, "bob")).start()
            time.sleep(0.2)
            return pd.DataFrame({"Low": [90.0], "High": [110.0]})

        at = AppTest.from_function(page)
        at.session_state["folder"] = ann
        with mock.patch("risk_analyzer.fetch_history", slow_history):
            at.run()
        self.assertFalse(at.exception)
        count = lambda d: len(portfolio_ledger.load_holdings(os.path.join(d, "holdings.json")))
        self.assertEqual((count(ann), count(bob)), (2, 2))

    def test_hub_counts_this_users_holdings(self):
        def page():
            import streamlit as st
            import edu_db, portfolio_ledger
            from quest_app.tabs import hub
            d = st.session_state["folder"]
            portfolio_ledger.set_data_dir(d, username="x"); edu_db.set_data_dir(d, username="x")
            hub.render({"display_name": "X"})
        with mock.patch.object(portfolio_cache, "warm") as warm:
            for name, n in (("ann", 3), ("bob", 5)):
                at = AppTest.from_function(page)
                at.session_state["folder"] = self.user(name, n)
                start = time.time()
                at.run()
                self.assertFalse(at.exception)
                self.assertLess(time.time() - start, 3)
                html = " ".join(m.value for m in at.markdown)
                self.assertIn(f'Markets Tracked</div>\n<div class="hub-mini-stat-val">{n}</div>', html)
                self.assertEqual(len(warm.call_args[0][0]), n)


    def test_news_archive_and_its_helper_threads_stay_with_the_user(self):
        def page():
            import os
            import streamlit as st
            import news_sentiment, user_scope
            if "folder" in st.session_state:
                folder = st.session_state.pop("folder")
                user_scope.remember(folder, "x")
                news_sentiment.set_data_dir(folder)
            with user_scope.pool(2) as pool:
                st.text(pool.submit(os.fspath, news_sentiment.NEWS_ARCHIVE_FILE).result())
            st.text(os.fspath(news_sentiment.NEWS_ARCHIVE_FILE))
        a, b = AppTest.from_function(page), AppTest.from_function(page)
        a.session_state["folder"], b.session_state["folder"] = self.user("ann"), self.user("bob")
        a.run(), b.run(), a.run()
        self.assertFalse(a.exception)
        self.assertEqual({os.path.basename(os.path.dirname(t.value)) for t in a.text}, {"ann"})

    def test_monthly_sip_is_paid_once_even_with_two_tabs(self):
        import virtual_trading
        edu_db.set_data_dir(self.user("ann"), username="ann")
        account = virtual_trading._default_account()
        this_month = pd.Timestamp.now().strftime("%Y-%m-01")
        account["sim_state"]["next_sip_date"] = this_month
        virtual_trading.save_account(account, "ann", self.root)
        tabs = [threading.Thread(target=virtual_trading.collect_due_sip, args=("ann", self.root)) for _ in range(6)]
        [t.start() for t in tabs]
        [t.join() for t in tabs]
        self.assertEqual(edu_db.load_progress()["virtual_balance"], 15000.0 + virtual_trading.MONTHLY_SIP)


class SharedAnalysis(unittest.TestCase):
    def setUp(self):
        portfolio_cache._kept.clear()
        self.calls = 0

        def slow(assets, **_):
            self.calls += 1
            time.sleep(0.2)
            return pd.DataFrame({"Name": [a.name for a in assets]}), {"total_value": 5.0}
        p = mock.patch.object(portfolio_cache.risk_analyzer, "analyze_portfolio", side_effect=slow)
        self.analyse = p.start()
        h = mock.patch.object(portfolio_cache.risk_analyzer, "fetch_history")
        h.start()
        self.addCleanup(h.stop)
        self.addCleanup(p.stop)
        self.addCleanup(portfolio_cache._kept.clear)

    def test_same_holdings_are_analysed_once_even_together(self):
        pool = [threading.Thread(target=portfolio_cache.get, args=([_asset()],)) for _ in range(6)]
        [t.start() for t in pool]
        [t.join() for t in pool]
        self.assertEqual(self.calls, 1)
        self.assertEqual(portfolio_cache._busy, {})

    def test_changed_holdings_and_old_results_are_analysed_again(self):
        portfolio_cache.get([_asset()])
        portfolio_cache.get([_asset(qty=3.0)])
        self.assertEqual(self.calls, 2)
        with mock.patch.object(portfolio_cache.time, "time", return_value=time.time() + portfolio_cache.TTL + 1):
            self.assertIsNone(portfolio_cache.peek([_asset()]))

    def test_pages_cannot_change_each_others_copy(self):
        df, summary, _ = portfolio_cache.get([_asset()])
        summary["total_value"] = 0
        df["Name"] = "x"
        again = portfolio_cache.peek([_asset()])
        self.assertEqual((again[1]["total_value"], again[0]["Name"][0]), (5.0, "Tata Steel"))

    def test_nothing_priced_is_not_kept(self):
        self.analyse.side_effect = lambda *a, **k: (pd.DataFrame(), {"error": "x"})
        portfolio_cache.get([_asset()])
        self.assertIsNone(portfolio_cache.peek([_asset()]))


class DeadPriceSource(unittest.TestCase):
    def setUp(self):
        for d in (nse_live._source_misses, nse_live._source_quiet):
            d.clear()
            self.addCleanup(d.clear)

    def _source(self, knows=(), took=0.12):
        def fetch(symbol):
            fetch.asked.append(symbol)
            time.sleep(took)
            return 10.0 if symbol in fetch.knows else None
        fetch.asked, fetch.knows = [], set(knows)
        return fetch

    def _ask(self, source, symbols):
        return [nse_live._ask_source(source, s) for s in symbols]

    def test_dead_source_is_paused_then_comes_back(self):
        source = self._source()
        self._ask(source, "ABCDEF")
        self.assertEqual(source.asked, ["A", "B", "C", "RELIANCE.NS"])
        nse_live._source_quiet[source] = time.time() - 1
        self._ask(source, "GH")                                   # still dead: one test, nobody else waits
        self.assertEqual(source.asked[4:], ["RELIANCE.NS"])
        source.knows = {"RELIANCE.NS", "G"}
        nse_live._source_quiet[source] = time.time() - 1
        self.assertEqual(self._ask(source, "XG"), [None, 10.0])   # an unknown stock can't use up the test

    def test_healthy_source_is_never_paused_by_unknown_stocks(self):
        for took in (0.12, 0):
            source = self._source({"RELIANCE.NS"}, took)
            self._ask(source, "ABCDEFG")
            self.assertEqual(nse_live._ask_source(source, "RELIANCE.NS"), 10.0)


class ProfileReads(unittest.TestCase):
    def setUp(self):
        firebase_db.forget_profiles()
        self.addCleanup(firebase_db.forget_profiles)
        self.store = {"display_name": "Ann", "tags": []}
        doc = mock.Mock()
        doc.get.side_effect = lambda: mock.Mock(exists=True, to_dict=lambda: dict(self.store))
        doc.set.side_effect = lambda data, merge=False: self.store.update(data)
        self.doc = doc
        db = mock.Mock()
        db.collection.return_value.document.return_value = doc
        p = mock.patch.object(firebase_db, "get_db", return_value=db)
        p.start()
        self.addCleanup(p.stop)

    def test_one_click_reads_once_and_a_write_is_seen_at_once(self):
        for _ in range(5):
            firebase_db.get_user_profile("ann")
        self.assertEqual(self.doc.get.call_count, 1)
        firebase_db.save_avatar("ann", "new")
        self.assertEqual(firebase_db.get_user_profile("ann")["avatar"], "new")

    def test_a_read_that_started_before_a_write_is_not_kept(self):
        def slow_get():
            old = dict(self.store)
            firebase_db.save_avatar("ann", "new")                 # lands while the read is on its way
            return mock.Mock(exists=True, to_dict=lambda: old)
        normal, self.doc.get.side_effect = self.doc.get.side_effect, slow_get
        firebase_db.get_user_profile("ann")
        self.doc.get.side_effect = normal
        self.assertEqual(firebase_db.get_user_profile("ann")["avatar"], "new")

    def test_callers_cannot_change_the_kept_copy(self):
        firebase_db.get_user_profile("ann")["tags"].append("x")
        self.assertEqual(firebase_db.get_user_profile("ann")["tags"], [])


class PagesThatWereBroken(Folders):
    def test_risk_breakdown_shows_the_scores(self):
        def page():
            import pandas as pd, streamlit as st
            from quest_app.tabs import risk_breakdown
            st.session_state.setdefault("show_risk_breakdown", True)
            parts = dict(score_conc=80.0, top_name="Tata Steel", top_pct=70.0, score_vol=30.0, vol_rupees=10.0,
                         vol_daily_pct=1.0, score_dd=20.0, n_losers=1, unrealised_loss=5.0, score_corr=10.0,
                         mean_corr=0.1, score_mom=60.0, mom_count=1, mom_weight=0.6, score_sent=50.0)
            df = pd.DataFrame({"Name": ["Tata Steel", "ITC"], "Invested (₹)": [70.0, 30.0], "P&L (₹)": [-5.0, 2.0],
                               "Weight %": [70.0, 30.0], "1Y Ret %": [5.0, 6.0]})
            risk_breakdown._idx_ret = lambda t: 4.0
            risk_breakdown.render(df, {"total_value": 100.0, "portfolio_risk_bucket": "MODERATE", "risk_parts": parts},
                                  [1, 2], {}, 0.0, 0, 45.0)
        at = AppTest.from_function(page).run()
        self.assertFalse(at.exception)
        self.assertEqual(at.subheader[0].value, "Composite Risk Score Breakdown")
        self.assertIn("Tata Steel", at.info[0].value)
        for word in ("Sell", "Trim", "Shift capital"):
            self.assertFalse(any(word in i.value for i in at.info))

    def test_tax_game_can_be_played_to_the_end(self):
        folder = self.user("ann")

        def page():
            import streamlit as st
            import edu_db, tax_detective_db
            from quest_app.tabs import tax_detective
            for m in (edu_db, tax_detective_db):
                m.set_data_dir(st.session_state["folder"], username="ann")
            tax_detective.render({})
        at = AppTest.from_function(page)
        at.session_state["folder"] = folder
        at.run()
        for case in range(4):
            right = next(i for i, c in enumerate(tax_detective_db.CASES[case]["choices"]) if c["c"])
            at.button(key=f"btn_{case}_{right}").click().run()
            self.assertFalse(at.exception)
            next(b for b in at.button if b.label in ("Next Case →", "Finish & See Final Result")).click().run()
            self.assertFalse(at.exception)
        self.assertIn("You cracked it", " ".join(m.value for m in at.markdown))

    def test_market_calendar_never_invents_dates(self):
        from quest_app.tabs import news
        news.get_upcoming_corporate_calendar.clear()
        soon = pd.Timestamp.now() + pd.Timedelta(days=9)
        with mock.patch.object(news.yf, "Ticker") as ticker:
            ticker.return_value.calendar = {"Earnings Date": [soon], "Ex-Dividend Date": pd.Timestamp("2020-01-01")}
            events = news.get_upcoming_corporate_calendar(("ITC.NS",))
            self.assertEqual({e["event_type"] for e in events}, {"Quarterly Results"})
            news.get_upcoming_corporate_calendar.clear()
            ticker.side_effect = OSError("offline")
            self.assertEqual(news.get_upcoming_corporate_calendar(("ITC.NS",)), [])
        news.get_upcoming_corporate_calendar.clear()


if __name__ == "__main__":
    unittest.main()
