#!/usr/bin/env python
"""Isolated-venv runner for the Toto Mind (Datadog, Apache-2.0).

Reads ``{"context": [float, ...], "horizon": int}`` on stdin and prints
``{"forecast": float}`` on stdout. Run by TOM via subprocess from the
``minds_venvs/toto`` sandbox; never imported into the main trading venv. Any
failure exits non-zero -> UNSURE.

Uses the ``Toto-Open-Base-1.0`` checkpoint — it matches the pip ``toto-ts``
library (the ``2.0-22m`` checkpoint's config lacks the architecture fields this
library's constructor needs). Toto wants a MaskedTimeseries, not a raw tensor:
one variate, all observations valid, a nominal daily interval; it forecasts a
sample distribution and we take the median at the horizon.
"""
import json
import sys


def main() -> None:
    req = json.loads(sys.stdin.read())
    closes = [float(c) for c in req["context"]]
    horizon = int(req["horizon"])
    if len(closes) < 2 or horizon < 1:
        raise ValueError("need at least 2 closes and horizon >= 1")

    import torch
    from toto.data.util.dataset import MaskedTimeseries
    from toto.inference.forecaster import TotoForecaster
    from toto.model.toto import Toto

    model = Toto.from_pretrained("Datadog/Toto-Open-Base-1.0")
    model.to("cpu")
    model.eval()

    s = torch.tensor(closes, dtype=torch.float32).reshape(1, -1)   # (variates=1, time)
    mt = MaskedTimeseries(
        series=s,
        padding_mask=torch.ones_like(s, dtype=torch.bool),
        id_mask=torch.zeros_like(s),
        timestamp_seconds=torch.zeros_like(s),
        time_interval_seconds=torch.full((1,), 86400.0),   # nominal daily
        num_exogenous_variables=0,
    )
    forecaster = TotoForecaster(model.model)
    out = forecaster.forecast(mt, prediction_length=horizon, num_samples=128, samples_per_batch=128)
    print(json.dumps({"forecast": float(out.median.reshape(-1)[-1])}))


if __name__ == "__main__":
    main()
