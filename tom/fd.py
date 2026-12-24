"""TOM's FD: Rs 10,000 of his cash that earns a fixed-deposit rate (Akshar, 15 Dec 2026).

* It runs while his cash is at least the FD amount. After a full year the interest is paid into his account.
* If cash drops below the amount, the FD is broken: the interest running since it started is lost and the clock stops.
  It starts again, from zero, once his cash is back at the amount.
* Ordinary buys may not touch it. Only a deal that everyone in his building says yes to may break it (``TomEngine``).
"""
from __future__ import annotations

from datetime import date
from typing import Optional

from tom.settings import FdPlan


def running_interest(fd: dict, plan: FdPlan, today: date) -> float:
    """Interest earned since the FD started, not paid yet (0 when no FD is running)."""
    if not fd.get("since"):
        return 0.0
    days = max(0, (today - date.fromisoformat(fd["since"])).days)
    return round(plan.amount * plan.rate_pct / 100.0 * days / 365.0, 2)


def step(fd: Optional[dict], cash: float, plan: FdPlan, today: date) -> tuple[dict, float, str]:
    """Move the FD on by one look. Returns (the new record, interest to pay into the account now, what happened)."""
    fd = {"since": None, "broken": 0, "lost": 0.0, "paid": 0.0, **(fd or {})}
    if fd["since"] and cash < plan.amount:
        lost = running_interest(fd, plan, today)
        fd.update(since=None, broken=fd["broken"] + 1, lost=round(fd["lost"] + lost, 2))
        return fd, 0.0, f"FD broken: cash is Rs {cash:,.0f}, under Rs {plan.amount:,.0f}; Rs {lost:,.2f} of interest lost"
    if not fd["since"] and cash >= plan.amount:
        fd["since"] = today.isoformat()
        return fd, 0.0, f"FD started: Rs {plan.amount:,.0f} at {plan.rate_pct:g}% a year"
    if fd["since"] and (today - date.fromisoformat(fd["since"])).days >= 365:
        pay = running_interest(fd, plan, today)
        fd.update(since=today.isoformat(), paid=round(fd["paid"] + pay, 2))
        return fd, pay, f"FD interest paid: Rs {pay:,.2f}; a new year starts"
    return fd, 0.0, ""


def in_words(fd: Optional[dict], cash: float, plan: FdPlan, today: date) -> str:
    """One line for the cockpit and the diary."""
    fd = fd or {}
    if fd.get("since"):
        return (f"FD: Rs {plan.amount:,.0f} at {plan.rate_pct:g}%, day {(today - date.fromisoformat(fd['since'])).days}, "
                f"Rs {running_interest(fd, plan, today):,.2f} earned so far")
    why = "broken" if fd.get("broken") else "not started"
    return f"FD {why}: cash is Rs {max(0.0, plan.amount - cash):,.0f} short of Rs {plan.amount:,.0f}"
