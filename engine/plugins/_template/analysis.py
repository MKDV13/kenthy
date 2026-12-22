"""Pure scientific analysis hooks for the Kenthy plugin SDK template."""

from __future__ import annotations

import math
from typing import Any


def analyze_series(x: list[float], y: list[float]) -> dict[str, Any]:
    """Calculate basic descriptive metrics without side effects or shared state."""
    if not x or len(x) != len(y):
        raise ValueError("Series 'x' and 'y' must be non-empty and have equal length.")
    peak_index = max(range(len(y)), key=y.__getitem__)
    mean_y = sum(value / len(y) for value in y)
    if not math.isfinite(mean_y):
        raise ValueError("The mean of series 'y' is not finite.")
    return {
        "count": len(y),
        "mean_y": mean_y,
        "peak_x": x[peak_index],
        "peak_y": y[peak_index],
    }
