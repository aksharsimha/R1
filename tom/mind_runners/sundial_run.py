#!/usr/bin/env python
"""Isolated-venv runner for the Sundial (~128M) Mind — a generative predictor.

Reads ``{"context": [float, ...], "horizon": int}`` on stdin and prints
``{"forecast": float}`` on stdout. Run by TOM via subprocess from the shared
``minds_venvs/legacy`` sandbox (transformers 4.40.x). Never imported into the
main venv; any failure exits non-zero -> UNSURE.

Sundial is generative: we draw 20 sample paths and take the median at the
horizon. It reads the series in patches of 16, so we keep the most recent whole
multiple of 16 closes.
"""
import json
import sys


def main() -> None:
    req = json.loads(sys.stdin.read())
    closes = [float(c) for c in req["context"]]
    horizon = int(req["horizon"])
    if len(closes) < 16 or horizon < 1:
        raise ValueError("need at least 16 closes and horizon >= 1")

    import torch
    from transformers import AutoModelForCausalLM

    keep = (len(closes) // 16) * 16   # Sundial reads patches of 16
    closes = closes[-keep:]

    model = AutoModelForCausalLM.from_pretrained(
        "thuml/sundial-base-128m", trust_remote_code=True, device_map="cpu")
    series = torch.tensor(closes, dtype=torch.float32).reshape(1, -1)
    out = model.generate(series, max_new_tokens=horizon, num_samples=20)  # (1, 20, horizon)
    print(json.dumps({"forecast": float(out.reshape(20, horizon).median(dim=0).values[-1])}))


if __name__ == "__main__":
    main()
