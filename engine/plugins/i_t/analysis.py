"""Time/current normalization, step detection, stability, photoresponse, and cycle analysis."""

from __future__ import annotations

import math
from typing import Any

PLANCK_LIGHT_EV_NM = 1239.8419843320026
ELEMENTARY_CHARGE_C = 1.602176634e-19


def _finite_or_none(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    cls = type(value)
    if cls.__module__ == "numpy" and cls.__name__ == "bool_":
        return None
    try:
        fval = float(value)
    except (TypeError, ValueError):
        return None
    return fval if math.isfinite(fval) else None


def _is_bool_like(value: Any) -> bool:
    if isinstance(value, bool):
        return True
    cls = type(value)
    return cls.__module__ == "numpy" and cls.__name__ == "bool_"


def _prepare_series(
    time_s: list[float],
    current_a: list[float],
    *,
    voltage_v: list[float] | None = None,
    outlier_mask: list[bool] | None = None,
    t0_bruto: float | None = None,
    min_points: int = 4,
) -> tuple[Any, Any, Any | None, int]:
    import numpy as np  # noqa: PLC0415

    time = np.asarray(time_s, dtype=float)
    current = np.asarray(current_a, dtype=float)
    if time.ndim != 1 or current.ndim != 1 or time.size != current.size:
        raise ValueError("Tempo e corrente devem ser listas unidimensionais de mesmo tamanho.")
    if time.size < min_points or np.any(~np.isfinite(time)) or np.any(~np.isfinite(current)):
        raise ValueError(f"A série precisa de ao menos {min_points} pontos finitos.")

    voltage: Any | None = None
    if voltage_v is not None:
        voltage = np.asarray(voltage_v, dtype=float)
        if voltage.ndim != 1 or voltage.size != time.size:
            raise ValueError("Tensão deve ser uma lista unidimensional de mesmo tamanho que tempo.")
        if np.any(~np.isfinite(voltage)):
            raise ValueError("Tensão deve conter apenas valores finitos.")

    n_masked_excluded = 0
    if outlier_mask is not None:
        if len(outlier_mask) != time.size:
            raise ValueError("outlier_mask deve ter o mesmo tamanho que time_s.")
        if any(not _is_bool_like(flag) for flag in outlier_mask):
            raise ValueError("outlier_mask deve conter apenas valores booleanos.")
        mask_arr = np.asarray(outlier_mask, dtype=bool)
        n_masked_excluded = int(np.sum(mask_arr))
        keep = ~mask_arr
        time = time[keep]
        current = current[keep]
        if voltage is not None:
            voltage = voltage[keep]
        if time.size < min_points:
            raise ValueError(
                f"São necessários ao menos {min_points} pontos ativos após aplicar outlier_mask."
            )

    order = np.argsort(time, kind="stable")
    time = time[order]
    current = current[order]
    if voltage is not None:
        voltage = voltage[order]
    if np.any(np.diff(time) <= 0):
        raise ValueError("Os tempos devem ser únicos e estritamente crescentes.")

    origin = float(time[0])
    if t0_bruto is not None:
        t0_val = _finite_or_none(t0_bruto)
        if t0_val is None:
            raise ValueError("t0_bruto deve ser um número finito.")
        if t0_val <= origin:
            origin = t0_val

    return time - origin, current, voltage, n_masked_excluded


def _numeric_arrays(time_s: list[float], current_a: list[float]) -> tuple[Any, Any]:
    time, current, _, _ = _prepare_series(time_s, current_a)
    return time, current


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
        "r_squared": _finite_or_none(score),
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


def _longest_true_run(mask: Any) -> tuple[int, int] | None:
    best: tuple[int, int] | None = None
    best_len = 0
    start: int | None = None
    for idx, active in enumerate(bool(x) for x in mask):
        if active and start is None:
            start = idx
        elif not active and start is not None:
            length = idx - start
            if length > best_len:
                best_len = length
                best = (start, idx - 1)
            start = None
    if start is not None:
        length = int(mask.size) - start
        if length > best_len:
            best = (start, int(mask.size) - 1)
    return best


def _detect_active_plateau(
    voltage: Any | None,
    current: Any,
    *,
    voltage_zero_tolerance_v: float = 1e-3,
) -> dict[str, Any]:
    import numpy as np  # noqa: PLC0415

    n = int(current.size)
    if voltage is not None:
        v_abs = np.abs(voltage)
        v_max_abs = float(np.max(v_abs))
        if v_max_abs > voltage_zero_tolerance_v:
            threshold_v = max(float(voltage_zero_tolerance_v), 0.05 * v_max_abs)
            run = _longest_true_run(v_abs > threshold_v)
            if run is not None:
                start_idx, end_idx = run
                if (end_idx - start_idx + 1) >= 4 and (start_idx > 0 or end_idx < n - 1):
                    return {
                        "detected": True,
                        "method": "voltage",
                        "start_index": int(start_idx),
                        "end_index": int(end_idx),
                        "point_count": int(end_idx - start_idx + 1),
                        "trailing_zero_v_protected": bool(end_idx < n - 1),
                        "leading_zero_v_trimmed": bool(start_idx > 0),
                        "bias_voltage_v": _finite_or_none(np.median(voltage[start_idx : end_idx + 1])),
                        "voltage_threshold_v": _finite_or_none(threshold_v),
                    }
        return {
            "detected": False,
            "method": "full_series",
            "start_index": 0,
            "end_index": n - 1,
            "point_count": n,
            "trailing_zero_v_protected": False,
            "leading_zero_v_trimmed": False,
            "bias_voltage_v": _finite_or_none(np.median(voltage)),
            "voltage_threshold_v": _finite_or_none(voltage_zero_tolerance_v),
        }

    for trim_count in (2, 1):
        end_exclusive = n - trim_count
        if end_exclusive < 5:
            continue
        prev_window = current[max(0, end_exclusive - 10) : end_exclusive]
        med_abs = float(np.median(np.abs(prev_window)))
        if med_abs <= 1e-30:
            continue
        diffs = np.diff(prev_window)
        diff_med = float(np.median(diffs))
        diff_mad = float(np.median(np.abs(diffs - diff_med)))
        cliff_thresh = max(10.0 * 1.4826 * diff_mad, 0.5 * med_abs)
        dropped = current[end_exclusive:]
        if all(abs(float(val)) <= 0.02 * med_abs for val in dropped) and all(
            abs(float(val) - float(prev_window[-1])) > cliff_thresh for val in dropped
        ):
            return {
                "detected": True,
                "method": "current_cliff",
                "start_index": 0,
                "end_index": int(end_exclusive - 1),
                "point_count": int(end_exclusive),
                "trailing_zero_v_protected": True,
                "leading_zero_v_trimmed": False,
                "bias_voltage_v": None,
                "voltage_threshold_v": None,
            }

    return {
        "detected": False,
        "method": "full_series",
        "start_index": 0,
        "end_index": n - 1,
        "point_count": n,
        "trailing_zero_v_protected": False,
        "leading_zero_v_trimmed": False,
        "bias_voltage_v": None,
        "voltage_threshold_v": None,
    }


def _detect_initial_spike(
    time: Any,
    current: Any,
    plateau_start: int,
    plateau_end: int,
    *,
    sigma_threshold: float = 5.0,
    window_points: int = 10,
    exclude_from_stability: bool = True,
) -> dict[str, Any]:
    import numpy as np  # noqa: PLC0415

    i_p = current[plateau_start : plateau_end + 1]
    m = int(i_p.size)
    window = min(max(1, int(window_points)), max(1, m // 4))
    ref = i_p[window:] if m >= 8 else i_p[1:]
    ref_median = float(np.median(ref))
    ref_mad = float(np.median(np.abs(ref - ref_median)))
    sigma_mad = 1.4826 * ref_mad
    scale = sigma_mad if sigma_mad > 1e-15 else max(abs(ref_median) * 0.05, 1e-15)

    indices: list[int] = []
    robust_z_max = 0.0
    max_scan = min(window, max(0, m - 3))
    for offset in range(max_scan):
        z_score = abs(float(i_p[offset]) - ref_median) / scale
        if z_score > sigma_threshold:
            indices.append(int(plateau_start + offset))
            if z_score > robust_z_max:
                robust_z_max = z_score
        else:
            break

    peak_index: int | None = None
    peak_time_s: float | None = None
    peak_current_a: float | None = None
    if indices:
        peak_index = max(indices, key=lambda idx: abs(float(current[idx]) - ref_median))
        peak_time_s = _finite_or_none(time[peak_index])
        peak_current_a = _finite_or_none(current[peak_index])

    return {
        "detected": bool(indices),
        "method": "mad",
        "sigma_threshold": _finite_or_none(sigma_threshold),
        "indices": indices,
        "count": len(indices),
        "peak_index": peak_index,
        "peak_time_s": peak_time_s,
        "peak_current_a": peak_current_a,
        "reference_median_a": _finite_or_none(ref_median),
        "reference_mad_a": _finite_or_none(ref_mad),
        "robust_z_max": _finite_or_none(robust_z_max) if indices else 0.0,
        "excluded_from_stability": bool(exclude_from_stability and indices),
    }


def _compute_stability(
    time: Any,
    current: Any,
    plateau_start: int,
    plateau_end: int,
    initial_spike: dict[str, Any],
    *,
    exclude_initial_spike: bool = True,
    skip_initial_fraction: float = 0.0,
) -> dict[str, Any]:
    import numpy as np  # noqa: PLC0415

    start = int(plateau_start)
    if exclude_initial_spike and initial_spike["detected"]:
        start += int(initial_spike["count"])
    if skip_initial_fraction > 0.0:
        frac = min(float(skip_initial_fraction), 0.499999)
        remaining = plateau_end - start + 1
        start += int(remaining * frac)
    if plateau_end - start + 1 < 2:
        start = max(int(plateau_start), int(plateau_end) - 1)

    t_stab = time[start : plateau_end + 1]
    i_stab = current[start : plateau_end + 1]
    i0 = float(i_stab[0])
    i_final = float(i_stab[-1])
    nonzero_i0 = abs(i0) > 1e-30

    if nonzero_i0:
        ratios = i_stab / i0
        i_over_i0: list[float | None] = [_finite_or_none(val) for val in ratios.tolist()]
        valid_ratios = [val for val in i_over_i0 if val is not None]
        final_i_over_i0 = _finite_or_none(i_final / i0)
        min_i_over_i0 = min(valid_ratios) if valid_ratios else None
        max_i_over_i0 = max(valid_ratios) if valid_ratios else None
        retention_pct = _finite_or_none((i_final / i0) * 100.0)
        cum_var_pct = _finite_or_none(((i_final - i0) / abs(i0)) * 100.0)
        cum_series_pct: list[float | None] = [
            _finite_or_none(val) for val in (((i_stab - i0) / abs(i0)) * 100.0).tolist()
        ]
    else:
        i_over_i0 = [None] * int(i_stab.size)
        final_i_over_i0 = None
        min_i_over_i0 = None
        max_i_over_i0 = None
        retention_pct = None
        cum_var_pct = None
        cum_series_pct = [None] * int(i_stab.size)

    cum_var_a = _finite_or_none(i_final - i0)
    cum_path_var_a = _finite_or_none(np.sum(np.abs(np.diff(i_stab))))

    x = t_stab - t_stab[0]
    x_mean = float(np.mean(x))
    y_mean = float(np.mean(i_stab))
    sxx = float(np.sum((x - x_mean) ** 2))
    drift_a_per_s: float | None = None
    drift_intercept_a: float | None = None
    drift_r2: float | None = None
    if sxx > 0.0:
        slope = float(np.sum((x - x_mean) * (i_stab - y_mean)) / sxx)
        intercept = y_mean - slope * x_mean
        predicted = slope * x + intercept
        ss_res = float(np.sum((i_stab - predicted) ** 2))
        ss_tot = float(np.sum((i_stab - y_mean) ** 2))
        r2 = 1.0 - ss_res / ss_tot if ss_tot > 0.0 else (1.0 if ss_res <= 1e-30 else 0.0)
        drift_a_per_s = _finite_or_none(slope)
        drift_intercept_a = _finite_or_none(intercept)
        drift_r2 = _finite_or_none(r2)

    i_ref = abs(i0) if nonzero_i0 else abs(y_mean)
    drift_pct_per_min = (
        _finite_or_none(drift_a_per_s * 60.0 / i_ref * 100.0)
        if drift_a_per_s is not None and i_ref > 1e-30
        else None
    )
    std_a = float(np.std(i_stab))
    cv_pct = _finite_or_none((std_a / abs(y_mean)) * 100.0) if abs(y_mean) > 1e-30 else None

    return {
        "start_index": int(start),
        "end_index": int(plateau_end),
        "point_count": int(i_stab.size),
        "duration_s": _finite_or_none(t_stab[-1] - t_stab[0]),
        "time_s": [_finite_or_none(val) for val in t_stab.tolist()],
        "i0_a": _finite_or_none(i0),
        "i_final_a": _finite_or_none(i_final),
        "i_over_i0": i_over_i0,
        "final_i_over_i0": final_i_over_i0,
        "min_i_over_i0": min_i_over_i0,
        "max_i_over_i0": max_i_over_i0,
        "retention_pct": retention_pct,
        "cumulative_variation_a": cum_var_a,
        "cumulative_variation_pct": cum_var_pct,
        "cumulative_path_variation_a": cum_path_var_a,
        "cumulative_variation_series_pct": cum_series_pct,
        "drift_a_per_s": drift_a_per_s,
        "drift_pct_per_min": drift_pct_per_min,
        "drift_intercept_a": drift_intercept_a,
        "drift_r_squared": drift_r2,
        "mean_current_a": _finite_or_none(y_mean),
        "std_current_a": _finite_or_none(std_a),
        "cv_pct": cv_pct,
    }


def analyze_time_series(
    time_s: list[float],
    current_a: list[float],
    *,
    voltage_v: list[float] | None = None,
    outlier_mask: list[bool] | None = None,
    t0_bruto: float | None = None,
    voltage_zero_tolerance_v: float = 1e-3,
    spike_mad_sigma: float = 5.0,
    spike_initial_window_points: int = 10,
    exclude_initial_spike: bool = True,
    stability_skip_initial_fraction: float = 0.0,
) -> dict[str, Any]:
    """Analyze a single series in seconds, amperes, and coulombs."""
    import numpy as np  # noqa: PLC0415

    if not math.isfinite(voltage_zero_tolerance_v) or voltage_zero_tolerance_v < 0:
        raise ValueError("voltage_zero_tolerance_v deve ser finito e >= 0.")
    if not math.isfinite(spike_mad_sigma) or spike_mad_sigma <= 0:
        raise ValueError("spike_mad_sigma deve ser finito e > 0.")
    if isinstance(spike_initial_window_points, bool) or spike_initial_window_points < 1:
        raise ValueError("spike_initial_window_points deve ser um inteiro >= 1.")
    if not math.isfinite(stability_skip_initial_fraction) or not (0.0 <= stability_skip_initial_fraction < 0.5):
        raise ValueError("stability_skip_initial_fraction deve estar no intervalo [0, 0.5).")

    time, current, voltage, n_masked_excluded = _prepare_series(
        time_s,
        current_a,
        voltage_v=voltage_v,
        outlier_mask=outlier_mask,
        t0_bruto=t0_bruto,
        min_points=4,
    )
    steps, step_threshold = _detect_steps(current)
    transients = _transients(time, current, steps)
    active_plateau = _detect_active_plateau(
        voltage,
        current,
        voltage_zero_tolerance_v=voltage_zero_tolerance_v,
    )
    initial_spike = _detect_initial_spike(
        time,
        current,
        active_plateau["start_index"],
        active_plateau["end_index"],
        sigma_threshold=spike_mad_sigma,
        window_points=spike_initial_window_points,
        exclude_from_stability=exclude_initial_spike,
    )
    stability = _compute_stability(
        time,
        current,
        active_plateau["start_index"],
        active_plateau["end_index"],
        initial_spike,
        exclude_initial_spike=exclude_initial_spike,
        skip_initial_fraction=stability_skip_initial_fraction,
    )
    di_dt = np.gradient(current, time)
    di_dt_safe = [_finite_or_none(val) for val in di_dt.tolist()]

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
        "n_masked_excluded": n_masked_excluded,
        "final_i_over_i0": stability["final_i_over_i0"],
        "cumulative_variation_pct": stability["cumulative_variation_pct"],
        "drift_a_per_s": stability["drift_a_per_s"],
        "drift_pct_per_min": stability["drift_pct_per_min"],
        "max_abs_di_dt_a_per_s": _finite_or_none(np.max(np.abs(di_dt))),
        "mean_di_dt_a_per_s": _finite_or_none(np.mean(di_dt)),
    }
    return {
        "time_s": time.tolist(),
        "current_a": current.tolist(),
        "voltage_v": voltage.tolist() if voltage is not None else None,
        "outlier_mask": [False] * int(time.size),
        "steps": [
            {"index": index, "time_s": float(time[index]), "current_a": float(current[index])}
            for index in steps
        ],
        "step_threshold_a": _finite_or_none(step_threshold),
        "transients": transients,
        "active_plateau": active_plateau,
        "initial_spike": initial_spike,
        "stability": stability,
        "di_dt_a_per_s": di_dt_safe,
        "metrics": metrics,
        "units": {"time": "s", "current": "A", "charge": "C"},
    }


def _interpolate_crossing(
    time: Any,
    norm: Any,
    start: int,
    end: int,
    level: float,
    *,
    rising: bool,
) -> tuple[int, float] | None:
    hi = min(end, int(time.size) - 1)
    lo = max(0, start)
    for idx in range(lo, hi):
        y0 = float(norm[idx])
        y1 = float(norm[idx + 1])
        if rising and y0 <= level <= y1 and y1 > y0:
            frac = (level - y0) / (y1 - y0)
            return idx, float(time[idx]) + frac * float(time[idx + 1] - time[idx])
        if not rising and y0 >= level >= y1 and y0 > y1:
            frac = (y0 - level) / (y0 - y1)
            return idx, float(time[idx]) + frac * float(time[idx + 1] - time[idx])
    return None


def _collect_edge_times(
    time: Any,
    norm: Any,
    low_frac: float,
    high_frac: float,
    *,
    rising: bool,
) -> list[float]:
    times: list[float] = []
    start_level = low_frac if rising else high_frac
    end_level = high_frac if rising else low_frac
    n = int(time.size)
    idx = 0
    while idx < n - 1:
        y0 = float(norm[idx])
        y1 = float(norm[idx + 1])
        crossed_start = (
            (rising and y0 <= start_level <= y1 and y1 > y0)
            or (not rising and y0 >= start_level >= y1 and y0 > y1)
        )
        if not crossed_start:
            idx += 1
            continue
        t_start = (
            float(time[idx])
            + ((start_level - y0) / (y1 - y0) if rising else (y0 - start_level) / (y0 - y1))
            * float(time[idx + 1] - time[idx])
        )
        end_hit = _interpolate_crossing(time, norm, idx, n - 1, end_level, rising=rising)
        if end_hit is None:
            break
        end_idx, t_end = end_hit
        if t_end >= t_start:
            times.append(t_end - t_start)
        idx = max(idx + 1, end_idx + 1)
    return times


def _validate_positive_optional(value: float | None, name: str) -> float | None:
    if value is None:
        return None
    fval = _finite_or_none(value)
    if fval is None or fval <= 0.0:
        raise ValueError(f"'{name}' deve ser um número finito positivo.")
    return fval


def _validate_window(window: tuple[float, float] | list[float] | None, name: str) -> tuple[float, float] | None:
    if window is None:
        return None
    if len(window) != 2:
        raise ValueError(f"'{name}' deve conter exatamente [início, fim].")
    start = _finite_or_none(window[0])
    end = _finite_or_none(window[1])
    if start is None or end is None or start >= end:
        raise ValueError(f"'{name}' deve ter início < fim finitos.")
    return start, end


def analyze_photoresponse(
    time_s: list[float],
    current_a: list[float],
    *,
    outlier_mask: list[bool] | None = None,
    t0_bruto: float | None = None,
    dark_window_s: tuple[float, float] | list[float] | None = None,
    light_window_s: tuple[float, float] | list[float] | None = None,
    optical_power_w: float | None = None,
    irradiance_w_cm2: float | None = None,
    active_area_cm2: float | None = None,
    wavelength_nm: float | None = None,
    rise_low_frac: float = 0.1,
    rise_high_frac: float = 0.9,
) -> dict[str, Any]:
    """Analyze dark/light photoresponse figures of merit and transition times."""
    import numpy as np  # noqa: PLC0415

    if not (0.0 < rise_low_frac < rise_high_frac < 1.0):
        raise ValueError("rise_low_frac e rise_high_frac devem satisfazer 0 < low < high < 1.")
    opt_power = _validate_positive_optional(optical_power_w, "optical_power_w")
    irradiance = _validate_positive_optional(irradiance_w_cm2, "irradiance_w_cm2")
    area_cm2 = _validate_positive_optional(active_area_cm2, "active_area_cm2")
    wl_nm = _validate_positive_optional(wavelength_nm, "wavelength_nm")
    dark_win = _validate_window(dark_window_s, "dark_window_s")
    light_win = _validate_window(light_window_s, "light_window_s")

    time, current, _, n_masked_excluded = _prepare_series(
        time_s,
        current_a,
        outlier_mask=outlier_mask,
        t0_bruto=t0_bruto,
        min_points=4,
    )

    p15 = float(np.percentile(current, 15))
    p85 = float(np.percentile(current, 85))
    mid = 0.5 * (p15 + p85)
    low_count = int(np.sum(current <= mid))
    high_count = int(current.size) - low_count
    auto_dark_mask = (current <= mid) if low_count >= high_count else (current >= mid)
    auto_light_mask = ~auto_dark_mask

    if dark_win is not None:
        dark_mask = (time >= dark_win[0]) & (time <= dark_win[1])
        if not np.any(dark_mask):
            raise ValueError("Nenhum ponto ativo encontrado em dark_window_s.")
        dark_vals = current[dark_mask]
    else:
        dark_vals = current[auto_dark_mask] if np.any(auto_dark_mask) else current[: max(1, current.size // 4)]

    if light_win is not None:
        light_mask = (time >= light_win[0]) & (time <= light_win[1])
        if not np.any(light_mask):
            raise ValueError("Nenhum ponto ativo encontrado em light_window_s.")
        light_vals = current[light_mask]
    else:
        light_vals = current[auto_light_mask] if np.any(auto_light_mask) else current[-max(1, current.size // 4) :]

    i_dark = float(np.median(dark_vals))
    i_light = float(np.median(light_vals))
    photocurrent = i_light - i_dark
    abs_photocurrent = abs(photocurrent)
    dark_noise_rms = float(np.std(dark_vals))

    on_off_ratio = _finite_or_none(abs(i_light) / abs(i_dark)) if abs(i_dark) > 1e-30 else None
    photosensitivity_pct = (
        _finite_or_none((photocurrent / abs(i_dark)) * 100.0) if abs(i_dark) > 1e-30 else None
    )
    snr = _finite_or_none(abs_photocurrent / dark_noise_rms) if dark_noise_rms > 1e-30 else None

    effective_power_w = opt_power if opt_power is not None else (
        irradiance * area_cm2 if (irradiance is not None and area_cm2 is not None) else None
    )
    responsivity = (
        _finite_or_none(abs_photocurrent / effective_power_w)
        if effective_power_w is not None and effective_power_w > 0.0
        else None
    )
    eqe_pct = (
        _finite_or_none(responsivity * (PLANCK_LIGHT_EV_NM / wl_nm) * 100.0)
        if responsivity is not None and wl_nm is not None
        else None
    )
    detectivity_jones = (
        _finite_or_none(
            responsivity
            * math.sqrt(area_cm2)
            / math.sqrt(2.0 * ELEMENTARY_CHARGE_C * abs(i_dark))
        )
        if responsivity is not None and area_cm2 is not None and abs(i_dark) > 1e-30
        else None
    )

    rise_times_s: list[float] = []
    fall_times_s: list[float] = []
    if abs_photocurrent > 1e-30:
        norm = (current - i_dark) / photocurrent
        rise_times_s = _collect_edge_times(time, norm, rise_low_frac, rise_high_frac, rising=True)
        fall_times_s = _collect_edge_times(time, norm, rise_low_frac, rise_high_frac, rising=False)

    return {
        "time_s": time.tolist(),
        "current_a": current.tolist(),
        "i_dark_a": _finite_or_none(i_dark),
        "i_light_a": _finite_or_none(i_light),
        "photocurrent_a": _finite_or_none(photocurrent),
        "abs_photocurrent_a": _finite_or_none(abs_photocurrent),
        "on_off_ratio": on_off_ratio,
        "photosensitivity_pct": photosensitivity_pct,
        "dark_noise_rms_a": _finite_or_none(dark_noise_rms),
        "snr": snr,
        "effective_optical_power_w": _finite_or_none(effective_power_w),
        "responsivity_a_per_w": responsivity,
        "eqe_pct": eqe_pct,
        "specific_detectivity_jones": detectivity_jones,
        "rise_time_s": _finite_or_none(np.median(rise_times_s)) if rise_times_s else None,
        "fall_time_s": _finite_or_none(np.median(fall_times_s)) if fall_times_s else None,
        "rise_times_s": [_finite_or_none(val) for val in rise_times_s],
        "fall_times_s": [_finite_or_none(val) for val in fall_times_s],
        "rise_low_frac": float(rise_low_frac),
        "rise_high_frac": float(rise_high_frac),
        "n_masked_excluded": n_masked_excluded,
        "units": {
            "time": "s",
            "current": "A",
            "power": "W",
            "responsivity": "A/W",
            "detectivity": "Jones",
        },
    }


def _runs_from_bool(states: list[bool]) -> list[tuple[bool, int, int]]:
    if not states:
        return []
    runs: list[tuple[bool, int, int]] = []
    start = 0
    current = states[0]
    for idx in range(1, len(states)):
        if states[idx] != current:
            runs.append((current, start, idx - 1))
            start = idx
            current = states[idx]
    runs.append((current, start, len(states) - 1))
    return runs


def _filter_short_runs(states: list[bool], min_points: int) -> list[bool]:
    if min_points <= 1:
        return states
    cleaned = list(states)
    for _ in range(4):
        runs = _runs_from_bool(cleaned)
        if len(runs) <= 1:
            break
        changed = False
        for idx, (state, start, end) in enumerate(runs):
            if (end - start + 1) < min_points:
                neighbor = runs[idx - 1][0] if idx > 0 else runs[idx + 1][0]
                if neighbor != state:
                    for pos in range(start, end + 1):
                        cleaned[pos] = neighbor
                    changed = True
        if not changed:
            break
    return cleaned


def _mean_std_finite(values: list[float | None]) -> tuple[float | None, float | None]:
    import numpy as np  # noqa: PLC0415

    valid = [val for val in values if val is not None and math.isfinite(val)]
    if not valid:
        return None, None
    arr = np.asarray(valid, dtype=float)
    return _finite_or_none(np.mean(arr)), _finite_or_none(np.std(arr))


def analyze_sensor_cycles(
    time_s: list[float],
    current_a: list[float],
    *,
    outlier_mask: list[bool] | None = None,
    t0_bruto: float | None = None,
    threshold_a: float | None = None,
    hysteresis_fraction: float = 0.1,
    min_cycle_points: int = 3,
    rise_low_frac: float = 0.1,
    rise_high_frac: float = 0.9,
) -> dict[str, Any]:
    """Segment ON/OFF sensor cycles with Schmitt hysteresis and compute repeatability metrics."""
    import numpy as np  # noqa: PLC0415

    if not math.isfinite(hysteresis_fraction) or not (0.0 <= hysteresis_fraction < 0.5):
        raise ValueError("hysteresis_fraction deve estar no intervalo [0, 0.5).")
    if isinstance(min_cycle_points, bool) or min_cycle_points < 1:
        raise ValueError("min_cycle_points deve ser um inteiro >= 1.")
    if not (0.0 < rise_low_frac < rise_high_frac < 1.0):
        raise ValueError("rise_low_frac e rise_high_frac devem satisfazer 0 < low < high < 1.")

    time, current, _, n_masked_excluded = _prepare_series(
        time_s,
        current_a,
        outlier_mask=outlier_mask,
        t0_bruto=t0_bruto,
        min_points=4,
    )

    low_lvl = float(np.percentile(current, 15))
    high_lvl = float(np.percentile(current, 85))
    span = high_lvl - low_lvl
    mid = 0.5 * (low_lvl + high_lvl)
    low_count = int(np.sum(current <= mid))
    polarity = "positive" if low_count >= (int(current.size) - low_count) else "negative"

    if threshold_a is not None:
        thr = _finite_or_none(threshold_a)
        if thr is None:
            raise ValueError("threshold_a deve ser um número finito.")
    else:
        thr = mid

    hyst = float(hysteresis_fraction) * max(0.0, span)
    low_thr = thr - hyst
    high_thr = thr + hyst

    states: list[bool] = []
    state = bool(current[0] > thr) if polarity == "positive" else bool(current[0] < thr)
    for raw_val in current:
        val = float(raw_val)
        if polarity == "positive":
            if not state and val >= high_thr:
                state = True
            elif state and val <= low_thr:
                state = False
        else:
            if not state and val <= low_thr:
                state = True
            elif state and val >= high_thr:
                state = False
        states.append(state)

    states = _filter_short_runs(states, int(min_cycle_points))
    runs = _runs_from_bool(states)

    cycles: list[dict[str, Any]] = []
    cycle_index = 0
    for run_pos, (is_on, on_start, on_end) in enumerate(runs):
        if not is_on:
            continue
        cycle_index += 1
        prev_off = runs[run_pos - 1] if run_pos > 0 and not runs[run_pos - 1][0] else None
        next_off = runs[run_pos + 1] if run_pos + 1 < len(runs) and not runs[run_pos + 1][0] else None

        if prev_off is not None:
            baseline_slice = current[prev_off[1] : prev_off[2] + 1]
            prev_off_mid = (prev_off[1] + prev_off[2]) // 2
        else:
            baseline_slice = current[: max(1, on_start)] if on_start > 0 else np.asarray([low_lvl if polarity == "positive" else high_lvl])
            prev_off_mid = 0

        baseline_a = float(np.median(baseline_slice))
        on_slice = current[on_start : on_end + 1]
        peak_local = int(np.argmax(on_slice)) if polarity == "positive" else int(np.argmin(on_slice))
        peak_global = on_start + peak_local
        peak_a = float(on_slice[peak_local])
        plateau_a = float(np.median(on_slice[max(0, int(on_slice.size) // 2) :]))
        delta_a = plateau_a - baseline_a
        peak_delta_a = peak_a - baseline_a

        response_ratio = _finite_or_none(plateau_a / baseline_a) if abs(baseline_a) > 1e-30 else None
        response_pct = _finite_or_none((delta_a / abs(baseline_a)) * 100.0) if abs(baseline_a) > 1e-30 else None

        response_time_s: float | None = None
        if abs(peak_delta_a) > 1e-30 and prev_off is not None:
            norm_rise = (current - baseline_a) / peak_delta_a
            hit_lo = _interpolate_crossing(time, norm_rise, prev_off_mid, peak_global, rise_low_frac, rising=True)
            if hit_lo is not None:
                hit_hi = _interpolate_crossing(time, norm_rise, hit_lo[0], peak_global, rise_high_frac, rising=True)
                if hit_hi is not None and hit_hi[1] >= hit_lo[1]:
                    response_time_s = _finite_or_none(hit_hi[1] - hit_lo[1])

        recovery_time_s: float | None = None
        recovery_current_a: float | None = None
        recovery_pct: float | None = None
        if next_off is not None:
            rec_slice = current[next_off[1] : next_off[2] + 1]
            tail_n = max(1, int(rec_slice.size) // 3)
            rec_val = float(np.median(rec_slice[-tail_n:]))
            recovery_current_a = _finite_or_none(rec_val)
            if abs(delta_a) > 1e-30:
                recovery_pct = _finite_or_none((1.0 - (rec_val - baseline_a) / delta_a) * 100.0)
            if abs(peak_delta_a) > 1e-30:
                norm_fall = (current - baseline_a) / peak_delta_a
                hit_hi = _interpolate_crossing(time, norm_fall, peak_global, next_off[2], rise_high_frac, rising=False)
                if hit_hi is not None:
                    hit_lo = _interpolate_crossing(time, norm_fall, hit_hi[0], next_off[2], rise_low_frac, rising=False)
                    if hit_lo is not None and hit_lo[1] >= hit_hi[1]:
                        recovery_time_s = _finite_or_none(hit_lo[1] - hit_hi[1])

        cycles.append(
            {
                "cycle_index": cycle_index,
                "on_start_index": int(on_start),
                "on_end_index": int(on_end),
                "on_start_time_s": _finite_or_none(time[on_start]),
                "on_end_time_s": _finite_or_none(time[on_end]),
                "on_duration_s": _finite_or_none(time[on_end] - time[on_start]),
                "baseline_current_a": _finite_or_none(baseline_a),
                "peak_current_a": _finite_or_none(peak_a),
                "plateau_current_a": _finite_or_none(plateau_a),
                "delta_current_a": _finite_or_none(delta_a),
                "peak_delta_current_a": _finite_or_none(peak_delta_a),
                "response_ratio": response_ratio,
                "response_pct": response_pct,
                "response_time_s": response_time_s,
                "recovery_time_s": recovery_time_s,
                "recovery_current_a": recovery_current_a,
                "recovery_pct": recovery_pct,
            }
        )

    mean_delta, std_delta = _mean_std_finite([c["delta_current_a"] for c in cycles])
    cv_delta = (
        _finite_or_none((std_delta / abs(mean_delta)) * 100.0)
        if mean_delta is not None and std_delta is not None and abs(mean_delta) > 1e-30
        else None
    )
    mean_resp_pct, std_resp_pct = _mean_std_finite([c["response_pct"] for c in cycles])
    cv_resp_pct = (
        _finite_or_none((std_resp_pct / abs(mean_resp_pct)) * 100.0)
        if mean_resp_pct is not None and std_resp_pct is not None and abs(mean_resp_pct) > 1e-30
        else None
    )
    mean_resp_t, std_resp_t = _mean_std_finite([c["response_time_s"] for c in cycles])
    mean_rec_t, std_rec_t = _mean_std_finite([c["recovery_time_s"] for c in cycles])
    mean_rec_pct, _ = _mean_std_finite([c["recovery_pct"] for c in cycles])

    baselines = [c["baseline_current_a"] for c in cycles if c["baseline_current_a"] is not None]
    baseline_drift_per_cycle: float | None = None
    if len(baselines) >= 2:
        bx = np.arange(len(baselines), dtype=float)
        by = np.asarray(baselines, dtype=float)
        bx_m = float(np.mean(bx))
        by_m = float(np.mean(by))
        bsxx = float(np.sum((bx - bx_m) ** 2))
        if bsxx > 0.0:
            baseline_drift_per_cycle = _finite_or_none(np.sum((bx - bx_m) * (by - by_m)) / bsxx)

    deltas = [c["delta_current_a"] for c in cycles if c["delta_current_a"] is not None]
    response_retention_pct = (
        _finite_or_none((deltas[-1] / deltas[0]) * 100.0)
        if len(deltas) >= 2 and abs(deltas[0]) > 1e-30
        else None
    )

    return {
        "time_s": time.tolist(),
        "current_a": current.tolist(),
        "cycles": cycles,
        "summary": {
            "cycle_count": len(cycles),
            "threshold_a": _finite_or_none(thr),
            "polarity": polarity,
            "mean_delta_current_a": mean_delta,
            "std_delta_current_a": std_delta,
            "cv_delta_current_pct": cv_delta,
            "mean_response_pct": mean_resp_pct,
            "std_response_pct": std_resp_pct,
            "cv_response_pct": cv_resp_pct,
            "mean_response_time_s": mean_resp_t,
            "std_response_time_s": std_resp_t,
            "mean_recovery_time_s": mean_rec_t,
            "std_recovery_time_s": std_rec_t,
            "mean_recovery_pct": mean_rec_pct,
            "baseline_drift_a_per_cycle": baseline_drift_per_cycle,
            "response_retention_pct": response_retention_pct,
            "n_masked_excluded": n_masked_excluded,
        },
        "units": {"time": "s", "current": "A"},
    }
