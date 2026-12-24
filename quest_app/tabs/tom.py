"""TOM tab (Education workspace): To Optimize MICHAEL.

A plain control and inspection page for TOM, QUEST's paper-trading agent.
All the logic lives in the ``tom`` package; this file only displays it.
"""

from __future__ import annotations

from dataclasses import asdict

import pandas as pd
import streamlit as st

from tom import diary
from tom import mind
from tom import tax
from tom.data import LiveMarketData
from tom.debate import Debate
from tom.engine import DEFAULT_DATA_DIR, TomEngine, now_ist
from tom.history_feed import default_history_feed
from tom.minds import MindsPanel, score_minds, votes_by_symbol
from tom.nse_universe import default_universe
from tom.settings import FdPlan, RiskLimits

_RECENT_DECISIONS = 40


@st.cache_resource
def _engine() -> TomEngine:
    # One engine per server process; it holds no per-user state.
    return TomEngine(LiveMarketData(), debater=Debate.from_environment(), minds=MindsPanel.default(), fd=FdPlan(),
                     universe_source=default_universe(DEFAULT_DATA_DIR),
                     history_feed=default_history_feed(DEFAULT_DATA_DIR))


def _money(value: float) -> str:
    return f"₹{value:,.2f}"


def _render_account(engine: TomEngine) -> None:
    account = engine.broker.load()
    holdings = account.get("holdings", {})
    invested = sum(float(h.get("quantity", 0)) * float(h.get("average_cost", 0)) for h in holdings.values())
    metrics = account.get("metrics", {})

    top = st.columns(3)
    top[0].metric("Starting capital", _money(float(account.get("starting_capital", 0.0))))
    top[1].metric("Cash", _money(float(account.get("cash", 0.0))))
    top[2].metric("Invested (at cost)", _money(invested))
    bottom = st.columns(3)
    bottom[0].metric("Realised P&L", _money(float(metrics.get("total_realized_pnl", 0.0))))
    bottom[1].metric("Trades", int(metrics.get("total_trades", 0)))

    plan = engine.plan
    if plan:
        anchor = " + ".join(f"{b.target_pct:g}% {b.region}" for b in plan.buckets)
        st.caption(f"Plan: core-satellite. Anchor {plan.anchor_target_pct:g}% held across index ETFs "
                   f"({anchor}, rebalanced outside ±{plan.band_pct:g} points); satellite up to "
                   f"{plan.satellite_invest_pct:g}% in TOM's own trades; the rest stays in cash.")
    anchor_syms = set(plan.anchor_candidates) if plan else set()
    if holdings:
        st.dataframe(
            pd.DataFrame([
                {"Stock": sym, "Role": "anchor" if sym in anchor_syms else "satellite",
                 "Shares": h.get("quantity"), "Avg cost": round(float(h.get("average_cost", 0)), 2)}
                for sym, h in sorted(holdings.items())
            ]),
            hide_index=True, width="stretch",
        )
    else:
        st.caption("TOM holds no stocks yet.")


def _render_diary(engine: TomEngine) -> None:
    st.markdown("#### TOM's journal")
    es = diary.entries(engine.data_dir)
    if not es:
        st.caption("After each trading day's close, TOM writes a short entry here in his own "
                   "voice — a note to himself about what he did and why. Nothing he writes is advice.")
        return
    last = es[-1]
    st.markdown(f"> {last['text']}")
    st.caption(f"— TOM, {last['date']}")
    if len(es) > 1:
        with st.expander(f"Earlier entries ({len(es) - 1})"):
            for e in reversed(es[:-1]):
                st.markdown(f"**{e['date']}** — {e['text']}")


def _render_performance(engine: TomEngine) -> None:
    st.markdown("#### TOM vs NIFTY 50")
    account = engine.broker.load()
    core = engine.plan.core_symbol if engine.plan else None
    start = next((r["price"] for r in engine.reviewer.records() if r["symbol"] == core and r.get("execution")), None)
    result = engine.performance.summary(float(account.get("starting_capital", 0.0)), start)
    if result is None:
        st.caption("No comparison yet. It starts with the next cycle.")
        return
    cols = st.columns(3)
    cols[0].metric("TOM", f"{result['tom_return']:+.2%}")
    cols[1].metric("NIFTY 50 (NIFTYBEES)", f"{result['benchmark_return']:+.2%}")
    cols[2].metric("Difference", f"{result['difference']:+.2%}")
    costs = float(account.get("metrics", {}).get("total_costs", 0.0))
    due = tax.due_on_sales(account, now_ist().date())
    st.caption(f"These returns are before income tax. Estimated tax due on sales so far: {_money(due)}.")
    st.caption(f"Biggest drop from a peak: TOM {result['tom_max_drawdown']:.2%}, NIFTY {result['benchmark_max_drawdown']:.2%}. "
               f"Trading costs charged so far: {_money(costs)}. As of {result['as_of'][:16].replace('T', ' ')} IST.")


def _render_last_cycle(report) -> None:
    st.markdown("#### Last cycle")
    st.write(f"Ran at {report.started_at[:19].replace('T', ' ')} IST · market "
             f"{'open' if report.market_open else 'closed'}")
    if report.note:
        st.info(report.note)
    if report.decisions:
        st.dataframe(pd.DataFrame(report.decisions), hide_index=True, width="stretch")
    if report.coach:
        st.write(f"**Coach:** {report.coach.reason}")
        for change in report.coach.changes:
            st.write(f"- {change}")
    st.caption(f"Outcomes filled in this cycle: {report.outcomes_filled}")
    for error in report.errors:
        st.warning(error)


def _render_journal(engine: TomEngine) -> None:
    records = engine.reviewer.records()
    st.markdown("#### Reviewer's journal")
    if not records:
        st.caption("No decisions recorded yet. Run a cycle during market hours (9:15 AM to 3:30 PM IST).")
        return
    rows = []
    for r in reversed(records[-_RECENT_DECISIONS:]):
        rows.append({
            "When": r["decided_at"][:16].replace("T", " "),
            "Stock": r["symbol"],
            "Classical": (r.get("classical") or {}).get("action", "-"),
            "Behavioural": (r.get("behavioural") or {}).get("action", "-"),
            "TOM": r["decision"]["action"],
            "Path": r["decision"]["path"],
            "Shares": (r.get("execution") or {}).get("quantity", 0),
            "Debate": (f"{r['debate']['action']} {r['debate']['confidence']:.0%}" if r.get("debate") else ""),
            "5-day result": f"{r['outcomes']['5']:+.2%}" if "5" in r.get("outcomes", {}) else "pending",
            "Loss type": r.get("loss_category") or "",
            "Why": r["decision"]["reason"],
        })
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    st.caption(f"Showing the latest {len(rows)} of {len(records)} decisions.")


def _render_settings(engine: TomEngine) -> None:
    st.markdown("#### Settings the Coach tunes")
    history = engine.store.history() or [engine.store.current()]
    current = history[-1]
    st.write(f"Current version **{current.version}** ({current.changed_by})")
    st.dataframe(
        pd.DataFrame([{"Setting": k, "Value": v} for k, v in asdict(current.settings).items()]),
        hide_index=True, width="stretch",
    )
    if len(history) > 1:
        st.dataframe(
            pd.DataFrame([
                {"Version": v.version, "When": v.changed_at[:16].replace("T", " "), "By": v.changed_by, "Why": v.reason}
                for v in reversed(history)
            ]),
            hide_index=True, width="stretch",
        )
    state = engine.load_state()
    st.caption(f"Coach writes a note after every trading day's close and makes changes on Saturday. "
               f"Last note: {state.get('coach_last_note') or 'none yet'} · "
               f"last weekly review: {state.get('coach_last_week') or 'none yet'}.")
    notes = engine.coach.notes()
    if notes:
        st.markdown("#### Coach's notepad")
        st.dataframe(
            pd.DataFrame([{"Day": n["date"], "Would change": "; ".join(n["would_change"]) or "nothing yet"}
                          for n in reversed(notes[-10:])]),
            hide_index=True, width="stretch",
        )

    st.markdown("#### Risk limits (fixed in code)")
    st.dataframe(
        pd.DataFrame([{"Limit": k, "Value": v} for k, v in asdict(RiskLimits()).items()]),
        hide_index=True, width="stretch",
    )


def _render_minds(engine: TomEngine) -> None:
    st.markdown("#### TOM's Minds (advisors, graded from day one — no vote yet)")
    records = engine.minds_book.records()
    if not records:
        st.caption("No morning opinions yet. The Minds run once each trading morning on the server.")
        return
    scores = score_minds(records)
    ordered = sorted(scores.values(), key=lambda s: (s.family != "forecaster", s.mind))
    st.dataframe(pd.DataFrame([
        {"Mind": s.mind, "Family": s.family, "Opinions": s.opinions, "Graded": s.graded,
         "Hit rate": f"{s.hit_rate:.0%}" if s.hit_rate is not None else "—", "Unsure": s.unsure}
        for s in ordered
    ]), hide_index=True, width="stretch")
    latest_day = records[-1]["decided_at"][:10]
    today = [r for r in records if r["decided_at"][:10] == latest_day]
    st.caption(f"Latest opinions ({latest_day}):")
    st.dataframe(pd.DataFrame([
        {"Stock": r["symbol"], "Mind": r["mind"], "Family": r.get("family", "forecaster"),
         "View": r["direction"], "Confidence": f"{r['confidence']:.0%}", "Why": r["reason"]}
        for r in today
    ]), hide_index=True, width="stretch")
    votes = votes_by_symbol(records, latest_day)
    if votes:
        st.caption("How the 7 Minds voted among themselves (forecasters ×1, predictors ×½ rising to ×1.5 when "
                   "they agree). TOM reads this as advice — it nudges his confidence, it never overrules him:")
        st.dataframe(pd.DataFrame([
            {"Stock": sym, "Minds vote": v.direction, "Strength": f"{v.strength:.0%}",
             "Forecasters": v.forecasters, "Predictors": v.predictors}
            for sym, v in sorted(votes.items())
        ]), hide_index=True, width="stretch")
    st.caption("Two families: 4 price forecasters + 3 market predictors, graded from day one. "
               "TOM always has the final say — the vote only nudges his confidence and can break a lens tie, "
               "never overrule.")


def _render_mind() -> None:
    st.markdown("#### TOM's mind")
    counts = {s: sum(1 for e in mind.REGISTER if e.status == s) for s in mind.STATUSES}
    st.caption(f"Every part, model, rule and resource TOM knows about, and what it's made to do: "
               + " · ".join(f"{n} {s}" for s, n in counts.items())
               + ". New models are shadow-tested in the Model lab before they count.")
    status_filter = st.radio("Show", ["All", "Built", "Next", "Later", "Optional", "Avoided"],
                             horizontal=True, key="tom_mind_filter")
    rows = [
        {"Part": e.part, "Group": e.group, "Model / part": e.name, "Made to do": e.job, "Status": e.status,
         "Params": (f"{e.params_m / 1000:,.1f}B" if e.params_m and e.params_m >= 1000
                    else f"{e.params_m:,.0f}M" if e.params_m else ""),
         "Licence": e.licence, "Runs on": e.runs_on, "Source": e.source}
        for e in mind.REGISTER
        if status_filter == "All" or e.status == status_filter.lower()
    ]
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")


def render(user_info: dict) -> None:
    """Draw the TOM tab."""
    st.title("TOM")
    st.caption("To Optimize MICHAEL · a news-driven paper-trading agent · "
               "educational simulation with virtual money, not investment advice")

    engine = _engine()

    buttons = st.columns(2)
    if buttons[0].button("Run one cycle now", type="primary"):
        with st.spinner("TOM is reading the news and checking prices..."):
            st.session_state["tom_last_report"] = engine.run_cycle()
    if buttons[1].button("Run the Minds now"):
        with st.spinner("TOM's Minds are forecasting..."):
            st.session_state["tom_minds_report"] = engine.run_minds()

    report = st.session_state.get("tom_last_report")
    if report is not None:
        _render_last_cycle(report)
    minds_report = st.session_state.get("tom_minds_report")
    if minds_report is not None and minds_report.note:
        st.info(minds_report.note)

    st.markdown("#### TOM's paper account")
    _render_account(engine)
    watchlist = (engine.load_state().get("watchlist") or {})
    if watchlist.get("symbols"):
        st.caption(f"Today's watchlist (filtered {watchlist.get('date', '')}): "
                   + ", ".join(watchlist["symbols"]))
    _render_diary(engine)
    _render_performance(engine)
    _render_minds(engine)
    _render_mind()
    _render_journal(engine)
    _render_settings(engine)
