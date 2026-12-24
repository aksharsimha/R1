"""TOM against simply holding the NIFTY 50.

Each cycle appends TOM's total value and the price of the NIFTY index fund
(NIFTYBEES) to ``<data_dir>/equity.jsonl``. The comparison starts from TOM's
starting capital and the fund's price at his first trade.
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from typing import Optional


def max_drawdown(values: list[float]) -> float:
    """The biggest fall from an earlier peak, as a fraction (0.05 = 5%)."""
    peak, worst = 0.0, 0.0
    for value in values:
        peak = max(peak, value)
        if peak > 0:
            worst = max(worst, 1.0 - value / peak)
    return worst


class Performance:
    """TOM's value over time, next to the benchmark's."""
    FILE_NAME = "equity.jsonl"

    def __init__(self, data_dir: str):
        self.path = os.path.join(data_dir, self.FILE_NAME)

    def record(self, when: datetime, value: float, benchmark_price: float) -> None:
        """Add one point."""
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"at": when.isoformat(), "value": round(value, 2),
                                 "benchmark": round(benchmark_price, 4)}) + "\n")

    def points(self) -> list[dict]:
        """Every point, oldest first (a damaged line is skipped)."""
        if not os.path.exists(self.path):
            return []
        out = []
        with open(self.path, "r", encoding="utf-8") as fh:
            for line in fh:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return out

    def summary(self, starting_capital: float, start_benchmark: Optional[float] = None) -> Optional[dict]:
        """Returns and biggest drops for TOM and the benchmark, or None with no data.

        ``start_benchmark`` is the fund's price when TOM started; without it the
        first recorded point is used.
        """
        points = self.points()
        if not points or starting_capital <= 0:
            return None
        base = start_benchmark or points[0]["benchmark"]
        values = [starting_capital] + [p["value"] for p in points]
        bench = [base] + [p["benchmark"] for p in points]
        tom_return = values[-1] / starting_capital - 1.0
        bench_return = bench[-1] / base - 1.0
        return {
            "as_of": points[-1]["at"],
            "tom_value": values[-1],
            "tom_return": tom_return,
            "benchmark_return": bench_return,
            "difference": tom_return - bench_return,
            "tom_max_drawdown": max_drawdown(values),
            "benchmark_max_drawdown": max_drawdown(bench),
            "points": len(points),
        }
