"""TOM's Minds: seven pre-trained market models, each wrapping one checkpoint.

Two families run side by side. Four price **forecasters** TOM already had, and
three market **predictors** (added Stage 3). Both are observers in Stage 1 —
every opinion is recorded and graded, and neither family votes yet. The only
planned difference is their later voting: the predictors get half a forecaster's
weight with an agreement bonus, and they never overrule TOM.

Every model is loaded **lazily** the first time it's used, and cached after. If a
model's library or weights aren't installed, or inference fails, the Mind raises
and :class:`tom.minds.ForecastMind` turns that into an UNSURE opinion. So the
laptop and the offline tests never need these downloads — the models light up
only on the server, where the libraries and weights live.

Sizes and licences (checked Dec 2026):

Forecasters:
  * Kronos-small   — 24.7M, MIT (finance candlesticks)     NeoQuasar/Kronos-small
  * Chronos-2      — 120M,  Apache-2.0 (general zero-shot)  amazon/chronos-2
  * TimesFM 2.5    — ~200M, Apache-2.0 (pin 2.5; 3.0 is non-commercial)  google/timesfm-2.5-200m-pytorch
  * Toto Open Base — ~151M, Apache-2.0 (general cross-check) Datadog/Toto-Open-Base-1.0

Market predictors:
  * Time-MoE 50M   — 50M,   Apache-2.0 (mixture of experts) Maple728/TimeMoE-50M
  * Granite TTM    — ~5M,   Apache-2.0 (IBM tiny time-mixer) ibm-granite/granite-timeseries-ttm-r2
  * Sundial        — ~128M, Apache-2.0 (generative)          thuml/sundial-base-128m

Each `predict_price` returns the model's predicted price `horizon` trading days
ahead. The exact call for each library is validated on the server; anything that
doesn't match there surfaces as the UNSURE reason, and is fixed in the adapter.
"""

from __future__ import annotations

import json
import os
import subprocess
from typing import Optional

from tom.minds import DEFAULT_HORIZON, ForecastMind
from tom.models import MarketSnapshot

MIN_HISTORY = 64   # foundation forecasters need a reasonable run of closes

# Sandbox venvs (one per Mind that can't share the main venv) and their runners.
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_VENVS_DIR = os.path.join(_REPO_ROOT, "minds_venvs")
_RUNNERS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mind_runners")


def _context(snapshot: MarketSnapshot, min_len: int = MIN_HISTORY) -> Optional[list[float]]:
    """Recent daily closes plus today's price, oldest first, or None if too short."""
    series = [c for c in snapshot.prior_closes if c > 0] + [snapshot.price]
    return series if len(series) >= min_len else None


def _subprocess_forecast(venv: str, runner: str, context: list[float], horizon: int) -> float:
    """Run one Mind in its isolated sandbox venv and return the forecast price.

    The heavy model (and its clashing dependencies) stays out of the
    trading-critical main venv: we shell out to ``minds_venvs/<venv>/bin/python``
    running ``mind_runners/<runner>``, hand it the closes on stdin, and read one
    forecast back. Any failure — venv not installed, crash, bad output — raises,
    and :class:`tom.minds.ForecastMind` turns that into an UNSURE opinion. On the
    laptop and in offline tests the venv simply isn't there, so the Mind is UNSURE
    and nothing downloads.
    """
    python = os.path.join(_VENVS_DIR, venv, "bin", "python")
    script = os.path.join(_RUNNERS_DIR, runner)
    if not os.path.exists(python):
        raise RuntimeError(f"sandbox venv '{venv}' not installed")
    payload = json.dumps({"context": context, "horizon": horizon})
    proc = subprocess.run(
        [python, script], input=payload,
        capture_output=True, text=True, timeout=180)
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or "").strip()[-300:] or "sandbox runner failed")
    line = (proc.stdout or "").strip().splitlines()[-1]
    return float(json.loads(line)["forecast"])


class KronosSmallMind(ForecastMind):
    """Finance-specific forecaster pre-trained on candlesticks.

    Runs in its own ``minds_venvs/kronos`` sandbox (the Kronos repo isn't
    pip-installable and pins its own deps), called via ``kronos_run.py``.
    """
    name = "Kronos-small"
    horizon = DEFAULT_HORIZON

    def predict_price(self, snapshot: MarketSnapshot) -> Optional[float]:
        """Kronos' predicted close `horizon` trading days ahead (isolated sandbox venv)."""
        context = _context(snapshot)
        if context is None:
            return None
        return _subprocess_forecast("kronos", "kronos_run.py", context, self.horizon)


class Chronos2Mind(ForecastMind):
    """Amazon's general zero-shot forecaster (chronos-forecasting library)."""
    name = "Chronos-2"
    horizon = DEFAULT_HORIZON

    def __init__(self):
        self._pipe = None

    def predict_price(self, snapshot: MarketSnapshot) -> Optional[float]:
        """Chronos-2's median forecast price 5 trading days ahead."""
        context = _context(snapshot)
        if context is None:
            return None
        import torch  # type: ignore
        if self._pipe is None:
            from chronos import BaseChronosPipeline  # type: ignore
            self._pipe = BaseChronosPipeline.from_pretrained("amazon/chronos-2", device_map="cpu")
        series = torch.tensor(context, dtype=torch.float32).reshape(1, 1, -1)  # chronos-2: (series, variates, history)
        quantiles, _mean = self._pipe.predict_quantiles(
            series, prediction_length=self.horizon, quantile_levels=[0.5])
        return float(quantiles[0].reshape(-1)[-1])   # median forecast at the horizon


class TimesFM25Mind(ForecastMind):
    """Google's TimesFM 2.5 (Apache-2.0 weights). Pin 2.5 — the 3.0 weights are non-commercial.

    Runs in its own ``minds_venvs/timesfm`` sandbox via ``timesfm_run.py``.
    """
    name = "TimesFM 2.5"
    horizon = DEFAULT_HORIZON

    def predict_price(self, snapshot: MarketSnapshot) -> Optional[float]:
        """TimesFM 2.5's forecast price `horizon` trading days ahead (isolated sandbox venv)."""
        context = _context(snapshot)
        if context is None:
            return None
        return _subprocess_forecast("timesfm", "timesfm_run.py", context, self.horizon)


class TotoMind(ForecastMind):
    """Datadog's Toto general forecaster, as an independent cross-check.

    Runs in its own ``minds_venvs/toto`` sandbox via ``toto_run.py`` on the
    ``Toto-Open-Base-1.0`` checkpoint (the one the pip ``toto-ts`` library loads).
    """
    name = "Toto"
    horizon = DEFAULT_HORIZON

    def predict_price(self, snapshot: MarketSnapshot) -> Optional[float]:
        """Toto's median forecast price `horizon` trading days ahead (isolated sandbox venv)."""
        context = _context(snapshot)
        if context is None:
            return None
        return _subprocess_forecast("toto", "toto_run.py", context, self.horizon)


# ── Market predictors: a second bloc (half weight + agreement bonus comes later) ──

class TimeMoEMind(ForecastMind):
    """Time-MoE (50M) mixture-of-experts time-series model — a market predictor.

    Runs in the shared ``minds_venvs/legacy`` sandbox (transformers 4.40.x) via
    ``timemoe_run.py``.
    """
    name = "Time-MoE"
    family = "predictor"
    horizon = DEFAULT_HORIZON

    def predict_price(self, snapshot: MarketSnapshot) -> Optional[float]:
        """Time-MoE's forecast price `horizon` trading days ahead (isolated sandbox venv)."""
        context = _context(snapshot)
        if context is None:
            return None
        return _subprocess_forecast("legacy", "timemoe_run.py", context, self.horizon)


class GraniteTTMMind(ForecastMind):
    """IBM Granite TinyTimeMixer (~5M) — a tiny, CPU-light market predictor."""
    name = "Granite TTM"
    family = "predictor"
    horizon = DEFAULT_HORIZON

    def __init__(self):
        self._model = None

    def predict_price(self, snapshot: MarketSnapshot) -> Optional[float]:
        """Granite TTM's forecast price 5 trading days ahead."""
        context = _context(snapshot)
        if context is None:
            return None
        import torch  # type: ignore
        if self._model is None:
            from tsfm_public import TinyTimeMixerForPrediction  # type: ignore
            self._model = TinyTimeMixerForPrediction.from_pretrained(
                "ibm-granite/granite-timeseries-ttm-r2")
        series = torch.tensor(context, dtype=torch.float32).reshape(1, -1, 1)
        output = self._model(past_values=series)
        return float(output.prediction_outputs.reshape(-1)[self.horizon - 1])


class SundialMind(ForecastMind):
    """Tsinghua's Sundial (~128M) generative time-series model — a market predictor.

    Runs in the shared ``minds_venvs/legacy`` sandbox (transformers 4.40.x) via
    ``sundial_run.py``.
    """
    name = "Sundial"
    family = "predictor"
    horizon = DEFAULT_HORIZON

    def predict_price(self, snapshot: MarketSnapshot) -> Optional[float]:
        """Sundial's median forecast price `horizon` trading days ahead (isolated sandbox venv)."""
        context = _context(snapshot)
        if context is None:
            return None
        return _subprocess_forecast("legacy", "sundial_run.py", context, self.horizon)
