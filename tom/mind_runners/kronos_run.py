#!/usr/bin/env python
"""Isolated-venv runner for the Kronos-small Mind.

Reads ``{"context": [float, ...], "horizon": int}`` on stdin and prints
``{"forecast": float}`` on stdout. TOM runs this via subprocess from the
``minds_venvs/kronos`` sandbox venv; it is never imported into the main
trading venv. Any failure exits non-zero, which TOM degrades to UNSURE.

Kronos is a finance candlestick model, so it wants an OHLCV frame. We only
have daily closes, so open/high/low/close all take the close and volume is
zero (Kronos normalises per-column, so a flat zero volume drops out). The
timestamps are synthetic business days — Kronos only reads calendar features
(weekday/day/month) from them, not absolute dates.
"""
import json
import os
import sys

# The cloned Kronos repo lives at <repo_root>/minds_venvs/Kronos.
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(_REPO_ROOT, "minds_venvs", "Kronos"))


def main() -> None:
    req = json.loads(sys.stdin.read())
    closes = [float(c) for c in req["context"]]
    horizon = int(req["horizon"])
    if len(closes) < 2 or horizon < 1:
        raise ValueError("need at least 2 closes and horizon >= 1")

    import pandas as pd
    from model import Kronos, KronosPredictor, KronosTokenizer

    df = pd.DataFrame({
        "open": closes,
        "high": closes,
        "low": closes,
        "close": closes,
        "volume": [0.0] * len(closes),
        "amount": [0.0] * len(closes),
    })
    x_ts = pd.date_range(end="2025-01-01", periods=len(closes), freq="B")
    y_ts = pd.date_range(start=x_ts[-1] + pd.offsets.BDay(1), periods=horizon, freq="B")

    tokenizer = KronosTokenizer.from_pretrained("NeoQuasar/Kronos-Tokenizer-base")
    model = Kronos.from_pretrained("NeoQuasar/Kronos-small")
    predictor = KronosPredictor(model, tokenizer, device="cpu", max_context=512)

    pred = predictor.predict(
        df=df,
        x_timestamp=pd.Series(x_ts),
        y_timestamp=pd.Series(y_ts),
        pred_len=horizon,
        T=1.0,
        top_p=0.9,
        sample_count=1,
        verbose=False,
    )
    print(json.dumps({"forecast": float(pred["close"].iloc[-1])}))


if __name__ == "__main__":
    main()
