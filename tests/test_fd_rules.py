"""Akshar's rules of 15 Dec 2026: the FD, the building's vote, adding to a holding, the distance from NIFTY."""
import json, os, sys, tempfile, unittest
from datetime import date, datetime, timedelta, timezone
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_gapfix import UP, engine, own
from tom import fd
from tom.debate import DebateResult
from tom.models import Action
from tom.portfolio_brain import HoleRules
from tom.risk_guard import PortfolioView, Position, RiskGuard
from tom.settings import CoreSatellitePlan, FdPlan, RiskLimits
IST = timezone(timedelta(hours=5, minutes=30)); P = FdPlan(); D = date(2026, 12, 16)
NEW = UP[-1] * 1.01


class Fd(unittest.TestCase):
    def test_start_break_restart(self):
        f, pay, what = fd.step(None, 9_944, P, D); self.assertEqual((f["since"], pay, what), (None, 0.0, "")); self.assertIn("Rs 56 short", fd.in_words(f, 9_944, P, D))
        f, _, what = fd.step(f, 10_000, P, D); self.assertEqual(f["since"], "2026-12-16"); self.assertIn("started", what)
        later = D + timedelta(days=100); self.assertEqual(fd.running_interest(f, P, later), 178.08)
        f, pay, what = fd.step(f, 9_999.99, P, later); self.assertEqual((f["since"], f["broken"], f["lost"], pay), (None, 1, 178.08, 0.0)); self.assertIn("broken", what)
        f, _, _ = fd.step(f, 12_000, P, later); self.assertEqual(fd.running_interest(f, P, later), 0.0)                       # from zero again

    def test_a_full_year_pays_once(self):
        f, _, _ = fd.step(None, 10_000, P, D); y = D + timedelta(days=365)
        self.assertEqual(fd.step(f, 10_000, P, y - timedelta(days=1))[1], 0.0)
        f, pay, _ = fd.step(f, 10_000, P, y); self.assertEqual((pay, f["since"], f["paid"]), (650.0, y.isoformat(), 650.0)); self.assertEqual(fd.step(f, 10_650, P, y)[1], 0.0)


class OrdinaryBuysLeaveItAlone(unittest.TestCase):
    def test_guard_never_spends_the_fd_not_even_by_the_charges(self):
        from tom.costs import trade_costs
        g = RiskGuard(RiskLimits(), None, fd_amount=10_000.0)
        for cash in (9_000, 10_000, 10_050, 11_000, 17_777):
            for price in (7.0, 99.5, 1_203.0):
                v = g.check_buy("A", price, 8_000, PortfolioView(cash, {"B": Position(100, 800.0)}, {"B": 800.0}, 0.0))
                left = cash - v.quantity * price - (trade_costs("A", "BUY", v.quantity, price)["total"] if v.quantity else 0)
                self.assertGreaterEqual(left, min(cash, 10_000), (cash, price, v))

    def test_no_fd_means_the_old_rule(self):
        v = PortfolioView(20_000.0, {}, {}, 0.0); self.assertEqual(RiskGuard(RiskLimits(), None).check_buy("A", 100.0, 50_000, v).quantity, 20)

    def test_index_top_ups_leave_it_alone_too(self):
        g = RiskGuard(RiskLimits(), CoreSatellitePlan(), fd_amount=10_000.0); v = PortfolioView(10_005.0, {"B": Position(100, 800.0)}, {"B": 800.0}, 0.0, core_symbol="NIFTYBEES")
        self.assertEqual(g.anchor_orders({"NIFTYBEES": 10.0, "MON100": 10.0}, v), [])


class Judge:
    def __init__(self, action=Action.BUY, fail=False, sure=0.8): self.action, self.fail, self.asked, self.sure = action, fail, 0, sure
    def run(self, *a):
        self.asked += 1
        if self.fail: raise RuntimeError("HTTP 429")
        return DebateResult(self.action, self.sure, "strong", "bull", "bear")


class TheBuilding(unittest.TestCase):
    """An account full of one stock, Rs 10,000 cash in a running FD, and a new stock he can't pay for."""
    def look(self, crowd="BUY", minds=4, judge=Judge, since="2026-12-01", cash=10_000.0, looks=1, twin=False, **holes):
        with tempfile.TemporaryDirectory() as tmp:
            j = judge() if isinstance(judge, type) else judge
            e, m, clock = engine(tmp, "2026-12-16T10:00:00", HoleRules(max_daily_swing_pct=99, **holes), universe=("NEW",), fd=P, debater=j)
            a = e.broker.load(); a["cash"] = cash; a["holdings"] = {"OLD": {"quantity": 800, "average_cost": 100.0, "peak_price": 100.0}}; e.broker.save(a)
            st = e.load_state(); st["fd"] = {"since": since, "broken": 0, "lost": 0.0, "paid": 0.0}; st["holdings_meta"] = {"OLD": {"entered": "2026-12-15", "price": 100.0, "kind": "trend"}}
            json.dump(st, open(e._state_path, "w")); m.px.update(OLD=100.0, NEW=NEW); m.closes["OLD"] = tuple(100 + (i % 3) for i in range(80)) if not twin else UP; e.classical.say["NEW"] = ("BUY", .9, .9); e.behavioural.say["NEW"] = (crowd, .9 if crowd == "BUY" else 0, .9 if crowd == "BUY" else 0)
            for i in range(minds):
                e.minds_book._rewrite(e.minds_book.records() + [{"mind": f"M{i}", "symbol": "NEW", "decided_at": "2026-12-16T08:55:00+05:30", "base_price": NEW, "direction": "UP", "confidence": .5,
                                                                "horizon_days": 2, "family": "forecaster", "outcome": None, "correct": None}])
            for k in range(looks): rep = e.run_cycle(); clock["now"] += timedelta(minutes=15)
            acct, st = e.broker.load(), e.load_state(); rec = [r for r in e.reviewer.records() if r["symbol"] == "NEW"]
            return acct, st, rep, rec, j

    def test_everyone_says_yes(self):
        acct, st, rep, rec, j = self.look()
        self.assertIn("NEW", acct["holdings"]); self.assertLess(acct["cash"], 10_000); self.assertGreaterEqual(acct["cash"], 0)
        self.assertIsNone(st["fd"]["since"]); self.assertEqual((st["fd"]["broken"], st["fd"]["lost"]), (1, 26.71)); self.assertEqual(j.asked, 1)
        why = rec[-1]["decision"]["reason"]; self.assertIn("Everyone in my building says yes", why); self.assertIn("Signed, TOM", why); self.assertEqual(rec[-1]["debate"]["action"], "BUY")
        value = acct["holdings"]["NEW"]["quantity"] * NEW; self.assertLessEqual(value, 0.10 * 90_000 + 1)                     # 10% per stock still holds

    def test_one_no_is_enough_to_leave_it(self):
        for name, kw in (("crowd lens", {"crowd": "HOLD"}), ("Minds", {"minds": 3}), ("judge HOLD", {"judge": Judge(Action.HOLD)}), ("judge barely says BUY", {"judge": Judge(sure=0.1)}), ("judge unreachable", {"judge": Judge(fail=True)}),
                         ("portfolio check", {"max_roundtrip_cost_pct": 0.01}), ("the same bet as a stock he owns", {"twin": True}), ("no running FD", {"since": None, "cash": 9_900.0})):
            acct, st, *_ = self.look(**kw); self.assertNotIn("NEW", acct["holdings"], name); self.assertEqual(st["fd"]["broken"], 0, name)

    def test_the_judge_is_asked_once_a_day_and_only_when_the_rest_agree(self):
        self.assertEqual(self.look(judge=Judge(Action.HOLD), looks=3)[4].asked, 1); self.assertEqual(self.look(minds=3)[4].asked, 0)

    def test_a_failed_call_may_be_tried_again_but_never_past_the_budget(self):
        self.assertEqual(self.look(judge=Judge(fail=True), looks=3)[4].asked, 3)

    def test_no_break_when_cash_is_not_the_problem(self):
        with tempfile.TemporaryDirectory() as tmp:
            e, m, _ = engine(tmp, "2026-12-16T10:00:00", fd=P, debater=Judge()); from tom.models import Decision, DecisionPath, LensView; from tom.minds import MindsVote
            b = LensView("x", Action.BUY, .9, .9, ()); m.px["NEW"] = NEW; snap = m.snapshot("NEW", e.clock()); d = Decision(Action.BUY, DecisionPath.AGREED, .9, "r", .07)
            for cash, breaks in ((20_000.0, False), (11_000.0, True)):
                st = {"fd": {"since": "2026-12-01", "broken": 0, "lost": 0.0, "paid": 0.0}}; from tom.engine import CycleReport
                v = PortfolioView(cash, {"OLD": Position(800, 100.0)}, {"OLD": 100.0}, 0.0); e.brain.rules = HoleRules(max_daily_swing_pct=99)
                got = e._deal_worth_the_fd("NEW", snap, b, b, d, None, MindsVote("UP", .5, "UP", "UP", "up"), v, {"NEW": UP, "OLD": tuple(100 + (i % 3) for i in range(80))}, e.clock(), st, CycleReport("x"))
                self.assertEqual((got is not None, st["fd"]["broken"]), (breaks, int(breaks)), cash)

    def test_interest_is_taxed_and_a_share_loss_cannot_cancel_it(self):
        from tom import tax
        t = [{"type": "INTEREST", "symbol": "FD", "quantity": 1, "price": 650.0, "value": 650.0, "timestamp": "2026-12-16T10:00"}]
        self.assertEqual(tax.due_on_sales({"cash": 0.0, "transactions": t}, D), 202.8)

    def test_after_breaking_it_he_refills_first(self):
        acct, st, rep, rec, j = self.look(looks=3); self.assertEqual(sum(1 for t in acct["transactions"] if t["type"] == "BUY"), 1); self.assertEqual(st["fd"]["broken"], 1)


class Adding(unittest.TestCase):
    def add(self, price, names, closes=UP, max_pct=None, qty=20, first=118.0):
        with tempfile.TemporaryDirectory() as tmp:
            e, m, _ = engine(tmp, "2026-12-16T10:00:00", HoleRules(max_daily_swing_pct=99)); own(e, "AAA", qty, first, "2026-12-15", **({"max_pct": max_pct} if max_pct else {}), **({"why": {"names": names, "level": 100.0}} if names else {}))
            st = e.load_state(); st["holdings_evidence"] = {"AAA": {"news_ts": "", "high": 1.0}}; json.dump(st, open(e._state_path, "w"))
            m.px["AAA"] = price; m.closes["AAA"] = closes; e._has_new_evidence = lambda *a: True; e.classical.say["AAA"] = e.behavioural.say["AAA"] = ("BUY", .9, .9); e.run_cycle()
            return e.broker.load()["holdings"]["AAA"], e.load_state()["holdings_meta"]["AAA"], e.reviewer.records()[-1], e._view(e.broker.load(), {"AAA": 100.0}, 0.0).positions["AAA"].stop_base

    def test_into_a_loss_only_while_every_reason_holds(self):
        h, rec, r, _ = self.add(117.5, ["TREND", "AVERAGES"]); self.assertGreater(h["quantity"], 20); self.assertIn("all 2 reasons still hold", r["decision"]["reason"]); self.assertIn("Signed, TOM", r["decision"]["reason"]); self.assertEqual(len(rec["adds"]), 1)
        self.assertEqual(self.add(105.0, ["TREND", "AVERAGES"])[0]["quantity"], 20)                                         # trend gone
        self.assertEqual(self.add(117.5, None)[0]["quantity"], 20); self.assertEqual(self.add(117.5, ["TREND"], closes=UP[:30])[0]["quantity"], 20)

    def test_never_past_his_own_limit(self):
        h, _, r, _ = self.add(119.0, ["TREND"], max_pct=4.0); self.assertLessEqual(h["quantity"] * 119.0, 4_010)
        h, _, r, _ = self.add(119.0, ["TREND"], max_pct=2.0); self.assertEqual(h["quantity"], 20); self.assertIn("My own limit", r["guard"]["reason"])

    def test_his_limit_is_set_at_the_first_buy_and_never_above_10(self):
        with tempfile.TemporaryDirectory() as tmp:
            e, m, _ = engine(tmp, "2026-12-16T10:00:00", universe=("NEW",)); m.px["NEW"] = NEW; e.classical.say["NEW"] = e.behavioural.say["NEW"] = ("BUY", .7, .7); e.run_cycle()
            self.assertEqual(e.load_state()["holdings_meta"]["NEW"]["max_pct"], 7.0)

    def test_adding_to_a_loser_never_lowers_the_stop(self):
        g = RiskGuard(RiskLimits(), None); view = lambda pos, p: PortfolioView(50_000.0, {"A": pos}, {"A": p}, 0.0)
        pos = Position(40, 95.0, 100.0, 100.0)                                                       # bought at 100, added at 90
        self.assertEqual(g.stop_loss_exits(view(pos, 85.0)), ["A"]); self.assertEqual(g.stop_loss_exits(view(pos, 85.1)), [])
        self.assertEqual(g.stop_loss_exits(view(Position(40, 110.0, 130.0, 100.0), 93.5)), ["A"])     # added to a winner: as before, from the average
        self.assertEqual(self.add(117.5, ["TREND", "AVERAGES"])[3], 118.0)


class NiftyLines(unittest.TestCase):
    def gap(self, *values):
        from tom.engine import TomEngine, CycleReport
        from test_gapfix import Market
        out = []
        with tempfile.TemporaryDirectory() as tmp:
            e = TomEngine(Market(), data_dir=tmp, clock=lambda: datetime(2026, 12, 16, 10, 0, tzinfo=IST), fd=P); state = {}
            acct = {"starting_capital": 100_000.0, "cash": 0, "transactions": [{"type": "BUY", "symbol": "NIFTYBEES", "price": 100.0}]}
            for v, n in values: rep = CycleReport("x"); e.performance.record(e.clock(), v, n); e._nifty_gap(acct, state, rep); out.append((state["nifty_gap"]["level"], len(rep.notices)))
        return out

    def test_one_notice_when_a_line_is_crossed(self):
        self.assertEqual(self.gap((98_000, 100.5), (97_000, 100.5), (96_900, 100.5), (97_600, 100.2), (90_000, 106.0), (99_900, 100.0)),
                         [("ok", 0), ("warning", 1), ("warning", 0), ("warning", 0), ("not working", 1), ("ok", 1)])


if __name__ == "__main__":
    unittest.main()
