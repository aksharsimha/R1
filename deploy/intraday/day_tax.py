"""Income tax on Intraday TOM's paper trades, for display only. Same-day trading is business income: 31.2% of each financial year's net profit
after costs (assumed slab rate). A losing year pays nothing; carrying losses to later years is left out. Nothing here touches his money or trades."""
from collections import defaultdict
from datetime import date

RATE = 0.312


def _year(day: str) -> int:
    d = date.fromisoformat(day[:10])
    return d.year if d.month >= 4 else d.year - 1


def _left(profit_by_year: dict) -> float:
    return sum(p - RATE * max(0.0, p) for p in profit_by_year.values())


def summary(account: dict, today: str, open_gain: float = 0.0) -> dict:
    """Profit after costs and after tax: since the start, and for ``today`` (what today added to both)."""
    all_years, before = defaultdict(float), defaultdict(float)
    for t in account.get("transactions", []):
        if t.get("type") in ("BUY", "SELL"):
            gain = float(t.get("realized_pnl") or 0.0) - float(t.get("costs") or 0.0)
            all_years[_year(t["timestamp"])] += gain
            if t["timestamp"][:10] < today:
                before[_year(t["timestamp"])] += gain
    all_years[_year(today)] += open_gain
    net, after = sum(all_years.values()), _left(all_years)
    return {"net": net, "after": after, "tax": net - after, "day_net": net - sum(before.values()), "day_after": after - _left(before)}
