"""Input parsing and validation hooks for the Kenthy plugin SDK template."""

from __future__ import annotations

import math
from typing import Any


def require_finite_series(values: Any, field_name: str) -> list[float]:
    """Return a non-empty numeric series, rejecting booleans and non-finite values."""
    if not isinstance(values, (list, tuple)) or not values:
        raise ValueError(f"'{field_name}' must be a non-empty numeric series.")
    parsed: list[float] = []
    for index, value in enumerate(values):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"'{field_name}[{index}]' must be numeric.")
        number = float(value)
        if not math.isfinite(number):
            raise ValueError(f"'{field_name}[{index}]' must be finite.")
        parsed.append(number)
    return parsed
