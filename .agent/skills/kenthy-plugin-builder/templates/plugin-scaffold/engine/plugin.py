"""Scaffold for a Kenthy lone-wolf scientific technique plugin.

Copy this directory to ``engine/plugins/<slug>/``, update ``manifest.json`` so
``manifest["id"] == "<slug>"``, and keep all scientific logic self-contained.

Non-negotiable rules:
1. Zero imports from sibling plugins.
2. Never call ``print()`` or write diagnostics to ``stdout`` — use ``logger``.
3. Check ``cancel_event.is_set()`` during loops and emit progress via ``emit_progress``.
4. Return JSON-serializable dicts containing only finite numbers (no ``NaN``/``Infinity``).
"""

from __future__ import annotations

import logging
import math
import threading
from collections.abc import Callable
from typing import Any

from engine.protocol import CancelledError, ErrorCode, RpcError

logger = logging.getLogger(__name__)

ProgressEmitter = Callable[[float, str, str | None], None]


def _require_finite_series(values: Any, field_name: str) -> list[float]:
    if not isinstance(values, list) or not values:
        raise RpcError(
            ErrorCode.INVALID_PARAMS,
            f"Field '{field_name}' must be a non-empty list of finite numbers",
        )
    parsed: list[float] = []
    for idx, raw in enumerate(values):
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise RpcError(
                ErrorCode.INVALID_PARAMS,
                f"Field '{field_name}[{idx}]' must be a number",
            )
        val = float(raw)
        if not math.isfinite(val):
            raise RpcError(
                ErrorCode.INVALID_PARAMS,
                f"Field '{field_name}[{idx}]' must be finite (no NaN/Infinity)",
            )
        parsed.append(val)
    return parsed


def compute_sample_metrics(x: list[float], y: list[float]) -> dict[str, float]:
    """Layer 1 pure deterministic calculation (no I/O, no RPC side effects)."""
    if len(x) != len(y):
        raise ValueError("Series 'x' and 'y' must have identical length")

    peak_index = max(range(len(y)), key=lambda i: y[i])
    mean_y = sum(y) / len(y)
    return {
        "count": float(len(y)),
        "mean_y": mean_y,
        "peak_x": x[peak_index],
        "peak_y": y[peak_index],
    }


def _handle_analyze(
    params: dict[str, Any],
    emit_progress: ProgressEmitter,
    cancel_event: threading.Event,
) -> dict[str, Any]:
    x = _require_finite_series(params.get("x"), "x")
    y = _require_finite_series(params.get("y"), "y")
    if len(x) != len(y):
        raise RpcError(
            ErrorCode.INVALID_PARAMS,
            "Fields 'x' and 'y' must have identical length",
        )

    emit_progress(0.0, "Validating input series", "init")
    if cancel_event.is_set():
        raise CancelledError("Analysis cancelled before calculation")

    logger.info("Running sample_technique.analyze on %d points", len(x))
    metrics = compute_sample_metrics(x, y)

    if cancel_event.is_set():
        raise CancelledError("Analysis cancelled after calculation")

    emit_progress(100.0, "Analysis completed", "done")
    return {
        "metrics": metrics,
        "units": {
            "x": str(params.get("x_unit", "a.u.")),
            "y": str(params.get("y_unit", "a.u.")),
        },
    }


def handle_action(
    action: str,
    params: dict[str, Any],
    emit_progress: ProgressEmitter,
    cancel_event: threading.Event,
) -> dict[str, Any]:
    """Layer 2 JSON-RPC action dispatcher invoked by ``engine.registry``."""
    if action == "analyze":
        return _handle_analyze(params, emit_progress, cancel_event)
    raise RpcError(ErrorCode.METHOD_NOT_FOUND, f"Unsupported action '{action}'")
