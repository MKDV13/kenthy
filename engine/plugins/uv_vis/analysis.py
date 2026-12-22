"""UV-Vis normalization, peak/saturation detection, derivative, Tauc, and Beer-Lambert analysis."""

from __future__ import annotations

import importlib
import math
from typing import Any

PLANCK_LIGHT_EV_NM = 1239.8419843320026
_VALID_NORMALIZATIONS = frozenset({"none", "peak", "minmax"})
_VALID_BASELINE_STATS = frozenset({"mean", "median"})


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


def _numeric_arrays(
    wavelength_nm: list[float],
    absorbance: list[float] | None,
    transmittance: list[float] | None,
    outlier_mask: list[bool] | None = None,
) -> tuple[Any, Any, int]:
    import numpy as np  # noqa: PLC0415

    wavelength = np.asarray(wavelength_nm, dtype=float)
    if absorbance is None:
        if transmittance is None:
            raise ValueError("Informe absorbância ou transmitância.")
        trans = np.asarray(transmittance, dtype=float)
        if trans.size != wavelength.size:
            raise ValueError("Transmitância e comprimento de onda devem ter o mesmo tamanho.")
        if np.any(~np.isfinite(trans)) or np.any(trans <= 0.0):
            raise ValueError("Transmitância deve ser uma fração finita e positiva (> 0).")
        absorb = -np.log10(trans)
    else:
        absorb = np.asarray(absorbance, dtype=float)
        if absorb.size != wavelength.size:
            raise ValueError("Absorbância e comprimento de onda devem ter o mesmo tamanho.")
        if np.any(~np.isfinite(absorb)):
            raise ValueError("Absorbância deve conter valores finitos.")

    if wavelength.size < 3 or np.any(~np.isfinite(wavelength)) or np.any(wavelength <= 0.0):
        raise ValueError("Comprimentos de onda devem ser positivos, finitos e conter ao menos 3 pontos.")

    n_masked_excluded = 0
    if outlier_mask is not None:
        if len(outlier_mask) != wavelength.size:
            raise ValueError("A máscara de outliers deve ter o mesmo tamanho que wavelength_nm.")
        out_bool = np.asarray(outlier_mask, dtype=bool)
        n_masked_excluded = int(np.sum(out_bool))
        keep = ~out_bool
        wavelength = wavelength[keep]
        absorb = absorb[keep]
        if wavelength.size < 3:
            raise ValueError("São necessários ao menos 3 pontos ativos após aplicar outlier_mask.")

    order = np.argsort(wavelength)
    wavelength = wavelength[order]
    absorb = absorb[order]
    if np.any(np.diff(wavelength) <= 0):
        raise ValueError("Comprimentos de onda devem ser únicos.")
    return wavelength, absorb, n_masked_excluded


def _detect_saturation(
    wavelength: Any,
    absorbance_raw: Any,
    threshold_au: float,
) -> tuple[dict[str, Any], set[int]]:
    import numpy as np  # noqa: PLC0415

    sat_mask = absorbance_raw >= threshold_au
    sat_indices = np.flatnonzero(sat_mask)

    sat_ranges: list[list[float]] = []
    if sat_indices.size > 0:
        run_start = int(sat_indices[0])
        run_prev = run_start
        for idx_raw in sat_indices[1:]:
            idx = int(idx_raw)
            if idx == run_prev + 1:
                run_prev = idx
            else:
                sat_ranges.append([float(wavelength[run_start]), float(wavelength[run_prev])])
                run_start = idx
                run_prev = idx
        sat_ranges.append([float(wavelength[run_start]), float(wavelength[run_prev])])

    flat_top_indices: set[int] = set()
    n = int(absorbance_raw.size)
    if n >= 3:
        run_start = 0
        while run_start < n:
            run_end = run_start
            while run_end + 1 < n:
                span = float(
                    np.max(absorbance_raw[run_start : run_end + 2])
                    - np.min(absorbance_raw[run_start : run_end + 2])
                )
                if span <= 1e-4:
                    run_end += 1
                else:
                    break
            if (run_end - run_start + 1) >= 3 and float(np.mean(absorbance_raw[run_start : run_end + 1])) >= 1.5:
                flat_top_indices.update(range(run_start, run_end + 1))
                run_range = [float(wavelength[run_start]), float(wavelength[run_end])]
                if run_range not in sat_ranges:
                    sat_ranges.append(run_range)
            run_start = run_end + 1

    sat_ranges.sort(key=lambda pair: pair[0])
    saturated_index_set = {int(i) for i in sat_indices.tolist()} | flat_top_indices
    flat_top_detected = bool(flat_top_indices)
    detected = bool(sat_indices.size > 0 or flat_top_detected)
    max_abs = float(np.max(absorbance_raw))
    warning: str | None = None
    if detected:
        if flat_top_detected and sat_indices.size > 0:
            warning = (
                f"Saturação detectada (A ≥ {threshold_au:g} AU e platô plano em A ≥ 1.5 AU; "
                f"Amax = {max_abs:.3f} AU)."
            )
        elif flat_top_detected:
            warning = f"Possível clipping de detector (platô plano em A ≥ 1.5 AU; Amax = {max_abs:.3f} AU)."
        else:
            warning = (
                f"Saturação de pico detectada em {int(sat_indices.size)} ponto(s) "
                f"(A ≥ {threshold_au:g} AU; Amax = {max_abs:.3f} AU)."
            )

    sat_wls = [float(wavelength[i]) for i in sorted(saturated_index_set)]
    return (
        {
            "detected": detected,
            "threshold_au": float(threshold_au),
            "max_absorbance_au": _finite_or_none(max_abs),
            "saturated_point_count": len(sat_wls),
            "saturated_wavelengths_nm": sat_wls,
            "saturated_ranges_nm": sat_ranges,
            "flat_top_detected": flat_top_detected,
            "warning": warning,
        },
        saturated_index_set,
    )


def _apply_baseline_offset(
    wavelength: Any,
    absorbance_raw: Any,
    *,
    enabled: bool,
    min_nm: float,
    max_nm: float,
    stat: str,
) -> tuple[Any, dict[str, Any]]:
    import numpy as np  # noqa: PLC0415

    if not enabled:
        return absorbance_raw.copy(), {
            "applied": False,
            "window_nm": [float(min_nm), float(max_nm)],
            "stat": stat,
            "offset_au": None,
            "n_points": 0,
            "reason": None,
        }

    mask = (wavelength >= min_nm) & (wavelength <= max_nm)
    n_points = int(np.sum(mask))
    if n_points == 0:
        return absorbance_raw.copy(), {
            "applied": False,
            "window_nm": [float(min_nm), float(max_nm)],
            "stat": stat,
            "offset_au": None,
            "n_points": 0,
            "reason": f"Nenhum ponto ativo na janela de linha de base ({min_nm:g}–{max_nm:g} nm).",
        }

    window_vals = absorbance_raw[mask]
    offset_au = float(np.median(window_vals) if stat == "median" else np.mean(window_vals))
    if not math.isfinite(offset_au):
        return absorbance_raw.copy(), {
            "applied": False,
            "window_nm": [float(min_nm), float(max_nm)],
            "stat": stat,
            "offset_au": None,
            "n_points": n_points,
            "reason": "Offset calculado não é finito.",
        }

    return absorbance_raw - offset_au, {
        "applied": True,
        "window_nm": [float(min_nm), float(max_nm)],
        "stat": stat,
        "offset_au": offset_au,
        "n_points": n_points,
        "reason": None,
    }


def _apply_normalization(absorbance: Any, mode: str) -> tuple[Any, dict[str, Any]]:
    import numpy as np  # noqa: PLC0415

    if mode == "none":
        return absorbance.copy(), {
            "mode": "none",
            "applied": False,
            "offset": 0.0,
            "scale_factor": 1.0,
        }
    if mode == "peak":
        max_a = float(np.max(absorbance))
        if not math.isfinite(max_a) or max_a <= 1e-15:
            return absorbance.copy(), {
                "mode": "peak",
                "applied": False,
                "offset": 0.0,
                "scale_factor": 1.0,
            }
        return absorbance / max_a, {
            "mode": "peak",
            "applied": True,
            "offset": 0.0,
            "scale_factor": max_a,
        }

    min_a = float(np.min(absorbance))
    span = float(np.max(absorbance) - min_a)
    if not math.isfinite(span) or span <= 1e-15:
        return absorbance.copy(), {
            "mode": "minmax",
            "applied": False,
            "offset": 0.0,
            "scale_factor": 1.0,
        }
    return (absorbance - min_a) / span, {
        "mode": "minmax",
        "applied": True,
        "offset": min_a,
        "scale_factor": span,
    }


def _compute_derivative(
    wavelength: Any,
    absorbance: Any,
    window: int,
    polyorder: int,
) -> dict[str, Any]:
    import numpy as np  # noqa: PLC0415

    n = int(wavelength.size)
    win_eff = 0
    poly_eff = polyorder
    method = "gradient"
    if window >= 3 and n >= 5:
        win_eff = min(window, n)
        if win_eff % 2 == 0:
            win_eff -= 1
        poly_eff = min(polyorder, win_eff - 1)
        if win_eff >= 5 and poly_eff >= 1 and win_eff >= poly_eff + 2:
            signal = importlib.import_module("scipy.signal")
            diffs = np.diff(wavelength)
            median_dx = float(np.median(diffs))
            is_uniform = median_dx > 0.0 and float(np.max(np.abs(diffs - median_dx))) <= 0.01 * median_dx
            if is_uniform:
                deriv = signal.savgol_filter(
                    absorbance,
                    window_length=win_eff,
                    polyorder=poly_eff,
                    deriv=1,
                    delta=median_dx,
                )
                method = "savgol_uniform"
            else:
                smooth = signal.savgol_filter(
                    absorbance,
                    window_length=win_eff,
                    polyorder=poly_eff,
                )
                deriv = np.gradient(smooth, wavelength, edge_order=2 if n >= 3 else 1)
                method = "savgol_smooth_gradient"
        else:
            win_eff = 0
            deriv = np.gradient(absorbance, wavelength, edge_order=2 if n >= 3 else 1)
    else:
        deriv = np.gradient(absorbance, wavelength, edge_order=2 if n >= 3 else 1)

    finite_mask = np.isfinite(deriv)
    if np.any(finite_mask):
        idx_min = int(np.flatnonzero(finite_mask)[int(np.argmin(deriv[finite_mask]))])
        idx_max = int(np.flatnonzero(finite_mask)[int(np.argmax(deriv[finite_mask]))])
        min_da = _finite_or_none(deriv[idx_min])
        max_da = _finite_or_none(deriv[idx_max])
        lam_min = _finite_or_none(wavelength[idx_min])
        lam_max = _finite_or_none(wavelength[idx_max])
    else:
        min_da = max_da = lam_min = lam_max = None

    return {
        "wavelength_nm": [float(x) for x in wavelength],
        "da_dlambda": [_finite_or_none(x) for x in deriv],
        "window_length": int(win_eff),
        "polyorder": int(poly_eff) if win_eff > 0 else 0,
        "method": method,
        "min_da_dlambda": min_da,
        "max_da_dlambda": max_da,
        "lambda_min_da_nm": lam_min,
        "lambda_max_da_nm": lam_max,
        "unit": "AU/nm",
    }


def _peak_rows(
    wavelength: Any,
    absorbance: Any,
    prominence: float,
    saturated_indices: set[int],
) -> list[dict[str, Any]]:
    signal = importlib.import_module("scipy.signal")
    indices, props = signal.find_peaks(absorbance, prominence=prominence)
    return [
        {
            "wavelength_nm": float(wavelength[idx]),
            "absorbance_au": float(absorbance[idx]),
            "prominence_au": float(props["prominences"][pos]),
            "is_saturated": int(idx) in saturated_indices,
        }
        for pos, idx in enumerate(indices)
    ]


def _ols_line(x: Any, y: Any) -> tuple[float, float, float | None]:
    import numpy as np  # noqa: PLC0415

    slope_raw, intercept_raw = np.polyfit(x, y, 1)
    slope = float(slope_raw)
    intercept = float(intercept_raw)
    pred = slope * x + intercept
    ss_res = float(np.sum((y - pred) ** 2))
    ss_tot = float(np.sum((y - float(np.mean(y))) ** 2))
    if ss_tot > 0.0:
        r2 = 1.0 - (ss_res / ss_tot)
    else:
        r2 = 1.0 if ss_res <= 1e-30 else 0.0
    return slope, intercept, _finite_or_none(r2)


def _select_auto_tauc_window(x: Any, y: Any, max_energy: float) -> tuple[int, int] | None:
    import numpy as np  # noqa: PLC0415

    n = int(x.size)
    if n < 3:
        return None
    if n < 5:
        return 0, n - 1

    y_max = float(np.max(y))
    if not math.isfinite(y_max) or y_max <= 0.0:
        return None

    min_pts = max(5, min(8, n // 4))
    grid = np.unique(np.linspace(0, n - 1, min(n, 100), dtype=int))
    xg = x[grid]
    yg = y[grid]
    ng = int(xg.size)

    px = np.concatenate(([0.0], np.cumsum(xg)))
    py = np.concatenate(([0.0], np.cumsum(yg)))
    pxx = np.concatenate(([0.0], np.cumsum(xg * xg)))
    pyy = np.concatenate(([0.0], np.cumsum(yg * yg)))
    pxy = np.concatenate(([0.0], np.cumsum(xg * yg)))

    candidates: list[tuple[int, int, float, float, float, int]] = []
    for a in range(ng):
        i = int(grid[a])
        for b in range(a + 2, ng):
            j = int(grid[b])
            w_full = j - i + 1
            if w_full < min_pts:
                continue
            dy = float(yg[b] - yg[a])
            if dy < 0.15 * y_max:
                continue
            cnt = b - a + 1
            sx = float(px[b + 1] - px[a])
            sy = float(py[b + 1] - py[a])
            sxx = float(pxx[b + 1] - pxx[a])
            syy = float(pyy[b + 1] - pyy[a])
            sxy = float(pxy[b + 1] - pxy[a])
            sxx_c = sxx - (sx * sx) / cnt
            syy_c = syy - (sy * sy) / cnt
            if sxx_c <= 1e-18 or syy_c <= 1e-18:
                continue
            sxy_c = sxy - (sx * sy) / cnt
            slope = sxy_c / sxx_c
            if not math.isfinite(slope) or slope <= 0.0:
                continue
            intercept = (sy - slope * sx) / cnt
            eg = -intercept / slope
            if not (math.isfinite(eg) and 0.0 < eg < max_energy):
                continue
            r2 = (sxy_c * sxy_c) / (sxx_c * syy_c)
            if not math.isfinite(r2):
                continue
            r2 = min(1.0, max(0.0, r2))
            candidates.append((i, j, r2, slope, dy, w_full))

    if not candidates:
        return None

    high_r2 = [c[3] for c in candidates if c[2] >= 0.95]
    if not high_r2:
        high_r2 = [c[3] for c in candidates if c[2] >= 0.90]
    m_ref = max(high_r2) if high_r2 else max(c[3] for c in candidates)
    if m_ref <= 0.0:
        return None

    best_score = -1.0
    best_pair: tuple[int, int] | None = None
    for i, j, r2, slope, dy, w_full in candidates:
        score = (
            (r2**4)
            * ((slope / m_ref) ** 0.5)
            * ((dy / y_max) ** 0.35)
            * ((w_full / n) ** 0.15)
        )
        if score > best_score:
            best_score = score
            best_pair = (i, j)
    return best_pair


def _compute_makula_baseline(
    photon_energy: Any,
    ordinate: Any,
    valid: Any,
    fit_start_ev: float,
    fit_end_ev: float,
    slope_edge: float,
    intercept_edge: float,
    *,
    enabled: bool,
    base_min_ev: float | None,
    base_max_ev: float | None,
) -> dict[str, Any]:
    import numpy as np  # noqa: PLC0415

    empty = {
        "enabled": bool(enabled),
        "applied": False,
        "bandgap_ev": None,
        "baseline_slope": None,
        "baseline_intercept": None,
        "baseline_min_ev": base_min_ev,
        "baseline_max_ev": base_max_ev,
        "baseline_energy_ev": [],
        "baseline_y": [],
        "intersection_y": None,
        "n_baseline_points": 0,
        "reason": None,
    }
    if not enabled:
        return empty

    if base_min_ev is not None or base_max_ev is not None:
        mask = np.isfinite(ordinate) & valid
        if base_min_ev is not None:
            mask &= photon_energy >= base_min_ev
        if base_max_ev is not None:
            mask &= photon_energy <= base_max_ev
        base_x = photon_energy[mask]
        base_y = ordinate[mask]
    else:
        below_mask = np.isfinite(ordinate) & valid & (photon_energy < fit_start_ev)
        below_x = photon_energy[below_mask]
        below_y = ordinate[below_mask]
        if below_x.size >= 6:
            y_at_start = float(np.interp(fit_start_ev, photon_energy, ordinate))
            flat_mask = below_y <= 0.5 * y_at_start
            if int(np.sum(flat_mask)) >= 3:
                base_x = below_x[flat_mask]
                base_y = below_y[flat_mask]
            else:
                cut = max(3, int(round(below_x.size * 0.7)))
                base_x = below_x[:cut]
                base_y = below_y[:cut]
        else:
            base_x = below_x
            base_y = below_y

    if base_x.size < 2 or float(np.ptp(base_x)) <= 1e-12:
        return {**empty, "reason": "Pontos insuficientes para ajustar a linha de base Makuła."}

    m_base, b_base, _ = _ols_line(base_x, base_y)
    if not (math.isfinite(m_base) and math.isfinite(b_base)):
        return {**empty, "reason": "Ajuste da linha de base Makuła não convergiu."}

    denom = slope_edge - m_base
    if not math.isfinite(denom) or denom <= 1e-15:
        return {
            **empty,
            "n_baseline_points": int(base_x.size),
            "reason": "Inclinação da borda não excede a inclinação da linha de base Makuła.",
        }

    eg_makula = (b_base - intercept_edge) / denom
    max_e = float(np.max(photon_energy))
    if not (math.isfinite(eg_makula) and 0.0 < eg_makula < max_e):
        return {
            **empty,
            "n_baseline_points": int(base_x.size),
            "reason": "Interseção Makuła fora da faixa física de energia.",
        }

    intersection_y = m_base * eg_makula + b_base
    line_x = [float(np.min(base_x)), float(max(eg_makula, float(np.max(base_x)), fit_end_ev))]
    line_y = [m_base * val + b_base for val in line_x]
    return {
        "enabled": True,
        "applied": True,
        "bandgap_ev": float(eg_makula),
        "baseline_slope": float(m_base),
        "baseline_intercept": float(b_base),
        "baseline_min_ev": float(np.min(base_x)),
        "baseline_max_ev": float(np.max(base_x)),
        "baseline_energy_ev": line_x,
        "baseline_y": line_y,
        "intersection_y": _finite_or_none(intersection_y),
        "n_baseline_points": int(base_x.size),
        "reason": None,
    }


def _tauc_fit(
    photon_energy: Any,
    absorption: Any,
    exponent: float,
    fit_min_ev: float | None,
    fit_max_ev: float | None,
    *,
    makula_baseline: bool = False,
    makula_baseline_min_ev: float | None = None,
    makula_baseline_max_ev: float | None = None,
) -> dict[str, Any]:
    import numpy as np  # noqa: PLC0415

    raw = np.asarray(absorption, dtype=float) * photon_energy
    valid = raw > 0.0
    ordinate = np.zeros_like(raw)
    ordinate[valid] = np.power(raw[valid], exponent)
    max_energy = float(np.max(photon_energy))

    auto_window = fit_min_ev is None and fit_max_ev is None
    used_fit_min = fit_min_ev
    used_fit_max = fit_max_ev
    selected_x = np.asarray([], dtype=float)
    selected_y = np.asarray([], dtype=float)

    if auto_window:
        valid_x = photon_energy[valid]
        valid_y = ordinate[valid]
        chosen = _select_auto_tauc_window(valid_x, valid_y, max_energy)
        if chosen is not None:
            i_start, i_end = chosen
            selected_x = valid_x[i_start : i_end + 1]
            selected_y = valid_y[i_start : i_end + 1]
            used_fit_min = float(selected_x[0])
            used_fit_max = float(selected_x[-1])
        elif valid_x.size >= 3:
            threshold = float(np.max(valid_y)) * 0.75
            fallback = valid_y <= threshold
            selected_x = valid_x[fallback]
            selected_y = valid_y[fallback]
    else:
        mask = valid.copy()
        if fit_min_ev is not None:
            mask &= photon_energy >= fit_min_ev
        if fit_max_ev is not None:
            mask &= photon_energy <= fit_max_ev
        selected_x = photon_energy[mask]
        selected_y = ordinate[mask]

    bandgap: float | None = None
    bandgap_standard: float | None = None
    slope: float | None = None
    intercept: float | None = None
    r_squared: float | None = None
    fit_x: list[float] = []
    fit_y: list[float] = []
    makula: dict[str, Any] = {
        "enabled": bool(makula_baseline),
        "applied": False,
        "bandgap_ev": None,
        "baseline_slope": None,
        "baseline_intercept": None,
        "baseline_min_ev": makula_baseline_min_ev,
        "baseline_max_ev": makula_baseline_max_ev,
        "baseline_energy_ev": [],
        "baseline_y": [],
        "intersection_y": None,
        "n_baseline_points": 0,
        "reason": None,
    }

    if selected_x.size >= 3 and float(np.ptp(selected_x)) > 1e-12:
        slope_raw, intercept_raw, r2_raw = _ols_line(selected_x, selected_y)
        slope, intercept, r_squared = slope_raw, intercept_raw, r2_raw
        fit_start_ev = float(np.min(selected_x))
        fit_end_ev = float(np.max(selected_x))
        if math.isfinite(slope) and math.isfinite(intercept) and slope > 0.0:
            estimate = -intercept / slope
            if math.isfinite(estimate) and 0.0 < estimate < max_energy:
                bandgap_standard = estimate
                bandgap = estimate
                fit_x = [fit_start_ev, fit_end_ev]
                fit_y = [slope * value + intercept for value in fit_x]

            if makula_baseline:
                makula = _compute_makula_baseline(
                    photon_energy,
                    ordinate,
                    valid,
                    fit_start_ev,
                    fit_end_ev,
                    slope,
                    intercept,
                    enabled=True,
                    base_min_ev=makula_baseline_min_ev,
                    base_max_ev=makula_baseline_max_ev,
                )
                if makula["applied"] and makula["bandgap_ev"] is not None:
                    bandgap = float(makula["bandgap_ev"])
                    extrap_start = min(bandgap, fit_start_ev)
                    fit_x = [extrap_start, fit_end_ev]
                    fit_y = [slope * value + intercept for value in fit_x]
    elif makula_baseline:
        makula["reason"] = "Ajuste linear da borda Tauc indisponível."

    return {
        "photon_energy_ev": photon_energy.tolist(),
        "tauc_y": ordinate.tolist(),
        "fit_energy_ev": fit_x,
        "fit_y": fit_y,
        "slope": _finite_or_none(slope),
        "intercept": _finite_or_none(intercept),
        "r_squared": _finite_or_none(r_squared),
        "bandgap_ev": _finite_or_none(bandgap),
        "bandgap_standard_ev": _finite_or_none(bandgap_standard),
        "fit_min_ev": _finite_or_none(used_fit_min),
        "fit_max_ev": _finite_or_none(used_fit_max),
        "auto_window": auto_window,
        "n_fit_points": int(selected_x.size),
        "exponent": exponent,
        "makula": makula,
    }


def analyze_spectrum(
    wavelength_nm: list[float],
    absorbance_au: list[float] | None = None,
    transmittance_fraction: list[float] | None = None,
    *,
    outlier_mask: list[bool] | None = None,
    thickness_cm: float | None = None,
    fit_min_ev: float | None = None,
    fit_max_ev: float | None = None,
    peak_prominence_au: float = 0.01,
    baseline_offset: bool = False,
    baseline_min_nm: float = 780.0,
    baseline_max_nm: float = 880.0,
    baseline_stat: str = "mean",
    normalization: str = "none",
    saturation_threshold_au: float = 2.5,
    derivative_window: int = 11,
    derivative_polyorder: int = 3,
    makula_baseline: bool = False,
    makula_baseline_min_ev: float | None = None,
    makula_baseline_max_ev: float | None = None,
) -> dict[str, Any]:
    """Analyze one UV-Vis spectrum; Tauc exponents are 2 (direct) and 0.5 (indirect)."""
    import numpy as np  # noqa: PLC0415

    wavelength, absorbance_raw, n_masked_excluded = _numeric_arrays(
        wavelength_nm, absorbance_au, transmittance_fraction, outlier_mask=outlier_mask
    )

    if not math.isfinite(saturation_threshold_au) or saturation_threshold_au <= 0.0:
        raise ValueError("O limiar de saturação deve ser finito e positivo em AU.")
    if not math.isfinite(baseline_min_nm) or not math.isfinite(baseline_max_nm) or baseline_min_nm >= baseline_max_nm:
        raise ValueError("A janela de linha de base deve ser finita com mínimo < máximo (nm).")
    stat_key = str(baseline_stat or "mean").strip().lower()
    if stat_key not in _VALID_BASELINE_STATS:
        raise ValueError("baseline_stat deve ser 'mean' ou 'median'.")
    norm_key = str(normalization or "none").strip().lower()
    if norm_key not in _VALID_NORMALIZATIONS:
        raise ValueError("normalization deve ser 'none', 'peak' ou 'minmax'.")
    if isinstance(derivative_window, bool) or not isinstance(derivative_window, int):
        raise ValueError("derivative_window deve ser um inteiro.")
    if derivative_window != 0 and derivative_window < 3:
        raise ValueError("derivative_window deve ser 0 ou >= 3.")
    if isinstance(derivative_polyorder, bool) or not isinstance(derivative_polyorder, int) or derivative_polyorder < 1:
        raise ValueError("derivative_polyorder deve ser um inteiro >= 1.")

    if not math.isfinite(peak_prominence_au) or peak_prominence_au < 0:
        raise ValueError("A proeminência dos picos deve ser finita e não negativa em AU.")
    if fit_min_ev is not None and not math.isfinite(fit_min_ev):
        raise ValueError("Energia mínima de ajuste deve ser finita em eV.")
    if fit_max_ev is not None and not math.isfinite(fit_max_ev):
        raise ValueError("Energia máxima de ajuste deve ser finita em eV.")
    if fit_min_ev is not None and fit_max_ev is not None and fit_min_ev >= fit_max_ev:
        raise ValueError("A energia mínima de ajuste deve ser menor que a máxima.")
    if makula_baseline_min_ev is not None and not math.isfinite(makula_baseline_min_ev):
        raise ValueError("makula_baseline_min_ev deve ser finito em eV.")
    if makula_baseline_max_ev is not None and not math.isfinite(makula_baseline_max_ev):
        raise ValueError("makula_baseline_max_ev deve ser finito em eV.")
    if (
        makula_baseline_min_ev is not None
        and makula_baseline_max_ev is not None
        and makula_baseline_min_ev >= makula_baseline_max_ev
    ):
        raise ValueError("makula_baseline_min_ev deve ser menor que makula_baseline_max_ev.")

    saturation, sat_indices = _detect_saturation(wavelength, absorbance_raw, saturation_threshold_au)
    absorbance, baseline_info = _apply_baseline_offset(
        wavelength,
        absorbance_raw,
        enabled=bool(baseline_offset),
        min_nm=baseline_min_nm,
        max_nm=baseline_max_nm,
        stat=stat_key,
    )
    normalized_abs, norm_info = _apply_normalization(absorbance, norm_key)
    derivative = _compute_derivative(wavelength, absorbance, derivative_window, derivative_polyorder)

    if thickness_cm is not None:
        if not math.isfinite(thickness_cm) or thickness_cm <= 0:
            raise ValueError("A espessura deve ser finita e positiva em cm.")
        absorption = 2.302585092994046 * absorbance / thickness_cm
        absorption_unit = "cm⁻¹"
        direct_unit, indirect_unit = "eV²·cm⁻²", "eV¹ᐟ²·cm⁻¹ᐟ²"
    else:
        absorption = absorbance
        absorption_unit = "AU (proxy de α)"
        direct_unit, indirect_unit = "eV²·AU²", "eV¹ᐟ²·AU¹ᐟ²"

    photon_energy = PLANCK_LIGHT_EV_NM / wavelength
    order = np.argsort(photon_energy)
    photon_energy = photon_energy[order]
    tauc_absorption = absorption[order]
    direct = _tauc_fit(
        photon_energy,
        tauc_absorption,
        2.0,
        fit_min_ev,
        fit_max_ev,
        makula_baseline=makula_baseline,
        makula_baseline_min_ev=makula_baseline_min_ev,
        makula_baseline_max_ev=makula_baseline_max_ev,
    )
    indirect = _tauc_fit(
        photon_energy,
        tauc_absorption,
        0.5,
        fit_min_ev,
        fit_max_ev,
        makula_baseline=makula_baseline,
        makula_baseline_min_ev=makula_baseline_min_ev,
        makula_baseline_max_ev=makula_baseline_max_ev,
    )
    return {
        "wavelength_nm": wavelength.tolist(),
        "absorbance_au": absorbance.tolist(),
        "absorbance_raw_au": absorbance_raw.tolist(),
        "normalized_absorbance": normalized_abs.tolist(),
        "photon_energy_ev": photon_energy.tolist(),
        "absorption_coefficient": tauc_absorption.tolist(),
        "absorption_unit": absorption_unit,
        "n_masked_excluded": n_masked_excluded,
        "baseline": baseline_info,
        "normalization": norm_info,
        "saturation": saturation,
        "derivative": derivative,
        "peaks": _peak_rows(wavelength, absorbance, peak_prominence_au, sat_indices),
        "tauc": {
            "direct": {**direct, "y_unit": direct_unit},
            "indirect": {**indirect, "y_unit": indirect_unit},
        },
        "units": {
            "wavelength": "nm",
            "absorbance": "AU",
            "photon_energy": "eV",
            "bandgap": "eV",
            "absorption_coefficient": absorption_unit,
            "derivative": "AU/nm",
        },
    }


def analyze_beer_lambert(
    concentrations: list[float],
    absorbances: list[float],
    *,
    path_length_cm: float = 1.0,
    concentration_unit: str = "mol/L",
    wavelength_nm: float | None = None,
    include_intercept: bool = True,
    outlier_mask: list[bool] | None = None,
    unknown_absorbances: list[float] | None = None,
    unknown_labels: list[str] | None = None,
    blank_std_au: float | None = None,
    saturation_threshold_au: float = 2.5,
) -> dict[str, Any]:
    """Fit a Beer-Lambert calibration curve ``A = ε·l·c (+ b)`` with LOD/LOQ and predictions."""
    import numpy as np  # noqa: PLC0415

    c_arr = np.asarray(concentrations, dtype=float)
    a_arr = np.asarray(absorbances, dtype=float)
    if c_arr.ndim != 1 or a_arr.ndim != 1 or c_arr.size != a_arr.size:
        raise ValueError("Concentrações e absorbâncias devem ser listas 1D de mesmo tamanho.")
    if c_arr.size < 2 or np.any(~np.isfinite(c_arr)) or np.any(~np.isfinite(a_arr)):
        raise ValueError("São necessários ao menos 2 padrões finitos para calibração Beer-Lambert.")
    if not math.isfinite(path_length_cm) or path_length_cm <= 0.0:
        raise ValueError("path_length_cm deve ser finito e positivo.")
    if wavelength_nm is not None and (not math.isfinite(wavelength_nm) or wavelength_nm <= 0.0):
        raise ValueError("wavelength_nm deve ser finito e positivo.")
    if blank_std_au is not None and (not math.isfinite(blank_std_au) or blank_std_au < 0.0):
        raise ValueError("blank_std_au deve ser finito e não negativo.")
    if not math.isfinite(saturation_threshold_au) or saturation_threshold_au <= 0.0:
        raise ValueError("saturation_threshold_au deve ser finito e positivo.")

    n_masked_excluded = 0
    if outlier_mask is not None:
        if len(outlier_mask) != c_arr.size:
            raise ValueError("outlier_mask deve ter o mesmo tamanho que concentrations.")
        out_bool = np.asarray(outlier_mask, dtype=bool)
        n_masked_excluded = int(np.sum(out_bool))
        keep = ~out_bool
        c_act = c_arr[keep]
        a_act = a_arr[keep]
    else:
        c_act = c_arr
        a_act = a_arr

    n = int(c_act.size)
    if n < 2 or float(np.ptp(c_act)) <= 1e-15:
        raise ValueError("São necessários ao menos 2 padrões ativos com concentrações distintas.")

    order = np.argsort(c_act)
    c_ord = c_act[order]
    a_ord = a_act[order]

    c_mean = float(np.mean(c_ord))
    if include_intercept:
        slope_raw, intercept_raw = np.polyfit(c_ord, a_ord, 1)
        slope = float(slope_raw)
        intercept = float(intercept_raw)
        dof = n - 2
        s_xx = float(np.sum((c_ord - c_mean) ** 2))
    else:
        s_cc = float(np.sum(c_ord * c_ord))
        if s_cc <= 1e-30:
            raise ValueError("Concentrações nulas; ajuste pela origem indisponível.")
        slope = float(np.sum(c_ord * a_ord) / s_cc)
        intercept = 0.0
        dof = n - 1
        s_xx = s_cc

    a_fit = slope * c_ord + intercept
    residuals = a_ord - a_fit
    ss_res = float(np.sum(residuals**2))
    ss_tot = float(np.sum((a_ord - float(np.mean(a_ord))) ** 2))
    if ss_tot > 0.0:
        r_squared: float | None = 1.0 - (ss_res / ss_tot)
    else:
        r_squared = 1.0 if ss_res <= 1e-30 else 0.0

    rmse_au = float(np.sqrt(np.mean(residuals**2)))
    s_yx: float | None = float(np.sqrt(ss_res / dof)) if dof > 0 else None
    slope_se: float | None = None
    intercept_se: float | None = None
    if s_yx is not None and s_xx > 1e-30:
        slope_se = s_yx / math.sqrt(s_xx)
        if include_intercept:
            intercept_se = s_yx * math.sqrt((1.0 / n) + (c_mean * c_mean) / s_xx)
        else:
            intercept_se = 0.0

    eps = slope / path_length_cm
    eps_se = (slope_se / path_length_cm) if slope_se is not None else None
    sigma_det = blank_std_au if (blank_std_au is not None and blank_std_au > 0.0) else s_yx
    if sigma_det is not None and slope > 1e-30:
        lod: float | None = 3.3 * sigma_det / slope
        loq: float | None = 10.0 * sigma_det / slope
    else:
        lod = None
        loq = None

    c_min = float(c_ord[0])
    c_max = float(c_ord[-1])
    predictions: list[dict[str, Any]] = []
    if unknown_absorbances is not None:
        if unknown_labels is not None and len(unknown_labels) != len(unknown_absorbances):
            raise ValueError("unknown_labels deve ter o mesmo tamanho que unknown_absorbances.")
        for idx, raw_a in enumerate(unknown_absorbances):
            a_unk = float(raw_a)
            if not math.isfinite(a_unk):
                raise ValueError(f"unknown_absorbances[{idx}] deve ser finito.")
            label = str(unknown_labels[idx]) if unknown_labels is not None else f"Amostra {idx + 1}"
            if abs(slope) <= 1e-30:
                c_hat = None
                c_unc = None
                in_range = False
            else:
                c_hat = (a_unk - intercept) / slope
                in_range = c_min <= c_hat <= c_max
                if s_yx is not None and s_xx > 1e-30:
                    if include_intercept:
                        leverage = 1.0 + (1.0 / n) + ((c_hat - c_mean) ** 2) / s_xx
                    else:
                        leverage = 1.0 + (c_hat * c_hat) / s_xx
                    c_unc = (s_yx / abs(slope)) * math.sqrt(max(0.0, leverage))
                else:
                    c_unc = None
            predictions.append(
                {
                    "label": label,
                    "absorbance_au": _finite_or_none(a_unk),
                    "concentration": _finite_or_none(c_hat),
                    "uncertainty": _finite_or_none(c_unc),
                    "in_calibration_range": in_range,
                }
            )

    eps_unit = f"({concentration_unit})⁻¹·cm⁻¹"
    return {
        "slope": _finite_or_none(slope),
        "intercept": _finite_or_none(intercept),
        "molar_absorptivity": _finite_or_none(eps),
        "molar_absorptivity_std_error": _finite_or_none(eps_se),
        "slope_std_error": _finite_or_none(slope_se),
        "intercept_std_error": _finite_or_none(intercept_se),
        "r_squared": _finite_or_none(r_squared),
        "rmse_au": _finite_or_none(rmse_au),
        "residual_std_error_au": _finite_or_none(s_yx),
        "lod": _finite_or_none(lod),
        "loq": _finite_or_none(loq),
        "include_intercept": bool(include_intercept),
        "has_saturated_standards": bool(np.any(a_ord >= saturation_threshold_au)),
        "path_length_cm": float(path_length_cm),
        "wavelength_nm": _finite_or_none(wavelength_nm),
        "n_points": n,
        "n_masked_excluded": n_masked_excluded,
        "calibration_range": [c_min, c_max],
        "fit_curve": {
            "concentration": [float(x) for x in c_ord],
            "absorbance_au": [float(x) for x in a_ord],
            "absorbance_fit_au": [_finite_or_none(x) for x in a_fit],
            "residuals_au": [_finite_or_none(x) for x in residuals],
        },
        "predictions": predictions,
        "units": {
            "concentration": concentration_unit,
            "absorbance": "AU",
            "path_length": "cm",
            "wavelength": "nm",
            "molar_absorptivity": eps_unit,
            "lod": concentration_unit,
            "loq": concentration_unit,
        },
    }
