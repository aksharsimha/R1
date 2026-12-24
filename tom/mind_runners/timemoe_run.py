#!/usr/bin/env python
"""Isolated-venv runner for the Time-MoE (50M) Mind — a market predictor.

Reads ``{"context": [float, ...], "horizon": int}`` on stdin and prints
``{"forecast": float}`` on stdout. Run by TOM via subprocess from the shared
``minds_venvs/legacy`` sandbox (transformers 4.40.x — Time-MoE's remote code
needs that era of the generation API; it breaks on the main venv's 5.x). Never
imported into the main venv; any failure exits non-zero -> UNSURE.

Time-MoE expects a per-series normalised input; we undo the scaling on the way
out.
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
    from transformers import AutoModelForCausalLM

    model = AutoModelForCausalLM.from_pretrained(
        "Maple728/TimeMoE-50M", trust_remote_code=True, device_map="cpu")
    series = torch.tensor(closes, dtype=torch.float32)
    mean, std = series.mean(), series.std() + 1e-8
    normed = ((series - mean) / std).reshape(1, -1)
    out = model.generate(normed, max_new_tokens=horizon)
    print(json.dumps({"forecast": float(out[0, -horizon:][-1] * std + mean)}))


if __name__ == "__main__":
    main()
