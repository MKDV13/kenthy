"""Official dispatcher template for an isolated Kenthy scientific plugin.

Rules for every real plugin under ``engine/plugins/<slug>/``:
1. Directory name must match ``manifest.json["id"]``.
2. Zero imports from other plugins (strictly self-contained).
3. Never print or log to ``stdout`` — use ``logging.getLogger(__name__)`` instead.
4. Respect ``cancel_event`` during work and return finite JSON-serializable values.
5. Keep parsing, scientific analysis, and plotting in their own plugin modules.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .analysis import analyze_series
from .parser import require_finite_series
from .plotting import render_figure
from engine.protocol import CancelledError, ErrorCode, RpcError

logger = logging.getLogger(__name__)

ProgressEmitter = Callable[[float, str, str | None], None]


def _parse_series(params: dict[str, Any], field_name: str) -> list[float]:
    try:
        return require_finite_series(params.get(field_name), field_name)
    except ValueError as exc:
        raise RpcError(ErrorCode.INVALID_PARAMS, str(exc)) from exc


def _handle_analyze(
    params: dict[str, Any],
    emit_progress: ProgressEmitter,
    cancel_event: threading.Event,
) -> dict[str, Any]:
    x = _parse_series(params, "x")
    y = _parse_series(params, "y")
    if len(x) != len(y):
        raise RpcError(ErrorCode.INVALID_PARAMS, "Series 'x' and 'y' must have equal length.")
    if cancel_event.is_set():
        raise CancelledError("Analysis cancelled before calculation.")
    emit_progress(0.0, "Analyzing series", "analysis")
    result = analyze_series(x, y)
    if cancel_event.is_set():
        raise CancelledError("Analysis cancelled after calculation.")
    emit_progress(100.0, "Analysis completed", "done")
    return {
        "metrics": result,
        "units": {
            "x": str(params.get("x_unit", "a.u.")),
            "y": str(params.get("y_unit", "a.u.")),
        },
    }


def _handle_export_figure(
    params: dict[str, Any],
    emit_progress: ProgressEmitter,
    cancel_event: threading.Event,
) -> dict[str, Any]:
    x = _parse_series(params, "x")
    y = _parse_series(params, "y")
    if len(x) != len(y):
        raise RpcError(ErrorCode.INVALID_PARAMS, "Series 'x' and 'y' must have equal length.")
    output_path = params.get("output_path")
    if not isinstance(output_path, str) or not output_path.strip():
        raise RpcError(ErrorCode.INVALID_PARAMS, "Field 'output_path' must be a non-empty path.")
    overwrite = params.get("overwrite", False)
    if not isinstance(overwrite, bool):
        raise RpcError(ErrorCode.INVALID_PARAMS, "Field 'overwrite' must be a boolean.")
    if cancel_event.is_set():
        raise CancelledError("Figure export cancelled before rendering.")
    emit_progress(0.0, "Rendering figure", "plotting")
    result = render_figure(
        x,
        y,
        Path(output_path),
        overwrite=overwrite,
        cancel_event=cancel_event,
    )
    emit_progress(100.0, "Figure exported", "done")
    return result


def handle_action(
    action: str,
    params: dict[str, Any],
    emit_progress: ProgressEmitter,
    cancel_event: threading.Event,
) -> dict[str, Any]:
    """Dispatch an action declared in ``manifest.json``."""
    logger.info("Dispatching template action '%s'", action)
    if action == "analyze":
        return _handle_analyze(params, emit_progress, cancel_event)
    if action == "export_figure":
        return _handle_export_figure(params, emit_progress, cancel_event)
    raise RpcError(ErrorCode.METHOD_NOT_FOUND, f"Unsupported action '{action}'.")
