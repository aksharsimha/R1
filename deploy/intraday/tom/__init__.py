"""TOM — To Optimize MICHAEL.

TOM is QUEST's news-driven paper-trading agent. One trading cycle runs:

    news + prices
        -> ClassicalLens   (what the news should do to the price)
        -> BehaviouralLens (how the crowd is likely to misprice it)
        -> Tom.decide      (confirms when the lenses agree, breaks ties otherwise)
        -> RiskGuard       (hard limits in plain code; can only shrink or block)
        -> paper trade     (TOM's own virtual_trading account)
        -> Reviewer        (journals every decision, fills in outcomes later)
    and, at most once every 3 trading days after market close:
        -> Coach           (grades the lenses and nudges TOM's tunable settings)

Paper money only. TOM never tells a user what to trade.
"""

from tom.engine import CycleReport, TomEngine
from tom.models import Action, DecisionPath

__all__ = ["Action", "CycleReport", "DecisionPath", "TomEngine"]
