"""Time/current normalization, step detection, and transient decay analysis."""

from __future__ import annotations

import math
from typing import Any


def _numeric_arrays(time_s: list[float], current_a: list[float]) -> tuple[Any, Any]:
    import numpy as np  # noqa: PLC0415

    time = np.asarray(time_s, dtype=float)
    current = np.asarray(current_a, dtype=float)
    if time.ndim != 1 or current.ndim != 1 or time.size != current.size:
        raise ValueError("Tempo e corrente devem ser listas unidimensionais de mesmo tamanho.")
    if time.size < 4 or np.any(~np.isfinite(time)) or np.any(~np.isfinite(current)):
        raise ValueError("A série precisa de ao menos quatro pontos finitos.")
    order = np.argsort(time, kind="stable")
    time = time[order]
    current = current[order]
    if np.any(np.diff(time) <= 0):
        raise ValueError("Os tempos devem ser únicos e estritamente crescentes.")
    return time - time[0], current


def _detect_steps(current: Any) -> tuple[list[int], float]:
    import numpy as np  # noqa: PLC0415

    differences = np.diff(current)
    center = float(np.median(differences))
    mad = float(np.median(np.abs(differences - center)))
    amplitude = float(np.max(current) - np.min(current))
    threshold = max(6.0 * 1.4826 * mad, amplitude * 0.04, np.finfo(float).eps)
    return [int(index + 1) for index in np.flatnonzero(np.abs(differences - center) > threshold)], threshold


def _fit_cottrell(time: Any, current: Any) -> dict[str, Any] | None:
    import numpy as np  # noqa: PLC0415
    from scipy.optimize import curve_fit  # noqa: PLC0415

    dt = time - time[0]
    if time.size < 6 or float(dt[-1]) <= 0:
        return None
    tail_count = max(2, time.size // 5)
    offset = float(np.median(current[-tail_count:]))
    amplitude = float((current[0] - offset) * math.sqrt(float(np.median(np.diff(time)))))
    if abs(amplitude) <= np.finfo(float).eps:
        return None

    def model(x: Any, amp: float, onset_s: float, base: float) -> Any:
        return base + amp / np.sqrt(x + onset_s)

    try:
        params, _ = curve_fit(
            model,
            dt,
            current,
            p0=(amplitude, max(float(np.median(np.diff(time))), np.finfo(float).eps), offset),
            bounds=([-np.inf, np.finfo(float).eps, -np.inf], [np.inf, max(float(dt[-1]) * 10.0, 1.0), np.inf]),
            maxfev=5000,
        )
    except (RuntimeError, ValueError, FloatingPointError):
        return None
    predicted = model(dt, *params)
    return _fit_result(
        "cottrell",
        current,
        predicted,
        {
            "amplitude_a_sqrt_s": float(params[0]),
            "onset_offset_s": float(params[1]),
            "offset_a": float(params[2]),
        },
    )


def _fit_exponential(time: Any, current: Any) -> dict[str, Any] | None:
    import numpy as np  # noqa: PLC0415
    from scipy.optimize import curve_fit  # noqa: PLC0415

    dt = time - time[0]
    if time.size < 6 or float(dt[-1]) <= 0:
        return None
    tail_count = max(2, time.size // 5)
    offset = float(np.median(current[-tail_count:]))
    amplitude = float(current[0] - offset)
    if abs(amplitude) <= np.finfo(float).eps:
        return None

    def model(x: Any, amp: float, tau: float, base: float) -> Any:
        return base + amp * np.exp(-x / tau)

    try:
        params, _ = curve_fit(
            model,
            dt,
            current,
            p0=(amplitude, max(float(dt[-1]) / 5.0, np.finfo(float).eps), offset),
            bounds=([-np.inf, np.finfo(float).eps, -np.inf], [np.inf, np.inf, np.inf]),
            maxfev=5000,
        )
    except (RuntimeError, ValueError, FloatingPointError):
        return None
    predicted = model(dt, *params)
    return _fit_result(
        "exponential",
        current,
        predicted,
        {
            "amplitude_a": float(params[0]),
            "tau_s": float(params[1]),
            "offset_a": float(params[2]),
        },
    )


def _fit_result(model: str, observed: Any, predicted: Any, parameters: dict[str, float]) -> dict[str, Any]:
    import numpy as np  # noqa: PLC0415

    residual = float(np.sum((observed - predicted) ** 2))
    total = float(np.sum((observed - np.mean(observed)) ** 2))
    score = 1.0 - residual / total if total > 0 else 0.0
    return {
        "model": model,
        "r_squared": score if math.isfinite(score) else None,
        "parameters": parameters if all(math.isfinite(value) for value in parameters.values()) else {},
    }


def _transients(time: Any, current: Any, step_indices: list[int]) -> list[dict[str, Any]]:
    starts = step_indices or [0]
    output: list[dict[str, Any]] = []
    for position, start in enumerate(starts):
        end = starts[position + 1] if position + 1 < len(starts) else int(time.size)
        segment_time = time[start:end]
        segment_current = current[start:end]
        if segment_time.size < 6:
            continue
        fits = [
            fit
            for fit in (_fit_cottrell(segment_time, segment_current), _fit_exponential(segment_time, segment_current))
            if fit is not None
        ]
        best = max(fits, key=lambda fit: fit["r_squared"] if fit["r_squared"] is not None else -math.inf, default=None)
        output.append(
            {
                "start_index": int(start),
                "end_index": int(end - 1),
                "start_time_s": float(time[start]),
                "end_time_s": float(time[end - 1]),
                "fits": fits,
                "best_model": best["model"] if best else None,
                "fit_time_s": segment_time.tolist(),
                "fit_current_a": segment_current.tolist(),
            }
        )
    return output


def analyze_time_series(time_s: list[float], current_a: list[float]) -> dict[str, Any]:
    """Analyze a single series in seconds, amperes, and coulombs."""
    import numpy as np  # noqa: PLC0415

    time, current = _numeric_arrays(time_s, current_a)
    steps, step_threshold = _detect_steps(current)
    transients = _transients(time, current, steps)
    metrics = {
        "point_count": int(time.size),
        "duration_s": float(time[-1] - time[0]),
        "initial_current_a": float(current[0]),
        "final_current_a": float(current[-1]),
        "mean_current_a": float(np.mean(current)),
        "median_current_a": float(np.median(current)),
        "std_current_a": float(np.std(current)),
        "minimum_current_a": float(np.min(current)),
        "maximum_current_a": float(np.max(current)),
        "charge_c": float(np.sum((current[:-1] + current[1:]) * np.diff(time) * 0.5)),
        "step_count": len(steps),
        "transient_count": len(transients),
    }
    return {
        "time_s": time.tolist(),
        "current_a": current.tolist(),
        "steps": [
            {"index": index, "time_s": float(time[index]), "current_a": float(current[index])}
            for index in steps
        ],
        "step_threshold_a": step_threshold,
        "transients": transients,
        "metrics": metrics,
        "units": {"time": "s", "current": "A", "charge": "C"},
    }
