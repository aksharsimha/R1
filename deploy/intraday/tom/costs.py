"""INTRADAY COPY: same-day trades (rates below in CostRates); the table describes delivery.

Rates checked against public broker and market sources on 4 Dec 2026, except
where marked. They change; a person updates them here.

| Charge | Rate | Side |
|---|---|---|
| STT, shares | 0.1% | buy and sell |
| STT, equity index ETF | 0.001% (from memory, not confirmed in the search) | sell |
| Stamp duty | 0.015% | buy |
| NSE transaction charge | about ₹307 per crore (0.00307%) | both |
| SEBI turnover fee | ₹10 per crore (0.0001%) | both |
| Brokerage | assumed 0.03%, at most ₹20 (brokers differ; many charge nothing) | both |
| GST | 18% on brokerage + exchange charge + SEBI fee | both |
| Depository (DP) charge | assumed ₹16 per sell (brokers differ) | sell |
| Slippage | assumed 0.05% (the price you get is worse than the one you saw) | both |
"""

from __future__ import annotations

from dataclasses import dataclass

# Exchange-traded index funds TOM may hold; their STT is far lower than a share's.
EQUITY_ETFS = frozenset({"NIFTYBEES"})


@dataclass(frozen=True)
class CostRates:
    """The rates used for every paper trade."""
    stt_share: float = 0.00025           # intraday: 0.025%, sale only
    stt_etf_sell: float = 0.00001
    stamp_buy: float = 0.00003
    exchange: float = 0.0000307
    sebi: float = 0.000001
    brokerage: float = 0.0003
    brokerage_cap: float = 20.0
    gst: float = 0.18
    dp_per_sell: float = 0.0             # intraday: shares never reach the depository
    slippage: float = 0.0005


def trade_costs(symbol: str, side: str, quantity: float, price: float, rates: CostRates = CostRates()) -> dict[str, float]:
    """Itemised cost of one order in rupees, with ``total``. ``side`` is "BUY" or "SELL"."""
    value = quantity * price
    selling = side == "SELL"
    brokerage = min(value * rates.brokerage, rates.brokerage_cap)
    exchange = value * rates.exchange
    sebi = value * rates.sebi
    if symbol in EQUITY_ETFS:
        stt = value * rates.stt_etf_sell if selling else 0.0
    else:
        stt = value * rates.stt_share if selling else 0.0
    items = {
        "brokerage": brokerage,
        "stt": stt,
        "stamp": 0.0 if selling else value * rates.stamp_buy,
        "exchange": exchange,
        "sebi": sebi,
        "gst": (brokerage + exchange + sebi) * rates.gst,
        "dp": rates.dp_per_sell if selling else 0.0,
        "slippage": value * rates.slippage,
    }
    items = {name: round(amount, 4) for name, amount in items.items()}
    items["total"] = round(sum(items.values()), 2)
    return items


def break_even_price(symbol: str, quantity: float, buy_price: float,
                     rates: CostRates = CostRates()) -> float:
    """The lowest sell price at which this trade still returns the capital put in.

    It bakes the *real* round trip into one number: the buy costs already paid plus
    the sell costs still to come (STT, the flat DP charge, slippage, GST, ...). TOM
    uses it so a profit-protecting exit can never be dragged into a net loss by the
    fees -- below this price the sale would hand more to tax and charges than it
    returns. Solved numerically because the flat DP charge makes it non-linear.
    """
    if quantity <= 0 or buy_price <= 0:
        return buy_price
    buy_cost = trade_costs(symbol, "BUY", quantity, buy_price, rates)["total"]
    needed = quantity * buy_price + buy_cost       # net sell proceeds must reach this
    price = buy_price
    for _ in range(12):                            # converges in a few steps
        sell_cost = trade_costs(symbol, "SELL", quantity, price, rates)["total"]
        net = quantity * price - sell_cost
        price += (needed - net) / quantity
    return round(price, 4)
