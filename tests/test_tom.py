"""
Unit tests for the TOM trading agent (tom/ package).

Run with:
    python -m unittest tests.test_tom -v

Everything runs offline: market data and the paper account are fakes, and
files go to temporary folders.
"""

import json
import math
import os
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import date, datetime, timedelta
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tom.agent import Tom
from tom.coach import MIN_LENS_CALLS, Coach, week_key
from tom.data import LiveMarketData, parse_published
from tom.ratings import rating_phrase_sentiment
from tom.sentiment import EnsembleScore
from tom.engine import IST, TomEngine, intraday_gate
from tom.lenses import BehaviouralLens, ClassicalLens, item_sentiment
from tom.market_calendar import add_trading_days, trading_days_between
from tom.models import Action, DecisionPath, LensView, MarketSnapshot, NewsItem
from tom.portfolio_brain import HoleRules, PortfolioBrain, root_cause
OFF = HoleRules(enabled=False)
from tom.reviewer import Reviewer, classify_loss
from tom.risk_guard import PortfolioView, Position, RiskGuard
from tom import mind
from tom.costs import break_even_price, trade_costs
from tom.events import RELATIVE_RELEVANCE, group_events, relative_penalty
from tom.performance import Performance, max_drawdown
from tom.debate import (CALLS_PER_DEBATE, GROQ_MODEL, MAX_CALLS_PER_DAY, RESERVE_MIN_CONVICTION, Debate,
                        DebateBudget, DebateResult, FallbackClient, LLMError, build_brief, parse_verdict)
from tom.minds import (DOWN, UNSURE, UP, ForecastMind, MindsBook, MindsPanel, MindsVote, Opinion,
                       opinion_from_forecast, score_minds, tally_votes, votes_by_symbol)
from tom import stock_filter
from tom import nse_universe
from tom import goals
from tom import diary
from tom.history_feed import HistoryFeed
from tom.sentiment import MODELS as SENTIMENT_MODELS, SentimentEnsemble, SentimentModel
from tom.settings import CoreSatellitePlan, RiskLimits, SettingsStore, TomSettings, clamp_to_bounds, write_json_atomic
from tom.strategies import breakout, moving_average_trend, rsi

NOW = datetime(2025, 6, 10, 11, 0, tzinfo=IST)     # a Tuesday, no NSE holiday nearby
SATURDAY = datetime(2025, 6, 14, 10, 0, tzinfo=IST)  # the Saturday after NOW
NO_HOLIDAYS = frozenset()


def news(sentiment, hours_ago=1.0, relevance=1.0, timestamp=True):
    return NewsItem("headline", sentiment, relevance, NOW - timedelta(hours=hours_ago) if timestamp else None)


def snapshot(symbol="INFY", price=100.0, previous_close=100.0, closes=None, items=(), market=0.0):
    closes = tuple(closes) if closes is not None else tuple(100.0 for _ in range(25))
    return MarketSnapshot(symbol, NOW, price, previous_close, closes, tuple(items), market)


def view(action, score, confidence, lens="x"):
    return LensView(lens, action, score, confidence, ("test",))


# ── lenses ────────────────────────────────────────────────────────────────────

class ClassicalLensTests(unittest.TestCase):
    def setUp(self):
        self.lens, self.settings = ClassicalLens(), TomSettings()

    def test_good_news_in_an_uptrend_is_a_buy(self):
        rising = [90 + i * 0.4 for i in range(25)]
        result = self.lens.evaluate(snapshot(price=102, closes=rising, items=[news(0.8)]), self.settings)
        self.assertIs(result.action, Action.BUY)
        self.assertGreater(result.confidence, 0)

    def test_bad_news_in_a_downtrend_is_a_sell(self):
        falling = [110 - i * 0.4 for i in range(25)]
        result = self.lens.evaluate(snapshot(price=99, closes=falling, items=[news(-0.8)]), self.settings)
        self.assertIs(result.action, Action.SELL)

    def test_news_without_a_timestamp_is_ignored(self):
        result = self.lens.evaluate(snapshot(items=[news(0.9, timestamp=False)]), self.settings)
        self.assertIn("No recent news", result.reasons[0])

    def test_news_from_the_future_is_ignored(self):
        result = self.lens.evaluate(snapshot(items=[news(0.9, hours_ago=-2)]), self.settings)
        self.assertIn("No recent news", result.reasons[0])

    def test_stale_news_is_ignored(self):
        result = self.lens.evaluate(snapshot(items=[news(0.9, hours_ago=100)]), self.settings)
        self.assertIn("No recent news", result.reasons[0])


class BehaviouralLensTests(unittest.TestCase):
    def setUp(self):
        self.lens, self.settings = BehaviouralLens(), TomSettings()

    def test_a_huge_jump_is_faded(self):
        result = self.lens.evaluate(snapshot(price=107, previous_close=100, items=[news(0.8)]), self.settings)
        self.assertLess(result.score, 0)
        self.assertIs(result.action, Action.SELL)

    def test_strong_news_the_price_ignored_is_followed(self):
        result = self.lens.evaluate(snapshot(price=100.2, previous_close=100, items=[news(0.7)]), self.settings)
        self.assertIs(result.action, Action.BUY)

    def test_news_already_priced_in_is_a_hold(self):
        result = self.lens.evaluate(snapshot(price=102.5, previous_close=100, items=[news(0.7)]), self.settings)
        self.assertIs(result.action, Action.HOLD)

    def test_herding_market_lowers_confidence(self):
        calm = self.lens.evaluate(snapshot(price=100.2, previous_close=100, items=[news(0.7)]), self.settings)
        herd = self.lens.evaluate(snapshot(price=100.2, previous_close=100, items=[news(0.7)], market=-2.5),
                                  self.settings)
        self.assertLess(herd.confidence, calm.confidence)


class NoNewsStrategyTests(unittest.TestCase):
    def test_rsi_bounds(self):
        self.assertGreater(rsi([float(i) for i in range(1, 40)]), 90)
        self.assertLess(rsi([float(i) for i in range(40, 1, -1)]), 10)
        self.assertIsNone(rsi([1.0, 2.0]))

    def test_breakout_signals(self):
        closes = [100.0] * 19 + [105.0]
        self.assertGreater(breakout(106.0, closes).score, 0)
        self.assertLess(breakout(99.0, closes).score, 0)
        self.assertEqual(breakout(102.0, closes).score, 0)

    def test_moving_average_uptrend(self):
        closes = [80 + i * 0.5 for i in range(60)]
        self.assertGreater(moving_average_trend(closes[-1] + 1, closes).score, 0)

    def test_classical_lens_buys_an_uptrend_breakout_without_news(self):
        closes = [80 + i * 0.25 for i in range(120)]
        result = ClassicalLens().evaluate(snapshot(price=closes[-1] * 1.01, previous_close=closes[-1],
                                                   closes=closes), TomSettings())
        self.assertIs(result.action, Action.BUY)
        self.assertIn("No recent news", result.reasons[0])

    def test_behavioural_lens_buys_a_panic_without_news(self):
        closes = [100 - i * 0.8 for i in range(40)]
        result = BehaviouralLens().evaluate(snapshot(price=closes[-1] * 0.99, previous_close=closes[-1],
                                                     closes=closes), TomSettings())
        self.assertIs(result.action, Action.BUY)
        self.assertTrue(any("oversold" in r for r in result.reasons))


# ── TOM ───────────────────────────────────────────────────────────────────────

class TomDecisionTests(unittest.TestCase):
    def setUp(self):
        self.tom, self.settings = Tom(), TomSettings()

    def test_confident_agreement_is_confirmed_and_sized(self):
        d = self.tom.decide(view(Action.BUY, 0.6, 0.9), view(Action.BUY, 0.5, 0.8), self.settings)
        self.assertEqual((d.action, d.path), (Action.BUY, DecisionPath.AGREED))
        self.assertAlmostEqual(d.size_fraction, self.settings.position_fraction * d.confidence, places=4)

    def test_weak_agreement_is_vetoed(self):
        d = self.tom.decide(view(Action.BUY, 0.3, 0.3), view(Action.BUY, 0.3, 0.3), self.settings)
        self.assertEqual((d.action, d.path), (Action.HOLD, DecisionPath.VETOED))

    def test_disagreement_is_a_tie_break(self):
        d = self.tom.decide(view(Action.BUY, 0.9, 0.95), view(Action.HOLD, 0.1, 0.9), self.settings)
        self.assertEqual((d.action, d.path), (Action.BUY, DecisionPath.TIE_BREAK))

    def test_opposite_lenses_of_equal_strength_hold(self):
        d = self.tom.decide(view(Action.BUY, 0.6, 0.8), view(Action.SELL, -0.6, 0.8), self.settings)
        self.assertEqual((d.action, d.path), (Action.HOLD, DecisionPath.TIE_BREAK))

    def test_a_lens_with_no_opinion_abstains(self):
        d = self.tom.decide(view(Action.BUY, 0.8, 0.9, "classical"), view(Action.HOLD, 0.0, 0.0, "behavioural"),
                            self.settings)
        self.assertEqual((d.action, d.path), (Action.BUY, DecisionPath.TIE_BREAK))
        self.assertAlmostEqual(d.confidence, 0.72)       # 0.9 x 0.8 disagreement penalty
        self.assertIn("Only the classical lens", d.reason)

    def test_two_holds_is_no_signal(self):
        d = self.tom.decide(view(Action.HOLD, 0, 0), view(Action.HOLD, 0, 0), self.settings)
        self.assertEqual(d.path, DecisionPath.NO_SIGNAL)


# ── risk guard ────────────────────────────────────────────────────────────────

class RiskGuardTests(unittest.TestCase):
    def setUp(self):
        self.guard = RiskGuard(RiskLimits())

    def portfolio(self, cash=10_000.0, positions=None, prices=None, day_start=10_000.0):
        return PortfolioView(cash, positions or {}, prices or {}, day_start)

    def test_buy_is_capped_at_the_position_limit(self):
        verdict = self.guard.check_buy("INFY", 100.0, 5_000.0, self.portfolio())
        self.assertTrue(verdict.approved)
        self.assertEqual(verdict.quantity, 10)        # 10% of ₹10,000 = ₹1,000

    def test_existing_position_counts_toward_the_limit(self):
        p = self.portfolio(cash=9_200, positions={"INFY": Position(8, 100)}, prices={"INFY": 100})
        self.assertEqual(self.guard.check_buy("INFY", 100.0, 5_000.0, p).quantity, 2)

    def test_daily_loss_blocks_new_buys(self):
        verdict = self.guard.check_buy("INFY", 100.0, 500.0, self.portfolio(cash=9_700, day_start=10_000))
        self.assertFalse(verdict.approved)

    def test_minimum_cash_is_kept(self):
        # ₹10,000 portfolio with ₹1,000 cash: that cash is exactly the 10% floor, so nothing is spendable.
        p = self.portfolio(cash=1_000, positions={"TCS": Position(90, 100)}, prices={"TCS": 100})
        verdict = self.guard.check_buy("INFY", 100.0, 500.0, p)
        self.assertFalse(verdict.approved)

    def test_max_open_positions(self):
        held = {f"S{i}": Position(1, 10) for i in range(11)}     # at the 11-stock limit
        p = self.portfolio(cash=9_890, positions=held, prices={k: 10 for k in held}, day_start=10_000)
        self.assertFalse(self.guard.check_buy("NEW", 10.0, 500.0, p).approved)

    def test_never_short_sells(self):
        self.assertFalse(self.guard.check_sell("INFY", 5, self.portfolio()).approved)

    def test_stop_loss_exits(self):
        p = self.portfolio(positions={"A": Position(10, 100), "B": Position(10, 100)},
                           prices={"A": 84.0, "B": 87.0})          # 14 Dec: stop widened to 15% (A -16% sells, B -13% holds)
        self.assertEqual(self.guard.stop_loss_exits(p), ["A"])


# ── settings, calendar ────────────────────────────────────────────────────────

class SettingsStoreTests(unittest.TestCase):
    def test_versions_bounds_and_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SettingsStore(tmp)
            self.assertEqual(store.current().version, 1)
            saved = store.save(TomSettings(min_confidence=0.99), now=NOW, changed_by="coach", reason="test")
            self.assertEqual(saved.version, 2)
            self.assertEqual(saved.settings.min_confidence, 0.80)      # clamped to bounds
            rolled = store.rollback(1, now=NOW)
            self.assertEqual(rolled.version, 3)
            self.assertEqual(rolled.settings.min_confidence, TomSettings().min_confidence)


class CalendarTests(unittest.TestCase):
    def test_weekends_are_skipped(self):
        friday = date(2025, 6, 6)
        self.assertEqual(trading_days_between(friday, date(2025, 6, 9), NO_HOLIDAYS), 1)
        self.assertEqual(add_trading_days(friday, 1, NO_HOLIDAYS), date(2025, 6, 9))

    def test_holidays_are_skipped(self):
        monday = date(2025, 6, 9)
        self.assertEqual(trading_days_between(date(2025, 6, 6), monday, frozenset({monday})), 0)


class ParsePublishedTests(unittest.TestCase):
    def test_iso_epoch_and_garbage(self):
        self.assertEqual(parse_published("2025-06-10T05:30:00Z").hour, 5)
        self.assertEqual(parse_published(0).year, 1970)
        self.assertIsNone(parse_published("not a date"))


# ── reviewer ──────────────────────────────────────────────────────────────────

def _journal_entry(reviewer, *, decided=NOW, action=Action.BUY, path=DecisionPath.AGREED, confidence=0.9,
                   executed=True, classical=Action.BUY, behavioural=Action.BUY):
    from tom.models import Decision, GuardVerdict
    from tom.reviewer import Execution
    snap = MarketSnapshot("INFY", decided, 100.0, 100.0, (), (), 0.0)
    return reviewer.record(
        snapshot=snap,
        classical=view(classical, 0.5, 0.8, "classical"),
        behavioural=view(behavioural, 0.5, 0.8, "behavioural"),
        decision=Decision(action, path, confidence, "test", 0.05),
        verdict=GuardVerdict(True, 1, "ok"),
        execution=Execution(1, 100.0) if executed else None,
        settings_version=1,
    )


class ReviewerTests(unittest.TestCase):
    def test_outcomes_fill_in_as_horizons_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            reviewer = Reviewer(tmp)
            _journal_entry(reviewer)
            closes = {NOW.date() + timedelta(days=d): 100.0 + d for d in range(1, 40)}
            today = NOW.date() + timedelta(days=10)            # 8 trading days later
            added = reviewer.fill_outcomes(lambda _s: list(closes.items()), today)
            self.assertEqual(added, 2)
            outcomes = reviewer.records()[0]["outcomes"]
            self.assertEqual(set(outcomes), {"1", "5"})
            self.assertAlmostEqual(outcomes["1"], 0.01)        # next trading day close is 101

    def test_losing_tie_break_is_bad_judgement(self):
        record = {"execution": {"quantity": 1}, "outcomes": {"5": -0.03},
                  "decision": {"action": "BUY", "path": "TIE_BREAK", "confidence": 0.7}}
        self.assertEqual(classify_loss(record), "bad_judgement")

    def test_winning_sell_is_not_a_loss(self):
        record = {"execution": {"quantity": 1}, "outcomes": {"5": -0.03},
                  "decision": {"action": "SELL", "path": "AGREED", "confidence": 0.9}}
        self.assertIsNone(classify_loss(record))


# ── coach ─────────────────────────────────────────────────────────────────────

def _graded(lens_actions, outcome, n):
    """n journal-like records where each lens made the given call and the price moved by outcome."""
    c_action, b_action = lens_actions
    return [{
        "decided_at": (NOW - timedelta(days=7)).isoformat(),
        "outcomes": {"5": outcome},
        "classical": {"action": c_action},
        "behavioural": {"action": b_action},
        "decision": {"action": "HOLD", "path": "TIE_BREAK", "confidence": 0.5},
        "execution": None,
    } for _ in range(n)]


def _graded_news(model_scores, outcome, n):
    """n graded records whose one news story got these per-model scores."""
    return [{
        "decided_at": (NOW - timedelta(days=7)).isoformat(),
        "outcomes": {"5": outcome},
        "snapshot": {"news": [{"relevance": 1.0, "model_scores": dict(model_scores)}]},
        "classical": None, "behavioural": None,
        "decision": {"action": "HOLD", "path": "NO_SIGNAL", "confidence": 0.0},
        "execution": None,
    } for _ in range(n)]


class SentimentWeightTests(unittest.TestCase):
    def test_lenses_use_the_current_split(self):
        story = NewsItem("h", 0.0, 1.0, NOW - timedelta(hours=1), "ensemble",
                         (("deberta", 1.0), ("distilroberta", -1.0), ("finbert", -1.0)), 0.0)
        default = TomSettings()
        finbert_heavy = TomSettings(sentiment_deberta=0.1, sentiment_distilroberta=0.1, sentiment_finbert=0.8)
        self.assertAlmostEqual(item_sentiment(story, default), 0.6)
        self.assertAlmostEqual(item_sentiment(story, finbert_heavy), -0.8)

    def test_split_always_sums_to_one(self):
        s = TomSettings(sentiment_deberta=2.0, sentiment_distilroberta=1.0, sentiment_finbert=1.0).normalised()
        self.assertAlmostEqual(sum(s.sentiment_weights.values()), 1.0)
        self.assertAlmostEqual(s.sentiment_deberta, 0.5)

    def test_coach_moves_weight_to_the_accurate_model(self):
        # Price rose every time. DistilRoBERTa said positive (right), FinBERT said negative (wrong).
        records = _spread(_graded_news({"deberta": 0.5, "distilroberta": 0.7, "finbert": -0.6}, +0.03, 20))
        with tempfile.TemporaryDirectory() as tmp:
            store = SettingsStore(tmp)
            report = Coach(store).weekly_review(records, SATURDAY)
            w = store.current().settings.sentiment_weights
            self.assertTrue(any("News models" in c for c in report.changes), report.changes)
            self.assertAlmostEqual(sum(w.values()), 1.0)
            self.assertLess(w["finbert"], 0.10)            # the wrong model lost weight
            self.assertGreater(w["deberta"] + w["distilroberta"], 0.90)

    def test_coach_needs_enough_calls_from_every_model(self):
        records = _graded_news({"deberta": 0.5, "distilroberta": 0.7, "finbert": -0.6}, +0.03, 19)
        with tempfile.TemporaryDirectory() as tmp:
            store = SettingsStore(tmp)
            Coach(store).weekly_review(records, SATURDAY)
            self.assertEqual(store.current().version, 1)

    def test_no_model_ever_drops_below_five_percent(self):
        s = clamp_to_bounds(TomSettings(sentiment_deberta=0.98, sentiment_distilroberta=0.01,
                                        sentiment_finbert=0.01))
        self.assertTrue(all(v >= 0.04 for v in s.sentiment_weights.values()), s.sentiment_weights)


class RatingOverrideTests(unittest.TestCase):
    def test_sell_side_rating_phrases_read_negative(self):
        self.assertLess(rating_phrase_sentiment("Kitex Garments Ltd is Rated Strong Sell"), 0)
        self.assertLess(rating_phrase_sentiment("Brokerage downgrades Infosys to Underperform"), 0)

    def test_buy_side_rating_phrases_read_positive(self):
        self.assertGreater(rating_phrase_sentiment("Infosys upgraded to Strong Buy"), 0)
        self.assertGreater(rating_phrase_sentiment("Analyst initiates with Buy rating"), 0)

    def test_a_plain_headline_is_left_to_the_models(self):
        self.assertIsNone(rating_phrase_sentiment("Infosys Q3 profit beats estimates"))

    def test_a_contradictory_headline_is_left_to_the_models(self):
        # Both a strong buy and a strong sell phrase: don't guess, let the models decide.
        self.assertIsNone(rating_phrase_sentiment("Strong Buy or Strong Sell? Analysts split"))

    def test_item_sentiment_honours_the_override_over_the_models(self):
        # Models say very positive; the rating phrase forces negative, and that wins.
        story = NewsItem("Rated Strong Sell", 0.95, 1.0, NOW - timedelta(hours=1), "ensemble",
                         (("deberta", 0.99), ("distilroberta", 0.99), ("finbert", 0.58)),
                         0.9, 1, rating_override=-0.9)
        self.assertEqual(item_sentiment(story, TomSettings()), -0.9)

    def test_news_item_flips_the_kitex_headline_but_keeps_the_model_scores(self):
        # The exact failure: the ensemble scored a "Strong Sell" headline +0.957.
        scored = EnsembleScore(0.957, {"deberta": 0.998, "distilroberta": 0.999, "finbert": 0.58}, 0.6)
        article = {"title": "Kitex Garments Ltd is Rated Strong Sell",
                   "connection_score": 90, "date": None}
        item = LiveMarketData._news_item(article, scored)
        self.assertLess(item.sentiment, 0)                  # the stored sign is now negative
        self.assertEqual(item.rating_override, -0.9)
        self.assertEqual(dict(item.model_scores)["deberta"], 0.998)  # models still on record
        self.assertLess(item_sentiment(item, TomSettings()), 0)      # the lenses see it too

    def test_news_item_leaves_a_plain_headline_to_the_ensemble(self):
        scored = EnsembleScore(0.42, {"deberta": 0.4, "distilroberta": 0.44, "finbert": 0.42}, 0.95)
        article = {"title": "Infosys wins large cloud deal", "connection_score": 80, "date": None}
        item = LiveMarketData._news_item(article, scored)
        self.assertIsNone(item.rating_override)
        self.assertAlmostEqual(item.sentiment, 0.42)


def _trail_view(peak, price, qty=90, cost=100.0):
    return PortfolioView(cash=5000.0, positions={"ACME": Position(qty, cost, peak)},
                         prices={"ACME": price}, day_start_value=100000.0)


class BreakEvenPriceTests(unittest.TestCase):
    def test_break_even_is_above_cost_because_fees_exist(self):
        self.assertGreater(break_even_price("ACME", 90, 100.0), 100.0)

    def test_selling_at_break_even_nets_roughly_zero(self):
        be = break_even_price("ACME", 90, 100.0)
        buy = 90 * 100.0 + trade_costs("ACME", "BUY", 90, 100.0)["total"]
        net_sale = 90 * be - trade_costs("ACME", "SELL", 90, be)["total"]
        self.assertAlmostEqual(net_sale - buy, 0.0, delta=0.5)


class TrailingStopTests(unittest.TestCase):
    """Mechanism tests, pinned to the pre-14-Dec trail (+5% arm, 6% trail, R-13 on) so the R-13 logic stays tested."""
    def setUp(self):
        self.guard = RiskGuard(limits=replace(RiskLimits(), trail_pct=6.0, trail_activate_pct=5.0,
                                              trail_breakeven_floor=True))

    def test_sells_a_winner_that_rolled_over_from_its_peak(self):
        # Up to 112 (peak), now 105 -> fell past the 6% trail (105.28) and still above break-even.
        self.assertIn("ACME", self.guard.trailing_exits(_trail_view(peak=112.0, price=105.0)))

    def test_holds_while_still_near_the_peak(self):
        self.assertEqual(self.guard.trailing_exits(_trail_view(peak=112.0, price=108.0)), [])

    def test_waits_until_the_gain_is_real(self):
        # Peak only +3%, below the 5% activation -> the trail isn't armed yet.
        self.assertEqual(self.guard.trailing_exits(_trail_view(peak=103.0, price=100.0)), [])

    def test_r13_armed_winner_is_sold_at_break_even_not_left_to_the_stop(self):
        # R-13: peak +5% arms the trail; its 6% level (98.7) sits under break-even, so the floor is
        # break-even itself. Back at break-even -> sell, instead of sliding to the -5% stop.
        be = break_even_price("ACME", 90, 100.0)
        self.assertIn("ACME", self.guard.trailing_exits(_trail_view(peak=105.0, price=be)))

    def test_r13_holds_while_above_break_even_and_above_the_trail(self):
        # Peak 106 -> trail level 99.64 < break-even (~100.4); price 101 is above both -> hold.
        self.assertEqual(self.guard.trailing_exits(_trail_view(peak=106.0, price=101.0)), [])

    def test_r13_sells_on_a_gap_below_break_even_but_above_the_stop(self):
        # Armed at +5%, then gaps to 98 (below break-even, above the -5% stop at 95): sell now, small loss.
        self.assertIn("ACME", self.guard.trailing_exits(_trail_view(peak=105.0, price=98.0)))

    def test_reason_text_names_the_rule_that_fired(self):
        pos = _trail_view(peak=112.0, price=105.0).positions["ACME"]
        self.assertIn("fell 6% from peak", self.guard.trailing_reason("ACME", 105.0, pos))
        pos2 = _trail_view(peak=105.0, price=98.0).positions["ACME"]
        r = self.guard.trailing_reason("ACME", 98.0, pos2)
        self.assertIn("R-13 break-even floor", r)
        self.assertIn("small loss", r)
        self.assertNotIn("net gain", r)

    def test_r13_off_restores_the_old_hold_below_break_even(self):
        from dataclasses import replace
        guard = RiskGuard(limits=replace(RiskLimits(), trail_breakeven_floor=False))
        self.assertEqual(guard.trailing_exits(_trail_view(peak=105.0, price=98.0)), [])

    def test_disabled_knob_turns_it_off(self):
        from dataclasses import replace
        guard = RiskGuard(limits=replace(RiskLimits(), trail_enabled=False))
        self.assertEqual(guard.trailing_exits(_trail_view(peak=112.0, price=105.0)), [])


class LiveTrailDefaultsTests(unittest.TestCase):
    """14 Dec 2026: live trail is +15% arm, 20% below the peak, R-13 floor off."""
    def setUp(self):
        self.guard = RiskGuard()

    def test_defaults(self):
        lim = RiskLimits()
        self.assertEqual((lim.trail_activate_pct, lim.trail_pct, lim.trail_breakeven_floor), (15.0, 20.0, False))

    def test_a_plus8_winner_dipping_6pct_is_held(self):
        # A real-style case: peak +8.7%, then -6% from the peak -> not armed under the new trail -> hold.
        self.assertEqual(self.guard.trailing_exits(_trail_view(peak=108.7, price=102.2)), [])

    def test_holds_a_big_winner_through_a_normal_pullback(self):
        # Peak +30% (130), now 110 = 15.4% below the peak -> under 20% -> hold.
        self.assertEqual(self.guard.trailing_exits(_trail_view(peak=130.0, price=110.0)), [])

    def test_sells_a_big_winner_that_falls_20pct_from_its_peak(self):
        # Peak 130, now 103 = 20.8% below the peak, still above break-even -> sell, gain locked.
        self.assertIn("ACME", self.guard.trailing_exits(_trail_view(peak=130.0, price=103.0)))


class IntradayGateTests(unittest.TestCase):
    def test_no_bar_yet_does_not_block(self):
        self.assertEqual(intraday_gate(None, 100.0), (True, ""))

    def test_first_look_open_equals_high_lets_the_buy_through(self):
        # On the first cycle open == high == price, so a buy fires.
        ok, _ = intraday_gate({"open": 100.0, "high": 100.0}, 100.0)
        self.assertTrue(ok)

    def test_blocks_a_buy_below_todays_open(self):
        ok, why = intraday_gate({"open": 100.0, "high": 102.0}, 99.0)
        self.assertFalse(ok)
        self.assertIn("open", why)

    def test_blocks_a_buy_that_faded_off_the_high(self):
        # 1% off the day's high is past the 0.5% pullback -> wait.
        ok, why = intraday_gate({"open": 100.0, "high": 104.0}, 102.9)
        self.assertFalse(ok)
        self.assertIn("high", why)

    def test_allows_a_buy_pressing_the_high(self):
        # Above open and within 0.5% of the high -> intraday strength, buy fires.
        ok, _ = intraday_gate({"open": 100.0, "high": 104.0}, 103.8)
        self.assertTrue(ok)

    def test_non_positive_price_does_not_block(self):
        self.assertEqual(intraday_gate({"open": 100.0, "high": 104.0}, 0.0), (True, ""))


def _spread(records, days=10):
    """The same calls, each on its own stock and spread over ``days`` different trading days (still inside the Coach's window)."""
    out = []
    for i, r in enumerate(records):
        day = datetime.fromisoformat(r["decided_at"]).date()
        back = i % days
        while back:
            day -= timedelta(days=1); back -= day.weekday() < 5
        out.append({**r, "symbol": f"S{i}", "decided_at": day.isoformat() + r["decided_at"][10:]})
    return out


class CoachTests(unittest.TestCase):
    def test_one_stock_counted_all_day_is_one_call(self):
        records = _graded(("BUY", "SELL"), +0.02, MIN_LENS_CALLS * 6)              # 120 looks, one day
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(Coach(SettingsStore(tmp)).weekly_review(records, SATURDAY).changes, [])
            nine = _spread(records, 9)
            self.assertEqual(Coach(SettingsStore(tmp)).weekly_review(nine, SATURDAY).changes, [])      # 9 days: not yet

    def test_daily_note_proposes_but_changes_nothing(self):
        records = _spread(_graded(("BUY", "SELL"), +0.02, MIN_LENS_CALLS))
        with tempfile.TemporaryDirectory() as tmp:
            store = SettingsStore(tmp)
            coach = Coach(store, tmp)
            report = coach.write_note(records, NOW.replace(hour=16))
            self.assertTrue(report.changes)                              # it knows what it wants
            self.assertEqual(store.current().version, 1)                 # but changes nothing
            [note] = coach.notes(week_key(NOW.date()))
            self.assertEqual(note["date"], NOW.date().isoformat())
            self.assertTrue(note["would_change"])

    def test_saturday_review_applies_the_change_and_cites_the_notes(self):
        records = _spread(_graded(("BUY", "SELL"), +0.02, MIN_LENS_CALLS))
        with tempfile.TemporaryDirectory() as tmp:
            store = SettingsStore(tmp)
            coach = Coach(store, tmp)
            for day in range(4):                                         # notes Tue-Fri
                coach.write_note(records, (NOW + timedelta(days=day)).replace(hour=16))
            report = coach.weekly_review(records, SATURDAY)
            self.assertEqual(report.new_version, 2)
            self.assertAlmostEqual(store.current().settings.classical_weight, 0.55)
            self.assertIn("4 day(s) of notes", store.current().reason)

    def test_saturday_belongs_to_the_week_before_it(self):
        self.assertEqual(week_key(SATURDAY.date()), week_key(NOW.date()))

    def test_too_little_evidence_changes_nothing(self):
        records = _graded(("BUY", "SELL"), +0.02, MIN_LENS_CALLS - 1)
        with tempfile.TemporaryDirectory() as tmp:
            store = SettingsStore(tmp)
            report = Coach(store).weekly_review(records, SATURDAY)
            self.assertTrue(report.ran)
            self.assertEqual(report.changes, [])
            self.assertEqual(store.current().version, 1)


# ── engine, end to end ────────────────────────────────────────────────────────

class FakeMarket:
    def __init__(self, open_, snapshots, closes=None):
        self.open_, self.snapshots, self.closes = open_, snapshots, closes or {}

    def is_open(self, now):
        return self.open_

    def snapshot(self, symbol, now):
        return self.snapshots.get(symbol)

    def daily_closes(self, symbol):
        return self.closes.get(symbol, [])

    def price(self, symbol):
        snap = self.snapshots.get(symbol)
        return snap.price if snap else self.closes.get(f"{symbol}_price")


class FakeBroker:
    def __init__(self, cash=15_000.0, holdings=None):
        self.account = {"cash": cash, "holdings": holdings or {}, "transactions": []}
        self.saves = 0

    def load(self):
        return self.account

    def save(self, account):
        self.saves += 1

    def buy(self, account, symbol, quantity, price):
        account["cash"] -= quantity * price
        held = account["holdings"].setdefault(symbol, {"quantity": 0, "average_cost": price})
        held["quantity"] += quantity

    def sell(self, account, symbol, quantity, price):
        account["cash"] += quantity * price
        account["holdings"][symbol]["quantity"] -= quantity
        if account["holdings"][symbol]["quantity"] <= 0:
            del account["holdings"][symbol]


class EngineTests(unittest.TestCase):
    def engine(self, tmp, market, broker, universe=("INFY",), plan=None, holes=None):
        # Most engine tests switch the core-satellite plan off to test one thing at a time.
        return TomEngine(market, data_dir=tmp, broker=broker, universe=universe, clock=lambda: NOW, plan=plan,
                         holes=holes)

    def test_open_market_buys_a_strong_setup_and_journals_it(self):
        rising = [90 + i * 0.4 for i in range(25)]
        snap = snapshot(price=100.3, previous_close=100.0, closes=rising, items=[news(0.9), news(0.8)])
        broker = FakeBroker()
        with tempfile.TemporaryDirectory() as tmp:
            # Old buy flow on a small account (Rs 1,103 = 11 shares): the 7-holes patch (R-4) would correctly block it
            # as too small to clear its own costs, so this test runs with the patch off.
            report = self.engine(tmp, FakeMarket(True, {"INFY": snap}), broker, holes=OFF).run_cycle()
            self.assertEqual(len(report.trades), 1, report.decisions)
            self.assertIn("INFY", broker.account["holdings"])
            self.assertLessEqual(broker.account["holdings"]["INFY"]["quantity"] * 100.3, 1_500.0)
            self.assertEqual(len(Reviewer(tmp).records()), 1)
            self.assertEqual(broker.saves, 1)

    def test_a_full_book_rotates_dead_weight_for_a_stronger_pick(self):
        rising = [90 + i * 0.4 for i in range(25)]
        snaps = {
            "NEWX": snapshot("NEWX", price=100.3, previous_close=100.0, closes=rising,
                             items=[news(0.9), news(0.8)]),        # a strong, lens-backed buy on the watchlist
            "OLDA": snapshot("OLDA", price=99.0, previous_close=100.0),   # held, flat/−1%, off the watchlist
            "OLDB": snapshot("OLDB", price=100.0, previous_close=100.0),  # held, flat, off the watchlist
        }
        broker = FakeBroker(cash=15_000.0, holdings={
            "OLDA": {"quantity": 10, "average_cost": 100.0},    # ~990, -1% -- a small flat laggard, cheap to free
            "OLDB": {"quantity": 400, "average_cost": 100.0},   # ~40,000 -- the rest of the capital deployed
        })   # a big book + a small laggard, so the swap clearly clears its round-trip cost (the margin guard)
        with tempfile.TemporaryDirectory() as tmp:
            write_json_atomic(os.path.join(tmp, "state.json"),
                              {"watchlist": {"date": NOW.date().isoformat(), "symbols": ["NEWX"]}})
            engine = TomEngine(FakeMarket(True, snaps), data_dir=tmp, broker=broker, plan=None,
                               universe=("NEWX",), clock=lambda: NOW,
                               limits=RiskLimits(max_open_positions=2))
            engine.run_cycle()
            self.assertNotIn("OLDA", broker.account["holdings"])   # the flat laggard was swapped out
            self.assertIn("OLDB", broker.account["holdings"])      # the other holding stays
            self.assertIn("NEWX", broker.account["holdings"])      # the stronger pick took the freed slot
            paths = [(r["symbol"], r["decision"]["action"], r["decision"]["path"])
                     for r in Reviewer(tmp).records()]
            self.assertIn(("OLDA", "SELL", DecisionPath.ROTATION.value), paths)
            self.assertIn(("NEWX", "BUY", DecisionPath.ROTATION.value), paths)

    def test_a_full_book_never_rotates_out_a_winner(self):
        rising = [90 + i * 0.4 for i in range(25)]
        snaps = {
            "NEWX": snapshot("NEWX", price=100.3, previous_close=100.0, closes=rising,
                             items=[news(0.9), news(0.8)]),
            "WINA": snapshot("WINA", price=130.0, previous_close=129.0),   # held, +30% — a winner
            "WINB": snapshot("WINB", price=125.0, previous_close=124.0),   # held, +25% — a winner
        }
        broker = FakeBroker(cash=15_000.0, holdings={
            "WINA": {"quantity": 5, "average_cost": 100.0},
            "WINB": {"quantity": 5, "average_cost": 100.0},
        })
        with tempfile.TemporaryDirectory() as tmp:
            write_json_atomic(os.path.join(tmp, "state.json"),
                              {"watchlist": {"date": NOW.date().isoformat(), "symbols": ["NEWX"]}})
            engine = TomEngine(FakeMarket(True, snaps), data_dir=tmp, broker=broker, plan=None,
                               universe=("NEWX",), clock=lambda: NOW,
                               limits=RiskLimits(max_open_positions=2))
            engine.run_cycle()
            self.assertIn("WINA", broker.account["holdings"])    # winners are left to run
            self.assertIn("WINB", broker.account["holdings"])
            self.assertNotIn("NEWX", broker.account["holdings"])  # so the full book turns the newcomer away
            rotations = [r for r in Reviewer(tmp).records() if r["decision"]["path"] == DecisionPath.ROTATION.value]
            self.assertEqual(rotations, [])

    def test_a_capital_wall_rotates_even_with_slots_free(self):
        # CASHLOCK: the book is NOT full (2 of 11 slots used) but cash sits at the 10% floor,
        # so a strong newcomer is turned away for want of capital, not a slot. Rotation must
        # still free a flat laggard -- before the fix it only fired when every slot was taken.
        rising = [90 + i * 0.4 for i in range(25)]
        snaps = {
            "NEWX": snapshot("NEWX", price=100.3, previous_close=100.0, closes=rising,
                             items=[news(0.9), news(0.8)]),       # a strong, lens-backed buy on the watchlist
            "OLDA": snapshot("OLDA", price=99.0, previous_close=100.0),   # held, -1%, off the watchlist
            "OLDB": snapshot("OLDB", price=100.0, previous_close=100.0),  # held, flat, off the watchlist
        }
        # 14 Dec: sized like a realistic book so the newcomer's position (~Rs 5,600) clears the R-6 tax hurdle;
        # at the old ~Rs 3,600 size the swap would (correctly) be refused as too thin after tax.
        broker = FakeBroker(cash=4_000.0, holdings={
            "OLDA": {"quantity": 120, "average_cost": 100.0},   # ~11,880 -- the flat laggard to free
            "OLDB": {"quantity": 600, "average_cost": 100.0},   # ~60,000 -- the rest of the book
        })
        with tempfile.TemporaryDirectory() as tmp:
            write_json_atomic(os.path.join(tmp, "state.json"),
                              {"watchlist": {"date": NOW.date().isoformat(), "symbols": ["NEWX"]}})
            engine = TomEngine(FakeMarket(True, snaps), data_dir=tmp, broker=broker, plan=None,
                               universe=("NEWX",), clock=lambda: NOW,
                               limits=RiskLimits())     # 11 slots, only 2 used -- the cash floor binds first
            engine.run_cycle()
            self.assertNotIn("OLDA", broker.account["holdings"])   # the flat laggard was freed for cash
            self.assertIn("OLDB", broker.account["holdings"])      # the rest of the book stays
            self.assertIn("NEWX", broker.account["holdings"])      # the newcomer got in on the freed capital
            paths = [(r["symbol"], r["decision"]["action"], r["decision"]["path"])
                     for r in Reviewer(tmp).records()]
            self.assertIn(("OLDA", "SELL", DecisionPath.ROTATION.value), paths)
            self.assertIn(("NEWX", "BUY", DecisionPath.ROTATION.value), paths)

    def test_rotation_skips_a_swap_that_would_not_cover_its_costs(self):
        # The margin guard: a flat laggard is there and a slot could be freed, but the newcomer's
        # capped size is so small that the round-trip fees (the flat DP charge especially) outweigh
        # its assumed edge -- so TOM leaves the book alone rather than churn for nothing.
        rising = [90 + i * 0.4 for i in range(25)]
        snaps = {
            "NEWX": snapshot("NEWX", price=100.3, previous_close=100.0, closes=rising,
                             items=[news(0.9), news(0.8)]),
            "OLDA": snapshot("OLDA", price=99.0, previous_close=100.0),
            "OLDB": snapshot("OLDB", price=100.0, previous_close=100.0),
        }
        broker = FakeBroker(cash=1_500.0, holdings={
            "OLDA": {"quantity": 5, "average_cost": 100.0},    # tiny positions -> a tiny, unprofitable swap
            "OLDB": {"quantity": 5, "average_cost": 100.0},
        })
        with tempfile.TemporaryDirectory() as tmp:
            write_json_atomic(os.path.join(tmp, "state.json"),
                              {"watchlist": {"date": NOW.date().isoformat(), "symbols": ["NEWX"]}})
            engine = TomEngine(FakeMarket(True, snaps), data_dir=tmp, broker=broker, plan=None,
                               universe=("NEWX",), clock=lambda: NOW,
                               limits=RiskLimits(max_open_positions=2))
            engine.run_cycle()
            self.assertIn("OLDA", broker.account["holdings"])      # the laggard is left in place
            self.assertNotIn("NEWX", broker.account["holdings"])   # the swap that wouldn't pay never happened
            rotations = [r for r in Reviewer(tmp).records() if r["decision"]["path"] == DecisionPath.ROTATION.value]
            self.assertEqual(rotations, [])

    def closed_engine(self, tmp, when, broker=None):
        return TomEngine(FakeMarket(False, {}), data_dir=tmp, broker=broker or FakeBroker(),
                         universe=("INFY",), clock=lambda: when)

    def test_after_the_close_never_trades_and_writes_the_daily_note(self):
        broker = FakeBroker()
        with tempfile.TemporaryDirectory() as tmp:
            engine = self.closed_engine(tmp, NOW.replace(hour=16), broker)
            report = engine.run_cycle()
            self.assertEqual(report.decisions, [])
            self.assertEqual(broker.account["holdings"], {})
            self.assertTrue(report.coach.ran)
            self.assertIn("Notepad", report.coach.reason)
            self.assertEqual(engine.load_state()["coach_last_note"], NOW.date().isoformat())
            self.assertFalse(engine.run_cycle().coach.ran)            # one note per day

    def test_coach_waits_for_the_close_before_the_open(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = self.closed_engine(tmp, NOW.replace(hour=9, minute=5))
            self.assertFalse(engine.run_cycle().coach.ran)
            self.assertNotIn("coach_last_note", engine.load_state())

    def test_saturday_runs_the_weekly_review_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = self.closed_engine(tmp, SATURDAY)
            report = engine.run_cycle()
            self.assertTrue(report.coach.ran)
            self.assertIn("Weekly review", report.coach.reason)
            self.assertEqual(engine.load_state()["coach_last_week"], week_key(SATURDAY.date()))
            self.assertFalse(self.closed_engine(tmp, SATURDAY + timedelta(days=1)).run_cycle().coach.ran)

    def test_trades_on_strategies_when_the_news_feed_is_down(self):
        # Zig-zag 6-month uptrend (+0.6, -0.3 a day, so RSI stays near 67, not overbought)
        # breaking out to a new high, and no news at all.
        closes = [80.0]
        for i in range(119):
            closes.append(closes[-1] + (0.6 if i % 2 == 0 else -0.3))
        snap = MarketSnapshot("INFY", NOW, closes[-1] + 0.1, closes[-1], tuple(closes), (), 0.0,
                              news_available=False)
        broker = FakeBroker(cash=100_000)
        with tempfile.TemporaryDirectory() as tmp:
            report = self.engine(tmp, FakeMarket(True, {"INFY": snap}), broker).run_cycle()
            self.assertEqual(len(report.trades), 1, report.decisions)
            record = Reviewer(tmp).records()[0]
            self.assertFalse(record["snapshot"]["news_available"])
            self.assertIn("News feed unavailable", record["classical"]["reasons"][0])

    def test_stop_loss_forces_an_exit(self):
        broker = FakeBroker(cash=14_000, holdings={"INFY": {"quantity": 10, "average_cost": 100.0}})
        snap = snapshot(price=84.0, previous_close=85.0)          # 14 Dec: -16% clears the widened 15% stop
        with tempfile.TemporaryDirectory() as tmp:
            report = self.engine(tmp, FakeMarket(True, {"INFY": snap}), broker).run_cycle()
            self.assertNotIn("INFY", broker.account["holdings"])
            self.assertEqual(report.trades[0]["path"], "STOP_LOSS")

    def test_a_10pct_dip_no_longer_stops_out(self):
        """14 Dec: with the 15% stop, an ordinary 10% dip is held, not sold."""
        broker = FakeBroker(cash=14_000, holdings={"INFY": {"quantity": 10, "average_cost": 100.0}})
        snap = snapshot(price=90.0, previous_close=91.0)
        with tempfile.TemporaryDirectory() as tmp:
            report = self.engine(tmp, FakeMarket(True, {"INFY": snap}), broker).run_cycle()
            self.assertFalse(any(t.get("path") == "STOP_LOSS" for t in report.trades))

    def test_a_second_program_cannot_run_a_cycle_at_the_same_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = self.engine(tmp, FakeMarket(False, {}), FakeBroker())
            self.assertTrue(engine._take_file_lock())            # "another program" holds the lock
            report = engine.run_cycle()
            self.assertIn("already running", report.note)
            engine._release_file_lock()
            self.assertNotIn("already running", engine.run_cycle().note)
            self.assertFalse(os.path.exists(os.path.join(tmp, ".cycle.lock")))   # released after the cycle

    def test_a_stale_lock_from_a_crash_is_replaced(self):
        import tom.engine as engine_module
        with tempfile.TemporaryDirectory() as tmp:
            engine = self.engine(tmp, FakeMarket(False, {}), FakeBroker())
            lock = os.path.join(tmp, ".cycle.lock")
            open(lock, "w").close()
            old = engine_module.time_module.time() - engine_module.CYCLE_LOCK_STALE_SECONDS - 60
            os.utime(lock, (old, old))
            self.assertNotIn("already running", engine.run_cycle().note)

    def test_missing_market_data_is_reported_not_fatal(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = self.engine(tmp, FakeMarket(True, {}), FakeBroker()).run_cycle()
            self.assertTrue(any("skipped" in e for e in report.errors))
            self.assertEqual(report.decisions, [])

    def test_a_failing_data_source_skips_the_stock_and_says_why(self):
        class BrokenNews(FakeMarket):
            def snapshot(self, symbol, now):
                raise RuntimeError("news feed failed: down")

        with tempfile.TemporaryDirectory() as tmp:
            report = self.engine(tmp, BrokenNews(True, {}), FakeBroker()).run_cycle()
            self.assertEqual(report.decisions, [])
            self.assertIn("news feed failed", report.errors[0])


class CoreSatelliteTests(unittest.TestCase):
    """The two-bucket anchor: India 20% + US 25%, held in index ETFs, rebalanced to band."""

    def setUp(self):
        self.plan = CoreSatellitePlan()
        self.guard = RiskGuard(RiskLimits(), self.plan)

    def view(self, cash, holdings=None, prices=None):
        positions = {sym: Position(qty, cost) for sym, (qty, cost) in (holdings or {}).items()}
        px = dict(prices or {})
        for sym, pos in positions.items():
            px.setdefault(sym, pos.average_cost)
        # day_start_value 0 disables the daily-loss guard, so these tests isolate the anchor/cap logic.
        return PortfolioView(cash, positions, px, 0.0, core_symbol="NIFTYBEES",
                             anchor_symbols=frozenset(self.plan.anchor_candidates))

    def test_empty_account_buys_each_bucket_to_target(self):
        orders = {o.symbol: (o.side, o.quantity)
                  for o in self.guard.anchor_orders({"NIFTYBEES": 100.0, "MON100": 200.0}, self.view(100_000))}
        self.assertEqual(orders["NIFTYBEES"], ("BUY", 200))   # India 20% of ₹1L / ₹100
        self.assertEqual(orders["MON100"], ("BUY", 125))      # US 25% of ₹1L / ₹200

    def test_a_bucket_inside_the_band_is_left_alone(self):
        v = self.view(80_000, holdings={"NIFTYBEES": (200, 100.0)})   # India exactly 20%
        orders = {o.symbol for o in self.guard.anchor_orders({"NIFTYBEES": 100.0}, v)}
        self.assertNotIn("NIFTYBEES", orders)

    def test_a_bucket_above_the_band_is_trimmed(self):
        v = self.view(70_000, holdings={"NIFTYBEES": (300, 100.0)})   # India 30%
        nifty = next(o for o in self.guard.anchor_orders({"NIFTYBEES": 100.0}, v) if o.symbol == "NIFTYBEES")
        self.assertEqual((nifty.side, nifty.quantity), ("SELL", 100))  # 30k → 20k

    def test_tom_picks_an_equivalent_us_etf_when_default_has_no_price(self):
        # MON100 unpriced this cycle; TOM rolls to the next US candidate.
        order = next(o for o in self.guard.anchor_orders({"NIFTYBEES": 100.0, "MAFANG": 50.0}, self.view(100_000))
                     if o.symbol in self.plan.buckets[1].candidates)
        self.assertEqual(order.symbol, "MAFANG")

    def test_satellite_is_capped_at_forty_five_percent(self):
        # ₹20k anchor + ₹40k stocks + ₹20k cash = ₹80k; satellite cap 45% = ₹36k < ₹40k held → no room.
        v = self.view(20_000, holdings={"NIFTYBEES": (200, 100.0), "TCS": (400, 100.0)})
        verdict = self.guard.check_buy("INFY", 100.0, 8_000.0, v)
        self.assertFalse(verdict.approved)
        self.assertIn("satellite", verdict.reason)

    def test_anchor_etfs_are_never_traded_by_the_lenses_or_stopped_out(self):
        v = self.view(40_000, holdings={"NIFTYBEES": (600, 100.0), "MON100": (100, 100.0)},
                      prices={"NIFTYBEES": 80.0, "MON100": 80.0})   # both below cost
        self.assertEqual(self.guard.stop_loss_exits(v), [])
        self.assertFalse(self.guard.check_sell("MON100", 10, v).approved)
        self.assertFalse(self.guard.check_buy("NIFTYBEES", 80.0, 1_000, v).approved)

    def test_anchor_does_not_count_toward_open_positions(self):
        holdings = {f"S{i}": (1, 10.0) for i in range(5)}
        holdings["NIFTYBEES"] = (600, 100.0)
        v = self.view(39_950, holdings=holdings)
        self.assertTrue(self.guard.check_buy("NEW", 10.0, 500.0, v).approved)

    def test_engine_buys_both_anchor_buckets_on_the_first_cycle(self):
        broker = FakeBroker(cash=100_000)
        market = FakeMarket(True, {}, closes={"NIFTYBEES_price": 290.0, "MON100_price": 200.0})
        with tempfile.TemporaryDirectory() as tmp:
            engine = TomEngine(market, data_dir=tmp, broker=broker, universe=(), clock=lambda: NOW,
                               plan=self.plan)
            report = engine.run_cycle()
            self.assertIn("CORE_REBALANCE", [d["path"] for d in report.trades])
            self.assertEqual(broker.account["holdings"]["NIFTYBEES"]["quantity"], 68)    # ₹20k / 290
            self.assertEqual(broker.account["holdings"]["MON100"]["quantity"], 125)      # ₹25k / 200
            engine.run_cycle()                                                            # in band now
            self.assertEqual(broker.account["holdings"]["NIFTYBEES"]["quantity"], 68)


def _fake_pipeline(pos, neg):
    """A stand-in Hugging Face pipeline that gives every text the same probabilities."""
    return mock.Mock(side_effect=lambda texts, **_kw: [[{"label": "positive", "score": pos},
                                                         {"label": "negative", "score": neg},
                                                         {"label": "neutral", "score": 1 - pos - neg}]
                                                        for _ in texts])


class SentimentModelTests(unittest.TestCase):
    def test_falls_back_when_the_model_cannot_load(self):
        model = SentimentModel("x", loader=mock.Mock(side_effect=OSError("no model")))
        self.assertIsNone(model.score(["Infosys beats estimates"]))
        self.assertTrue(model.status.startswith("unavailable"))
        self.assertIsNone(model.score(["Second call doesn't retry the load"]))
        self.assertEqual(model._loader.call_count, 1)

    def test_scores_are_positive_minus_negative_and_cached(self):
        fake = _fake_pipeline(0.9, 0.05)
        model = SentimentModel("x", loader=lambda _n: fake)
        self.assertEqual(model.score(["Profit jumps"]), [0.85])
        self.assertEqual(model.score(["Profit jumps"]), [0.85])
        self.assertEqual(fake.call_count, 1)                    # second call came from the cache

    def test_unknown_labels_disable_the_model(self):
        odd = mock.Mock(return_value=[[{"label": "LABEL_0", "score": 1.0}]])
        model = SentimentModel("x", loader=lambda _n: odd)
        self.assertIsNone(model.score(["text"]))


class SentimentEnsembleTests(unittest.TestCase):
    def ensemble(self, pipelines):
        """pipelines: model key -> fake pipeline, or an Exception to make that model fail."""
        def loader(hf_name):
            key = next(s.key for s in SENTIMENT_MODELS if s.hf_name == hf_name)
            result = pipelines[key]
            if isinstance(result, Exception):
                raise result
            return result
        return SentimentEnsemble(loader=loader)

    def test_weights_are_80_10_10_and_every_model_runs(self):
        fakes = {"deberta": _fake_pipeline(1.0, 0.0), "distilroberta": _fake_pipeline(0.0, 1.0),
                 "finbert": _fake_pipeline(0.0, 1.0)}
        [result] = self.ensemble(fakes).score(["headline"])
        self.assertAlmostEqual(result.score, 0.8 * 1 + 0.1 * -1 + 0.1 * -1)
        self.assertEqual(result.models_used, 3)
        self.assertAlmostEqual(result.agreement, 0.0)           # +1 vs -1: complete disagreement
        self.assertTrue(all(f.call_count == 1 for f in fakes.values()))

    def test_a_failed_checker_is_covered_by_the_others(self):
        fakes = {"deberta": _fake_pipeline(0.6, 0.0), "distilroberta": OSError("gone"),
                 "finbert": _fake_pipeline(0.0, 0.0)}
        [result] = self.ensemble(fakes).score(["headline"])
        self.assertAlmostEqual(result.score, (0.8 * 0.6 + 0.1 * 0.0) / 0.9, places=4)
        self.assertEqual(set(result.per_model), {"deberta", "finbert"})

    def test_main_model_failing_still_scores_from_the_checkers(self):
        fakes = {"deberta": OSError("gone"), "distilroberta": _fake_pipeline(0.5, 0.0),
                 "finbert": _fake_pipeline(0.7, 0.0)}
        [result] = self.ensemble(fakes).score(["headline"])
        self.assertAlmostEqual(result.score, 0.6)

    def test_all_models_failing_returns_none(self):
        fakes = {k: OSError("gone") for k in ("finbert", "distilroberta", "deberta")}
        self.assertIsNone(self.ensemble(fakes).score(["headline"]))


class SentimentCheckInLensTests(unittest.TestCase):
    def item(self, scores, agreement):
        return NewsItem("h", sum(scores.values()) / 3, 1.0, NOW - timedelta(hours=1), "ensemble",
                        tuple(sorted(scores.items())), agreement)

    def test_disagreement_cuts_confidence_and_is_explained(self):
        rising = [90 + i * 0.4 for i in range(25)]
        agree = [self.item({"finbert": 0.8, "distilroberta": 0.8, "deberta": 0.7}, 0.95)]
        clash = [self.item({"finbert": 0.8, "distilroberta": -0.6, "deberta": -0.5}, 0.3)]
        calm = ClassicalLens().evaluate(snapshot(price=102, closes=rising, items=agree), TomSettings())
        torn = ClassicalLens().evaluate(snapshot(price=102, closes=rising, items=clash), TomSettings())
        self.assertIn("Sentiment models agree", calm.reasons[1])
        self.assertIn("finbert +0.80", calm.reasons[1])
        self.assertIn("Sentiment models disagree", torn.reasons[1])
        self.assertLess(torn.confidence, calm.confidence)


# ── debate ────────────────────────────────────────────────────────────────────

class FakeChat:
    def __init__(self, verdict='{"action": "BUY", "confidence": 0.7, "reason": "strong results"}', fail=False):
        self.verdict, self.fail, self.calls = verdict, fail, []

    def complete(self, system, user, *, json_mode=False, max_tokens=700):
        self.calls.append(system.split(".")[1] if "." in system else system)
        if self.fail:
            raise LLMError("Groq HTTP 429")
        return self.verdict if json_mode else "an argument"


class DebateTests(unittest.TestCase):
    def test_bull_then_bear_then_judge(self):
        chat = FakeChat()
        snap = snapshot(items=[news(0.6)])
        result = Debate(chat).run(snap, view(Action.BUY, 0.5, 0.6), view(Action.HOLD, 0, 0),
                                  Tom().decide(view(Action.BUY, 0.5, 0.6), view(Action.HOLD, 0, 0), TomSettings()))
        self.assertEqual(len(chat.calls), 3)
        self.assertEqual((result.action, result.confidence), (Action.BUY, 0.7))

    def test_verdict_parsing(self):
        self.assertEqual(parse_verdict('Sure: {"action":"hold","confidence":2,"reason":"mixed"}'),
                         (Action.HOLD, 1.0, "mixed"))
        with self.assertRaises(LLMError):
            parse_verdict("I think buy")
        with self.assertRaises(LLMError):
            parse_verdict('{"action": "YOLO", "confidence": 0.5}')

    def test_budget_resets_each_day(self):
        b = DebateBudget.for_today({"day": "2025-06-09", "calls": 119}, NOW.date())
        self.assertEqual(b.calls, 0)
        b = DebateBudget.for_today({"day": NOW.date().isoformat(), "calls": MAX_CALLS_PER_DAY - 2}, NOW.date())
        self.assertFalse(b.can_afford(3))

    def test_budget_splits_the_day_into_two_halves(self):
        # The morning can spend at most its half; the afternoon's half stays untouched.
        b = DebateBudget(NOW.date().isoformat(), cap=MAX_CALLS_PER_DAY)
        half = b.window_cap()
        self.assertGreater(half, 0)
        while b.can_afford(CALLS_PER_DEBATE, morning=True):
            b.spend(CALLS_PER_DEBATE, morning=True)
        self.assertFalse(b.can_afford(CALLS_PER_DEBATE, morning=True))    # morning share spent
        self.assertTrue(b.can_afford(CALLS_PER_DEBATE, morning=False))    # afternoon share untouched
        self.assertLessEqual(b.morning_calls, half)

    def test_highest_conviction_reserve_is_a_separate_once_a_day_pool(self):
        b = DebateBudget(NOW.date().isoformat(), cap=MAX_CALLS_PER_DAY)
        for m in (True, False):                                           # spend both half-day shares
            while b.can_afford(CALLS_PER_DEBATE, morning=m):
                b.spend(CALLS_PER_DEBATE, morning=m)
        self.assertFalse(b.can_afford(CALLS_PER_DEBATE, morning=False))   # normal budget gone
        self.assertTrue(b.can_afford(CALLS_PER_DEBATE, reserve=True))     # the reserve is still there
        b.spend(CALLS_PER_DEBATE, reserve=True)
        self.assertFalse(b.can_afford(CALLS_PER_DEBATE, reserve=True))    # one debate, once a day
        self.assertLessEqual(b.calls + b.reserve_calls, MAX_CALLS_PER_DAY)  # never past the day's cap

    def test_budget_windows_round_trip_through_state(self):
        b = DebateBudget(NOW.date().isoformat(), cap=MAX_CALLS_PER_DAY)
        b.spend(CALLS_PER_DEBATE, morning=True)
        b.spend(CALLS_PER_DEBATE, reserve=True)
        restored = DebateBudget.for_today(b.to_dict(), NOW.date(), cap=MAX_CALLS_PER_DAY)
        self.assertEqual((restored.calls, restored.morning_calls, restored.reserve_calls),
                         (b.calls, b.morning_calls, b.reserve_calls))

    def test_tom_only_follows_a_side_a_lens_supported(self):
        tom, s = Tom(), TomSettings()
        c, b = view(Action.BUY, 0.5, 0.6), view(Action.HOLD, 0, 0)
        rule = tom.decide(c, b, s)
        buy = DebateResult(Action.BUY, 0.7, "ok", "", "")
        sell = DebateResult(Action.SELL, 0.9, "ok", "", "")
        weak = DebateResult(Action.BUY, 0.4, "meh", "", "")
        self.assertEqual(tom.consider_debate(rule, buy, c, b, s).action, Action.BUY)
        self.assertEqual(tom.consider_debate(rule, sell, c, b, s).action, Action.HOLD)   # no lens said SELL
        self.assertEqual(tom.consider_debate(rule, weak, c, b, s).action, Action.HOLD)   # under the bar
        self.assertEqual(tom.consider_debate(rule, buy, c, b, s).path, DecisionPath.DEBATE)


class EngineDebateTests(unittest.TestCase):
    def contested_market(self, n):
        # Each stock: zig-zag uptrend breaking out, no news -> classical BUY, behavioural
        # has no opinion -> TOM must tie-break, which makes it a close call worth debating.
        closes = [80.0]
        for i in range(119):
            closes.append(closes[-1] + (0.6 if i % 2 == 0 else -0.3))
        snaps = {f"S{i}": MarketSnapshot(f"S{i}", NOW, closes[-1] + 0.1, closes[-1], tuple(closes), (), 0.0)
                 for i in range(n)}
        return FakeMarket(True, snaps)

    def run_engine(self, chat, n=5):
        broker = FakeBroker(cash=100_000)
        with tempfile.TemporaryDirectory() as tmp:
            engine = TomEngine(self.contested_market(n), data_dir=tmp, broker=broker,
                               universe=tuple(f"S{i}" for i in range(n)), clock=lambda: NOW, plan=None,
                               debater=Debate(chat))
            report = engine.run_cycle()
            return report, engine.load_state(), Reviewer(tmp).records()

    def test_only_close_calls_are_debated_and_capped_per_cycle(self):
        chat = FakeChat()
        report, state, records = self.run_engine(chat, n=5)
        contested = [d for d in report.decisions if d["path"] in ("TIE_BREAK", "VETOED", "DEBATE")]
        self.assertGreater(len(contested), 3, report.decisions)
        self.assertEqual(report.debates, 3)                   # MAX_DEBATES_PER_CYCLE
        self.assertEqual(len(chat.calls), 9)                  # 3 calls per debate
        self.assertEqual(state["debate_budget"]["calls"], 9)
        debated = [r for r in records if r.get("debate")]
        self.assertEqual(len(debated), 3)
        self.assertEqual(debated[0]["debate"]["bull"], "an argument")

    def mixed_conviction_market(self):
        # SLOUD: a strong breakout (classical BUY ~0.53); SFAINT: a gentle drift
        # (classical BUY ~0.26). Both are tie-break close calls, but only SLOUD clears
        # MIN_CONVICTION_TO_DEBATE, so only it should ever spend a (paid) debate slot.
        def closes(up, dn):
            out = [80.0]
            for i in range(119):
                out.append(out[-1] + (up if i % 2 == 0 else dn))
            return tuple(out)
        snaps = {}
        for sym, (up, dn) in {"SLOUD": (0.6, -0.3), "SFAINT": (0.35, -0.3)}.items():
            cl = closes(up, dn)
            snaps[sym] = MarketSnapshot(sym, NOW, cl[-1] + 0.1, cl[-1], cl, (), 0.0)
        return FakeMarket(True, snaps)

    def test_only_strong_close_calls_spend_a_debate_slot(self):
        chat = FakeChat()
        broker = FakeBroker(cash=100_000)
        with tempfile.TemporaryDirectory() as tmp:
            engine = TomEngine(self.mixed_conviction_market(), data_dir=tmp, broker=broker,
                               universe=("SLOUD", "SFAINT"), clock=lambda: NOW, plan=None,
                               debater=Debate(chat))
            report = engine.run_cycle()
            paths = {d["symbol"]: d["path"] for d in report.decisions}
            self.assertEqual(report.debates, 1)            # only SLOUD cleared the conviction bar
            self.assertEqual(len(chat.calls), 3)           # one debate = 3 Groq calls, not 6
            self.assertEqual(paths["SLOUD"], "DEBATE")     # the loud contest was debated
            self.assertNotEqual(paths["SFAINT"], "DEBATE")  # the faint near-tie never got a slot
            self.assertNotIn("SFAINT", broker.account["holdings"])  # and so was never bought undebated

    def test_a_rate_limited_debate_falls_back_and_stops_further_debates(self):
        chat = FakeChat(fail=True)                     # every call raises "Groq HTTP 429"
        report, state, _ = self.run_engine(chat, n=3)
        self.assertEqual(report.debates, 0)
        self.assertEqual(len(chat.calls), 1)           # stopped after the first 429
        self.assertTrue(any("debate failed, TOM doesn't buy" in e for e in report.errors))
        self.assertTrue(any("skipped debates" in e for e in report.errors))
        self.assertTrue(all(d["path"] != "DEBATE" for d in report.decisions))
        self.assertEqual(report.trades, [], report.decisions)   # no close call bought without a debate
        self.assertEqual(len(report.decisions), 3)


class DebateGapTests(unittest.TestCase):
    """A close call with no successful debate must never buy, and a hold lasts the day."""

    UPTREND = tuple(80.0 + sum(0.6 if j % 2 == 0 else -0.3 for j in range(i)) for i in range(120))

    def close_call_market(self, n, news_items=()):
        # Zig-zag uptrend breaking out, so the classical lens says BUY and the
        # behavioural lens abstains -> TOM must tie-break: a close call worth debating.
        snaps = {f"S{i}": MarketSnapshot(f"S{i}", NOW, self.UPTREND[-1] + 0.1, self.UPTREND[-1],
                                         self.UPTREND, tuple(news_items), 0.0)
                 for i in range(n)}
        return FakeMarket(True, snaps)

    def engine(self, tmp, market, chat, universe):
        return TomEngine(market, data_dir=tmp, broker=FakeBroker(cash=100_000), universe=universe,
                         clock=lambda: NOW, plan=None, debater=Debate(chat))

    def test_a_failed_debate_means_no_buy(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = self.engine(tmp, self.close_call_market(1), FakeChat(fail=True), ("S0",))
            report = engine.run_cycle()
            self.assertEqual(report.trades, [], report.decisions)
            self.assertEqual(report.decisions[0]["decision"], "HOLD")
            self.assertIn("doesn't buy", report.decisions[0]["reason"])
            self.assertIn("S0", engine.load_state()["held_today"]["news_ts"])

    def test_the_daily_debate_limit_means_no_buy(self):
        # Pretend the whole day's Groq budget is already spent before the cycle runs.
        with tempfile.TemporaryDirectory() as tmp:
            engine = self.engine(tmp, self.close_call_market(1), FakeChat(), ("S0",))
            state = {"debate_budget": {"day": NOW.date().isoformat(), "calls": MAX_CALLS_PER_DAY}}
            write_json_atomic(os.path.join(tmp, "state.json"), state)
            report = engine.run_cycle()
            self.assertEqual(report.debates, 0)
            self.assertEqual(report.trades, [], report.decisions)
            self.assertIn("daily debate limit", report.decisions[0]["reason"])

    def test_a_hold_verdict_lasts_the_day_without_fresh_news(self):
        chat = FakeChat(verdict='{"action": "HOLD", "confidence": 0.6, "reason": "mixed"}')
        with tempfile.TemporaryDirectory() as tmp:
            engine = self.engine(tmp, self.close_call_market(1), chat, ("S0",))
            self.assertEqual(engine.run_cycle().debates, 1)
            self.assertEqual(len(chat.calls), 3)
            second = engine.run_cycle()
            self.assertEqual(second.debates, 0)                 # held, not re-debated
            self.assertEqual(len(chat.calls), 3)                # no new Groq calls spent
            self.assertEqual(second.decisions[0]["decision"], "HOLD")
            self.assertIn("keeps the hold", second.decisions[0]["reason"])

    def test_fresh_news_re_opens_a_held_close_call(self):
        chat = FakeChat(verdict='{"action": "HOLD", "confidence": 0.6, "reason": "mixed"}')
        first = MarketSnapshot("S0", NOW, self.UPTREND[-1] + 0.1, self.UPTREND[-1], self.UPTREND, (), 0.0)
        later = MarketSnapshot("S0", NOW, self.UPTREND[-1] + 0.1, self.UPTREND[-1], self.UPTREND,
                               (news(0.2, hours_ago=0.5),), 0.0)
        market = FakeMarket(True, {"S0": first})
        with tempfile.TemporaryDirectory() as tmp:
            engine = self.engine(tmp, market, chat, ("S0",))
            engine.run_cycle()
            self.assertEqual(len(chat.calls), 3)
            market.snapshots["S0"] = later                      # a fresh headline arrives
            self.assertEqual(engine.run_cycle().debates, 1)     # re-opened and debated again
            self.assertEqual(len(chat.calls), 6)

    def test_a_crowded_out_close_call_stays_eligible_next_cycle(self):
        # Five close calls, only three debate slots per cycle: the other two are held
        # without a settled verdict, so they are NOT remembered as a day-long hold.
        with tempfile.TemporaryDirectory() as tmp:
            engine = self.engine(tmp, self.close_call_market(5), FakeChat(),
                                 tuple(f"S{i}" for i in range(5)))
            report = engine.run_cycle()
            self.assertEqual(report.debates, 3)
            remembered = set(engine.load_state()["held_today"]["news_ts"])
            self.assertEqual(len(remembered), 0)                # crowd-out is not a settled hold

    def test_freed_cash_re_opens_a_cash_blocked_hold(self):
        # A name turned away earlier only for lack of capital (on the day's cash-waitlist) and
        # now a sticky hold must be re-read the moment cash rises -- not frozen as "already held".
        chat = FakeChat(verdict='{"action": "HOLD", "confidence": 0.6, "reason": "mixed"}')
        with tempfile.TemporaryDirectory() as tmp:
            engine = self.engine(tmp, self.close_call_market(1), chat, ("S0",))
            self.assertEqual(engine.run_cycle().debates, 1)      # S0 debated -> HOLD -> sticky
            self.assertEqual(engine.run_cycle().debates, 0)      # still sticky, not re-debated
            self.assertEqual(len(chat.calls), 3)
            state = engine.load_state()                          # mark S0 cash-waitlisted; pretend less cash before
            state["held_today"]["cash_waitlist"] = ["S0"]
            state["held_today"]["cash_seen"] = 0.0
            write_json_atomic(os.path.join(tmp, "state.json"), state)
            third = engine.run_cycle()                           # cash is now higher -> S0 re-opened
            self.assertEqual(third.debates, 1)                   # re-read fresh, not auto-held
            self.assertEqual(len(chat.calls), 6)
            self.assertEqual(engine.load_state()["held_today"]["cash_waitlist"], [])  # waitlist cleared

    def test_a_failed_debate_still_allows_a_protective_sell(self):
        falling = tuple(110.0 - i * 0.4 for i in range(60))
        snap = MarketSnapshot("S0", NOW, falling[-1] - 0.1, falling[-1], falling, (news(-0.8),), 0.0)
        broker = FakeBroker(cash=10_000, holdings={"S0": {"quantity": 10, "average_cost": 88.0}})
        with tempfile.TemporaryDirectory() as tmp:
            engine = TomEngine(FakeMarket(True, {"S0": snap}), data_dir=tmp, broker=broker,
                               universe=("S0",), clock=lambda: NOW, plan=None, debater=Debate(FakeChat(fail=True)))
            report = engine.run_cycle()
            sells = [d for d in report.decisions if d["decision"] == "SELL"]
            self.assertTrue(sells, report.decisions)            # a close-call sell isn't blocked

    def test_new_news_helpers(self):
        snap = snapshot(items=[news(0.5, hours_ago=3), news(0.5, hours_ago=1)])
        newest = (NOW - timedelta(hours=1)).isoformat()
        self.assertEqual(TomEngine._newest_news(snap), newest)
        self.assertFalse(TomEngine._has_new_news(snap, newest))                       # nothing newer
        self.assertTrue(TomEngine._has_new_news(snap, (NOW - timedelta(hours=5)).isoformat()))
        self.assertTrue(TomEngine._has_new_news(snap, ""))                            # held with no dated news
        self.assertEqual(TomEngine._newest_news(snapshot(items=())), "")
        self.assertFalse(TomEngine._has_new_news(snapshot(items=()), ""))


class FixedMind:
    """A Mind that always gives the same opinion, for tests."""
    def __init__(self, name, direction=UP, confidence=0.7):
        self.name, self._dir, self._conf = name, direction, confidence

    def opine(self, snapshot):
        return Opinion(self.name, snapshot.symbol, self._dir, self._conf, "fixed")


class MindsTests(unittest.TestCase):
    """The Minds advise and are graded; in Stage 1 they carry no weight in any trade."""

    def test_opinion_from_forecast_reads_direction_and_confidence(self):
        snap = snapshot(price=100.0)
        self.assertEqual(opinion_from_forecast("m", snap, 105.0).direction, UP)          # +5% -> up
        self.assertEqual(opinion_from_forecast("m", snap, 105.0).confidence, 1.0)         # >=full-confidence move -> capped at 1.0
        self.assertEqual(opinion_from_forecast("m", snap, 95.0).direction, DOWN)
        self.assertEqual(opinion_from_forecast("m", snap, 100.2).direction, UNSURE)       # +0.2% inside the flat band
        from tom.minds import FULL_CONFIDENCE_MOVE
        self.assertAlmostEqual(opinion_from_forecast("m", snap, 101.0).confidence,
                               min(0.01 / FULL_CONFIDENCE_MOVE, 1.0), places=4)           # a 1% move, scaled to the full-confidence move

    def test_a_forecast_mind_degrades_to_unsure(self):
        class Breaks(ForecastMind):
            name = "breaks"
            def predict_price(self, snapshot):
                raise RuntimeError("model not installed")

        class NoHistory(ForecastMind):
            name = "nohist"
            def predict_price(self, snapshot):
                return None

        snap = snapshot()
        self.assertEqual(Breaks().opine(snap).direction, UNSURE)
        self.assertIn("unavailable", Breaks().opine(snap).reason)
        self.assertEqual(NoHistory().opine(snap).direction, UNSURE)

    def test_the_book_records_and_grades(self):
        decided = NOW - timedelta(days=20)                       # well past the 5-day horizon
        target = add_trading_days(decided.date(), 5)
        closes = lambda sym: [(target, 110.0)]                   # +10% from a base of 100
        with tempfile.TemporaryDirectory() as tmp:
            book = MindsBook(tmp)
            book.record(Opinion("bull", "INFY", UP, 0.8, "r"), decided_at=decided, base_price=100.0)
            book.record(Opinion("bear", "INFY", DOWN, 0.8, "r"), decided_at=decided, base_price=100.0)
            book.record(Opinion("shy", "INFY", UNSURE, 0.0, "r"), decided_at=decided, base_price=100.0)
            self.assertEqual(book.fill_outcomes(closes, NOW.date()), 2)   # the two sure calls
            scores = score_minds(book.records())
            self.assertEqual(scores["bull"].hit_rate, 1.0)               # up was right
            self.assertEqual(scores["bear"].hit_rate, 0.0)               # down was wrong
            self.assertIsNone(scores["shy"].hit_rate)                    # unsure is never graded
            self.assertEqual(scores["shy"].unsure, 1)

    def test_engine_run_minds_records_every_mind_per_stock(self):
        market = FakeMarket(True, {"INFY": snapshot(symbol="INFY"), "SBIN": snapshot(symbol="SBIN")})
        panel = MindsPanel((FixedMind("M1"), FixedMind("M2")))
        with tempfile.TemporaryDirectory() as tmp:
            engine = TomEngine(market, data_dir=tmp, broker=FakeBroker(), universe=("INFY", "SBIN"),
                               clock=lambda: NOW, plan=None, minds=panel)
            report = engine.run_minds()
            self.assertEqual(report.opinions, 4)                         # 2 minds x 2 stocks
            self.assertEqual(set(report.scores), {"M1", "M2"})
            self.assertEqual(len(MindsBook(tmp).records()), 4)

    def test_run_minds_is_a_no_op_without_a_panel(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = TomEngine(FakeMarket(True, {}), data_dir=tmp, broker=FakeBroker(),
                               universe=("INFY",), clock=lambda: NOW, plan=None)
            self.assertEqual(engine.run_minds().opinions, 0)

    def test_the_default_panel_has_both_families(self):
        panel = MindsPanel.default()
        self.assertEqual(len(panel.minds), 7)                 # 4 forecasters + 3 predictors
        self.assertEqual(len(panel.families["forecaster"]), 4)
        self.assertEqual(len(panel.families["predictor"]), 3)

    def test_a_predictor_mind_is_tagged_and_degrades_to_unsure(self):
        from tom.mind_models import GraniteTTMMind, SundialMind, TimeMoEMind
        for mind_cls in (TimeMoEMind, GraniteTTMMind, SundialMind):
            op = mind_cls().opine(snapshot())                 # library absent -> UNSURE, still tagged
            self.assertEqual(op.direction, UNSURE)
            self.assertEqual(op.family, "predictor")

    def test_score_keeps_each_minds_family(self):
        with tempfile.TemporaryDirectory() as tmp:
            book = MindsBook(tmp)
            book.record(Opinion("f", "INFY", UP, 0.6, "r"), decided_at=NOW, base_price=100.0)
            book.record(Opinion("p", "INFY", UP, 0.6, "r", family="predictor"),
                        decided_at=NOW, base_price=100.0)
            scores = score_minds(book.records())
            self.assertEqual(scores["f"].family, "forecaster")
            self.assertEqual(scores["p"].family, "predictor")

    def test_vote_weights_forecasters_full_and_a_lone_predictor_half(self):
        ops = [{"family": "forecaster", "direction": UP, "confidence": 1.0},
               {"family": "predictor", "direction": DOWN, "confidence": 1.0}]
        v = tally_votes(ops)                          # +1.0 (w1) and -1.0 (w0.5) -> net +0.5, weight 1.5
        self.assertEqual(v.direction, UP)
        self.assertAlmostEqual(v.strength, round(0.5 / 1.5, 4))

    def test_three_agreeing_predictors_can_outweigh_the_forecasters(self):
        ops = ([{"family": "forecaster", "direction": UP, "confidence": 1.0} for _ in range(4)]
               + [{"family": "predictor", "direction": DOWN, "confidence": 1.0} for _ in range(3)])
        v = tally_votes(ops)                          # forecasters +4, united predictors 3x1.5 = -4.5 -> DOWN
        self.assertEqual(v.direction, DOWN)

    def test_all_unsure_is_no_vote(self):
        v = tally_votes([{"family": "forecaster", "direction": UNSURE, "confidence": 0.0}])
        self.assertEqual((v.direction, v.strength), (UNSURE, 0.0))

    def test_votes_by_symbol_only_uses_the_given_day(self):
        records = [{"symbol": "INFY", "decided_at": "2026-12-06T09:00:00", "family": "forecaster",
                    "direction": UP, "confidence": 0.8},
                   {"symbol": "INFY", "decided_at": "2026-12-05T09:00:00", "family": "forecaster",
                    "direction": DOWN, "confidence": 0.8}]
        votes = votes_by_symbol(records, "2026-12-06")
        self.assertEqual(set(votes), {"INFY"})
        self.assertEqual(votes["INFY"].direction, UP)

    def test_minds_vote_nudges_a_borderline_call_but_never_overrules(self):
        tom, s = Tom(), TomSettings()                 # confidence bar 0.55
        up, down = MindsVote(UP, 1.0, "up", "up", ""), MindsVote(DOWN, 1.0, "down", "down", "")
        weak = (view(Action.BUY, 0.6, 0.50), view(Action.BUY, 0.6, 0.50))     # 0.50 confidence, under the bar
        self.assertEqual(tom.decide(*weak, s).action, Action.HOLD)            # vetoed without the vote
        self.assertEqual(tom.decide(*weak, s, up).action, Action.BUY)         # an agreeing vote tips it over
        strong = (view(Action.BUY, 0.9, 0.95), view(Action.BUY, 0.9, 0.95))   # a clear BUY
        self.assertEqual(tom.decide(*strong, s, down).action, Action.BUY)     # a disagreeing vote can't flip it
        holds = (view(Action.HOLD, 0, 0), view(Action.HOLD, 0, 0))
        self.assertEqual(tom.decide(*holds, s, up).path, DecisionPath.NO_SIGNAL)   # never starts a trade on two holds


class StockFilterTests(unittest.TestCase):
    """The funnel ranks a pool on daily closes and hands the cycle a watchlist."""

    @staticmethod
    def rising(n=60, start=100.0, step=1.0):
        return [start + step * i for i in range(n)]

    def test_score_rewards_an_uptrend_breakout_over_a_flat_line(self):
        up = self.rising()
        up_score = stock_filter.score_stock(up[:-1], up[-1], benchmark_return=0.0)
        flat = [100.0] * 60
        flat_score = stock_filter.score_stock(flat[:-1], flat[-1], benchmark_return=0.0)
        self.assertIsNotNone(up_score)
        self.assertGreater(up_score.points, 30)          # trend + breakout + strength vs NIFTY
        self.assertGreater(up_score.points, flat_score.points)

    def test_too_little_history_is_skipped(self):
        self.assertIsNone(stock_filter.score_stock([100.0] * 10, 100.0))

    def test_volume_surge_adds_points_over_a_quiet_tape(self):
        up = self.rising()
        quiet = [1000.0] * 60
        surge = [1000.0] * 59 + [3000.0]        # today 3x its average
        quiet_score = stock_filter.score_stock(up[:-1], up[-1], volumes=quiet)
        surge_score = stock_filter.score_stock(up[:-1], up[-1], volumes=surge)
        self.assertGreater(surge_score.points, quiet_score.points)
        self.assertIn("volume", surge_score.reason)

    def test_liquid_universe_cuts_by_price_turnover_and_restricted(self):
        rows = {
            "BIG":   (500.0, 10_000, 9_000.0),   # high turnover — kept
            "MID":   (200.0,  5_000, 3_000.0),   # kept
            "PENNY": (12.0,  99_999, 8_000.0),   # below the price floor — dropped
            "THIN":  (300.0,     10,    40.0),   # below the turnover floor — dropped
            "BANNED":(400.0, 20_000, 9_999.0),   # on the ASM/GSM list — dropped
        }
        liquid = stock_filter.liquid_universe(rows, exclude={"BANNED"}, top_n=10)
        self.assertEqual(liquid, ["BIG", "MID"])   # ordered by traded value, floors applied

    def test_liquid_universe_caps_at_top_n_by_turnover(self):
        rows = {f"S{i}": (100.0, 1000, float(i) * 1000) for i in range(1, 11)}
        liquid = stock_filter.liquid_universe(rows, top_n=3)
        self.assertEqual(liquid, ["S10", "S9", "S8"])

    def test_median_turnover_floor_drops_a_pump_day_spike(self):
        # Both clear today's floor; PUMP only because one session spiked. The median
        # floor keeps the normally-liquid name and drops the normally-thin one.
        rows = {
            "LIQUID": (300.0, 10_000, 8_000.0),   # typically liquid
            "PUMP":   (300.0, 90_000, 8_000.0),   # huge today, normally thin
        }
        medians = {"LIQUID": 7_500.0, "PUMP": 120.0}   # ₹75 crore vs ₹1.2 crore typical
        liquid = stock_filter.liquid_universe(rows, median_turnovers=medians, top_n=10)
        self.assertEqual(liquid, ["LIQUID"])
        # Without the median map (fallback path) only today's floor applies — both pass.
        self.assertEqual(sorted(stock_filter.liquid_universe(rows, top_n=10)), ["LIQUID", "PUMP"])

    def test_news_event_score_rewards_positive_relevant_news_only(self):
        self.assertGreater(stock_filter.news_event_score([(0.8, 1.0), (0.6, 0.9)]), 0)
        self.assertEqual(stock_filter.news_event_score([(-0.9, 1.0)]), 0.0)   # bad news earns nothing
        self.assertEqual(stock_filter.news_event_score([]), 0.0)

    def test_event_points_lift_a_stock_with_strong_news(self):
        up = self.rising()
        plain = stock_filter.score_stock(up[:-1], up[-1])
        with_news = stock_filter.score_stock(up[:-1], up[-1], event_score=1.0)
        self.assertAlmostEqual(with_news.points - plain.points, stock_filter.EVENT_POINTS)
        self.assertIn("news", with_news.reason)

    def test_engine_event_pass_promotes_the_stock_with_news(self):
        base = [(NOW.date() - timedelta(days=60 - i), 100.0 + i * 0.1) for i in range(60)]
        market = FakeMarket(True, {"B": snapshot(symbol="B", closes=[c for _d, c in base],
                                                 items=[news(0.9), news(0.8)])},
                            closes={"A": base, "B": base, "C": base})
        with tempfile.TemporaryDirectory() as tmp:
            engine = TomEngine(market, data_dir=tmp, broker=FakeBroker(), clock=lambda: NOW, plan=None)
            report = engine.run_filter(pool=("A", "B", "C"))
            self.assertEqual(report.top[0]["symbol"], "B")       # identical charts; news broke the tie
            self.assertIn("news", report.top[0]["reason"])

    def test_window_return(self):
        self.assertAlmostEqual(stock_filter.window_return([100.0] * 21 + [110.0], n=20), 0.10, places=4)

    def test_rank_pool_orders_best_first_caps_and_skips_short_history(self):
        pool = {"UP": self.rising(), "FLAT": [100.0] * 60, "SHORT": [100.0] * 10}
        ranked = stock_filter.rank_pool(pool, benchmark_return=0.0, top_n=2)
        self.assertEqual([s.symbol for s in ranked][0], "UP")   # best first
        self.assertEqual(len(ranked), 2)                        # capped at top_n
        self.assertNotIn("SHORT", [s.symbol for s in ranked])   # too little history

    def test_engine_run_filter_writes_the_days_watchlist(self):
        up = [(NOW.date() - timedelta(days=60 - i), 100.0 + i) for i in range(60)]
        flat = [(NOW.date() - timedelta(days=60 - i), 100.0) for i in range(60)]
        market = FakeMarket(True, {}, closes={"UP": up, "FLAT": flat})
        with tempfile.TemporaryDirectory() as tmp:
            engine = TomEngine(market, data_dir=tmp, broker=FakeBroker(), clock=lambda: NOW, plan=None)
            report = engine.run_filter(pool=("UP", "FLAT"))
            self.assertEqual(report.ranked, 2)
            self.assertEqual(report.top[0]["symbol"], "UP")
            self.assertEqual(engine.load_state()["watchlist"]["symbols"][0], "UP")


_BHAV_HEADER = ("SYMBOL, SERIES, DATE1, PREV_CLOSE, OPEN_PRICE, HIGH_PRICE, LOW_PRICE, "
                "LAST_PRICE, CLOSE_PRICE, AVG_PRICE, TTL_TRD_QNTY, TURNOVER_LACS, NO_OF_TRADES, "
                "DELIV_QTY, DELIV_PER")
_BHAV_BASE = date(2024, 1, 1)   # well before NOW, so UP's rising close stays positive


def _bhav_csv(rows):
    """A full-bhavcopy CSV (NSE's leading-space headers and all) from (sym, series, close, vol, turnover)."""
    lines = [_BHAV_HEADER]
    for sym, series, close, vol, turn in rows:
        lines.append(f"{sym}, {series}, 01-DEC-2026, {close}, {close}, {close}, {close}, {close}, "
                     f"{close}, {close}, {vol}, {turn}, 100, 0, 0")
    return "\n".join(lines)


def _rising_bhav_fetch(day):
    """A day's bhavcopy where UP rises each day, FLAT is flat, PENNY is sub-₹50."""
    i = (day - _BHAV_BASE).days
    return _bhav_csv([("UP", "EQ", 100.0 + i, 5000, 5000.0),
                      ("FLAT", "EQ", 100.0, 5000, 5000.0),
                      ("PENNY", "EQ", 10.0, 99999, 9000.0)])


class NseUniverseTests(unittest.TestCase):
    """One bhavcopy a day, accumulated, feeds the funnel the whole market."""

    def test_parse_keeps_eq_only_and_reads_the_numbers(self):
        csv_text = _bhav_csv([("RELIANCE", "EQ", 1200.5, 1000, 500.0),
                              ("ILLIQ", "BE", 10.0, 5, 1.0),       # not EQ — dropped
                              ("BAD", "EQ", "oops", 1, 1)])         # unparseable — skipped
        rows = nse_universe.parse_bhavcopy(csv_text)
        self.assertEqual(set(rows), {"RELIANCE"})
        self.assertEqual(rows["RELIANCE"].close, 1200.5)
        self.assertEqual(rows["RELIANCE"].volume, 1000)
        self.assertEqual(rows["RELIANCE"].turnover, 500.0)

    def test_refresh_accumulates_history_and_trims_the_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            u = nse_universe.NseUniverse(tmp, fetch=_rising_bhav_fetch, max_sessions=5)
            fetched = u.refresh(NOW.date(), lookback=5)
            self.assertGreater(fetched, 0)
            self.assertLessEqual(len(u.sessions), 5)                 # window trimmed
            closes = u.closes_by_symbol({"UP"})["UP"]
            self.assertEqual(closes, sorted(closes))                 # oldest first, rising
            self.assertEqual(u.volumes_by_symbol({"UP"})["UP"][-1], 5000)
            self.assertAlmostEqual(u.latest_rows()["UP"][0], max(closes))

    def test_refresh_is_degrade_safe_when_nse_is_unreachable(self):
        with tempfile.TemporaryDirectory() as tmp:
            u = nse_universe.NseUniverse(tmp, fetch=lambda day: None)
            self.assertEqual(u.refresh(NOW.date(), lookback=5), 0)   # nothing fetched, nothing raised
            self.assertEqual(u.latest_rows(), {})

    def test_restricted_reads_a_local_asm_gsm_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, nse_universe.RESTRICTED_NAME), "w", encoding="utf-8") as fh:
                json.dump({"symbols": ["abc", "XyZ"]}, fh)
            u = nse_universe.NseUniverse(tmp, fetch=lambda day: None)
            self.assertEqual(u.restricted(), {"ABC", "XYZ"})

    def test_engine_run_filter_funnels_the_whole_market_to_a_watchlist(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = nse_universe.NseUniverse(tmp, fetch=_rising_bhav_fetch)
            engine = TomEngine(FakeMarket(True, {}), data_dir=tmp, broker=FakeBroker(),
                               clock=lambda: NOW, plan=None, universe_source=source)
            report = engine.run_filter()
            self.assertEqual(report.scanned, 3)                       # UP, FLAT, PENNY seen
            self.assertEqual(report.liquid, 2)                        # PENNY cut (sub-₹50)
            self.assertEqual(report.top[0]["symbol"], "UP")           # the uptrend wins
            self.assertEqual(engine.load_state()["watchlist"]["symbols"][0], "UP")

    def test_engine_run_filter_falls_back_to_the_pool_when_nse_is_empty(self):
        up = [(NOW.date() - timedelta(days=60 - i), 100.0 + i) for i in range(60)]
        market = FakeMarket(True, {}, closes={"UP": up, "FLAT": [(NOW.date(), 100.0)] * 1})
        with tempfile.TemporaryDirectory() as tmp:
            source = nse_universe.NseUniverse(tmp, fetch=lambda day: None)   # NSE unreachable
            engine = TomEngine(market, data_dir=tmp, broker=FakeBroker(),
                               clock=lambda: NOW, plan=None, universe_source=source)
            report = engine.run_filter(pool=("UP", "FLAT"))
            self.assertTrue(any("fallback pool" in e for e in report.errors))
            self.assertEqual(report.top[0]["symbol"], "UP")           # pool path still ranks


def _hist_fetch(symbols):
    """Fake Yahoo history: UP rises with a volume surge on its last day, FLAT is flat."""
    out = {}
    for s in symbols:
        rows = []
        for i in range(40):
            iso = (NOW.date() - timedelta(days=40 - i)).isoformat()
            close = 100.0 + i if s == "UP" else 100.0
            volume = 20000.0 if (s == "UP" and i == 39) else 5000.0
            rows.append((iso, close, volume))
        out[s] = rows
    return out


class HistoryFeedTests(unittest.TestCase):
    """The fallback feed: disk-cached closes + volume, so the funnel survives NSE being down."""

    def test_refresh_stores_closes_and_volumes_and_persists(self):
        with tempfile.TemporaryDirectory() as tmp:
            feed = HistoryFeed(tmp, fetch=_hist_fetch, max_sessions=30)
            self.assertEqual(feed.refresh(("UP", "FLAT")), 2)
            closes = feed.closes_by_symbol({"UP"})["UP"]
            self.assertEqual(closes, sorted(closes))                 # oldest first
            self.assertLessEqual(len(closes), 30)                    # window trimmed
            self.assertEqual(len(feed.volumes_by_symbol({"UP"})["UP"]), len(closes))
            reopened = HistoryFeed(tmp, fetch=lambda s: {})          # written to disk
            self.assertIn("UP", reopened.closes_by_symbol())

    def test_refresh_is_degrade_safe_when_yahoo_fails(self):
        def boom(_symbols):
            raise RuntimeError("yahoo down")
        with tempfile.TemporaryDirectory() as tmp:
            feed = HistoryFeed(tmp, fetch=boom)
            self.assertEqual(feed.refresh(("UP",)), 0)               # nothing stored, nothing raised
            self.assertEqual(feed.closes_by_symbol(), {})

    def test_engine_fallback_ranks_with_the_feeds_volume(self):
        with tempfile.TemporaryDirectory() as tmp:
            feed = HistoryFeed(tmp, fetch=_hist_fetch)
            engine = TomEngine(FakeMarket(True, {}), data_dir=tmp, broker=FakeBroker(),
                               clock=lambda: NOW, plan=None,
                               universe_source=nse_universe.NseUniverse(tmp, fetch=lambda d: None),
                               history_feed=feed)
            report = engine.run_filter(pool=("UP", "FLAT"))
            self.assertEqual(report.top[0]["symbol"], "UP")
            self.assertIn("volume", report.top[0]["reason"])         # volume points came from the feed


class MindRegisterTests(unittest.TestCase):
    """TOM's register of his own mind must match the code he actually runs."""

    def test_built_news_models_match_the_ensemble(self):
        built = {e.source for e in mind.by_part(mind.BUILT)[mind.CLASSICAL] if e.params_m}
        self.assertEqual(built, {spec.hf_name for spec in SENTIMENT_MODELS})

    def test_built_debate_roles_use_the_model_in_the_code(self):
        roles = [e for e in mind.by_part(mind.BUILT)[mind.BRAINS]
                 if e.group == "Debate" and e.params_m and not e.name.startswith("Backup")]
        self.assertEqual({e.name for e in roles}, {"Bull researcher", "Bear researcher", "Judge"})
        self.assertTrue(all(e.source == GROQ_MODEL for e in roles))

    def test_risk_limit_entries_match_the_real_limits(self):
        limits, plan = RiskLimits(), CoreSatellitePlan()
        names = {e.name for e in mind.REGISTER if e.part == mind.SAFETY}
        self.assertIn(f"Daily loss limit {limits.max_daily_loss_pct:g}%", names)
        self.assertIn(f"{limits.max_position_pct:g}% per stock", names)
        self.assertIn(f"{limits.stop_loss_pct:g}% stop-loss", names)
        self.assertIn(f"{limits.max_open_positions} positions max", names)
        self.assertIn(f"{limits.min_cash_pct:g}% cash floor", names)
        anchor = " + ".join(f"{b.region} {b.target_pct:g}%" for b in plan.buckets)
        self.assertIn(f"Anchor: {anchor}", names)
        self.assertIn(f"Satellite: up to {plan.satellite_invest_pct:g}%", names)

    def test_every_entry_is_well_formed(self):
        names = [e.name for e in mind.REGISTER]
        self.assertEqual(len(names), len(set(names)), "names must be unique")
        for e in mind.REGISTER:
            self.assertIn(e.part, mind.PARTS, e.name)
            self.assertIn(e.status, mind.STATUSES, e.name)
            self.assertTrue(e.job and e.group, e.name)

    def test_every_planned_item_has_a_phase(self):
        for e in mind.REGISTER:
            if e.status == mind.BUILT:
                self.assertEqual(e.phase, 0, e.name)
            elif e.status in (mind.NEXT, mind.LATER):
                self.assertIn(e.phase, range(1, len(mind.PHASES)), e.name)
            else:
                self.assertIsNone(e.phase, e.name)
        self.assertTrue(set(mind.PHASE_OF) <= {e.name for e in mind.REGISTER}, "phase map names a missing entry")
        self.assertTrue(all(mind.in_phase(p.number) for p in mind.PHASES), "every phase builds something")

    def test_tree_holds_every_entry(self):
        t = mind.tree()
        count = sum(len(g["entries"]) for p in t["parts"] for g in p["groups"])
        self.assertEqual(count, len(mind.REGISTER))

    def test_tom_can_ask_what_a_part_does(self):
        self.assertIn("forecast", mind.what_is("chronos-2").job.lower())
        self.assertIsNone(mind.what_is("not a model"))


class DocsTests(unittest.TestCase):
    """The insurance: docs generated from the code must always match the code."""

    def test_generated_docs_are_up_to_date(self):
        from tom import docs
        self.assertEqual(docs.stale_docs(), [], "Run `python -m tom.docs` and include the result")

    def test_every_public_class_and_function_says_what_it_does(self):
        from tom import docs
        self.assertNotIn(": —\n", docs.render_code_index(), "Add a one-line docstring")


class EventTests(unittest.TestCase):
    """4 Dec 2026: one ITC Infotech merger was counted as six pieces of good ITC news."""

    def story(self, title, sentiment=0.9, hours_ago=2.0):
        return NewsItem(title, sentiment, 0.5, NOW - timedelta(hours=hours_ago))

    def test_headlines_about_one_deal_become_one_event(self):
        items = [self.story("Happiest Minds shares jump 13% as CCI clears ITC Infotech merger deal", hours_ago=9),
                 self.story("Happiest Minds shares surge nearly 12% after CCI approves ITC Infotech stake, merger"),
                 self.story("CCI clears ITC Infotech's proposed Happiest Minds combination"),
                 self.story("ITC raises cigarette prices across key brands", -0.4)]
        events = group_events("ITC", items)
        self.assertEqual(sorted(e.story_count for e in events), [1, 3])
        merger = max(events, key=lambda e: e.story_count)
        self.assertAlmostEqual(merger.relevance, 0.5 * RELATIVE_RELEVANCE)     # about a subsidiary
        self.assertEqual(merger.published_at, NOW - timedelta(hours=9))        # when it first broke

    def test_different_events_stay_separate(self):
        items = [self.story("HDFC Bank appoints new chief financial officer"),
                 self.story("HDFC Bank rises Thursday, outperforms market")]
        self.assertEqual(len(group_events("HDFCBANK", items)), 2)

    def test_relative_penalty(self):
        self.assertEqual(relative_penalty("ITC", "ITC raises prices"), 1.0)
        self.assertEqual(relative_penalty("ITC", "ITC Infotech wins approval"), RELATIVE_RELEVANCE)
        self.assertEqual(relative_penalty("ITC", "ITC says ITC Infotech deal cleared"), 1.0)
        self.assertEqual(relative_penalty("SBIN", "SBI Life premium jumps"), RELATIVE_RELEVANCE)


class MoveSinceNewsTests(unittest.TestCase):
    def snap(self, price):
        days = tuple(NOW.date() - timedelta(days=d) for d in range(5, 0, -1))
        return MarketSnapshot("INFY", NOW, price, 110.0, (100.0, 100.0, 100.0, 100.0, 110.0),
                              (), 0.0, prior_dates=days)

    def test_old_news_is_measured_from_before_it_broke(self):
        # News a day ago, before yesterday's close: the price already ran from 100 to 110.5.
        yesterday_morning = (NOW - timedelta(days=1)).replace(hour=10)
        self.assertAlmostEqual(self.snap(110.5).change_since(yesterday_morning), 10.5)
        item = NewsItem("great results", 0.9, 1.0, yesterday_morning)
        view_ = BehaviouralLens().evaluate(replace(self.snap(110.5), news=(item,)), TomSettings())
        self.assertIs(view_.action, Action.HOLD)                    # already reacted, no "underreaction"
        self.assertIn("since the news broke", view_.reasons[0])

    def test_without_dates_it_uses_todays_move(self):
        self.assertIsNone(snapshot().change_since(NOW))


class CostTests(unittest.TestCase):
    def test_share_buy_and_sell(self):
        buy = trade_costs("ITC", "BUY", 100, 300.0)          # Rs 30,000
        self.assertAlmostEqual(buy["stt"], 30.0)
        self.assertAlmostEqual(buy["stamp"], 4.5)
        self.assertAlmostEqual(buy["brokerage"], 9.0)
        self.assertEqual(buy["dp"], 0)
        sell = trade_costs("ITC", "SELL", 100, 300.0)
        self.assertEqual(sell["stamp"], 0)
        self.assertEqual(sell["dp"], 16)
        self.assertGreater(sell["total"], buy["total"])

    def test_index_fund_pays_almost_no_stt(self):
        self.assertEqual(trade_costs("NIFTYBEES", "BUY", 200, 294.0)["stt"], 0)
        self.assertLess(trade_costs("NIFTYBEES", "SELL", 200, 294.0)["stt"], 1)

    def test_paper_account_pays_them(self):
        from tom.engine import PaperBroker
        with tempfile.TemporaryDirectory() as tmp:
            broker = PaperBroker(tmp)
            account = broker.load()
            cost = broker.buy(account, "ITC", 10, 300.0)
            self.assertGreater(cost, 0)
            self.assertAlmostEqual(account["cash"], 100_000 - 3_000 - cost)
            broker.save(account)
            self.assertAlmostEqual(broker.load()["metrics"]["total_costs"], cost)


class PerformanceTests(unittest.TestCase):
    def test_returns_and_drawdown(self):
        self.assertAlmostEqual(max_drawdown([100, 120, 90, 110]), 0.25)
        with tempfile.TemporaryDirectory() as tmp:
            perf = Performance(tmp)
            self.assertIsNone(perf.summary(100_000))
            perf.record(NOW, 99_000, 100.0)
            perf.record(NOW, 103_000, 102.0)
            result = perf.summary(100_000, 100.0)
            self.assertAlmostEqual(result["tom_return"], 0.03)
            self.assertAlmostEqual(result["benchmark_return"], 0.02)
            self.assertAlmostEqual(result["tom_max_drawdown"], 0.01)


class TopUpTests(unittest.TestCase):
    """Adding to a holding (a top-up) is allowed only on new evidence: a fresh event or breakout."""

    def _engine(self, tmp, market, broker):
        # Top-up mechanics only; the 7-holes cost check (R-4) would block these deliberately tiny top-ups.
        return TomEngine(market, data_dir=tmp, broker=broker, universe=("INFY",),
                         clock=lambda: NOW, plan=None, holes=OFF)

    def test_new_evidence_helper(self):
        stored = {"news_ts": (NOW - timedelta(hours=2)).isoformat(), "high": 105.0}
        stale = snapshot(price=104.0, closes=[100.0] * 25, items=[news(0.5, hours_ago=3)])   # old news, below 105
        self.assertFalse(TomEngine._has_new_evidence(stale, stored))
        fresh_news = snapshot(price=104.0, closes=[100.0] * 25, items=[news(0.5, hours_ago=1)])
        self.assertTrue(TomEngine._has_new_evidence(fresh_news, stored))
        breakout = snapshot(price=106.0, closes=[100.0] * 25, items=[news(0.5, hours_ago=3)])  # new high above 105
        self.assertTrue(TomEngine._has_new_evidence(breakout, stored))

    def test_no_top_up_without_new_evidence(self):
        rising = [90 + i * 0.4 for i in range(25)]
        snap = snapshot(price=100.3, previous_close=100.0, closes=rising, items=[news(0.9)])
        broker = FakeBroker(cash=100_000)
        with tempfile.TemporaryDirectory() as tmp:
            engine = self._engine(tmp, FakeMarket(True, {"INFY": snap}), broker)
            self.assertEqual(len(engine.run_cycle().trades), 1)          # opens the position
            second = engine.run_cycle()                                  # same snapshot: nothing new
            self.assertEqual(second.trades, [])
            self.assertIn("new evidence", second.decisions[0]["guard"])

    def test_top_up_when_fresh_news_arrives(self):
        rising = [90 + i * 0.4 for i in range(25)]
        first = snapshot(price=100.3, previous_close=100.0, closes=rising, items=[news(0.9, hours_ago=1)])
        later = snapshot(price=100.3, previous_close=100.0, closes=rising, items=[news(0.9, hours_ago=0.1)])
        broker = FakeBroker(cash=100_000)
        market = FakeMarket(True, {"INFY": first})
        with tempfile.TemporaryDirectory() as tmp:
            engine = self._engine(tmp, market, broker)
            engine.run_cycle()
            opened = broker.account["holdings"]["INFY"]["quantity"]
            market.snapshots["INFY"] = later                            # a newer headline arrives
            self.assertEqual(len(engine.run_cycle().trades), 1)         # TOM tops up on the new event
            self.assertGreater(broker.account["holdings"]["INFY"]["quantity"], opened)

    def test_a_pre_existing_holding_is_seeded_then_blocked(self):
        rising = [90 + i * 0.4 for i in range(25)]
        snap = snapshot(price=100.3, previous_close=100.0, closes=rising, items=[news(0.9, hours_ago=1)])
        broker = FakeBroker(cash=100_000, holdings={"INFY": {"quantity": 5, "average_cost": 95.0}})
        with tempfile.TemporaryDirectory() as tmp:
            engine = self._engine(tmp, FakeMarket(True, {"INFY": snap}), broker)
            report = engine.run_cycle()
            self.assertEqual(report.trades, [])                          # no blind top-up on a holding just met
            self.assertIn("First read", report.decisions[0]["guard"])
            self.assertIn("INFY", engine.load_state()["holdings_evidence"])


class BackupDebaterTests(unittest.TestCase):
    def test_backup_takes_over_only_on_a_rate_limit(self):
        primary = mock.Mock(complete=mock.Mock(side_effect=LLMError("Groq HTTP 429: slow down")))
        backup = mock.Mock(complete=mock.Mock(return_value="ok"))
        client = FallbackClient(primary, backup)
        self.assertEqual(client.complete("s", "u"), "ok")
        self.assertEqual(client.backup_calls, 1)
        primary.complete.side_effect = LLMError("Groq HTTP 401: bad key")
        with self.assertRaises(LLMError):
            client.complete("s", "u")

    def test_brief_labels_every_price_number(self):
        closes = [100.0 + i for i in range(60)]
        text = build_brief(snapshot(price=160.0, closes=closes), view(Action.BUY, 0.5, 0.6),
                           view(Action.HOLD, 0, 0), Tom().decide(view(Action.BUY, 0.5, 0.6),
                                                                  view(Action.HOLD, 0, 0), TomSettings()))
        self.assertIn("change over the last 5 trading days", text)
        self.assertIn("20-day average vs 50-day average", text)


class PaperBrokerTests(unittest.TestCase):
    def test_new_account_starts_with_one_lakh_and_no_sip(self):
        from tom.engine import PaperBroker
        with tempfile.TemporaryDirectory() as tmp:
            account = PaperBroker(tmp).load()
            self.assertEqual(account["cash"], 100_000.0)
            self.assertEqual(account["starting_capital"], 100_000.0)
            self.assertIsNone(account["sim_state"]["next_sip_date"])
            account["cash"] = 90_000.0
            PaperBroker(tmp).save(account)
            again = PaperBroker(tmp).load()
            self.assertEqual(again["cash"], 90_000.0)              # not reset on reload
            self.assertEqual(again["starting_capital"], 100_000.0)


class GoalsTests(unittest.TestCase):
    """The Coach's weekly goal scorecard — measured and reported, never fed into trading."""

    def _rec(self, action="BUY", ret=0.1, path="AGREED", loss=None, execed=False):
        return {"decided_at": "2026-12-04T10:00:00+05:30", "symbol": "X",
                "decision": {"action": action, "path": path, "confidence": 0.8},
                "outcomes": {str(goals.GRADING_HORIZON): ret}, "loss_category": loss,
                "execution": {"quantity": 1, "price": 100.0} if execed else None}

    def _goal(self, results, key):
        return next(g for g in results if g.key == key)

    def test_market_goals_are_pending_without_an_equity_curve(self):
        results = goals.scorecard([], data_dir=None)
        self.assertEqual(self._goal(results, "beat_nifty").status, goals.PENDING)
        self.assertEqual(self._goal(results, "drawdown").status, goals.PENDING)

    def test_hit_rate_is_pending_until_enough_calls(self):
        results = goals.scorecard([self._rec() for _ in range(5)])
        self.assertEqual(self._goal(results, "hit_rate").status, goals.PENDING)

    def test_hit_rate_met_on_a_winning_sample_missed_on_a_losing_one(self):
        won = goals.scorecard([self._rec(ret=0.1) for _ in range(goals.MIN_HIT_SAMPLE)])
        self.assertEqual(self._goal(won, "hit_rate").status, goals.MET)
        lost = goals.scorecard([self._rec(ret=-0.1) for _ in range(goals.MIN_HIT_SAMPLE)])
        self.assertEqual(self._goal(lost, "hit_rate").status, goals.MISSED)

    def test_a_sell_that_falls_counts_as_a_hit(self):
        results = goals.scorecard([self._rec(action="SELL", ret=-0.1) for _ in range(goals.MIN_HIT_SAMPLE)])
        self.assertEqual(self._goal(results, "hit_rate").status, goals.MET)

    def test_bad_override_goal(self):
        losers = ([self._rec(loss="bad_judgement")] * 1) + ([self._rec(loss="bad_luck")] * 4)
        self.assertEqual(self._goal(goals.scorecard(losers), "judgement").status, goals.MET)   # 20% <= 40%
        many = ([self._rec(loss="bad_judgement")] * 3) + ([self._rec(loss="bad_luck")] * 2)
        self.assertEqual(self._goal(goals.scorecard(many), "judgement").status, goals.MISSED)  # 60% > 40%

    def test_coach_weekly_review_writes_and_keeps_a_scorecard(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SettingsStore(tmp)
            coach = Coach(store, tmp)
            report = coach.weekly_review([], datetime(2026, 12, 12, 10, 0, tzinfo=IST))
            self.assertTrue(report.scorecard)                       # the report carries the goals
            self.assertIn("goals:", report.reason)                  # and the tally is in the reason
            self.assertEqual(len(coach.scorecards()), 1)            # persisted to its own log


class DeployKitTests(unittest.TestCase):
    """The server schedules must cover the funnel and the Minds, not just sessions."""

    _ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    _SYSTEMD = os.path.join(_ROOT, "deploy", "server", "systemd")

    def _enable_timers(self):
        with open(os.path.join(self._ROOT, "deploy", "server", "enable.sh"), encoding="utf-8") as fh:
            for line in fh:
                if line.strip().startswith("TIMERS="):
                    return line.split("=", 1)[1].strip().strip('"').split()
        self.fail("no TIMERS= line in enable.sh")

    def test_every_enabled_timer_has_service_and_timer_files(self):
        for timer in self._enable_timers():
            base = timer[:-len(".timer")]
            for suffix in (".timer", ".service"):
                path = os.path.join(self._SYSTEMD, base + suffix)
                self.assertTrue(os.path.exists(path), f"missing unit {base + suffix}")

    def test_funnel_and_minds_are_scheduled(self):
        timers = self._enable_timers()
        self.assertIn("tom-filter.timer", timers)   # builds the day's watchlist
        self.assertIn("tom-minds.timer", timers)     # morning forecasts and vote

    def test_filter_and_minds_services_call_the_right_flags(self):
        for base, flag in (("tom-filter", "--filter"), ("tom-minds", "--minds")):
            with open(os.path.join(self._SYSTEMD, base + ".service"), encoding="utf-8") as fh:
                body = fh.read()
            self.assertIn(f"-m tom {flag}", body, f"{base}.service must run {flag}")
            self.assertIn("Type=oneshot", body)

    def test_morning_order_is_filter_then_minds_then_session(self):
        def minute(base):
            with open(os.path.join(self._SYSTEMD, base + ".timer"), encoding="utf-8") as fh:
                for line in fh:
                    if line.startswith("OnCalendar="):
                        hhmm = line.split()[1]
                        h, m = hhmm.split(":")
                        return int(h) * 60 + int(m)
            self.fail(f"no OnCalendar in {base}.timer")
        self.assertLess(minute("tom-filter"), minute("tom-minds"))
        self.assertLess(minute("tom-minds"), minute("tom-session"))


def _scorecard(met: int, missed: int, pending: int = 0):
    """A fake goals scorecard with the given met/missed/pending counts."""
    cards = []
    for i in range(met):
        cards.append(goals.GoalResult(f"m{i}", "met goal", "t", "a", goals.MET))
    for i in range(missed):
        cards.append(goals.GoalResult(f"x{i}", "missed goal", "t", "a", goals.MISSED))
    for i in range(pending):
        cards.append(goals.GoalResult(f"p{i}", "pending goal", "t", "a", goals.PENDING))
    return cards


SATURDAY = datetime(2025, 6, 14, 16, 0, tzinfo=IST)          # a Saturday review
REWARD_WEEK = "2025-W25"                                      # the Mon-Fri week it applies to


class _FakeClient:
    """Stands in for the Groq client; records the prompt and returns a canned line."""
    def __init__(self, reply="A calm, patient day at the desk.", raises=False):
        self.reply, self.raises = reply, raises
        self.system = self.user = None

    def complete(self, system, user, *, json_mode=False, max_tokens=700):
        self.system, self.user = system, user
        if self.raises:
            raise LLMError("boom")
        return self.reply


def _diary_record(symbol, action, day, *, price=100.0, executed=False, debate=False):
    rec = {
        "decided_at": datetime(day.year, day.month, day.day, 15, 40, tzinfo=IST).isoformat(),
        "symbol": symbol,
        "decision": {"action": action, "path": "SATELLITE", "reason": "x"},
        "snapshot": {"price": price},
    }
    if executed:
        rec["execution"] = {"quantity": 1}
    if debate:
        rec["debate"] = {"action": action, "confidence": 0.6}
    return rec


_DIARY_ACCOUNT = {
    "cash": 10078.37,
    "starting_capital": 100000.0,
    "holdings": {
        "SAMPLEBANK": {"quantity": 33, "average_cost": 150.00},
        "WIPRO": {"quantity": 5, "average_cost": 194.12},
    },
    "metrics": {"total_realized_pnl": -308.40, "total_costs": 163.02, "total_trades": 17},
}


class DiaryTests(unittest.TestCase):
    DAY = date(2026, 12, 9)

    def _records(self):
        return [
            _diary_record("SAMPLEBANK", "HOLD", self.DAY, price=161.85),
            _diary_record("WIPRO", "HOLD", self.DAY, price=201.55),
            _diary_record("GROWW", "BUY", self.DAY, executed=True, debate=True),
            _diary_record("OLDONE", "SELL", date(2026, 12, 8)),   # different day: ignored
        ]

    def test_day_facts_counts_only_today(self):
        f = diary.day_facts(self._records(), _DIARY_ACCOUNT, self.DAY)
        self.assertEqual(f["decisions"], {"HOLD": 2, "BUY": 1})   # the Dec-8 SELL is excluded
        self.assertEqual(f["executed_buys"], 1)
        self.assertEqual(f["executed_sells"], 0)
        self.assertEqual(f["debates"], 1)
        self.assertEqual(f["realized_pnl"], -308.40)

    def test_day_facts_uses_journal_price_for_upnl(self):
        f = diary.day_facts(self._records(), _DIARY_ACCOUNT, self.DAY)
        samplebank = next(line for line in f["holdings"] if line.startswith("SAMPLEBANK"))
        self.assertIn("+7.9% vs cost", samplebank)   # 161.85 / 150.00 - 1

    def test_voice_entry_persists_and_round_trips(self):
        with tempfile.TemporaryDirectory() as d:
            client = _FakeClient("Quiet tape; I held and let the winner run.")
            scribe = diary.Diarist(client, d)
            entry = scribe.write_entry(self._records(), _DIARY_ACCOUNT, self.DAY)
            self.assertEqual(entry.source, "voice")
            self.assertEqual(entry.text, "Quiet tape; I held and let the winner run.")
            self.assertIs(client.system, diary.PERSONA)        # persona is the system prompt
            self.assertEqual(diary.latest(d)["text"], entry.text)

    def test_one_entry_per_day_last_wins(self):
        with tempfile.TemporaryDirectory() as d:
            scribe = diary.Diarist(_FakeClient("first"), d)
            scribe.write_entry(self._records(), _DIARY_ACCOUNT, self.DAY)
            diary.Diarist(_FakeClient("second"), d).write_entry(self._records(), _DIARY_ACCOUNT, self.DAY)
            got = diary.entries(d)
            self.assertEqual(len(got), 1)
            self.assertEqual(got[0]["text"], "second")

    def test_no_client_falls_back_to_facts(self):
        with tempfile.TemporaryDirectory() as d:
            entry = diary.Diarist(None, d).write_entry(self._records(), _DIARY_ACCOUNT, self.DAY)
            self.assertEqual(entry.source, "fallback")
            self.assertIn("bought 1 GROWW", entry.text)   # fallback names the actual trade
            self.assertIn("-308", entry.text.replace(",", ""))

    def test_llm_error_falls_back_never_raises(self):
        with tempfile.TemporaryDirectory() as d:
            entry = diary.Diarist(_FakeClient(raises=True), d).write_entry(
                self._records(), _DIARY_ACCOUNT, self.DAY)
            self.assertEqual(entry.source, "fallback")
            self.assertTrue(entry.text)

    def test_persona_forbids_advice(self):
        self.assertIn("Never give advice", diary.PERSONA)


if __name__ == "__main__":
    unittest.main()


class SevenHolesTests(unittest.TestCase):
    """The 7 logical holes patch (R-4..R-12, tom/portfolio_brain.py): each rule, plus the off switch."""

    @staticmethod
    def view(positions, prices, cash=50_000.0):
        from tom.risk_guard import PortfolioView, Position
        pos = {s: Position(q, c, max(c, prices.get(s, c))) for s, (q, c) in positions.items()}
        return PortfolioView(cash=cash, positions=pos, prices=prices, day_start_value=0.0)

    @staticmethod
    def calm(n=80, start=100.0, step=0.002):
        return tuple(start * (1 + step) ** i for i in range(n))

    def test_off_switch_restores_old_behaviour(self):
        brain = PortfolioBrain(OFF)
        self.assertEqual(brain.check_buy("INFY", 100.0, 1, self.view({}, {}), {}), (True, ""))
        self.assertEqual(brain.rejustify(self.view({}, {}), {}, {}, NOW.date(), trading_days_between), [])

    def test_r4_blocks_a_position_too_small_to_clear_its_costs(self):
        brain = PortfolioBrain()
        ok, why = brain.check_buy("TINY", 200.0, 5, self.view({}, {}), {"TINY": self.calm(start=180)})
        self.assertFalse(ok)                                       # Rs 1,000: the flat Rs 16 DP charge alone is 1.6%
        self.assertIn("R-4", why)
        ok, why = brain.check_buy("SAMPLECAM", 4549.0, 2, self.view({}, {}), {"SAMPLECAM": self.calm(start=4000)})
        self.assertTrue(ok, why)                                   # Rs 9,098: round trip well under 1%
        self.assertIn("round trip", why)

    def test_r6_blocks_a_stock_too_jumpy_for_the_stop(self):
        jumpy = tuple(100 * (1.04 if i % 2 else 0.96) for i in range(80))
        ok, why = PortfolioBrain().check_buy("JMP", 100.0, 200, self.view({}, {}), {"JMP": jumpy})
        self.assertFalse(ok)
        self.assertIn("R-6", why)

    def test_r5_sector_cap_and_correlation_and_weakest(self):
        sectors = {"A": "IT", "B": "IT", "C": "IT"}
        brain = PortfolioBrain(sectors=sectors)
        v = self.view({"A": (100, 100.0), "B": (100, 100.0)}, {"A": 110.0, "B": 110.0})
        closes = {s: self.calm() for s in "ABC"}
        ok, why = brain.check_buy("C", 100.0, 200, v, closes)
        self.assertFalse(ok)
        self.assertIn("R-5 sector", why)
        twin = tuple(100 + 5 * math.sin(i / 3) for i in range(80))   # moves exactly like the book
        ok, why = PortfolioBrain().check_buy("T", twin[-1], 200, self.view({"A": (100, 100.0)}, {"A": twin[-1]}),
                                             {"A": twin, "T": twin})
        self.assertFalse(ok)
        self.assertIn("correlation", why)
        rising = self.calm(step=0.01); falling = self.calm(step=-0.001)
        v2 = self.view({"A": (100, 100.0)}, {"A": rising[-1]})
        ok, why = PortfolioBrain().check_buy("W", falling[-1], 500, v2, {"A": rising, "W": falling})
        self.assertFalse(ok)
        self.assertIn("weakest holding", why)

    def test_r7_time_stop_and_broken_reason(self):
        brain = PortfolioBrain()
        v = self.view({"OLD": (10, 100.0)}, {"OLD": 100.5})
        meta = {"OLD": {"entered": (NOW.date() - timedelta(days=45)).isoformat()}}
        exits = brain.rejustify(v, {"OLD": self.calm(start=99.0, step=0.0001)}, meta, NOW.date(), trading_days_between)
        self.assertEqual(exits[0][2], "time stop")
        sliding = tuple(120 - i * 0.2 for i in range(80))
        v = self.view({"BRK": (10, 110.0)}, {"BRK": sliding[-1]})
        exits = brain.rejustify(v, {"BRK": sliding}, {"BRK": {"entered": NOW.date().isoformat()}},
                                NOW.date(), trading_days_between)
        self.assertEqual(exits, [])                                  # review H2: never judged on its first days
        old = (NOW.date() - timedelta(days=12)).isoformat()
        exits = brain.rejustify(v, {"BRK": sliding}, {"BRK": {"entered": old}}, NOW.date(), trading_days_between)
        self.assertEqual(exits[0][2], "thesis broke")

    def test_r12_rotation_keeps_risers_and_winners(self):
        rising, stalled = self.calm(step=0.003), self.calm(step=-0.002)
        v = self.view({"UP": (10, 100.0), "FLAT": (10, 100.0), "WIN": (10, 50.0)},
                      {"UP": rising[-1], "FLAT": stalled[-1], "WIN": stalled[-1]})
        target = PortfolioBrain().rotation_target(v, {"UP": rising, "FLAT": stalled, "WIN": stalled}, 2.0)
        self.assertEqual(target, "FLAT")

    def test_r9_root_causes(self):
        self.assertEqual(root_cause("STOP_LOSS", ""), "stop hit")
        self.assertEqual(root_cause("REJUSTIFY", "R-7 time stop: held 20"), "time stop")
        self.assertEqual(root_cause("ROTATION", ""), "rotated out")

    def test_r8_self_report_knows_the_book(self):
        v = self.view({"A": (100, 100.0), "B": (50, 200.0)}, {"A": 110.0, "B": 190.0})
        rep = PortfolioBrain().self_report(v, {"A": self.calm(), "B": self.calm(step=0.001)})
        self.assertEqual(rep["holdings"], 2)
        self.assertEqual(rep["rows"][0]["symbol"], "A")              # the winner is listed first
        self.assertIsNotNone(rep["avg_pair_corr"])

    def test_engine_buy_carries_the_reasoning_trace_and_exit_gets_a_postmortem(self):
        rising = [90 + i * 0.4 for i in range(70)]
        snap = snapshot(price=118.0, previous_close=117.6, closes=rising, items=[news(0.9), news(0.8)])
        broker = FakeBroker(cash=1_000_000)
        with tempfile.TemporaryDirectory() as tmp:
            engine = TomEngine(FakeMarket(True, {"INFY": snap}), data_dir=tmp, broker=broker, universe=("INFY",),
                               clock=lambda: NOW, plan=None)
            report = engine.run_cycle()
            self.assertEqual(len(report.trades), 1, report.decisions)
            self.assertIn("R-11 checks", report.decisions[0]["reason"])
            crash = snapshot(price=100.0, previous_close=118.0, closes=rising, items=[])
            engine.market.snapshots["INFY"] = crash                  # falls through the -5% stop
            engine.run_cycle()
            with open(os.path.join(tmp, "postmortems.jsonl"), encoding="utf-8") as fh:
                pm = [json.loads(line) for line in fh]
            self.assertEqual(pm[-1]["root_cause"], "stop hit")
            self.assertIn("R-11 checks", pm[-1]["why_bought"])

    def test_bounce_trade_classification_and_take_profit(self):
        from tom.portfolio_brain import classify_entry
        dropped = tuple([100.0] * 30 + [99, 97, 95, 93, 91])
        self.assertEqual(classify_entry(dropped, 90.0), "bounce")
        self.assertEqual(classify_entry(self.calm(), 120.0), "trend")
        recovered = tuple([100.0] * 40)
        v = self.view({"BNC": (10, 95.0)}, {"BNC": 100.5})
        meta = {"BNC": {"entered": (NOW.date() - timedelta(days=10)).isoformat(), "kind": "bounce"}}
        exits = PortfolioBrain().rejustify(v, {"BNC": recovered}, meta, NOW.date(), trading_days_between)
        self.assertEqual(exits[0][2], "bounce done")

    def test_rebuy_cooldown_blocks_churn(self):
        ok, why = PortfolioBrain().check_buy("X", 1000.0, 10, self.view({}, {}), {"X": self.calm(start=900)},
                                             days_since_exit=2)
        self.assertFalse(ok)
        self.assertIn("cooldown", why)

    def test_new_engine_each_cycle_keeps_records_and_no_same_day_churn(self):
        """Review H1/H2: the server builds a NEW engine every cycle; records must survive and nothing churns."""
        rising = [90 + i * 0.4 for i in range(70)]
        snap = snapshot(price=118.0, previous_close=117.6, closes=rising, items=[news(0.9), news(0.8)])
        broker = FakeBroker(cash=1_000_000)
        market = FakeMarket(True, {"INFY": snap})
        with tempfile.TemporaryDirectory() as tmp:
            make = lambda: TomEngine(market, data_dir=tmp, broker=broker, universe=("INFY",), clock=lambda: NOW, plan=None)
            self.assertEqual(len(make().run_cycle().trades), 1)
            for _ in range(4):                                       # four more cycles, fresh engine each time
                self.assertEqual([t for t in make().run_cycle().trades if t["decision"] == "SELL"], [])
            market.snapshots["INFY"] = snapshot(price=100.0, previous_close=118.0, closes=rising, items=[])
            make().run_cycle()                                       # stop-loss exit on a fresh engine
            with open(os.path.join(tmp, "postmortems.jsonl"), encoding="utf-8") as fh:
                pm = [json.loads(line) for line in fh]
            self.assertIn("R-11 checks", pm[-1]["why_bought"])       # the buy reason survived across engines
            with open(os.path.join(tmp, "state.json"), encoding="utf-8") as fh:
                state = json.load(fh)
            self.assertNotIn("INFY", state.get("holdings_meta", {}))
            self.assertIn("INFY", state.get("exit_cooldown", {}))


class SevenHolesEveningFixes(unittest.TestCase):
    """Evening review (12 Dec): a bounce back at its average but under +1% is closed after bounce_days."""

    def test_bounce_over_without_profit_is_closed(self):
        from tom.risk_guard import PortfolioView, Position
        v = PortfolioView(cash=0.0, positions={"B": Position(10, 100.0, 100.5)}, prices={"B": 100.5}, day_start_value=0.0)
        flat = tuple([100.0] * 40)
        meta = {"B": {"entered": (NOW.date() - timedelta(days=20)).isoformat(), "kind": "bounce"}}
        exits = PortfolioBrain().rejustify(v, {"B": flat}, meta, NOW.date(), trading_days_between)
        self.assertEqual(exits[0][2], "bounce over")


class SRulesTests(unittest.TestCase):
    """S-5, S-6, S-7, S-9, S-11, S-12 (tom/casebook.py, tom/minds.py gate, engine wiring)."""

    def test_s6_minds_pressure_only_on_strong_agreement(self):
        from tom.minds import strong_agreement
        five = [{"direction": "UP", "confidence": 0.60 + i * 0.02} for i in range(5)] + \
               [{"direction": "UNSURE", "confidence": 0.0}] * 2
        self.assertEqual(strong_agreement(five), "UP")
        spread = [{"direction": "UP", "confidence": c} for c in (0.3, 0.5, 0.6, 0.7, 0.9)]
        self.assertIsNone(strong_agreement(spread))                    # confidences 60 points apart
        four = [{"direction": "UP", "confidence": 0.6}] * 4 + [{"direction": "DOWN", "confidence": 0.6}] * 3
        self.assertIsNone(strong_agreement(four))                      # only 4 of 7 agree

    def test_s11_s12_s9_case_is_recorded_graded_and_calibrated(self):
        from tom.casebook import CaseBook
        with tempfile.TemporaryDirectory() as tmp:
            cb = CaseBook(tmp)
            d0 = date(2026, 1, 5)
            self.assertTrue(cb.record(symbol="X", day=d0.isoformat(), price=100.0, confidence=0.7, path="AGREED",
                                      executed_qty=0, intended_value=4000, reason="idea"))
            self.assertFalse(cb.record(symbol="X", day=d0.isoformat(), price=101.0, confidence=0.8, path="AGREED",
                                       executed_qty=0, intended_value=4000, reason="same day again"))
            before = [(d0 - timedelta(days=40 - i), 100.0 * (1.01 if i % 2 else 0.99)) for i in range(40)]
            after = [(add_trading_days(d0, k), 100.0 + 2 * k) for k in range(1, 8)]
            nifty = [(d, 100.0) for d, _ in before + after] + [(d0, 100.0)]
            closes = {"X": before + after, "NIFTYBEES": sorted(nifty)}
            n = cb.grade(lambda s: closes[s], add_trading_days(d0, 6), "NIFTYBEES")
            self.assertEqual(n, 1)
            g = cb.records()[0]["grade"]
            self.assertEqual(g["barrier"], "take-profit")                 # +2%/day beats 2x a ~1% daily move
            self.assertTrue(g["right"])
            table = cb.calibration(add_trading_days(d0, 6))
            self.assertEqual(table["graded_cases"], 1)
            self.assertEqual(table["by_confidence"]["0.65-0.75"]["hit_rate"], 1.0)

    def test_s7_falsifier_is_checked(self):
        from tom.casebook import CaseBook, falsifier_text
        with tempfile.TemporaryDirectory() as tmp:
            cb = CaseBook(tmp)
            d0 = date(2026, 1, 5)
            meta = {"Y": {"entered": d0.isoformat(), "price": 100.0, "falsifier": falsifier_text(100.0, 0.05)}}
            closes = {"Y": [(add_trading_days(d0, k), 100.0 - 2 * k) for k in range(1, 7)]}
            self.assertEqual(cb.check_falsifiers(meta, lambda s: closes[s], add_trading_days(d0, 6), None), 1)
            self.assertEqual(meta["Y"]["falsifier"]["verdict"], "proved wrong")

    def test_s5_new_name_needs_the_higher_entry_bar(self):
        rising = [90 + i * 0.4 for i in range(70)]
        snap = snapshot(price=118.0, previous_close=117.6, closes=rising, items=[news(0.9), news(0.8)])
        with tempfile.TemporaryDirectory() as tmp:
            strict = HoleRules(entry_margin=0.99)                    # impossible entry bar
            eng = TomEngine(FakeMarket(True, {"INFY": snap}), data_dir=tmp, broker=FakeBroker(cash=1_000_000),
                            universe=("INFY",), clock=lambda: NOW, plan=None, holes=strict)
            report = eng.run_cycle()
            self.assertEqual(report.trades, [])
            self.assertIn("S-5 entry bar", report.decisions[0]["reason"])
            with open(os.path.join(tmp, "cases.jsonl"), encoding="utf-8") as fh:
                rows = [json.loads(line) for line in fh]
            self.assertTrue(rows[0]["path"].endswith("S5_BLOCKED"))     # the blocked idea is still a case (S-11)


class SRulesHotfixTests(unittest.TestCase):
    """Review (13 Dec) must-fixes: damaged case lines, finished days only, double-counted Minds runs."""

    def test_damaged_case_line_is_ignored(self):
        from tom.casebook import CaseBook
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "cases.jsonl"), "w", encoding="utf-8") as fh:
                fh.write("42\n{not json\n")
            cb = CaseBook(tmp)
            self.assertTrue(cb.record(symbol="X", day="2026-01-05", price=100.0, confidence=0.7, path="AGREED",
                                      executed_qty=0, intended_value=0, reason="r"))
            self.assertEqual(len(cb.records()), 1)

    def test_same_day_second_minds_run_counts_once(self):
        from tom.minds import strong_agreement
        run = [{"mind": f"m{i}", "direction": "UP", "confidence": 0.6, "decided_at": "2026-01-05T09:00"} for i in range(3)]
        rerun = [dict(o, decided_at="2026-01-05T13:00") for o in run]
        self.assertIsNone(strong_agreement(run + rerun))               # 3 Minds, not 6

    def test_grade_ignores_todays_unfinished_price(self):
        from tom.casebook import CaseBook
        with tempfile.TemporaryDirectory() as tmp:
            cb = CaseBook(tmp); d0 = date(2026, 1, 5)
            cb.record(symbol="X", day=d0.isoformat(), price=100.0, confidence=0.7, path="AGREED",
                      executed_qty=0, intended_value=4000, reason="r")
            today = add_trading_days(d0, 5)
            before = [(d0 - timedelta(days=40 - i), 100.0) for i in range(40)]
            after = [(add_trading_days(d0, k), 100.0) for k in range(1, 6)]   # day 5 = today (unfinished)
            self.assertEqual(cb.grade(lambda s: before + after, today, None), 0)
