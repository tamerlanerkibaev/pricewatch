from __future__ import annotations

import statistics
from typing import Optional, Sequence


def summary(prices: Sequence[float]) -> dict:
    n = len(prices)
    if n == 0:
        return {"n": 0}
    return {
        "n": n,
        "mean": statistics.fmean(prices),
        "median": statistics.median(prices),
        "stdev": statistics.stdev(prices) if n > 1 else 0.0,
        "min": min(prices),
        "max": max(prices),
    }


def zscore(x: float, sample: Sequence[float]) -> Optional[float]:
    """z-score of x relative to the sample; None if the sample has no spread."""
    if len(sample) < 2:
        return None
    sd = statistics.stdev(sample)
    if sd == 0:
        return None
    return (x - statistics.fmean(sample)) / sd


def pct_change(new: float, old: float) -> Optional[float]:
    if not old:
        return None
    return (new - old) / old * 100.0
