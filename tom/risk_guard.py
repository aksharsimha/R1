"""The risk guard: hard limits in plain code that sit between TOM and the trade.

It can shrink an order or block it, never enlarge it. TOM, the lenses and the
Coach can't change its limits; they come from ``RiskLimits`` and
``CoreSatellitePlan`` in code.

The anchor ETF holdings are managed separately (see ``anchor_orders``). They're
left out of the per-stock limits, the position count and the stop-loss, but they
still count toward portfolio value, the cash floor and the daily loss limit.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

from tom.costs import break_even_price
from tom.models import GuardVerdict
from tom.settings import AnchorBucket, CoreSatellitePlan, RiskLimits


FD_CHARGES = 0.005      # left aside when a buy goes right up to the FD, so its own charges can't break it


@dataclass(frozen=True)
class Position:
    """Shares held, their average cost, and the highest price seen since entry."""
    quantity: float
    average_cost: float
    peak_price: float = 0.0             # high-water mark; feeds the trailing stop
    first_price: float = 0.0            # the first buy's price: adding to a loser never lowers the stop

    @property
    def stop_base(self) -> float:
        """What the stop-loss is measured from: the average cost, or the first price if that is higher."""
        return max(self.average_cost, self.first_price) if self.average_cost > 0 else self.average_cost


@dataclass(frozen=True)
class PortfolioView:
    """A snapshot of the account that the guard checks orders against."""
    cash: float
    positions: dict[str, Position]
    prices: dict[str, float]          # latest price per held symbol
    day_start_value: float
    core_symbol: Optional[str] = None   # kept for the NIFTY benchmark; also an anchor symbol
    anchor_symbols: frozenset = frozenset()   # every ETF the anchor buckets may hold

    @property
    def value(self) -> float:
        """Cash plus everything held, at the latest prices."""
        return self.cash + sum(self.position_value(sym) for sym in self.positions)

    def position_value(self, symbol: str) -> float:
        """Value of one holding at its latest price."""
        pos = self.positions.get(symbol)
        if pos is None:
            return 0.0
        return pos.quantity * self.prices.get(symbol, pos.average_cost)

    @property
    def _anchor_set(self) -> set:
        anchors = set(self.anchor_symbols)
        if self.core_symbol:
            anchors.add(self.core_symbol)
        return anchors

    @property
    def satellite_positions(self) -> dict[str, Position]:
        """Every holding except the anchor ETFs (TOM's own stock picks)."""
        anchors = self._anchor_set
        return {sym: pos for sym, pos in self.positions.items() if sym not in anchors}

    @property
    def satellite_value(self) -> float:
        """Value of all satellite holdings."""
        return sum(self.position_value(sym) for sym in self.satellite_positions)


@dataclass(frozen=True)
class AnchorOrder:
    """A buy or sell that brings one anchor bucket back toward its target share."""
    symbol: str
    side: str          # "BUY" or "SELL"
    quantity: int
    reason: str


@dataclass
class RiskGuard:
    """Hard limits that sit between TOM's decision and the order."""
    limits: RiskLimits = field(default_factory=RiskLimits)
    plan: Optional[CoreSatellitePlan] = field(default_factory=CoreSatellitePlan)
    fd_amount: float = field(default=0.0, kw_only=True)      # cash set aside as TOM's FD; ordinary buys stay out of it

    def spendable_cash(self, cash: float, total: float) -> float:
        """Cash an ordinary buy may use: above the cash floor and above the FD, with room left for the buy's own charges."""
        free = cash - total * self.limits.min_cash_pct / 100.0
        return min(free, (cash - self.fd_amount) / (1.0 + FD_CHARGES)) if self.fd_amount > 0 else free

    def daily_loss_breached(self, view: PortfolioView) -> bool:
        """Has the portfolio fallen by the daily loss limit since the day started?"""
        if view.day_start_value <= 0:
            return False
        loss_pct = (1.0 - view.value / view.day_start_value) * 100.0
        return loss_pct >= self.limits.max_daily_loss_pct

    def check_buy(self, symbol: str, price: float, desired_value: float, view: PortfolioView,
                  break_fd: bool = False) -> GuardVerdict:
        """Approve, shrink or block a buy under every limit. ``break_fd``: the FD's money may be spent on this one buy,
        so cash and the stock part may stretch by that amount; 10% per stock, the slots and the daily brake still hold."""
        if price <= 0 or desired_value <= 0:
            return GuardVerdict(False, 0, "Nothing to buy")
        if self.plan and symbol in self.plan.anchor_candidates:
            return GuardVerdict(False, 0, "Blocked: the anchor ETFs are only changed by anchor rebalancing")
        if self.daily_loss_breached(view):
            return GuardVerdict(False, 0, f"Blocked: daily loss limit of {self.limits.max_daily_loss_pct:g}% reached")
        satellite = view.satellite_positions
        if symbol not in satellite and len(satellite) >= self.limits.max_open_positions:
            return GuardVerdict(False, 0, f"Blocked: already holding {self.limits.max_open_positions} positions")

        total = view.value
        caps = {
            "position": total * self.limits.max_position_pct / 100.0 - view.position_value(symbol),
            "cash": view.cash / (1.0 + FD_CHARGES) if break_fd else self.spendable_cash(view.cash, total),
        }
        if self.plan:
            caps["satellite"] = (total * self.plan.satellite_invest_pct / 100.0 - view.satellite_value
                                 + (self.fd_amount if break_fd else 0.0))
        allowed = min(desired_value, *caps.values())
        quantity = math.floor(allowed / price) if allowed > 0 else 0

        if quantity < 1:
            tightest = min(caps, key=caps.get)
            return GuardVerdict(False, 0, f"Blocked: no room left under the {tightest} limit")
        if quantity * price < desired_value - price:
            tightest = min(caps, key=caps.get)
            return GuardVerdict(True, quantity, f"Shrunk to {quantity} shares by the {tightest} limit")
        return GuardVerdict(True, quantity, "Within limits")

    def check_sell(self, symbol: str, desired_quantity: float, view: PortfolioView) -> GuardVerdict:
        """Approve or block a sell (TOM never short-sells)."""
        if self.plan and symbol in self.plan.anchor_candidates:
            return GuardVerdict(False, 0, "Blocked: the anchor ETFs are only changed by anchor rebalancing")
        held = view.positions.get(symbol)
        if held is None or held.quantity <= 0:
            return GuardVerdict(False, 0, "Blocked: TOM doesn't hold this stock and never short-sells")
        quantity = math.floor(min(desired_quantity, held.quantity))
        if quantity < 1:
            return GuardVerdict(False, 0, "Nothing to sell")
        return GuardVerdict(True, quantity, "Within limits")

    def stop_loss_exits(self, view: PortfolioView) -> list[str]:
        """Satellite holdings that have fallen through the stop-loss and must be sold now."""
        floor_ratio = 1.0 - self.limits.stop_loss_pct / 100.0
        return sorted(
            sym for sym, pos in view.satellite_positions.items()
            if sym in view.prices and pos.average_cost > 0 and view.prices[sym] <= pos.stop_base * floor_ratio
        )

    def trailing_exits(self, view: PortfolioView) -> list[str]:
        """Satellite winners that have rolled over far enough to sell (R-13: at or near break-even, never lower by design).

        A holding is sold when it has (1) first risen ``trail_activate_pct`` above cost,
        then (2) fallen ``trail_pct`` from its own peak.

        R-13 (``trail_breakeven_floor``, approved by Akshar 11 Dec 2026): once armed, the exit
        floor is the HIGHER of the trail level and the break-even price (cost + all buy and sell
        charges). So a winner that peaked at +5-7% -- where the 6% trail sits below cost -- is sold
        when it slips back to break-even instead of sliding to the -5% stop. Once up 5%, it never
        becomes a loss. Tax only applies to gains, so selling at break-even can't create one.
        With the knob off, the old rule applies: sell only if the trail is hit AND the price is
        still at or above break-even (otherwise hold and leave it to ``stop_loss``).
        """
        if not self.limits.trail_enabled:
            return []
        out = []
        for sym, pos in view.satellite_positions.items():
            price = view.prices.get(sym)
            if price is None or pos.average_cost <= 0 or pos.peak_price <= 0:
                continue
            if pos.peak_price < pos.average_cost * (1 + self.limits.trail_activate_pct / 100.0):
                continue                                # never armed: not a real winner yet
            trail_floor = pos.peak_price * (1 - self.limits.trail_pct / 100.0)
            break_even = break_even_price(sym, pos.quantity, pos.average_cost)
            if self.limits.trail_breakeven_floor:
                if price <= max(trail_floor, break_even):
                    out.append(sym)                     # R-13: trail hit, or back at break-even -> lock it in
            elif price <= trail_floor and price >= break_even:
                out.append(sym)                         # old rule: trail hit and the sale still nets a gain
        return sorted(out)

    def trailing_reason(self, sym: str, price: float, pos: "Position") -> str:
        """The honest journal reason for a trailing exit: the 6% trail, or R-13's break-even floor."""
        trail = self.limits.trail_pct
        floor = pos.peak_price * (1 - trail / 100.0)
        be = break_even_price(sym, pos.quantity, pos.average_cost)
        peak_gain = (pos.peak_price / pos.average_cost - 1.0) * 100.0 if pos.average_cost else 0.0
        if price <= floor and price >= be:
            return (f"Trailing stop: price {price:.2f} fell {trail:g}% from peak {pos.peak_price:.2f}; "
                    f"still a net gain after costs")
        if not self.limits.trail_breakeven_floor:
            return (f"Trailing stop: price {price:.2f} fell {trail:g}% from peak {pos.peak_price:.2f} (+{peak_gain:.1f}%); "
                    f"sold at {(price / pos.average_cost - 1) * 100:+.1f}% against its cost")
        text = (f"R-13 break-even floor: price {price:.2f} slipped back to break-even {be:.2f} after peaking at "
                f"{pos.peak_price:.2f} (+{peak_gain:.1f}%); sold so the winner never turns into a real loss")
        if price < be:
            text += f" (gapped {(1 - price / be) * 100:.1f}% below break-even: a small loss, far smaller than the -5% stop)"
        return text

    def bucket_symbol(self, bucket: AnchorBucket, view: PortfolioView,
                      prices: dict[str, float]) -> Optional[str]:
        """Which ETF fills this bucket: the one TOM already holds, else the first with a live price."""
        for candidate in bucket.candidates:
            pos = view.positions.get(candidate)
            if pos is not None and pos.quantity > 0:
                return candidate
        for candidate in bucket.candidates:
            if prices.get(candidate):
                return candidate
        return None

    def anchor_orders(self, prices: dict[str, float], view: PortfolioView) -> list[AnchorOrder]:
        """Top up or trim each anchor bucket that has drifted outside target ± band.

        One order per out-of-band bucket. Cash is budgeted across the buys so they
        don't together breach the cash floor; the caller applies them in order.
        """
        if not self.plan or view.value <= 0:
            return []
        total = view.value
        cash_left = view.cash
        orders: list[AnchorOrder] = []
        for bucket in self.plan.buckets:
            symbol = self.bucket_symbol(bucket, view, prices)
            price = prices.get(symbol) if symbol else None
            if not symbol or not price or price <= 0:
                continue
            target_value = total * bucket.target_pct / 100.0
            held_value = view.position_value(symbol)
            held_pct = held_value / total * 100.0
            low, high = bucket.target_pct - self.plan.band_pct, bucket.target_pct + self.plan.band_pct
            if held_pct < low:
                spendable = self.spendable_cash(cash_left, total)
                quantity = math.floor(min(target_value - held_value, spendable) / price) if spendable > 0 else 0
                if quantity >= 1:
                    orders.append(AnchorOrder(symbol, "BUY", quantity,
                                  f"{bucket.region} anchor ({symbol}) at {held_pct:.1f}% is below {low:g}%: "
                                  f"buying toward {bucket.target_pct:g}%"))
                    cash_left -= quantity * price
            elif held_pct > high:
                quantity = math.floor((held_value - target_value) / price)
                if quantity >= 1:
                    orders.append(AnchorOrder(symbol, "SELL", quantity,
                                  f"{bucket.region} anchor ({symbol}) at {held_pct:.1f}% is above {high:g}%: "
                                  f"trimming to {bucket.target_pct:g}%"))
                    cash_left += quantity * price
        return orders
