#!/usr/bin/env python
"""Isolated-venv runner for the TimesFM 2.5 Mind (Google, Apache-2.0 weights).

Reads ``{"context": [float, ...], "horizon": int}`` on stdin and prints
``{"forecast": float}`` on stdout. Run by TOM via subprocess from the
``minds_venvs/timesfm`` sandbox; never imported into the main trading venv.
Any failure exits non-zero, which TOM degrades to UNSURE.

TimesFM 2.5 must be ``compile()``-d with a ForecastConfig before ``forecast()``
(the bare ``compile()`` the old in-process adapter used is why it failed). We
normalise inputs because closes are far from the model's native scale.
"""
import json
import sys


def main() -> None:
    req = json.loads(sys.stdin.read())
    closes = [float(c) for c in req["context"]]
    horizon = int(req["horizon"])
    if len(closes) < 2 or horizon < 1:
        raise ValueError("need at least 2 closes and horizon >= 1")

    import numpy as np
    import timesfm

    model = timesfm.TimesFM_2p5_200M_torch.from_pretrained("google/timesfm-2.5-200m-pytorch")
    model.compile(timesfm.ForecastConfig(
        max_context=512,
        max_horizon=max(horizon, 8),
        normalize_inputs=True,
    ))
    point, _quantiles = model.forecast(
        horizon=horizon, inputs=[np.array(closes, dtype=np.float32)])
    print(json.dumps({"forecast": float(np.asarray(point)[0][-1])}))


if __name__ == "__main__":
    main()
