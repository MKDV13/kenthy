"""Pure scientific analysis routines for DC I×V and OPV characterization.

Maintains strict numerical parity with standard linear ohmic regression,
semi-log rectification, Savitzky-Golay differential conductance, cyclic
hysteresis integration, and 4th-quadrant OPV parameter extraction.
All returned scalars are strictly finite floats or ``None`` (never NaN/Inf).
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from engine.plugins.iv_dc.parser import classify_sweep

if TYPE_CHECKING:
    import numpy as np

AM15G_IRRADIANCE_MW_CM2 = 100.0

AREA_UNITS_TO_CM2: dict[str, float] = {
    "cm²": 1.0,
    "cm2": 1.0,
    "mm²": 1e-2,
    "mm2": 1e-2,
    "m²": 1e4,
    "m2": 1e4,
}

IRRADIANCE_UNITS_TO_MW_CM2: dict[str, float] = {
    "mW/cm²": 1.0,
    "mW/cm2": 1.0,
    "W/m²": 0.1,
    "W/m2": 0.1,
    "W/cm²": 1e3,
    "W/cm2": 1e3,
}

J_UNITS_TO_MA_CM2: dict[str, float] = {
    "mA/cm²": 1.0,
    "mA/cm2": 1.0,
    "A/cm²": 1e3,
    "A/cm2": 1e3,
    "µA/cm²": 1e-3,
    "uA/cm2": 1e-3,
    "uA/cm²": 1e-3,
    "μA/cm²": 1e-3,
    "μA/cm2": 1e-3,
    "A/m²": 0.1,
    "A/m2": 0.1,
}


def _finite_or_none(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    cls = type(value)
    if cls.__module__ == "numpy" and cls.__name__ == "bool_":
        return None
    fval = float(value)
    return fval if math.isfinite(fval) else None


def _trapezoid_integral(y: np.ndarray, x: np.ndarray) -> float:
    import numpy as np  # noqa: PLC0415

    fn = getattr(np, "trapezoid", None)
    if fn is not None:
        return float(fn(y, x))
    return float(np.trapz(y, x))


def convert_area_to_cm2(value: float, unit: str = "cm²") -> float:
    area = float(value)
    if not math.isfinite(area) or area <= 0.0:
        raise ValueError("A área ativa deve ser um número positivo e finito.")
    key = str(unit or "").strip()
    if key not in AREA_UNITS_TO_CM2:
        raise ValueError(f"Unidade de área desconhecida: '{unit}'.")
    return area * AREA_UNITS_TO_CM2[key]


def convert_irradiance_to_mw_cm2(value: float, unit: str = "mW/cm²") -> float:
    irr = float(value)
    if not math.isfinite(irr) or irr <= 0.0:
        raise ValueError("A irradiância incidente deve ser um número positivo e finito.")
    key = str(unit or "").strip()
    if key not in IRRADIANCE_UNITS_TO_MW_CM2:
        raise ValueError(f"Unidade de irradiância desconhecida: '{unit}'.")
    return irr * IRRADIANCE_UNITS_TO_MW_CM2[key]


def _apply_filters(
    v: np.ndarray,
    y: np.ndarray,
    *,
    outlier_mask: np.ndarray | None = None,
    sweep_sign: np.ndarray | None = None,
    v_min: float | None = None,
    v_max: float | None = None,
    branch: str = "all",
) -> tuple[np.ndarray, np.ndarray, int]:
    """Filter non-finite values, masked outliers, voltage window, and sweep branch."""
    import numpy as np  # noqa: PLC0415

    if v.shape != y.shape:
        raise ValueError("Vetores de tensão e corrente devem ter o mesmo comprimento.")

    mask = np.isfinite(v) & np.isfinite(y)
    n_masked_excluded = 0
    if outlier_mask is not None:
        if len(outlier_mask) != len(v):
            raise ValueError("A máscara de outliers deve ter o mesmo comprimento da série.")
        out_bool = np.asarray(outlier_mask, dtype=bool)
        n_masked_excluded = int(np.sum(mask & out_bool))
        mask = mask & (~out_bool)

    if v_min is not None:
        mask = mask & (v >= float(v_min))
    if v_max is not None:
        mask = mask & (v <= float(v_max))

    branch_norm = str(branch or "all").strip().lower()
    if sweep_sign is not None and len(sweep_sign) == len(v):
        if branch_norm == "forward":
            mask = mask & (np.asarray(sweep_sign, dtype=float) > 0)
        elif branch_norm == "reverse":
            mask = mask & (np.asarray(sweep_sign, dtype=float) < 0)

    return v[mask], y[mask], n_masked_excluded


def fit_ohmic_regime(
    v: np.ndarray | list[float],
    i: np.ndarray | list[float],
    *,
    outlier_mask: np.ndarray | list[bool] | None = None,
    sweep_sign: np.ndarray | list[float] | None = None,
    v_min: float | None = None,
    v_max: float | None = None,
    branch: str = "all",
    include_intercept: bool = True,
    geom_factor: float | None = 5.1,
    thickness_cm: float | None = None,
    area_cm2: float | None = None,
) -> dict[str, Any]:
    """Fit linear ohmic model ``I = G·V + b`` honoring outlier mask and voltage window."""
    import numpy as np  # noqa: PLC0415

    v_arr = np.asarray(v, dtype=float)
    i_arr = np.asarray(i, dtype=float)
    out_arr = np.asarray(outlier_mask, dtype=bool) if outlier_mask is not None else None
    sign_arr = np.asarray(sweep_sign, dtype=float) if sweep_sign is not None else None

    v_ok, i_ok, n_masked = _apply_filters(
        v_arr,
        i_arr,
        outlier_mask=out_arr,
        sweep_sign=sign_arr,
        v_min=v_min,
        v_max=v_max,
        branch=branch,
    )
    if len(v_ok) < 2 or float(np.ptp(v_ok)) <= 1e-15:
        raise ValueError("São necessários pelo menos 2 pontos ativos com ΔV > 0 para o ajuste ôhmico.")

    order = np.argsort(v_ok)
    v_ord = v_ok[order]
    i_ord = i_ok[order]

    if include_intercept:
        slope, intercept = np.polyfit(v_ord, i_ord, 1)
        slope = float(slope)
        intercept = float(intercept)
    else:
        denom = float(np.sum(v_ord**2))
        if denom <= 1e-30:
            raise ValueError("Tensão nula em todos os pontos; ajuste pela origem indisponível.")
        slope = float(np.sum(v_ord * i_ord) / denom)
        intercept = 0.0

    i_fit = intercept + slope * v_ord
    residuals = i_ord - i_fit
    ss_res = float(np.sum(residuals**2))
    ss_tot = float(np.sum((i_ord - float(np.mean(i_ord))) ** 2))
    if ss_tot > 0.0:
        r2 = 1.0 - (ss_res / ss_tot)
    else:
        r2 = 1.0 if ss_res <= 1e-30 else 0.0

    rmse_a = float(np.sqrt(np.mean(residuals**2)))
    scale_i = max(1e-15, float(np.max(np.abs(i_ord))))
    idx_max = int(np.argmax(np.abs(residuals)))
    non_lin_pct = float((rmse_a / scale_i) * 100.0)
    r_ohms = (1.0 / slope) if (math.isfinite(slope) and abs(slope) > 1e-30) else None

    k_eff: float | None = None
    sigma_sm: float | None = None
    if thickness_cm is not None and area_cm2 is not None and thickness_cm > 0 and area_cm2 > 0:
        k_eff = (float(thickness_cm) / float(area_cm2)) * 100.0
        sigma_sm = k_eff * slope
    elif geom_factor is not None and float(geom_factor) > 0:
        k_eff = float(geom_factor)
        sigma_sm = k_eff * slope

    sigma_s_cm = (sigma_sm / 100.0) if sigma_sm is not None else None
    rho_ohm_m = (1.0 / sigma_sm) if (sigma_sm is not None and abs(sigma_sm) > 1e-30) else None
    rho_ohm_cm = (rho_ohm_m * 100.0) if rho_ohm_m is not None else None

    return {
        "slope_a_per_v": _finite_or_none(slope),
        "conductance_s": _finite_or_none(slope),
        "intercept_a": _finite_or_none(intercept),
        "r_ohms": _finite_or_none(r_ohms),
        "r2": _finite_or_none(r2),
        "rmse_a": _finite_or_none(rmse_a),
        "max_abs_residual_a": _finite_or_none(abs(residuals[idx_max])),
        "v_max_residual_v": _finite_or_none(v_ord[idx_max]),
        "non_linearity_pct": _finite_or_none(non_lin_pct),
        "sigma_sm": _finite_or_none(sigma_sm),
        "sigma_s_cm": _finite_or_none(sigma_s_cm),
        "resistivity_ohm_m": _finite_or_none(rho_ohm_m),
        "resistivity_ohm_cm": _finite_or_none(rho_ohm_cm),
        "effective_geom_factor_m_inv": _finite_or_none(k_eff),
        "include_intercept": bool(include_intercept),
        "n_points": int(len(v_ord)),
        "n_masked_excluded": int(n_masked),
        "v_min_used": _finite_or_none(v_ord[0]),
        "v_max_used": _finite_or_none(v_ord[-1]),
        "fit_curve": {
            "voltage_v": [float(x) for x in v_ord],
            "current_fit_a": [float(x) for x in i_fit],
            "residuals_a": [float(x) for x in residuals],
        },
    }


def compute_linear_residuals(
    v: np.ndarray | list[float],
    i: np.ndarray | list[float],
    *,
    outlier_mask: np.ndarray | list[bool] | None = None,
    sweep_sign: np.ndarray | list[float] | None = None,
    v_min: float | None = None,
    v_max: float | None = None,
    branch: str = "all",
    include_intercept: bool = True,
    geom_factor: float | None = None,
    thickness_cm: float | None = None,
    area_cm2: float | None = None,
) -> dict[str, Any]:
    """Compute residuals ``ΔI = I - I_linear`` relative to the linear ohmic fit."""
    import numpy as np  # noqa: PLC0415

    v_arr = np.asarray(v, dtype=float)
    i_arr = np.asarray(i, dtype=float)
    out_arr = np.asarray(outlier_mask, dtype=bool) if outlier_mask is not None else None
    sign_arr = np.asarray(sweep_sign, dtype=float) if sweep_sign is not None else None

    v_ok, i_ok, _ = _apply_filters(
        v_arr,
        i_arr,
        outlier_mask=out_arr,
        sweep_sign=sign_arr,
        v_min=v_min,
        v_max=v_max,
        branch=branch,
    )
    if len(v_ok) < 2 or float(np.ptp(v_ok)) <= 1e-15:
        raise ValueError(
            "São necessários pelo menos 2 pontos distintos de tensão para o resíduo linear."
        )

    fit = fit_ohmic_regime(
        v_arr,
        i_arr,
        outlier_mask=out_arr,
        sweep_sign=sign_arr,
        v_min=v_min,
        v_max=v_max,
        branch=branch,
        include_intercept=include_intercept,
        geom_factor=geom_factor,
        thickness_cm=thickness_cm,
        area_cm2=area_cm2,
    )

    order = np.argsort(v_ok)
    v_ord = v_ok[order]
    i_ord = i_ok[order]
    i_fit = np.asarray(fit["fit_curve"]["current_fit_a"], dtype=float)
    residuals = i_ord - i_fit
    scale_i = max(1e-15, float(np.max(np.abs(i_ord))))
    residuals_rel_pct = (residuals / scale_i) * 100.0
    rmse_a = float(np.sqrt(np.mean(residuals**2)))
    idx_max = int(np.argmax(np.abs(residuals)))
    non_lin_pct = float((rmse_a / scale_i) * 100.0)
    mean_res = float(np.mean(residuals))
    std_res = float(np.std(residuals, ddof=0))

    return {
        "voltage_v": [float(x) for x in v_ord],
        "current_a": [float(x) for x in i_ord],
        "current_fit_a": [float(x) for x in i_fit],
        "residuals_a": [float(x) for x in residuals],
        "residuals_rel_pct": [float(x) for x in residuals_rel_pct],
        "rmse_a": _finite_or_none(rmse_a),
        "max_abs_residual_a": _finite_or_none(abs(residuals[idx_max])),
        "v_max_residual_v": _finite_or_none(v_ord[idx_max]),
        "non_linearity_pct": _finite_or_none(non_lin_pct),
        "mean_residual_a": _finite_or_none(mean_res),
        "std_residual_a": _finite_or_none(std_res),
        "include_intercept": bool(include_intercept),
        "n_points": int(len(v_ord)),
        "n_masked_excluded": int(fit["n_masked_excluded"]),
        "fit": fit,
    }


def prepare_semilog(
    v: np.ndarray | list[float],
    i: np.ndarray | list[float],
    *,
    outlier_mask: np.ndarray | list[bool] | None = None,
    floor_abs: float = 1e-18,
) -> dict[str, Any]:
    """Prepare ``(V, |I|, log10|I|)`` safely for logarithmic plotting."""
    import numpy as np  # noqa: PLC0415

    v_arr = np.asarray(v, dtype=float)
    i_arr = np.asarray(i, dtype=float)
    out_arr = np.asarray(outlier_mask, dtype=bool) if outlier_mask is not None else np.zeros(len(v_arr), dtype=bool)
    if len(out_arr) != len(v_arr) or len(i_arr) != len(v_arr):
        raise ValueError("Vetores de tensão, corrente e máscara devem ter o mesmo comprimento.")

    abs_i = np.abs(i_arr)
    valid = np.isfinite(v_arr) & np.isfinite(i_arr) & (~out_arr) & (abs_i > float(floor_abs))
    v_ok = v_arr[valid]
    abs_ok = abs_i[valid]
    log_ok = np.log10(abs_ok)
    return {
        "voltage_v": [float(x) for x in v_ok],
        "abs_current_a": [float(x) for x in abs_ok],
        "log10_abs_current": [float(x) for x in log_ok],
        "n_discarded": int(len(v_arr) - int(np.sum(valid))),
    }


def compute_rectification_ratio(
    v: np.ndarray | list[float],
    i: np.ndarray | list[float],
    v0: float,
    *,
    outlier_mask: np.ndarray | list[bool] | None = None,
    floor_current: float = 1e-18,
) -> dict[str, Any]:
    """Compute rectification ratio ``RR = |I(+V0)| / |I(-V0)|`` via sorted interpolation."""
    import numpy as np  # noqa: PLC0415
    import pandas as pd  # noqa: PLC0415

    v0_val = float(v0)
    if not math.isfinite(v0_val) or v0_val <= 0.0:
        raise ValueError("A tensão de referência V0 deve ser positiva (> 0 V).")

    v_ok, i_ok, _ = _apply_filters(
        np.asarray(v, dtype=float),
        np.asarray(i, dtype=float),
        outlier_mask=np.asarray(outlier_mask, dtype=bool) if outlier_mask is not None else None,
    )
    if len(v_ok) < 2:
        raise ValueError("São necessários pelo menos 2 pontos válidos para calcular a retificação.")

    v_clean = np.where(v_ok == 0.0, 0.0, v_ok)
    v_round = np.round(v_clean, 6)
    v_round = np.where(v_round == 0.0, 0.0, v_round)
    df_ord = (
        pd.DataFrame({"V": v_round, "I": i_ok})
        .groupby("V", as_index=False)["I"]
        .mean()
        .sort_values("V")
    )
    v_u = df_ord["V"].to_numpy(dtype=float)
    i_u = df_ord["I"].to_numpy(dtype=float)

    if float(v_u[0]) > -v0_val or float(v_u[-1]) < v0_val:
        return {
            "available": False,
            "v0_v": v0_val,
            "i_pos_a": None,
            "i_neg_a": None,
            "ratio": None,
            "log10_ratio": None,
            "is_infinite": False,
            "reason": f"A faixa ({float(v_u[0]):.3g} a {float(v_u[-1]):.3g} V) não cobre ±{v0_val:.3g} V.",
        }

    i_pos = float(np.interp(v0_val, v_u, i_u))
    i_neg = float(np.interp(-v0_val, v_u, i_u))
    abs_pos = abs(i_pos)
    abs_neg = abs(i_neg)
    if abs_neg <= float(floor_current):
        is_inf = abs_pos > float(floor_current)
        return {
            "available": True,
            "v0_v": v0_val,
            "i_pos_a": _finite_or_none(i_pos),
            "i_neg_a": _finite_or_none(i_neg),
            "ratio": None,
            "log10_ratio": None,
            "is_infinite": bool(is_inf),
            "reason": "Corrente reversa nula (RR → ∞)." if is_inf else "Correntes nulas em ±V0.",
        }

    ratio = abs_pos / abs_neg
    log10_rr = math.log10(ratio) if ratio > 0.0 else None
    return {
        "available": True,
        "v0_v": v0_val,
        "i_pos_a": _finite_or_none(i_pos),
        "i_neg_a": _finite_or_none(i_neg),
        "ratio": _finite_or_none(ratio),
        "log10_ratio": _finite_or_none(log10_rr),
        "is_infinite": False,
        "reason": "",
    }


def compute_differential_conductance(
    v: np.ndarray | list[float],
    i: np.ndarray | list[float],
    *,
    outlier_mask: np.ndarray | list[bool] | None = None,
    smooth_window: int = 0,
    poly_order: int = 2,
    floor_g: float = 1e-18,
) -> dict[str, Any]:
    """Compute differential conductance ``dI/dV`` (S) and differential resistance (Ω)."""
    import numpy as np  # noqa: PLC0415
    import pandas as pd  # noqa: PLC0415

    v_ok, i_ok, _ = _apply_filters(
        np.asarray(v, dtype=float),
        np.asarray(i, dtype=float),
        outlier_mask=np.asarray(outlier_mask, dtype=bool) if outlier_mask is not None else None,
    )
    if len(v_ok) < 3:
        raise ValueError("São necessários pelo menos 3 pontos válidos para calcular dI/dV.")

    df_ord = (
        pd.DataFrame({"V": np.round(v_ok, 6), "I": i_ok})
        .groupby("V", as_index=False)["I"]
        .mean()
        .sort_values("V")
    )
    if len(df_ord) < 3 or float(np.ptp(df_ord["V"])) <= 1e-15:
        raise ValueError("São necessários pelo menos 3 valores distintos de tensão para dI/dV.")

    v_u = df_ord["V"].to_numpy(dtype=float)
    i_u = df_ord["I"].to_numpy(dtype=float)
    window_used = 0
    i_proc = i_u.copy()
    if int(smooth_window) >= 5 and len(i_u) >= 5:
        win = min(int(smooth_window), len(i_u))
        if win % 2 == 0:
            win -= 1
        ord_eff = min(int(poly_order), win - 1)
        if win >= 5 and ord_eff >= 1 and win > ord_eff:
            from scipy.signal import savgol_filter  # noqa: PLC0415

            i_proc = savgol_filter(i_u, window_length=win, polyorder=ord_eff)
            window_used = win

    g_diff = np.gradient(i_proc, v_u)
    with np.errstate(divide="ignore", invalid="ignore"):
        r_diff = np.where(np.isfinite(g_diff) & (np.abs(g_diff) > float(floor_g)), 1.0 / g_diff, np.nan)
    g_fin = g_diff[np.isfinite(g_diff)]
    r_fin = r_diff[np.isfinite(r_diff)]
    if len(g_fin) > 0:
        valid_idxs = np.flatnonzero(np.isfinite(g_diff))
        idx_max = int(valid_idxs[int(np.argmax(g_diff[np.isfinite(g_diff)]))])
        g_mean = float(np.mean(g_fin))
        g_median = float(np.median(g_fin))
        g_max = float(g_diff[idx_max])
        g_min = float(np.min(g_fin))
        v_g_max = float(v_u[idx_max])
    else:
        g_mean = g_median = g_max = g_min = v_g_max = None

    return {
        "voltage_v": [float(x) for x in v_u],
        "current_a": [float(x) for x in i_u],
        "current_smoothed_a": [float(x) for x in i_proc],
        "g_diff_s": [_finite_or_none(x) for x in g_diff],
        "r_diff_ohm": [_finite_or_none(x) for x in r_diff],
        "smooth_window_used": int(window_used),
        "g_diff_mean_s": _finite_or_none(g_mean),
        "g_diff_median_s": _finite_or_none(g_median),
        "g_diff_max_s": _finite_or_none(g_max),
        "g_diff_min_s": _finite_or_none(g_min),
        "v_g_diff_max_v": _finite_or_none(v_g_max),
        "r_diff_median_ohm": _finite_or_none(np.median(r_fin)) if len(r_fin) > 0 else None,
        "n_points": int(len(v_u)),
    }


def analyze_hysteresis_on_grid(
    v_grid: np.ndarray | list[float],
    i_forward: np.ndarray | list[float],
    i_reverse: np.ndarray | list[float],
    *,
    area_cm2: float | None = None,
) -> dict[str, Any]:
    """Quantify electrical hysteresis between forward and reverse branches on a common grid."""
    import numpy as np  # noqa: PLC0415

    v_arr = np.asarray(v_grid, dtype=float)
    fwd = np.asarray(i_forward, dtype=float)
    rev = np.asarray(i_reverse, dtype=float)
    if len(v_arr) < 2 or len(fwd) != len(v_arr) or len(rev) != len(v_arr):
        raise ValueError("Grade de tensão e ramos Ida/Volta devem ter o mesmo tamanho (>= 2).")

    finite = np.isfinite(v_arr) & np.isfinite(fwd) & np.isfinite(rev)
    if int(np.sum(finite)) < 2:
        raise ValueError("São necessários pelo menos 2 pontos finitos para quantificar a histerese.")

    order = np.argsort(v_arr[finite])
    v_ord = v_arr[finite][order]
    fwd_ord = fwd[finite][order]
    rev_ord = rev[finite][order]
    diff = fwd_ord - rev_ord
    diff_abs = np.abs(diff)

    area_abs_w = _trapezoid_integral(diff_abs, v_ord)
    area_signed_w = _trapezoid_integral(diff, v_ord)
    idx_max = int(np.argmax(diff_abs))
    max_open_a = float(diff_abs[idx_max])
    v_max_open = float(v_ord[idx_max])

    peak_i = max(1e-15, float(np.max(np.abs(np.concatenate([fwd_ord, rev_ord])))))
    max_dev_pct = float(max_open_a / peak_i * 100.0)
    span_v = float(v_ord[-1] - v_ord[0])
    envelope = max(1e-15, peak_i * span_v) if span_v > 0.0 else 1e-15
    norm_hist_pct = float(area_abs_w / envelope * 100.0)

    area_w_cm2: float | None = None
    open_a_cm2: float | None = None
    if area_cm2 is not None and math.isfinite(float(area_cm2)) and float(area_cm2) > 0.0:
        a = float(area_cm2)
        area_w_cm2 = area_abs_w / a
        open_a_cm2 = max_open_a / a

    return {
        "available": True,
        "area_histerese_w": _finite_or_none(area_abs_w),
        "area_histerese_signed_w": _finite_or_none(area_signed_w),
        "max_opening_a": _finite_or_none(max_open_a),
        "v_max_opening_v": _finite_or_none(v_max_open),
        "max_deviation_pct": _finite_or_none(max_dev_pct),
        "normalized_hysteresis_pct": _finite_or_none(norm_hist_pct),
        "area_histerese_w_cm2": _finite_or_none(area_w_cm2),
        "max_opening_a_cm2": _finite_or_none(open_a_cm2),
        "v_grid_v": [float(x) for x in v_ord],
        "i_forward_a": [float(x) for x in fwd_ord],
        "i_reverse_a": [float(x) for x in rev_ord],
        "delta_i_a": [float(x) for x in diff],
    }


def analyze_hysteresis(
    v: np.ndarray | list[float],
    i: np.ndarray | list[float],
    sweep_sign: np.ndarray | list[float] | None = None,
    *,
    outlier_mask: np.ndarray | list[bool] | None = None,
    area_cm2: float | None = None,
    n_grid: int = 101,
) -> dict[str, Any]:
    """Separate forward/reverse branches, interpolate on overlap grid, and quantify hysteresis."""
    import numpy as np  # noqa: PLC0415
    import pandas as pd  # noqa: PLC0415

    v_arr = np.asarray(v, dtype=float)
    i_arr = np.asarray(i, dtype=float)
    out_arr = np.asarray(outlier_mask, dtype=bool) if outlier_mask is not None else np.zeros(len(v_arr), dtype=bool)
    signs = (
        np.asarray(sweep_sign, dtype=float)
        if sweep_sign is not None and len(sweep_sign) == len(v_arr)
        else np.asarray(classify_sweep(v_arr)["sweep_sign"], dtype=float)
    )

    valid = np.isfinite(v_arr) & np.isfinite(i_arr) & (~out_arr)
    v_f = v_arr[valid]
    i_f = i_arr[valid]
    s_f = signs[valid]
    fwd_mask = s_f > 0
    rev_mask = s_f < 0
    if int(np.sum(fwd_mask)) < 2 or int(np.sum(rev_mask)) < 2:
        return {
            "available": False,
            "reason": "Curva unidirecional (sem ramos de ida e volta).",
            "area_histerese_w": None,
            "area_histerese_signed_w": None,
            "max_opening_a": None,
            "v_max_opening_v": None,
            "max_deviation_pct": None,
            "normalized_hysteresis_pct": None,
            "area_histerese_w_cm2": None,
            "max_opening_a_cm2": None,
            "v_grid_v": [],
            "i_forward_a": [],
            "i_reverse_a": [],
            "delta_i_a": [],
        }

    def _grouped(vs: np.ndarray, currs: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        v_r = np.round(np.where(vs == 0.0, 0.0, vs), 6)
        v_r = np.where(v_r == 0.0, 0.0, v_r)
        grp = pd.DataFrame({"V": v_r, "I": currs}).groupby("V", as_index=False)["I"].mean().sort_values("V")
        return grp["V"].to_numpy(dtype=float), grp["I"].to_numpy(dtype=float)

    vf, ifwd = _grouped(v_f[fwd_mask], i_f[fwd_mask])
    vr, irev = _grouped(v_f[rev_mask], i_f[rev_mask])
    ov_min = max(float(vf[0]), float(vr[0]))
    ov_max = min(float(vf[-1]), float(vr[-1]))
    if len(vf) < 2 or len(vr) < 2 or ov_max <= ov_min:
        return {
            "available": False,
            "reason": "Ramos de ida e volta não possuem sobreposição em tensão.",
            "area_histerese_w": None,
            "area_histerese_signed_w": None,
            "max_opening_a": None,
            "v_max_opening_v": None,
            "max_deviation_pct": None,
            "normalized_hysteresis_pct": None,
            "area_histerese_w_cm2": None,
            "max_opening_a_cm2": None,
            "v_grid_v": [],
            "i_forward_a": [],
            "i_reverse_a": [],
            "delta_i_a": [],
        }

    v_grid = np.linspace(ov_min, ov_max, max(21, int(n_grid)))
    i_fwd_grid = np.interp(v_grid, vf, ifwd)
    i_rev_grid = np.interp(v_grid, vr, irev)
    return analyze_hysteresis_on_grid(v_grid, i_fwd_grid, i_rev_grid, area_cm2=area_cm2)


def _estimate_local_resistance_ohm_cm2(
    v_ord: np.ndarray, j_ma_cm2: np.ndarray, v_target: float
) -> float | None:
    import numpy as np  # noqa: PLC0415

    if len(v_ord) < 2 or not math.isfinite(v_target):
        return None

    idx_ord = np.argsort(np.abs(v_ord - v_target))
    sel = np.sort(idx_ord[: min(4, len(v_ord))])
    v_loc = v_ord[sel]
    j_loc = j_ma_cm2[sel]

    slope = math.nan
    if len(np.unique(v_loc)) >= 2 and float(np.ptp(v_loc)) > 1e-12:
        slope_fit, _ = np.polyfit(v_loc, j_loc, 1)
        slope = float(slope_fit)

    if not math.isfinite(slope) or slope <= 1e-12:
        idx_dir = int(np.searchsorted(v_ord, v_target))
        i0 = max(0, min(len(v_ord) - 2, idx_dir - 1))
        dv = float(v_ord[i0 + 1] - v_ord[i0])
        if dv > 1e-12:
            slope = float((j_ma_cm2[i0 + 1] - j_ma_cm2[i0]) / dv)

    if not math.isfinite(slope) or slope <= 1e-12:
        return None
    return _finite_or_none(1000.0 / slope)


def _collapse_cyclic_jv(v_ok: np.ndarray, j_ok: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    import numpy as np  # noqa: PLC0415
    import pandas as pd  # noqa: PLC0415

    dv_ok = np.diff(v_ok)
    is_cyclic = bool(np.any(dv_ok > 1e-12) and np.any(dv_ok < -1e-12))
    if is_cyclic:
        signs = np.asarray(classify_sweep(v_ok)["sweep_sign"], dtype=int)
        df_fwd = (
            pd.DataFrame({"V": v_ok[signs > 0], "J": j_ok[signs > 0]})
            .assign(V_round=lambda d: d["V"].round(6))
            .groupby("V_round", as_index=False)[["V", "J"]]
            .mean()
            .sort_values("V")
            .reset_index(drop=True)
        )
        df_rev = (
            pd.DataFrame({"V": v_ok[signs < 0], "J": j_ok[signs < 0]})
            .assign(V_round=lambda d: d["V"].round(6))
            .groupby("V_round", as_index=False)[["V", "J"]]
            .mean()
            .sort_values("V")
            .reset_index(drop=True)
        )
        if len(df_fwd) >= 2 and len(df_rev) >= 2:
            vi = df_fwd["V"].to_numpy(dtype=float)
            ji = df_fwd["J"].to_numpy(dtype=float)
            vv = df_rev["V"].to_numpy(dtype=float)
            jv = df_rev["J"].to_numpy(dtype=float)
            ov_min = max(float(vi[0]), float(vv[0]))
            ov_max = min(float(vi[-1]), float(vv[-1]))
            if ov_max > ov_min:
                jv_interp = np.interp(vi, vv, jv)
                inside = (vi >= ov_min - 1e-9) & (vi <= ov_max + 1e-9)
                return vi, np.where(inside, 0.5 * (ji + jv_interp), ji)

    df_grp = (
        pd.DataFrame({"V": v_ok, "J": j_ok})
        .assign(V_round=lambda d: d["V"].round(6))
        .groupby("V_round", as_index=False)[["V", "J"]]
        .mean()
        .sort_values("V")
        .reset_index(drop=True)
    )
    if len(df_grp) < 2:
        raise ValueError("São necessários pelo menos 2 pontos distintos de tensão para análise OPV.")
    return df_grp["V"].to_numpy(dtype=float), df_grp["J"].to_numpy(dtype=float)


def _find_q4_mpp(
    v_ord: np.ndarray, j_ord: np.ndarray, j_0: float, v_oc_v: float
) -> tuple[float, float, float]:
    import numpy as np  # noqa: PLC0415

    inside = (v_ord > 1e-12) & (v_ord < v_oc_v - 1e-12)
    v_q4 = np.concatenate(([0.0], v_ord[inside], [v_oc_v]))
    j_q4 = np.concatenate(([j_0], j_ord[inside], [0.0]))
    candidates: list[tuple[float, float, float]] = [
        (float(vq), float(jq), float(-vq * jq)) for vq, jq in zip(v_q4, j_q4, strict=True)
    ]
    for m in range(len(v_q4) - 1):
        vm, vn = float(v_q4[m]), float(v_q4[m + 1])
        jm, jn = float(j_q4[m]), float(j_q4[m + 1])
        dv = vn - vm
        if dv <= 1e-15:
            continue
        b = (jn - jm) / dv
        a = jm - b * vm
        if b > 1e-15:
            v_star = -a / (2.0 * b)
            if vm < v_star < vn:
                j_star = a + b * v_star
                candidates.append((float(v_star), float(j_star), float(-v_star * j_star)))
    return max(candidates, key=lambda item: item[2])


def extract_opv_parameters(
    v: np.ndarray | list[float],
    current_or_j: np.ndarray | list[float],
    *,
    outlier_mask: np.ndarray | list[bool] | None = None,
    sweep_sign: np.ndarray | list[float] | None = None,
    v_min: float | None = None,
    v_max: float | None = None,
    branch: str = "all",
    area_cm2: float | None = None,
    area_unit: str = "cm²",
    irradiance: float = AM15G_IRRADIANCE_MW_CM2,
    irradiance_unit: str = "mW/cm²",
    input_is_j: bool = False,
    input_j_unit: str = "mA/cm²",
    invert_current: bool = False,
    power_tol: float = 1e-9,
) -> dict[str, Any]:
    """Extract OPV metrics (Jsc, Voc, Vmp, Jmp, Pmax, FF, PCE, Rs, Rsh) in 4th-quadrant convention."""
    import numpy as np  # noqa: PLC0415

    irr_mw_cm2 = convert_irradiance_to_mw_cm2(irradiance, irradiance_unit)
    v_arr = np.asarray(v, dtype=float)
    y_arr = np.asarray(current_or_j, dtype=float)
    if v_arr.shape != y_arr.shape:
        raise ValueError("Os vetores de tensão e corrente/densidade devem ter o mesmo tamanho.")

    if input_is_j:
        j_unit_norm = str(input_j_unit or "").strip()
        if j_unit_norm not in J_UNITS_TO_MA_CM2:
            raise ValueError(f"Unidade de densidade de corrente desconhecida: '{input_j_unit}'.")
        area_conv = convert_area_to_cm2(area_cm2, area_unit) if area_cm2 is not None else None
        j_raw = y_arr * J_UNITS_TO_MA_CM2[j_unit_norm]
    else:
        if area_cm2 is None:
            raise ValueError("Informe `area_cm2` quando a entrada estiver em corrente (A).")
        area_conv = convert_area_to_cm2(area_cm2, area_unit)
        j_raw = (y_arr / area_conv) * 1e3

    if invert_current:
        j_raw = -j_raw

    v_ok, j_ok, n_masked = _apply_filters(
        v_arr,
        j_raw,
        outlier_mask=np.asarray(outlier_mask, dtype=bool) if outlier_mask is not None else None,
        sweep_sign=np.asarray(sweep_sign, dtype=float) if sweep_sign is not None else None,
        v_min=v_min,
        v_max=v_max,
        branch=branch,
    )
    if len(v_ok) < 2:
        raise ValueError("São necessários pelo menos 2 pontos válidos para análise fotovoltaica.")

    v_ord, j_ord = _collapse_cyclic_jv(v_ok, j_ok)
    power_mw_cm2 = -v_ord * j_ord
    crossed_v0 = bool(v_ord[0] <= 0.0 <= v_ord[-1])
    j_0 = float(np.interp(0.0, v_ord, j_ord)) if crossed_v0 else math.nan

    if crossed_v0:
        pos_mask = v_ord > 1e-12
        v_pos = np.concatenate(([0.0], v_ord[pos_mask]))
        j_pos = np.concatenate(([j_0], j_ord[pos_mask]))
    else:
        pos_mask = v_ord > 0.0
        v_pos = v_ord[pos_mask]
        j_pos = j_ord[pos_mask]

    v_oc_v: float | None = None
    crossed_j0 = False
    for k in range(len(v_pos) - 1):
        jk, jn = float(j_pos[k]), float(j_pos[k + 1])
        vk, vn = float(v_pos[k]), float(v_pos[k + 1])
        if jk < -1e-12 and jn >= 0.0 and (jn - jk) > 1e-15:
            cand = vk - jk * (vn - vk) / (jn - jk)
            if cand > 0.0:
                v_oc_v = float(cand)
                crossed_j0 = True
                break

    j_sc: float | None = None
    if crossed_v0:
        if j_0 < -1e-12:
            j_sc = abs(j_0)
        elif abs(j_0) <= 1e-12:
            j_sc = 0.0

    r_sh = _estimate_local_resistance_ohm_cm2(v_ord, j_ord, 0.0) if crossed_v0 else None
    valid_pv = False
    v_mp = j_mp = j_mp_signed = p_max = ff = ff_pct = pce_pct = r_s = None
    has_power = (
        False
        if (crossed_v0 and j_0 >= -1e-12)
        else bool(np.any((v_ord > 0.0) & (j_ord < 0.0) & (power_mw_cm2 > float(power_tol))))
    )

    if crossed_v0 and j_0 < -1e-12 and crossed_j0 and v_oc_v is not None and v_oc_v > 0.0:
        v_best, j_best, p_best = _find_q4_mpp(v_ord, j_ord, j_0, v_oc_v)
        if p_best > float(power_tol) and j_sc is not None and j_sc > 0.0:
            has_power = True
            valid_pv = True
            v_mp = float(v_best)
            j_mp_signed = float(j_best)
            j_mp = abs(float(j_best))
            p_max = float(p_best)
            ff = p_max / (v_oc_v * j_sc)
            ff_pct = ff * 100.0
            pce_pct = (p_max / irr_mw_cm2) * 100.0
            r_s = _estimate_local_resistance_ohm_cm2(v_ord, j_ord, v_oc_v)

    if not valid_pv and crossed_v0 and not has_power:
        j_sc = None
        v_oc_v = None
        crossed_j0 = False

    if valid_pv:
        condition = "Iluminada (PV)"
        reason = ""
    elif not crossed_v0:
        condition = "Parcial / Incompleta"
        reason = "Janela de tensão não inclui V = 0 V (Jsc indisponível)."
    elif not has_power:
        condition = "Escuro / Sem geração"
        reason = "Sem geração de potência no 4º quadrante (escuro ou polaridade invertida)."
    else:
        condition = "Parcial / Incompleta"
        reason = "Curva não cruzou J = 0 para V > 0 (Voc e FF indisponíveis)."

    q4_v: list[float] = []
    q4_p: list[float] = []
    if valid_pv and v_oc_v is not None and v_mp is not None and p_max is not None:
        mq4 = (v_ord >= 0.0) & (v_ord <= v_oc_v)
        vq = v_ord[mq4]
        pq = np.clip(power_mw_cm2[mq4], 0.0, None)
        if len(vq) == 0 or vq[0] > 1e-12:
            vq = np.concatenate(([0.0], vq))
            pq = np.concatenate(([0.0], pq))
        if vq[-1] < v_oc_v - 1e-12:
            vq = np.concatenate((vq, [v_oc_v]))
            pq = np.concatenate((pq, [0.0]))
        if not np.any(np.abs(vq - v_mp) <= 1e-9):
            pos = int(np.searchsorted(vq, v_mp))
            vq = np.insert(vq, pos, v_mp)
            pq = np.insert(pq, pos, p_max)
        q4_v = [float(x) for x in vq]
        q4_p = [float(x) for x in pq]

    return {
        "valid_pv": valid_pv,
        "has_generated_power": has_power,
        "crossed_v0": crossed_v0,
        "crossed_j0": crossed_j0,
        "condition": condition,
        "reason": reason,
        "n_masked_excluded": int(n_masked),
        "metrics": {
            "j_0_ma_cm2": _finite_or_none(j_0),
            "j_sc_ma_cm2": _finite_or_none(j_sc),
            "v_oc_v": _finite_or_none(v_oc_v),
            "v_mp_v": _finite_or_none(v_mp),
            "j_mp_ma_cm2": _finite_or_none(j_mp),
            "j_mp_signed_ma_cm2": _finite_or_none(j_mp_signed),
            "p_max_mw_cm2": _finite_or_none(p_max),
            "ff_fraction": _finite_or_none(ff),
            "ff_pct": _finite_or_none(ff_pct),
            "pce_pct": _finite_or_none(pce_pct),
            "r_s_ohm_cm2": _finite_or_none(r_s),
            "r_sh_ohm_cm2": _finite_or_none(r_sh),
            "area_cm2": _finite_or_none(area_conv),
            "irradiance_mw_cm2": _finite_or_none(irr_mw_cm2),
        },
        "units": {
            "j_sc": "mA/cm²",
            "v_oc": "V",
            "v_mp": "V",
            "j_mp": "mA/cm²",
            "p_max": "mW/cm²",
            "ff": "%",
            "pce": "%",
            "r_s": "Ω·cm²",
            "r_sh": "Ω·cm²",
            "area": "cm²",
            "irradiance": "mW/cm²",
        },
        "curves": {
            "voltage_v": [float(x) for x in v_ord],
            "j_ma_cm2": [float(x) for x in j_ord],
            "power_mw_cm2": [float(x) for x in power_mw_cm2],
            "q4_voltage_v": q4_v,
            "q4_power_mw_cm2": q4_p,
        },
    }


_OPV_ROW_METRIC_KEYS = (
    "j_sc_ma_cm2",
    "v_oc_v",
    "v_mp_v",
    "j_mp_ma_cm2",
    "p_max_mw_cm2",
    "ff_pct",
    "pce_pct",
    "r_s_ohm_cm2",
    "r_sh_ohm_cm2",
    "area_cm2",
    "irradiance_mw_cm2",
)
_OPV_STAT_METRIC_KEYS = (
    "j_sc_ma_cm2",
    "v_oc_v",
    "v_mp_v",
    "j_mp_ma_cm2",
    "p_max_mw_cm2",
    "ff_pct",
    "pce_pct",
    "r_s_ohm_cm2",
    "r_sh_ohm_cm2",
)


def summarize_opv_comparison(entries: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Summarize multi-curve OPV results into ranking, champion, and aggregate statistics."""
    rows: list[dict[str, Any]] = []
    valid_rows: list[dict[str, Any]] = []
    n_valid_pv = 0
    n_dark = 0
    n_partial = 0
    n_failed = 0

    for pos, entry in enumerate(entries):
        idx = int(entry.get("index", pos))
        name = str(entry.get("name") or entry.get("label") or f"curva_{idx + 1}")
        dataset_id = entry.get("dataset_id")
        opv = entry.get("opv")
        error = entry.get("error")

        if error is not None or not isinstance(opv, Mapping):
            n_failed += 1
            row: dict[str, Any] = {
                "index": idx,
                "name": name,
                "dataset_id": dataset_id,
                "valid_pv": False,
                "condition": "Inválida / Insuficiente",
                "reason": str(error or "Análise OPV indisponível."),
            }
            for key in _OPV_ROW_METRIC_KEYS:
                row[key] = None
            rows.append(row)
            continue

        metrics_raw = opv.get("metrics") if isinstance(opv.get("metrics"), Mapping) else {}
        valid_pv = bool(opv.get("valid_pv", False))
        crossed_v0 = bool(opv.get("crossed_v0", False))
        has_power = bool(opv.get("has_generated_power", False))
        if valid_pv:
            n_valid_pv += 1
        elif crossed_v0 and not has_power:
            n_dark += 1
        else:
            n_partial += 1

        row = {
            "index": idx,
            "name": name,
            "dataset_id": dataset_id,
            "valid_pv": valid_pv,
            "condition": str(opv.get("condition") or ("Iluminada (PV)" if valid_pv else "Parcial / Incompleta")),
            "reason": str(opv.get("reason") or ""),
        }
        for key in _OPV_ROW_METRIC_KEYS:
            row[key] = _finite_or_none(metrics_raw.get(key))
        rows.append(row)
        if valid_pv:
            valid_rows.append(row)

    stats_by_metric: dict[str, dict[str, int | float | None]] = {}
    for key in _OPV_STAT_METRIC_KEYS:
        vals = [
            float(r[key])
            for r in valid_rows
            if r.get(key) is not None and math.isfinite(float(r[key]))
        ]
        if not vals:
            stats_by_metric[key] = {
                "n": 0,
                "mean": None,
                "std": None,
                "median": None,
                "min": None,
                "max": None,
            }
            continue
        stats_by_metric[key] = {
            "n": len(vals),
            "mean": _finite_or_none(statistics.fmean(vals)),
            "std": _finite_or_none(statistics.stdev(vals) if len(vals) >= 2 else 0.0),
            "median": _finite_or_none(statistics.median(vals)),
            "min": _finite_or_none(min(vals)),
            "max": _finite_or_none(max(vals)),
        }

    ranking_by_pce = sorted(
        (
            dict(r)
            for r in valid_rows
            if r.get("pce_pct") is not None and math.isfinite(float(r["pce_pct"]))
        ),
        key=lambda r: (
            -float(r["pce_pct"]),
            -(float(r["p_max_mw_cm2"]) if r.get("p_max_mw_cm2") is not None else -math.inf),
            int(r["index"]),
        ),
    )
    champion = dict(ranking_by_pce[0]) if ranking_by_pce else None

    return {
        "available": n_valid_pv > 0,
        "n_total": len(rows),
        "n_valid_pv": n_valid_pv,
        "n_dark": n_dark,
        "n_partial": n_partial,
        "n_failed": n_failed,
        "champion": champion,
        "ranking_by_pce": ranking_by_pce,
        "statistics": stats_by_metric,
        "rows": rows,
        "units": {
            "j_sc": "mA/cm²",
            "v_oc": "V",
            "v_mp": "V",
            "j_mp": "mA/cm²",
            "p_max": "mW/cm²",
            "ff": "%",
            "pce": "%",
            "r_s": "Ω·cm²",
            "r_sh": "Ω·cm²",
            "area": "cm²",
            "irradiance": "mW/cm²",
        },
    }
