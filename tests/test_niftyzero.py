"""NIFTYZERO (Akshar's yes, 23 Dec 2026). Run in ~/tom: python -m unittest tests.test_niftyzero"""
import json
import os
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from tom import debate
from tom.models import Action, Decision, DecisionPath, LensView, MarketSnapshot
from tom.reviewer import Reviewer

IST = timezone(timedelta(hours=5, minutes=30))


def snap(known):
    return MarketSnapshot(symbol="AAA", taken_at=datetime(2026, 12, 24, 10, 0, tzinfo=IST), price=100.0,
                          previous_close=99.0, prior_closes=tuple(90.0 + i * 0.1 for i in range(60)), news=(),
                          market_change_pct=0.0, market_known=known)


def lens(name):
    return LensView(lens=name, action=Action.HOLD, score=0.0, confidence=0.0, reasons=("x",))


class NiftyZero(unittest.TestCase):
    def test_debate_brief_says_unknown(self):
        rule = Decision(Action.HOLD, DecisionPath.NO_SIGNAL, 0.5, "r", 0.0)
        self.assertIn("NIFTY 50 today: unknown", debate.build_brief(snap(False), lens("classical"), lens("behavioural"), rule))
        self.assertIn("NIFTY 50 +0.00% today", debate.build_brief(snap(True), lens("classical"), lens("behavioural"), rule))

    def test_scribe_row_flags_it(self):
        d = tempfile.mkdtemp()
        r = Reviewer(d)
        rule = Decision(Action.HOLD, DecisionPath.NO_SIGNAL, 0.5, "r", 0.0)
        for known in (False, True):
            e = r.record(snapshot=snap(known), classical=lens("classical"), behavioural=lens("behavioural"),
                         decision=rule, verdict=None, execution=None, settings_version=1)
            self.assertIs(e["snapshot"]["market_known"], known)


if __name__ == "__main__":
    unittest.main()
