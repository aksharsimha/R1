"""
Live price overlay for the Overview page.

While the market is open and FYERS is logged in, the Overview hero and the
holdings cards run as Streamlit fragments that re-render every few seconds on
their own, so values tick in place without reloading the page. Each tick only
re-reads prices from the FYERS tick table (no history fetch, no risk maths),
so it costs milliseconds. Outside market hours, or without FYERS, nothing
auto-refreshes and the page shows the regular analysis.
"""

import pandas as pd
import streamlit as st

import nse_live
from risk_analyzer import AssetType, get_current_price

LIVE_INTERVAL = 3  # seconds between in-place price updates


def available() -> bool:
    """True when FYERS is logged in (live in hours, official close after)."""
    try:
        import fyers_feed
        return fyers_feed.is_ready()
    except Exception:
        return False


def is_live() -> bool:
    """True when prices are streaming: market open and FYERS logged in."""
    return nse_live.is_market_open() and available()


def run_every():
    """Fragment refresh interval: LIVE_INTERVAL while live, otherwise off."""
    return LIVE_INTERVAL if is_live() else None


def refresh(df: pd.DataFrame, summary: dict, assets: list):
    """Re-price the analysis table from the live feed.

    Returns (df, summary, today) where today is (₹ change, % change) since
    the previous close, or None when no previous closes are available.
    Risk columns are left as computed by the last full analysis.
    """
    if df is None or df.empty or not assets:
        return df, summary, None
    by_name = {a.name: a for a in assets}

    prev_closes = {}
    try:
        import fyers_feed
        # One batched pass so every symbol is in the tick table before pricing
        quotes = fyers_feed.get_quotes(
            [a.identifier for a in assets if a.asset_type != AssetType.MUTUAL_FUND])
        prev_closes = {t: q["prev_close"] for t, q in quotes.items() if q.get("prev_close")}
    except Exception:
        pass

    out = df.copy()
    day_change = day_base = 0.0
    for i, row in out.iterrows():
        asset = by_name.get(row["Name"])
        if asset is None or asset.asset_type == AssetType.MUTUAL_FUND:
            continue
        price, source = get_current_price(asset, hist_close=row["Last Price"])
        if not price:
            continue
        qty = float(row["Quantity"])
        value = qty * price
        invested = float(row["Invested (₹)"])
        out.at[i, "Last Price"] = price
        out.at[i, "Price Source"] = source
        out.at[i, "Current Value (₹)"] = value
        out.at[i, "P&L (₹)"] = value - invested
        out.at[i, "P&L %"] = (value - invested) / invested * 100 if invested > 0 else 0.0
        prev = prev_closes.get(asset.identifier)
        if prev:
            day_change += qty * (price - prev)
            day_base += qty * prev

    total = float(out["Current Value (₹)"].sum())
    out["Weight %"] = out["Current Value (₹)"] / total * 100 if total > 0 else 0.0
    new_summary = dict(summary)
    new_summary["total_value"] = total
    today = (day_change, day_change / day_base * 100) if day_base > 0 else None
    return out, new_summary, today


def fragment(func):
    """Wrap a render function as a fragment that ticks while the market is live."""
    return st.fragment(func, run_every=run_every())
