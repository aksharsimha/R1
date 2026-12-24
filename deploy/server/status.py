"""TOM's portfolio at a glance. Read-only.

    python deploy/server/status.py        # on the server: .venv/bin/python deploy/server/status.py
"""

from __future__ import annotations

import io
import json
import logging
import os
import sys
import warnings
from contextlib import redirect_stderr

APP_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, APP_DIR)
ACCOUNT = os.path.join(APP_DIR, "tom_data", "users", "tom", "virtual_trading.json")
_TRADES_SHOWN = 10


def _first_fund_price(account: dict):
    """The NIFTY fund's price at TOM's first purchase of it, so both are measured from the same start."""
    return next((t["price"] for t in account.get("transactions", [])
                 if t.get("symbol") == "NIFTYBEES" and t.get("type") == "BUY"), None)


def main() -> int:
    """Print holdings with live prices, totals, costs, TOM vs NIFTY and the latest trades."""
    warnings.filterwarnings("ignore")
    logging.disable(logging.CRITICAL)
    with redirect_stderr(io.StringIO()):
        import nse_live
        import virtual_trading
        nse_live.fyers_feed = None      # LEAKYTAP: never spend TOM's shared FYERS limit, even with FYERS_APP_ID or secrets set
        from tom.performance import Performance
    with open(ACCOUNT, encoding="utf-8") as fh:
        account = json.load(fh)

    print(f"{'STOCK':<12}{'QTY':>6}{'BOUGHT AT':>12}{'NOW':>12}{'COST Rs':>12}{'VALUE Rs':>12}{'P&L Rs':>10}{'%':>8}")
    invested = value = 0.0
    for symbol, holding in sorted(account.get("holdings", {}).items()):
        quantity, average = float(holding["quantity"]), float(holding["average_cost"])
        with redirect_stderr(io.StringIO()):
            quote = virtual_trading.get_quote(symbol)
        price = float(quote["price"]) if quote else average
        cost, worth = quantity * average, quantity * price
        invested += cost
        value += worth
        note = "" if quote else "  (no live price)"
        print(f"{symbol:<12}{quantity:>6.0f}{average:>12.2f}{price:>12.2f}{cost:>12,.0f}{worth:>12,.0f}"
              f"{worth - cost:>+10.0f}{(price / average - 1) * 100:>+7.2f}%{note}")

    cash = float(account.get("cash", 0.0))
    total = cash + value
    start = float(account.get("starting_capital", 100_000.0))
    metrics = account.get("metrics", {})
    print(f"\nInvested Rs {invested:,.0f} | Holdings now Rs {value:,.0f} | Cash Rs {cash:,.0f}")
    print(f"TOTAL    Rs {total:,.0f}  ({total - start:+,.0f}, {total / start - 1:+.2%} on Rs {start:,.0f})")
    print(f"Booked profit from sales Rs {float(metrics.get('total_realized_pnl', 0)):,.0f} | "
          f"Trading costs charged Rs {float(metrics.get('total_costs', 0)):,.2f}")

    result = Performance(os.path.join(APP_DIR, "tom_data")).summary(start, _first_fund_price(account))
    if result:
        print(f"TOM {result['tom_return']:+.2%} vs NIFTY fund {result['benchmark_return']:+.2%} "
              f"(since his first trade, as of {result['as_of'][:16].replace('T', ' ')})")

    trades = [t for t in account.get("transactions", []) if t.get("type") in ("BUY", "SELL")]
    print(f"\nLatest trades ({min(len(trades), _TRADES_SHOWN)} of {len(trades)}):")
    for t in trades[::-1][:_TRADES_SHOWN]:
        extra = f"  cost Rs {t['costs']:.2f}" if "costs" in t else ""
        print(f"  {t['timestamp'][:16].replace('T', ' ')}  {t['type']:<4}{t['quantity']:>5.0f} {t['symbol']:<12}"
              f"@ {t['price']:>9.2f}  Rs {t['quantity'] * t['price']:>9,.0f}{extra}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
