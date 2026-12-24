"""TOM's tunable settings and the hard risk limits.

Two kinds of numbers live here, and they are deliberately kept apart:

* ``TomSettings`` — tunable. The Coach may nudge the fields listed in
  ``TUNABLE_BOUNDS``, at most once every 3 trading days. Every change is
  saved as a new numbered version so it can be rolled back.
* ``RiskLimits`` — fixed in code. No agent can read them from a file or
  change them; only a person editing this module can.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, fields, replace
from datetime import datetime
from typing import Optional

from tom.models import clamp


@dataclass(frozen=True)
class RiskLimits:
    """Hard limits. Only a person changes these, in code."""
    max_daily_loss_pct: float = 2.0     # stop opening positions after losing this much today
    max_position_pct: float = 10.0      # one stock may never exceed this share of the portfolio
    stop_loss_pct: float = 15.0         # exit a holding that falls this far below its average cost
    # 14 Dec 2026, Akshar's explicit order: -5% -> -15%. Sealed lab test tom/STOP_TEST_DESIGN.md (5025bde5).
    max_open_positions: int = 11
    min_cash_pct: float = 10.0          # always keep this much of the portfolio in cash
    rotate_when_full: bool = True       # swap dead weight for a stronger pick when fully invested (slots OR capital)
    rotation_keep_winner_pct: float = 2.0  # never rotate out a holding up more than this (let winners run)
    rotation_edge_pct: float = 1.5      # only swap if the newcomer's assumed edge over the laggard covers the round-trip cost
    trail_enabled: bool = True          # protect a winner's gain with a stop that ratchets up under it
    trail_pct: float = 20.0             # sell when a winner falls this far below its own peak
    trail_activate_pct: float = 15.0    # ...but only once it has first risen this far above cost
    trail_breakeven_floor: bool = False # R-13 (break-even floor) switched OFF
    # 14 Dec 2026, Akshar's explicit order: trail +5%/6% with R-13 -> +15%/20% without R-13. Lab: tom/TRAIL_TEST_DESIGN.md


@dataclass(frozen=True)
class AnchorBucket:
    """One region of the anchor: its target share and the ETFs TOM may hold for it.

    ``candidates`` is ordered — TOM holds the one it already owns, else the first
    with a live price; its default is ``candidates[0]``. All are **India-listed
    ETFs** (NSE tickers in rupees), so no foreign feed, FX or calendar is involved.
    """
    region: str
    target_pct: float
    candidates: tuple[str, ...]


@dataclass(frozen=True)
class CoreSatellitePlan:
    """TOM's default portfolio plan. Fixed in code, like the risk limits.

    * Anchor (45%): bought-and-held index ETFs across regions — **India 20% and
      US 25%** — never traded by the lenses, no stop-loss, only rebalanced when a
      bucket drifts more than ``band_pct`` points from its target. TOM picks which
      ETF fills each bucket from that bucket's candidate list (decision #45).
    * Satellite (45%): TOM's active trades, at most ``satellite_invest_pct`` of the
      portfolio, with the 10% cash floor from ``RiskLimits`` kept aside.

    (Korea/Japan have no buyable India-listed ETF, so that leg went to the US one.)
    """

    buckets: tuple[AnchorBucket, ...] = (
        AnchorBucket("India", 20.0, ("NIFTYBEES",)),
        AnchorBucket("US", 25.0, ("MON100", "MAFANG", "MASPTOP50", "MONQ50")),
    )
    satellite_invest_pct: float = 45.0
    band_pct: float = 5.0

    @property
    def core_symbol(self) -> str:
        """The benchmark / India-anchor symbol — the first bucket's default ETF (NIFTYBEES)."""
        return self.buckets[0].candidates[0]

    @property
    def anchor_candidates(self) -> tuple[str, ...]:
        """Every ETF any bucket may hold, so the guard keeps them out of stock trading."""
        return tuple(c for bucket in self.buckets for c in bucket.candidates)

    @property
    def anchor_target_pct(self) -> float:
        """The whole anchor's share of the portfolio (45%)."""
        return sum(bucket.target_pct for bucket in self.buckets)


@dataclass(frozen=True)
class FdPlan:
    """TOM's fixed deposit (Akshar, 15 Dec 2026). Person-only, like RiskLimits; see ``tom/fd.py``."""
    amount: float = 10_000.0
    rate_pct: float = 6.5               # a normal one-year bank rate; a person updates it


@dataclass(frozen=True)
class NiftyLine:
    """How far behind NIFTY is too far (Akshar, 15 Dec 2026). Person-only. Points since TOM's first day."""
    warn_behind: float = 3.0            # a warning; he may keep buying
    not_working_behind: float = 15.0    # "TOM isn't working": Akshar decides what happens next


@dataclass(frozen=True)
class TomSettings:
    # How much TOM trusts each lens. Always sums to 1 (see normalised()).
    """Everything the Coach may tune, plus fixed strategy settings."""
    classical_weight: float = 0.5
    behavioural_weight: float = 0.5
    # A lens only says BUY/SELL when |score| reaches this.
    act_threshold: float = 0.25
    # TOM only trades when his combined confidence reaches this.
    min_confidence: float = 0.55
    # Classical lens: share of the score that comes from news (the rest is trend).
    news_weight: float = 0.6
    # Behavioural lens: a day move at least this big (%) counts as a possible overreaction.
    overreaction_pct: float = 4.0
    # Behavioural lens: strong news with a move smaller than this (%) counts as underreaction.
    underreaction_pct: float = 1.0
    # Only news published within this window, and before the snapshot, is used.
    news_lookback_hours: int = 48
    # BUY size at full confidence, as a share of the portfolio. The guard still caps it.
    position_fraction: float = 0.08
    # How much each news-sentiment model counts (the 80/10/10 split). Always sums to 1.
    # The Coach moves these toward whichever model's calls have matched what prices did.
    sentiment_deberta: float = 0.80
    sentiment_distilroberta: float = 0.10
    sentiment_finbert: float = 0.10

    @property
    def sentiment_weights(self) -> dict[str, float]:
        """The news models' split (80/10/10 at the start) as {model key: weight}."""
        return {key: getattr(self, field) for key, field in SENTIMENT_WEIGHT_FIELDS.items()}

    def normalised(self) -> "TomSettings":
        """The same settings with lens weights and model weights each summing to 1."""
        lens_total = self.classical_weight + self.behavioural_weight
        lens = ({"classical_weight": 0.5, "behavioural_weight": 0.5} if lens_total <= 0 else
                {"classical_weight": self.classical_weight / lens_total,
                 "behavioural_weight": self.behavioural_weight / lens_total})
        sentiment_total = sum(self.sentiment_weights.values())
        sentiment = ({} if sentiment_total <= 0 else
                     {field: getattr(self, field) / sentiment_total for field in SENTIMENT_WEIGHT_FIELDS.values()})
        return replace(self, **lens, **sentiment)


# Sentiment model key (as in tom.sentiment.MODELS) -> its TomSettings field.
SENTIMENT_WEIGHT_FIELDS = {
    "deberta": "sentiment_deberta",
    "distilroberta": "sentiment_distilroberta",
    "finbert": "sentiment_finbert",
}


# The only fields the Coach may change, with the range it must stay inside.
TUNABLE_BOUNDS: dict[str, tuple[float, float]] = {
    "classical_weight": (0.2, 0.8),
    "behavioural_weight": (0.2, 0.8),
    "act_threshold": (0.15, 0.45),
    "min_confidence": (0.40, 0.80),
    # No sentiment model is ever switched fully off or given total control.
    "sentiment_deberta": (0.05, 0.90),
    "sentiment_distilroberta": (0.05, 0.90),
    "sentiment_finbert": (0.05, 0.90),
}


def clamp_to_bounds(settings: TomSettings) -> TomSettings:
    """Keep every tunable setting inside its allowed range."""
    changes = {
        name: clamp(getattr(settings, name), low, high)
        for name, (low, high) in TUNABLE_BOUNDS.items()
    }
    return replace(settings, **changes).normalised()


def _settings_from_dict(data: dict) -> TomSettings:
    known = {f.name for f in fields(TomSettings)}
    return TomSettings(**{k: v for k, v in data.items() if k in known})


@dataclass(frozen=True)
class SettingsVersion:
    """One saved version of TOM's settings and why it changed."""
    version: int
    settings: TomSettings
    changed_at: str
    changed_by: str      # "default", "coach" or "rollback"
    reason: str


class SettingsStore:
    """Versioned settings kept in ``<data_dir>/settings.json``.

    The file holds every version ever written; the last one is current.
    """

    FILE_NAME = "settings.json"

    def __init__(self, data_dir: str):
        self.path = os.path.join(data_dir, self.FILE_NAME)

    def history(self) -> list[SettingsVersion]:
        """Every saved version, oldest first."""
        raw = self._read()
        return [
            SettingsVersion(
                version=int(entry["version"]),
                settings=_settings_from_dict(entry["settings"]),
                changed_at=str(entry.get("changed_at", "")),
                changed_by=str(entry.get("changed_by", "")),
                reason=str(entry.get("reason", "")),
            )
            for entry in raw
        ]

    def current(self) -> SettingsVersion:
        """The version in use now (the defaults if nothing was saved yet)."""
        history = self.history()
        if history:
            return history[-1]
        return SettingsVersion(1, TomSettings(), "", "default", "Starting settings")

    def save(self, settings: TomSettings, *, now: datetime, changed_by: str, reason: str) -> SettingsVersion:
        """Save new settings as the next version, clamped to their bounds."""
        settings = clamp_to_bounds(settings)
        history = self.history()
        if not history:
            history = [self.current()]
        entry = SettingsVersion(history[-1].version + 1, settings, now.isoformat(), changed_by, reason)
        history.append(entry)
        self._write(history)
        return entry

    def rollback(self, version: int, *, now: datetime) -> SettingsVersion:
        """Go back to an earlier version (saved as a new version, so history is kept)."""
        target: Optional[SettingsVersion] = next((v for v in self.history() if v.version == version), None)
        if target is None:
            raise ValueError(f"No settings version {version}")
        return self.save(target.settings, now=now, changed_by="rollback", reason=f"Rolled back to version {version}")

    def _read(self) -> list[dict]:
        if not os.path.exists(self.path):
            return []
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, json.JSONDecodeError):
            return []
        return data if isinstance(data, list) else []

    def _write(self, history: list[SettingsVersion]) -> None:
        payload = [
            {
                "version": v.version,
                "settings": asdict(v.settings),
                "changed_at": v.changed_at,
                "changed_by": v.changed_by,
                "reason": v.reason,
            }
            for v in history
        ]
        write_json_atomic(self.path, payload)


def write_json_atomic(path: str, payload) -> None:
    """Write JSON via a temp file + replace, so a crash never leaves half a file."""
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tom_", suffix=".json", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
