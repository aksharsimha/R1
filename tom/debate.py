"""Bull-vs-bear debate for TOM's close calls, run on Groq.

The design follows the researcher debate in the TradingAgents paper
(Xiao et al., arXiv 2412.20138): a Bull researcher argues for the trade, a Bear
researcher argues back, and a judge weighs both and decides. No TradingAgents
code is used; the current TauricResearch repo is a different product.

Where it fits:
* Only contested calls are debated: lenses disagree (TIE_BREAK) or TOM vetoed a
  weak agreement (VETOED). Clear calls never cost an API call.
* The judge can confirm, cancel or pick a side, but ``Tom.consider_debate`` only
  accepts a BUY/SELL that at least one lens supported, at TOM's confidence bar.
  The risk guard still checks every order after that.
* Limits: ``MAX_DEBATES_PER_CYCLE`` debates per cycle and ``MAX_CALLS_PER_DAY``
  Groq calls per day. Any error, timeout or exhausted budget -> TOM's rule decision stands.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from datetime import date
from typing import Optional, Protocol

from tom.models import Action, Decision, LensView, MarketSnapshot, clamp

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MODEL = "openai/gpt-oss-120b"        # same model MICHAEL uses
BACKUP_MODEL = "openai/gpt-oss-20b"       # takes over when the main model is rate-limited
TIMEOUT_SECONDS = 25
CALLS_PER_DEBATE = 3                       # bull, bear, judge
MAX_DEBATES_PER_CYCLE = 3
MAX_CALLS_PER_DAY = 151                     # a day's Groq budget (~50 debates); breathing room over the old 120
# A contested call must have at least this much conviction in its STRONGEST lens to be
# worth a (paid) Groq debate slot. Weaker close calls still never buy undebated -- they
# just HOLD, without spending the scarce budget on near-ties. Only a person changes this.
MIN_CONVICTION_TO_DEBATE = 0.30
# The day's debate budget is split across the trading day so the morning can't starve the
# afternoon: at most half the (non-reserve) Groq calls before noon IST, half after. A small
# reserve is held back all day for the single highest-conviction contest, so a genuine
# slam-dunk is never turned away just because a window's share ran out. Only a person changes these.
NOON_HOUR = 12
RESERVE_DEBATES = 1
RESERVE_MIN_CONVICTION = 0.60
_HEADLINES_IN_BRIEF = 6

_RULES = ("You are part of TOM, an educational paper-trading agent with virtual money. "
          "Use only the facts in the brief; never invent prices, numbers or news. ")
BULL_SYSTEM = _RULES + ("You are the BULL researcher. Make the strongest honest case for BUYING this stock today "
                        "in at most 120 words. Name the specific facts you rely on.")
BEAR_SYSTEM = _RULES + ("You are the BEAR researcher. Make the strongest honest case AGAINST buying (or for selling) "
                        "this stock today in at most 120 words. Answer the bull's points directly.")
JUDGE_SYSTEM = _RULES + (
    "You are the JUDGE. Weigh the bull and bear cases against the brief and decide what TOM should do "
    "with this stock now. Prefer HOLD when the evidence is mixed or thin. Reply with JSON only: "
    '{"action": "BUY" | "SELL" | "HOLD", "confidence": number between 0 and 1, '
    '"reason": "one sentence naming the deciding fact"}'
)


class LLMError(RuntimeError):
    """Groq failed, timed out or replied in a form TOM can't use."""
    pass


class ChatClient(Protocol):
    """Anything that can answer a prompt (Groq, or a fake in tests)."""
    def complete(self, system: str, user: str, *, json_mode: bool = False, max_tokens: int = 700) -> str:
        """Send a system and a user message; return the reply text."""


def load_groq_key() -> Optional[str]:
    """GROQ_API_KEY from the environment, else from .streamlit/secrets.toml (where MICHAEL reads it)."""
    key = os.environ.get("GROQ_API_KEY", "").strip()
    if key:
        return key
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".streamlit", "secrets.toml")
    try:
        import tomllib
        with open(path, "rb") as fh:
            return str(tomllib.load(fh).get("GROQ_API_KEY", "")).strip() or None
    except (OSError, ValueError):
        return None


class GroqClient:
    """Talks to Groq's chat API with TOM's model and settings."""
    def __init__(self, api_key: str, model: str = GROQ_MODEL, timeout: float = TIMEOUT_SECONDS):
        self.api_key, self.model, self.timeout = api_key, model, timeout

    def complete(self, system: str, user: str, *, json_mode: bool = False, max_tokens: int = 700) -> str:
        """Call Groq once; raises LLMError on any failure."""
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": 0.3,
            "max_tokens": max_tokens,
            "reasoning_effort": "low",
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        request = urllib.request.Request(
            GROQ_URL, data=json.dumps(body).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}",
                     "User-Agent": "Mozilla/5.0"},
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="ignore")[:200]
            raise LLMError(f"Groq HTTP {exc.code}: {detail}") from exc
        except Exception as exc:
            raise LLMError(f"Groq request failed: {exc}") from exc
        try:
            content = payload["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError("Groq returned no message") from exc
        if not content.strip():
            raise LLMError("Groq returned an empty message")
        return content.strip()


class FallbackClient:
    """Uses the main model, and the backup model for any call the main one rate-limits (HTTP 429)."""
    def __init__(self, primary: ChatClient, backup: ChatClient):
        self.primary, self.backup = primary, backup
        self.backup_calls = 0

    def complete(self, system: str, user: str, *, json_mode: bool = False, max_tokens: int = 700) -> str:
        """Try the main model, then the backup if the main one is rate-limited."""
        try:
            return self.primary.complete(system, user, json_mode=json_mode, max_tokens=max_tokens)
        except LLMError as exc:
            if "429" not in str(exc):
                raise
            self.backup_calls += 1
            return self.backup.complete(system, user, json_mode=json_mode, max_tokens=max_tokens)


@dataclass(frozen=True)
class DebateResult:
    """The Judge's verdict plus the Bull's and Bear's arguments."""
    action: Action
    confidence: float
    reason: str
    bull: str
    bear: str

    def to_dict(self) -> dict:
        """The debate as a dict, for the journal."""
        data = asdict(self)
        data["action"] = self.action.value
        return data


@dataclass
class DebateBudget:
    """Groq calls used today. The engine stores it in TOM's state file.

    ``cap`` is today's ceiling: ``MAX_CALLS_PER_DAY`` by default, or the reward-adjusted
    budget the engine passes in (see tom.rewards). The cap is not persisted -- it is
    recomputed each day from the current reward state -- so only the count carries over.

    The day's calls are split across two windows so the morning cannot starve the
    afternoon: at most ``window_cap`` (half the non-reserve budget) before noon IST and
    half after. ``reserve_calls`` is a separate all-day pool of ``reserve_cap`` calls that
    only the single highest-conviction contest may draw on once a window's share is spent.
    """

    day: str
    calls: int = 0              # total non-reserve calls spent today (morning + afternoon)
    cap: int = MAX_CALLS_PER_DAY
    morning_calls: int = 0      # the part of ``calls`` spent before noon IST
    reserve_calls: int = 0      # calls spent from the highest-conviction reserve

    @classmethod
    def for_today(cls, stored: Optional[dict], today: date, cap: int = MAX_CALLS_PER_DAY) -> "DebateBudget":
        """Today's budget, reset to zero when the day changes; ``cap`` is today's ceiling.

        Old state files hold only ``calls``; their calls are split evenly across the two
        windows so a budget already spent before an upgrade stays spent in both halves.
        """
        if stored and stored.get("day") == today.isoformat():
            calls = int(stored.get("calls", 0))
            return cls(today.isoformat(), calls, cap,
                       int(stored.get("morning_calls", calls // 2)),
                       int(stored.get("reserve_calls", 0)))
        return cls(today.isoformat(), 0, cap)

    @property
    def reserve_cap(self) -> int:
        """Calls held back all day for the single highest-conviction contest."""
        return RESERVE_DEBATES * CALLS_PER_DEBATE

    def window_cap(self) -> int:
        """Each half-day's share: half the day's budget once the reserve is set aside."""
        return max(0, (self.cap - self.reserve_cap) // 2)

    def can_afford(self, calls: int, *, morning: Optional[bool] = None, reserve: bool = False) -> bool:
        """Room for these calls today? A normal debate obeys its half-day's share; the
        reserve is a separate all-day pool only the top-conviction contest may draw on.
        ``morning`` None ignores the window split (whole-day budget minus the reserve)."""
        if self.calls + self.reserve_calls + calls > self.cap:
            return False
        if reserve:
            return self.reserve_calls + calls <= self.reserve_cap
        if morning is None:
            return self.calls + calls <= self.cap - self.reserve_cap
        used = self.morning_calls if morning else (self.calls - self.morning_calls)
        return used + calls <= self.window_cap()

    def spend(self, calls: int, *, morning: Optional[bool] = None, reserve: bool = False) -> None:
        """Record calls against the reserve, or the morning/afternoon half of the day."""
        if reserve:
            self.reserve_calls += calls
            return
        self.calls += calls
        if morning:
            self.morning_calls += calls

    def to_dict(self) -> dict:
        """The budget as a dict, for TOM's state file."""
        return {"day": self.day, "calls": self.calls,
                "morning_calls": self.morning_calls, "reserve_calls": self.reserve_calls}


def parse_verdict(text: str) -> tuple[Action, float, str]:
    """Read the Judge's JSON reply into (action, confidence, reason)."""
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        raise LLMError("Judge reply had no JSON")
    try:
        data = json.loads(match.group(0))
        action = Action(str(data["action"]).strip().upper())
        confidence = clamp(float(data["confidence"]), 0.0, 1.0)
    except (ValueError, KeyError, TypeError) as exc:
        raise LLMError(f"Judge reply was malformed: {exc}") from exc
    return action, confidence, str(data.get("reason", "")).strip()[:300]


def price_facts(snapshot: MarketSnapshot) -> list[str]:
    """Price facts as labelled lines, so no researcher can misread what a number measures."""
    closes, price = snapshot.prior_closes, snapshot.price
    facts = [f"- change today vs yesterday's close: {snapshot.day_change_pct:+.2f}%"]
    if len(closes) >= 5:
        facts.append(f"- change over the last 5 trading days: {(price / closes[-5] - 1) * 100:+.2f}%")
    if len(closes) >= 20:
        avg20 = sum(closes[-20:]) / 20
        facts.append(f"- current price vs its 20-day average price: {(price / avg20 - 1) * 100:+.2f}%")
        if len(closes) >= 50:
            avg50 = sum(closes[-50:]) / 50
            facts.append(f"- 20-day average vs 50-day average: {(avg20 / avg50 - 1) * 100:+.2f}%")
        facts.append(f"- highest and lowest close of the last 20 days: {max(closes[-20:]):.2f} and {min(closes[-20:]):.2f}")
    return facts


def _news_time(at) -> str:
    """A headline's time for the debaters, in IST (WRONGZONE, 23 Dec: it was labelled UTC without converting).
    A time with no zone is shown without a zone label rather than guessed."""
    if not at:
        return "undated"
    if at.tzinfo is None:
        return at.strftime("%d %b %H:%M")
    from datetime import timedelta, timezone
    return at.astimezone(timezone(timedelta(hours=5, minutes=30))).strftime("%d %b %H:%M IST")


def build_brief(snapshot: MarketSnapshot, classical: LensView, behavioural: LensView, rule: Decision) -> str:
    """The facts the Bull, Bear and Judge argue from: price, lenses, rule call and headlines."""
    news = sorted(snapshot.news, key=lambda n: n.relevance, reverse=True)[:_HEADLINES_IN_BRIEF]
    lines = [
        f"Stock: {snapshot.symbol} (NSE). Price {snapshot.price:.2f}. "
        + (f"NIFTY 50 {snapshot.market_change_pct:+.2f}% today." if getattr(snapshot, "market_known", True)
           else "NIFTY 50 today: unknown (could not be read)."),                     # NIFTYZERO, 23 Dec
        "Price facts (each line says exactly what it measures):",
        *price_facts(snapshot),
        f"Classical lens: {classical.action.value} (score {classical.score:+.2f}, confidence {classical.confidence:.0%}). "
        + " | ".join(classical.reasons),
        f"Behavioural lens: {behavioural.action.value} (score {behavioural.score:+.2f}, confidence "
        f"{behavioural.confidence:.0%}). " + " | ".join(behavioural.reasons),
        f"TOM's rule-based call: {rule.action.value} ({rule.reason}).",
        "Recent headlines (sentiment -1..+1 from three finance models; relevance 0..1):"
        if news else "Recent headlines: none available.",
    ]
    for item in news:
        when = _news_time(item.published_at)
        lines.append(f"- [{item.sentiment:+.2f}, rel {item.relevance:.1f}, {when}] {item.title}")
    return "\n".join(lines)


class Debate:
    """Runs a Bull -> Bear -> Judge debate for one stock."""
    def __init__(self, client: ChatClient):
        self.client = client

    @classmethod
    def from_environment(cls) -> Optional["Debate"]:
        """A Debate using GROQ_API_KEY, or None if there's no key."""
        key = load_groq_key()
        return cls(FallbackClient(GroqClient(key), GroqClient(key, BACKUP_MODEL))) if key else None

    def run(self, snapshot: MarketSnapshot, classical: LensView, behavioural: LensView,
            rule: Decision) -> DebateResult:
        """Hold one debate (3 Groq calls) and return the Judge's verdict."""
        brief = build_brief(snapshot, classical, behavioural, rule)
        bull = self.client.complete(BULL_SYSTEM, brief)
        bear = self.client.complete(BEAR_SYSTEM, f"{brief}\n\nBULL'S CASE:\n{bull}")
        verdict = self.client.complete(
            JUDGE_SYSTEM, f"{brief}\n\nBULL'S CASE:\n{bull}\n\nBEAR'S CASE:\n{bear}", json_mode=True, max_tokens=500
        )
        action, confidence, reason = parse_verdict(verdict)
        return DebateResult(action, confidence, reason, bull[:1200], bear[:1200])
