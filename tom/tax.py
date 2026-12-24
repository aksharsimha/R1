"""What TOM's account would be worth after Indian income tax. Display only: nothing here can change a trade.

Simplified and labelled as an estimate: gains under a year 20.8% (20% + 4% cess); over a year 13% above Rs 1.25 lakh a year;
foreign-index funds (MON100 and the like) at an assumed 31.2% slab rate under a year. Losses cancel gains within the same
financial year; losses carried over from earlier years are ignored (estimate a little too low). A top-up counts as bought on
the first buy's date (estimate too high once a position is over a year old).
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date

from tom.costs import trade_costs

SHORT, LONG, LONG_FREE, SLAB = 0.208, 0.13, 125_000.0, 0.312
SLAB_FUNDS = frozenset({"MON100", "MAFANG", "MASPTOP50", "MONQ50"})


def financial_year(day: date) -> int:
    """The year a financial year ends in (April to March)."""
    return day.year + (day.month > 3)


def _tax(short: float, slab: float, long: float) -> float:
    loss = -min(0.0, short) - min(0.0, slab)
    short, slab = max(0.0, short), max(0.0, slab)
    used = min(slab, loss); slab -= used; loss -= used              # a loss cancels the dearest gain first
    used = min(short, loss); short -= used; loss -= used
    return SHORT * short + SLAB * slab + LONG * max(0.0, long - loss - LONG_FREE)


def estimate(account: dict, prices: dict, today: date) -> dict:
    """{"tax", "value_now", "after_tax"}: what would be left if TOM sold everything at ``prices`` today and paid his tax."""
    cost_left: dict = defaultdict(float); held: dict = defaultdict(float); since: dict = {}
    years: dict = defaultdict(lambda: [0.0, 0.0, 0.0])               # short, slab, long
    interest: dict = defaultdict(float)                              # losses on shares can't cancel it

    def book(sym, day, gain):
        long = (day - since.get(sym, day)).days > 365
        years[financial_year(day)][2 if long else 1 if sym in SLAB_FUNDS else 0] += gain

    for t in account.get("transactions", []):
        if t.get("type") == "INTEREST":                              # FD interest is taxed at the slab rate
            interest[financial_year(date.fromisoformat(str(t["timestamp"])[:10]))] += float(t["value"])
        if t.get("type") not in ("BUY", "SELL"):
            continue
        sym, qty, day = t["symbol"], float(t["quantity"]), date.fromisoformat(str(t["timestamp"])[:10])
        fees = float(t.get("costs") or 0.0)
        if t["type"] == "BUY":
            if held[sym] <= 1e-9:
                since[sym], cost_left[sym] = day, 0.0
            held[sym] += qty; cost_left[sym] += qty * float(t["price"]) + fees
        elif held[sym] > 0:
            part = min(1.0, qty / held[sym]); cost = cost_left[sym] * part
            book(sym, day, qty * float(t["price"]) - fees - cost)
            held[sym] -= qty; cost_left[sym] -= cost
    value = left = float(account.get("cash", 0.0))
    for sym, h in account.get("holdings", {}).items():
        qty = float(h.get("quantity", 0.0)); price = float(prices.get(sym) or h.get("average_cost", 0.0))
        if qty <= 0:
            continue
        got = qty * price - trade_costs(sym, "SELL", qty, price)["total"]
        value += qty * price; left += got
        book(sym, today, got - (cost_left[sym] if held[sym] > 0 else qty * float(h.get("average_cost", 0.0))))
    tax = sum(_tax(*g) for g in years.values()) + SLAB * sum(interest.values())
    return {"tax": round(tax, 2), "value_now": round(value, 2), "after_tax": round(left - tax, 2)}


def due_on_sales(account: dict, today: date) -> float:
    """Tax on sales already made. 0.0 if the account can't be read: a display must never break anything."""
    try:
        return estimate({**account, "holdings": {}}, {}, today)["tax"]
    except (KeyError, TypeError, ValueError):
        return 0.0


def index_after_tax(start_money: float, start_price: float, price_now: float, start: date, today: date) -> float:
    """The same money put in the Nifty fund on TOM's first day and sold today, after the same costs and tax."""
    qty = start_money / start_price if start_price > 0 else 0.0
    paid = start_money + trade_costs("NIFTYBEES", "BUY", qty, start_price)["total"]
    got = qty * price_now - trade_costs("NIFTYBEES", "SELL", qty, price_now)["total"]
    gain = got - paid
    long = (today - start).days > 365
    return round(start_money + gain - (_tax(0.0, 0.0, gain) if long else _tax(gain, 0.0, 0.0)), 2)
