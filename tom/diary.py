"""TOM's journal: the short, first-person note he writes to himself after the close.

Akshar, 2026-12-09. This is a *voice*, not a trader. It only ever READS the day's
reviewer journal and the paper account, then writes a few reflective sentences in
TOM's character. It runs after the close, entirely off the decision path -- it
cannot place, change or influence a single trade.

SEBI line, non-negotiable: TOM writes about HIS OWN virtual paper trades only. He
never advises a reader, never names a buy or sell for anyone else, never forecasts
a price. It is a private diary, not a tip sheet. The persona prompt below enforces
this, and the deterministic fallback obeys it too.
"""

from __future__ import annotations

import json
import os
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from typing import Optional, Protocol

from tom import tax

DIARY_FILE = "tom_diary.jsonl"
MAX_TOKENS = 320

PERSONA = (
    "You are TOM, a disciplined paper-trading agent running a virtual Indian-market "
    "portfolio. Write today's journal entry as a plain, honest trading log in your own "
    "voice: first person, calm and matter-of-fact. Short, clear sentences that a beginner "
    "can follow on the first read.\n\n"
    "Hard rules you never break:\n"
    "- Write ONLY about your own virtual paper trades: what you did today and why.\n"
    "- If you bought or sold, NAME the stock, the number of shares, and the plain reason -- "
    "for example: 'I sold my 5 AXISBANK because it dropped out of my top-30 list, and bought "
    "1 DATAPATTNS in its place.' If you did nothing, just say so.\n"
    "- Plain words only. No poetic or flowery language. Do not use words like 'modest', "
    "'tidy', 'nudged', 'basket', 'stakes' or 'spread of positions'. State numbers directly.\n"
    "- Never give advice. Never tell anyone to buy or sell anything. Never forecast a price "
    "or a market move. This is your private log, not a tip.\n"
    "- No disclaimers, no preamble, no headings, no bullet points, no markdown. Just 3 to 5 "
    "plain sentences.\n"
    "- Stay grounded in the facts you are given. Invent nothing."
)


class ChatClient(Protocol):
    """Anything that can answer a prompt (the Groq client TOM already uses, or a fake)."""
    def complete(self, system: str, user: str, *, json_mode: bool = False,
                 max_tokens: int = 700) -> str:
        """Answer a prompt and return the text (raises on failure)."""
        ...


@dataclass
class DiaryEntry:
    """One day's journal line: the date, the text, and whether TOM's LLM or the fallback wrote it."""
    date: str
    text: str
    source: str   # "voice" when TOM's LLM wrote it, "fallback" when it was composed from facts

    def to_dict(self) -> dict:
        """The entry as a plain dict for the journal file."""
        return {"date": self.date, "text": self.text, "source": self.source}


# ── facts: a small, robust snapshot of the day (no network, no live prices) ──────────

def _as_date(day) -> date:
    return day.date() if isinstance(day, datetime) else day


def _today(records: list[dict], day: date) -> list[dict]:
    key = day.isoformat()
    return [r for r in records if (r.get("decided_at") or "").startswith(key)]


def _latest_prices(today_records: list[dict]) -> dict[str, float]:
    """Last price TOM saw per symbol today, read from the journal snapshots (no fetch)."""
    px: dict[str, float] = {}
    for r in today_records:
        price = (r.get("snapshot") or {}).get("price")
        if price:
            px[r.get("symbol")] = float(price)
    return px


def day_facts(records: list[dict], account: dict, day) -> dict:
    """A compact, factual summary of TOM's day for the journal prompt."""
    day = _as_date(day)
    todays = _today(records, day)
    actions = Counter((r.get("decision") or {}).get("action", "?") for r in todays)
    executed = [r for r in todays if r.get("execution")]
    buys = sum(1 for r in executed if (r.get("decision") or {}).get("action") == "BUY")
    sells = sum(1 for r in executed if (r.get("decision") or {}).get("action") == "SELL")
    debates = sum(1 for r in todays if r.get("debate"))

    trades = []
    for r in executed:
        d = r.get("decision") or {}
        trades.append({
            "action": d.get("action"),
            "symbol": r.get("symbol"),
            "qty": float((r.get("execution") or {}).get("quantity") or 0),
            "why": (d.get("reason") or "").strip()[:110],
        })

    px = _latest_prices(todays)
    holdings = account.get("holdings", {}) or {}
    lines = []
    for sym, h in sorted(holdings.items()):
        qty = float(h.get("quantity") or 0)
        avg = float(h.get("average_cost") or 0)
        price = px.get(sym)
        if avg and price:
            lines.append(f"{sym}: {qty:g} sh, {((price / avg - 1) * 100):+.1f}% vs cost")
        else:
            lines.append(f"{sym}: {qty:g} sh")

    metrics = account.get("metrics", {}) or {}
    return {
        "date": day.isoformat(),
        "decisions": dict(actions),
        "executed_buys": buys,
        "executed_sells": sells,
        "trades": trades,
        "debates": debates,
        "cash": round(float(account.get("cash", 0.0)), 2),
        "holdings": lines,
        "realized_pnl": round(float(metrics.get("total_realized_pnl", 0.0)), 2),
        "tax_due": tax.due_on_sales(account, day),      # on sales already made
        "costs": round(float(metrics.get("total_costs", 0.0)), 2),
    }


def _trade_lines(trades: list[dict]) -> str:
    if not trades:
        return "You executed no trades today -- every decision was a hold."
    out = ["Trades you actually executed today (name these):"]
    for t in trades:
        out.append(f"- {t['action']} {t['qty']:g} {t['symbol']} -- {t['why']}")
    return "\n".join(out)


def _facts_prompt(facts: dict) -> str:
    holds = "; ".join(facts["holdings"]) or "none"
    return (
        f"Date: {facts['date']}.\n"
        f"{_trade_lines(facts.get('trades') or [])}\n"
        f"Debates you ran today: {facts['debates']}.\n"
        f"Your holdings now (unrealised vs cost): {holds}.\n"
        f"Cash: Rs {facts['cash']:,.2f}. Realised P&L to date: Rs {facts['realized_pnl']:,.2f}. "
        f"Costs paid to date: Rs {facts['costs']:,.2f}. Income tax due on sales so far: Rs {facts.get('tax_due', 0.0):,.2f}.\n"
        + "".join(f"{line}.\n" for line in facts.get("extra") or ()) + "\n"
        "Write today's journal entry."
    )


def _fallback_text(facts: dict) -> str:
    """A plain, in-character line composed from the facts when no LLM is available."""
    verb = {"BUY": "bought", "SELL": "sold"}
    trades = facts.get("trades") or []
    if not trades:
        did = "I made no trades today and held everything"
    else:
        parts = [f"{verb.get(t['action'], t['action'].lower())} {t['qty']:g} {t['symbol']}" for t in trades]
        did = "I " + " and ".join(parts)
    holds_n = len(facts["holdings"])
    return (f"{did}. I'm holding {holds_n} stocks into the close. "
            + _money_line(facts))


def _money_line(facts: dict) -> str:
    """DIARYNET (18 Dec): realised P&L is BEFORE costs. Say so, then take off every cost paid to date (buys of stocks
    still held included, so this is the cautious figure) and name the tax due on sales so far."""
    pnl, costs = facts["realized_pnl"], facts["costs"]
    line = (f"Realised P&L is Rs {pnl:,.2f} before costs; after the Rs {costs:,.2f} in costs paid to date it is "
            f"Rs {pnl - costs:,.2f}.")
    if "tax_due" in facts:
        line += (f" Tax due on sales so far: Rs {facts['tax_due']:,.2f}, so after costs and tax it is "
                 f"Rs {pnl - costs - facts['tax_due']:,.2f}.")
    else:
        line += " That is before tax."
    return line


# ── the diarist ──────────────────────────────────────────────────────────────────────

class Diarist:
    """Writes TOM's end-of-day journal. Uses his LLM for the voice, facts as a fallback."""

    def __init__(self, client: Optional[ChatClient], data_dir: Optional[str] = None):
        self.client = client
        self.data_dir = data_dir
        self.path = os.path.join(data_dir, DIARY_FILE) if data_dir else None

    @classmethod
    def from_debater(cls, debater, data_dir: Optional[str] = None) -> "Diarist":
        """Reuse the Groq client TOM's debater already holds; no client -> facts fallback."""
        client = getattr(debater, "client", None) if debater is not None else None
        return cls(client, data_dir)

    def write_entry(self, records: list[dict], account: dict, now, *, persist: bool = True, extra=()) -> DiaryEntry:
        """Compose (and by default save) TOM's journal entry for the day in ``now``."""
        day = _as_date(now)
        facts = {**day_facts(records, account, day), "extra": list(extra)}
        text, source = self._compose(facts)
        entry = DiaryEntry(day.isoformat(), text, source)
        if persist and self.path:
            self._append(entry)
        return entry

    def _compose(self, facts: dict) -> tuple[str, str]:
        if self.client is not None:
            try:
                text = self.client.complete(PERSONA, _facts_prompt(facts), max_tokens=MAX_TOKENS).strip()
                if text:
                    return text, "voice"
            except Exception:
                pass   # a diary never breaks the trading loop; fall back to the facts line
        return _fallback_text(facts), "fallback"

    def _append(self, entry: DiaryEntry) -> None:
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry.to_dict()) + "\n")


# ── reading entries back (one per day, last write wins) ────────────────────────────────

def entries(data_dir: Optional[str], limit: Optional[int] = None) -> list[dict]:
    """Every journal entry so far, oldest first, one per day (the last write for a day wins)."""
    path = os.path.join(data_dir, DIARY_FILE) if data_dir else None
    if not path or not os.path.exists(path):
        return []
    by_day: dict[str, dict] = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if row.get("date"):
                by_day[row["date"]] = row          # last entry for a day wins
    out = [by_day[k] for k in sorted(by_day)]
    return out[-limit:] if limit else out


def latest(data_dir: Optional[str]) -> Optional[dict]:
    """TOM's most recent journal entry, or None if he hasn't written one yet."""
    got = entries(data_dir)
    return got[-1] if got else None
