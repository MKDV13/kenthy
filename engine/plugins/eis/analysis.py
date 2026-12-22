"""Impedance normalization, derived quantities, quality diagnostics, KK, and EEC fitting."""

from __future__ import annotations

import math
import threading
from collections.abc import Callable, Sequence
from typing import Any

from engine.core.batch import run_batch
from engine.protocol import CancelledError

ProgressEmitter = Callable[[float, str, str | None], None]

_SUPPORTED_EEC_MODELS = ("randles_c", "randles_cpe", "two_arcs_cpe")
_SUPPORTED_WEIGHTINGS = ("modulus", "proportional", "unit")
_EEC_PARAM_SPECS: dict[str, tuple[tuple[str, str, bool, float, float], ...]] = {
    "randles_c": (
        ("R_s", "Ω", False, 0.0, math.inf),
        ("R_ct", "Ω", True, -6.0, 15.0),
        ("C_dl", "F", True, -18.0, 15.0),
    ),
    "randles_cpe": (
        ("R_s", "Ω", False, 0.0, math.inf),
        ("R_ct", "Ω", True, -6.0, 15.0),
        ("Q", "S·s^n", True, -18.0, 15.0),
        ("n", "1", False, 0.1, 1.0),
    ),
    "two_arcs_cpe": (
        ("R_s", "Ω", False, 0.0, math.inf),
        ("R_1", "Ω", True, -6.0, 15.0),
        ("Q_1", "S·s^n", True, -18.0, 15.0),
        ("n_1", "1", False, 0.1, 1.0),
        ("R_2", "Ω", True, -6.0, 15.0),
        ("Q_2", "S·s^n", True, -18.0, 15.0),
        ("n_2", "1", False, 0.1, 1.0),
    ),
}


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


def _finite_series(values: Sequence[float], name: str) -> list[float]:
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence) or not values:
        raise ValueError(f"{name} deve ser uma lista não vazia.")
    output: list[float] = []
    for index, raw in enumerate(values):
        if _is_bool_like(raw) or not isinstance(raw, (int, float)):
            raise ValueError(f"{name}[{index}] deve ser numérico.")
        value = float(raw)
        if not math.isfinite(value):
            raise ValueError(f"{name}[{index}] deve ser finito.")
        output.append(value)
    return output


def _prepare_eis_series(
    frequency_hz: Sequence[float],
    z_real_ohm: Sequence[float],
    z_imag_ohm: Sequence[float],
    phase_deg: Sequence[float] | None = None,
    *,
    outlier_mask: Sequence[bool] | None = None,
    min_points: int = 3,
    cancel_event: threading.Event | None = None,
) -> tuple[list[float], list[float], list[float], list[float], list[float], bool, int]:
    if cancel_event is not None and cancel_event.is_set():
        raise CancelledError("Análise EIS cancelada.")

    frequency = _finite_series(frequency_hz, "frequency_hz")
    real = _finite_series(z_real_ohm, "z_real_ohm")
    imaginary = _finite_series(z_imag_ohm, "z_imag_ohm")
    if len({len(frequency), len(real), len(imaginary)}) != 1:
        raise ValueError("Frequência, Z' e Z'' devem ter o mesmo número de pontos.")
    phase = _finite_series(phase_deg, "phase_deg") if phase_deg is not None else None
    if phase is not None and len(phase) != len(frequency):
        raise ValueError("A fase deve ter o mesmo número de pontos que a impedância.")

    outlier_mask_applied = False
    n_masked_excluded = 0
    if outlier_mask is not None:
        if isinstance(outlier_mask, (str, bytes)) or not isinstance(outlier_mask, Sequence):
            raise ValueError("outlier_mask deve ser uma lista booleana.")
        if len(outlier_mask) != len(frequency):
            raise ValueError("outlier_mask deve ter o mesmo número de pontos que frequency_hz.")
        if any(not _is_bool_like(flag) for flag in outlier_mask):
            raise ValueError("outlier_mask deve conter apenas valores booleanos.")
        outlier_mask_applied = True
        keep_indices = [idx for idx, flag in enumerate(outlier_mask) if not bool(flag)]
        n_masked_excluded = len(frequency) - len(keep_indices)
        frequency = [frequency[idx] for idx in keep_indices]
        real = [real[idx] for idx in keep_indices]
        imaginary = [imaginary[idx] for idx in keep_indices]
        if phase is not None:
            phase = [phase[idx] for idx in keep_indices]

    if len(frequency) < min_points:
        if outlier_mask_applied:
            raise ValueError(
                f"O espectro precisa de pelo menos {min_points} pontos ativos após aplicar outlier_mask."
            )
        raise ValueError(f"O espectro precisa de pelo menos {min_points} pontos.")
    if any(value <= 0 for value in frequency):
        raise ValueError("As frequências devem ser positivas.")
    if len(set(frequency)) != len(frequency):
        raise ValueError("As frequências devem ser únicas.")

    order = sorted(range(len(frequency)), key=frequency.__getitem__)
    normalized_frequency = [frequency[index] for index in order]
    normalized_real = [real[index] for index in order]
    normalized_imaginary = [imaginary[index] for index in order]
    magnitude = [
        math.hypot(re_value, im_value)
        for re_value, im_value in zip(normalized_real, normalized_imaginary, strict=True)
    ]
    normalized_phase = (
        [((phase[index] + 180.0) % 360.0) - 180.0 for index in order]
        if phase is not None
        else [
            math.degrees(math.atan2(im_value, re_value))
            for re_value, im_value in zip(normalized_real, normalized_imaginary, strict=True)
        ]
    )
    if any(not math.isfinite(value) for value in (*magnitude, *normalized_phase)):
        raise ValueError("O espectro excede os limites numéricos representáveis.")
    if cancel_event is not None and cancel_event.is_set():
        raise CancelledError("Análise EIS cancelada.")

    return (
        normalized_frequency,
        normalized_real,
        normalized_imaginary,
        magnitude,
        normalized_phase,
        outlier_mask_applied,
        n_masked_excluded,
    )


def _compute_derived_and_quality(
    frequency: list[float],
    real: list[float],
    imaginary: list[float],
    magnitude: list[float],
    phase: list[float],
) -> tuple[dict[str, Any], dict[str, Any], float | None, float, float | None]:
    y_real: list[float | None] = []
    y_imag: list[float | None] = []
    y_mag: list[float | None] = []
    c_real: list[float | None] = []
    c_imag: list[float | None] = []
    tan_delta: list[float | None] = []

    for f_val, re_val, im_val, mag_val in zip(frequency, real, imaginary, magnitude, strict=True):
        mag2 = re_val * re_val + im_val * im_val
        omega = 2.0 * math.pi * f_val
        if mag2 > 0.0 and math.isfinite(mag2):
            y_real.append(_finite_or_none(re_val / mag2))
            y_imag.append(_finite_or_none(-im_val / mag2))
            y_mag.append(_finite_or_none(1.0 / mag_val if mag_val > 0.0 else None))
            denom_c = omega * mag2
            c_real.append(_finite_or_none(-im_val / denom_c if denom_c > 0.0 else None))
            c_imag.append(_finite_or_none(re_val / denom_c if denom_c > 0.0 else None))
        else:
            y_real.append(None)
            y_imag.append(None)
            y_mag.append(None)
            c_real.append(None)
            c_imag.append(None)
        if abs(im_val) > 1e-30 * max(1.0, mag_val):
            tan_delta.append(_finite_or_none(re_val / (-im_val)))
        else:
            tan_delta.append(None)

    phase_wrap_detected = False
    phase_steps: list[float] = []
    phase_unwrapped: list[float] = [phase[0]]
    for idx in range(len(phase) - 1):
        raw_diff = phase[idx + 1] - phase[idx]
        if abs(raw_diff) > 180.0:
            phase_wrap_detected = True
        circular_diff = ((raw_diff + 180.0) % 360.0) - 180.0
        phase_steps.append(circular_diff)
        phase_unwrapped.append(phase_unwrapped[-1] + circular_diff)

    max_phase_step_deg = max((abs(step) for step in phase_steps), default=0.0)
    phase_jump_count = sum(1 for step in phase_steps if abs(step) > 45.0)
    if len(phase_unwrapped) >= 4:
        second_diffs = [
            phase_unwrapped[i + 2] - 2.0 * phase_unwrapped[i + 1] + phase_unwrapped[i]
            for i in range(len(phase_unwrapped) - 2)
        ]
        phase_noise_rms_deg = _finite_or_none(
            math.sqrt(math.fsum(d * d for d in second_diffs) / len(second_diffs)) / math.sqrt(6.0)
        )
    else:
        phase_noise_rms_deg = None

    capacitive_indices = [idx for idx, im_val in enumerate(imaginary) if im_val < 0.0]
    characteristic_frequency_hz = (
        frequency[max(capacitive_indices, key=lambda idx: -imaginary[idx])]
        if capacitive_indices
        else None
    )
    frequency_decades = math.log10(frequency[-1] / frequency[0]) if frequency[-1] > frequency[0] else 0.0
    points_per_decade = (
        _finite_or_none((len(frequency) - 1) / frequency_decades)
        if frequency_decades > 0.0
        else None
    )

    negative_z_real_count = sum(1 for re_val in real if re_val < 0.0)
    inductive_point_count = sum(1 for im_val in imaginary if im_val > 0.0)
    inductive_fraction = inductive_point_count / len(imaginary)

    warnings: list[str] = []
    if negative_z_real_count > 0:
        warnings.append(f"Encontrados {negative_z_real_count} ponto(s) com Z' negativo.")
    if phase_jump_count > 0:
        warnings.append(
            f"Detectadas {phase_jump_count} descontinuidade(s) de fase > 45° (após proteção a wrap-around ±180°)."
        )
    if phase_noise_rms_deg is not None and phase_noise_rms_deg > 5.0:
        warnings.append(f"Ruído elevado na fase estimada (RMS ≈ {phase_noise_rms_deg:.2f}°).")
    if points_per_decade is not None and points_per_decade < 3.0:
        warnings.append(f"Amostragem esparsa em frequência ({points_per_decade:.2f} pontos/década).")
    if inductive_point_count > 0:
        warnings.append(f"Encontrados {inductive_point_count} ponto(s) no quadrante indutivo (Z'' > 0).")

    if negative_z_real_count > 0 or (phase_noise_rms_deg is not None and phase_noise_rms_deg > 10.0) or phase_jump_count >= 2:
        status = "poor"
    elif warnings:
        status = "warning"
    else:
        status = "good"

    derived = {
        "y_real_s": y_real,
        "y_imag_s": y_imag,
        "y_magnitude_s": y_mag,
        "c_real_f": c_real,
        "c_imag_f": c_imag,
        "tan_delta": tan_delta,
        "phase_unwrapped_deg": phase_unwrapped,
        "units": {
            "admittance": "S",
            "capacitance": "F",
            "tan_delta": "1",
            "phase_unwrapped": "°",
        },
    }
    quality = {
        "status": status,
        "phase_wrap_detected": phase_wrap_detected,
        "max_phase_step_deg": _finite_or_none(max_phase_step_deg),
        "phase_jump_count": phase_jump_count,
        "phase_noise_rms_deg": phase_noise_rms_deg,
        "negative_z_real_count": negative_z_real_count,
        "inductive_point_count": inductive_point_count,
        "inductive_fraction": _finite_or_none(inductive_fraction),
        "frequency_decades": _finite_or_none(frequency_decades),
        "points_per_decade": points_per_decade,
        "warnings": warnings,
    }
    return derived, quality, characteristic_frequency_hz, frequency_decades, points_per_decade


def analyze_spectrum(
    frequency_hz: Sequence[float],
    z_real_ohm: Sequence[float],
    z_imag_ohm: Sequence[float],
    phase_deg: Sequence[float] | None = None,
    *,
    outlier_mask: Sequence[bool] | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Sort and validate an impedance spectrum; return canonical SI series, derived quantities, and quality."""
    (
        normalized_frequency,
        normalized_real,
        normalized_imaginary,
        magnitude,
        normalized_phase,
        outlier_mask_applied,
        n_masked_excluded,
    ) = _prepare_eis_series(
        frequency_hz,
        z_real_ohm,
        z_imag_ohm,
        phase_deg,
        outlier_mask=outlier_mask,
        min_points=3,
        cancel_event=cancel_event,
    )
    (
        derived,
        quality,
        characteristic_frequency_hz,
        frequency_decades,
        points_per_decade,
    ) = _compute_derived_and_quality(
        normalized_frequency,
        normalized_real,
        normalized_imaginary,
        magnitude,
        normalized_phase,
    )

    metrics = {
        "point_count": len(normalized_frequency),
        "minimum_frequency_hz": normalized_frequency[0],
        "maximum_frequency_hz": normalized_frequency[-1],
        "high_frequency_resistance_ohm": normalized_real[-1],
        "low_frequency_resistance_ohm": normalized_real[0],
        "resistance_span_ohm": normalized_real[0] - normalized_real[-1],
        "maximum_impedance_ohm": max(magnitude),
        "minimum_impedance_ohm": min(magnitude),
        "minimum_phase_deg": min(normalized_phase),
        "maximum_phase_deg": max(normalized_phase),
        "characteristic_frequency_hz": _finite_or_none(characteristic_frequency_hz),
        "frequency_decades": _finite_or_none(frequency_decades),
        "points_per_decade": points_per_decade,
    }
    if any(
        isinstance(value, float) and not math.isfinite(value)
        for value in metrics.values()
    ):
        raise ValueError("As métricas calculadas excedem os limites numéricos representáveis.")
    return {
        "frequency_hz": normalized_frequency,
        "z_real_ohm": normalized_real,
        "z_imag_ohm": normalized_imaginary,
        "neg_z_imag_ohm": [-value for value in normalized_imaginary],
        "magnitude_ohm": magnitude,
        "phase_deg": normalized_phase,
        "metrics": metrics,
        "derived": derived,
        "quality": quality,
        "outlier_mask_applied": outlier_mask_applied,
        "n_masked_excluded": n_masked_excluded,
        "units": {
            "frequency": "Hz",
            "impedance": "Ω",
            "phase": "°",
        },
    }


def _solve_kk_voigt(
    omega: Any,
    z_real: Any,
    z_imag: Any,
    mag: Any,
    m_rc: int,
    *,
    add_cap: bool,
    add_ind: bool,
) -> dict[str, Any]:
    import numpy as np  # noqa: PLC0415

    n = omega.size
    omega_min = float(omega[0])
    omega_max = float(omega[-1])
    tau_min = 1.0 / omega_max
    tau_max = 1.0 / omega_min
    taus = np.array([math.sqrt(tau_min * tau_max)]) if m_rc == 1 else np.geomspace(tau_min, tau_max, m_rc)

    wt = omega[:, None] * taus[None, :]
    denom = 1.0 + wt * wt
    re_voigt = 1.0 / denom
    im_voigt = -wt / denom

    re_cols = [np.ones((n, 1), dtype=float), re_voigt]
    im_cols = [np.zeros((n, 1), dtype=float), im_voigt]
    if add_ind:
        re_cols.append(np.zeros((n, 1), dtype=float))
        im_cols.append((omega / omega_max)[:, None])
    if add_cap:
        re_cols.append(np.zeros((n, 1), dtype=float))
        im_cols.append((-omega_min / omega)[:, None])

    weights = 1.0 / np.maximum(mag, 1e-30)
    a_re = np.hstack(re_cols) * weights[:, None]
    a_im = np.hstack(im_cols) * weights[:, None]
    a_mat = np.vstack([a_re, a_im])
    b_vec = np.concatenate([z_real * weights, z_imag * weights])

    theta, _, _, _ = np.linalg.lstsq(a_mat, b_vec, rcond=None)

    r_ohm = float(theta[0])
    r_voigt = theta[1 : 1 + m_rc]
    cursor = 1 + m_rc
    l_ser_h: float | None = None
    if add_ind:
        l_ser_h = _finite_or_none(theta[cursor] / omega_max)
        cursor += 1
    c_ser_f: float | None = None
    if add_cap:
        inv_c = float(theta[cursor] * omega_min)
        c_ser_f = _finite_or_none(1.0 / inv_c) if abs(inv_c) > 1e-30 else None

    pos_sum = float(np.sum(r_voigt[r_voigt >= 0.0]))
    neg_sum = float(np.sum(np.abs(r_voigt[r_voigt < 0.0])))
    if pos_sum > 0.0:
        mu = 1.0 - neg_sum / pos_sum
    else:
        mu = 0.0 if neg_sum > 0.0 else 1.0

    z_fit_re = np.hstack(re_cols) @ theta
    z_fit_im = np.hstack(im_cols) @ theta
    res_re = (z_real - z_fit_re) * weights
    res_im = (z_imag - z_fit_im) * weights

    rms_re_pct = float(np.sqrt(np.mean(res_re * res_re)) * 100.0)
    rms_im_pct = float(np.sqrt(np.mean(res_im * res_im)) * 100.0)
    rms_pct = float(np.sqrt(np.mean(0.5 * (res_re * res_re + res_im * res_im))) * 100.0)
    max_pct = float(np.max(np.maximum(np.abs(res_re), np.abs(res_im))) * 100.0)
    pseudo_chi2 = float(np.sum(res_re * res_re + res_im * res_im))

    return {
        "m_rc": m_rc,
        "mu": mu,
        "r_ohm": r_ohm,
        "l_ser_h": l_ser_h,
        "c_ser_f": c_ser_f,
        "voigt_elements": [
            {
                "tau_s": _finite_or_none(tau_v),
                "r_ohm": _finite_or_none(r_v),
            }
            for tau_v, r_v in zip(taus, r_voigt, strict=True)
        ],
        "z_fit_re": z_fit_re,
        "z_fit_im": z_fit_im,
        "res_re": res_re,
        "res_im": res_im,
        "residual_real_rms_pct": rms_re_pct,
        "residual_imag_rms_pct": rms_im_pct,
        "residual_rms_pct": rms_pct,
        "max_residual_pct": max_pct,
        "pseudo_chi_squared": pseudo_chi2,
    }


def validate_kk(
    frequency_hz: Sequence[float],
    z_real_ohm: Sequence[float],
    z_imag_ohm: Sequence[float],
    *,
    outlier_mask: Sequence[bool] | None = None,
    mu_threshold: float = 0.85,
    max_rc_elements: int | None = None,
    m_rc: int | None = None,
    add_cap: bool = True,
    add_ind: bool = True,
    residual_threshold_pct: float = 1.0,
    emit_progress: ProgressEmitter | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Validate an EIS spectrum using linear Kramers-Kronig (Voigt elements + Schönleber µ)."""
    import numpy as np  # noqa: PLC0415

    if _is_bool_like(mu_threshold) or not math.isfinite(mu_threshold) or not (0.0 < mu_threshold <= 1.0):
        raise ValueError("mu_threshold deve estar no intervalo (0, 1].")
    if _is_bool_like(residual_threshold_pct) or not math.isfinite(residual_threshold_pct) or residual_threshold_pct <= 0.0:
        raise ValueError("residual_threshold_pct deve ser positivo e finito.")
    if m_rc is not None and (_is_bool_like(m_rc) or not isinstance(m_rc, int) or m_rc < 1):
        raise ValueError("m_rc deve ser um inteiro >= 1.")
    if max_rc_elements is not None and (_is_bool_like(max_rc_elements) or not isinstance(max_rc_elements, int) or max_rc_elements < 1):
        raise ValueError("max_rc_elements deve ser um inteiro >= 1.")

    (
        freq,
        real,
        imag,
        mag,
        _phase,
        outlier_mask_applied,
        n_masked_excluded,
    ) = _prepare_eis_series(
        frequency_hz,
        z_real_ohm,
        z_imag_ohm,
        outlier_mask=outlier_mask,
        min_points=4,
        cancel_event=cancel_event,
    )

    n = len(freq)
    omega = 2.0 * np.pi * np.asarray(freq, dtype=float)
    z_re = np.asarray(real, dtype=float)
    z_im = np.asarray(imag, dtype=float)
    z_mag = np.asarray(mag, dtype=float)

    mu_history: list[dict[str, Any]] = []
    if m_rc is not None:
        if m_rc > n:
            raise ValueError(f"m_rc ({m_rc}) não pode exceder o número de pontos ativos ({n}).")
        if emit_progress is not None:
            emit_progress(50.0, f"Executando Lin-KK com M={m_rc} elementos Voigt...", "kk")
        selected = _solve_kk_voigt(omega, z_re, z_im, z_mag, m_rc, add_cap=add_cap, add_ind=add_ind)
        mu_history.append(
            {
                "m_rc": selected["m_rc"],
                "mu": _finite_or_none(selected["mu"]),
                "residual_rms_pct": _finite_or_none(selected["residual_rms_pct"]),
            }
        )
    else:
        decades = math.log10(freq[-1] / freq[0]) if freq[-1] > freq[0] else 0.0
        upper_m = min(max_rc_elements if max_rc_elements is not None else min(100, n), max(1, n - 2))
        # Avoid stopping at coarse under-resolved Voigt bases (< ~1 element/decade)
        # where odd M can transiently dip mu < mu_threshold while RMS is still large.
        min_stop_m = min(upper_m, max(4, int(math.ceil(decades)) + 1))
        previous: dict[str, Any] | None = None
        last_candidate: dict[str, Any] | None = None
        selected: dict[str, Any] | None = None
        for m in range(1, upper_m + 1):
            if cancel_event is not None and cancel_event.is_set():
                raise CancelledError("Validação Kramers-Kronig cancelada.")
            candidate = _solve_kk_voigt(omega, z_re, z_im, z_mag, m, add_cap=add_cap, add_ind=add_ind)
            last_candidate = candidate
            mu_history.append(
                {
                    "m_rc": candidate["m_rc"],
                    "mu": _finite_or_none(candidate["mu"]),
                    "residual_rms_pct": _finite_or_none(candidate["residual_rms_pct"]),
                }
            )
            if emit_progress is not None:
                emit_progress(10.0 + 80.0 * (m / upper_m), f"Avaliando Lin-KK M={m}/{upper_m} (µ={candidate['mu']:.3f})...", "kk")
            if m >= min_stop_m and candidate["mu"] < mu_threshold:
                selected = candidate if (candidate["mu"] >= 0.5 or previous is None) else previous
                break
            if m >= 3 and candidate["mu"] >= mu_threshold and candidate["residual_rms_pct"] < 1e-3:
                selected = candidate
                break
            if candidate["mu"] >= mu_threshold or previous is None:
                previous = candidate
        if selected is None:
            selected = previous if previous is not None else last_candidate
        assert selected is not None

    rms_pct = selected["residual_rms_pct"]
    is_valid = bool(math.isfinite(rms_pct) and rms_pct <= residual_threshold_pct)
    if is_valid:
        status = "valid"
    elif math.isfinite(rms_pct) and rms_pct <= 3.0 * residual_threshold_pct:
        status = "marginal"
    else:
        status = "invalid"

    warnings: list[str] = []
    if not is_valid:
        warnings.append(
            f"Resíduo RMS Lin-KK ({rms_pct:.3f}%) excede o limiar ({residual_threshold_pct:.3f}%)."
        )
    if selected["mu"] < mu_threshold:
        warnings.append(
            f"Critério de Schönleber atingiu µ={selected['mu']:.3f} (< {mu_threshold:.3f})."
        )

    return {
        "frequency_hz": freq,
        "z_real_ohm": real,
        "z_imag_ohm": imag,
        "z_fit_real_ohm": [_finite_or_none(v) for v in selected["z_fit_re"].tolist()],
        "z_fit_imag_ohm": [_finite_or_none(v) for v in selected["z_fit_im"].tolist()],
        "neg_z_fit_imag_ohm": [_finite_or_none(-v) for v in selected["z_fit_im"].tolist()],
        "residual_real_rel": [_finite_or_none(v) for v in selected["res_re"].tolist()],
        "residual_imag_rel": [_finite_or_none(v) for v in selected["res_im"].tolist()],
        "m_rc": selected["m_rc"],
        "mu": _finite_or_none(selected["mu"]),
        "mu_threshold": mu_threshold,
        "r_ohm": _finite_or_none(selected["r_ohm"]),
        "l_ser_h": selected["l_ser_h"],
        "c_ser_f": selected["c_ser_f"],
        "voigt_elements": selected["voigt_elements"],
        "residual_real_rms_pct": _finite_or_none(selected["residual_real_rms_pct"]),
        "residual_imag_rms_pct": _finite_or_none(selected["residual_imag_rms_pct"]),
        "residual_rms_pct": _finite_or_none(rms_pct),
        "max_residual_pct": _finite_or_none(selected["max_residual_pct"]),
        "pseudo_chi_squared": _finite_or_none(selected["pseudo_chi_squared"]),
        "is_valid": is_valid,
        "status": status,
        "mu_history": mu_history,
        "outlier_mask_applied": outlier_mask_applied,
        "n_masked_excluded": n_masked_excluded,
        "warnings": warnings,
    }


def _eval_eec_impedance(omega: Any, model: str, params: Sequence[float]) -> Any:
    import numpy as np  # noqa: PLC0415

    jw = 1j * omega
    if model == "randles_c":
        r_s, r_ct, c_dl = params
        return r_s + r_ct / (1.0 + jw * r_ct * c_dl)
    if model == "randles_cpe":
        r_s, r_ct, q_val, n_exp = params
        return r_s + r_ct / (1.0 + r_ct * q_val * np.power(jw, n_exp))
    r_s, r_1, q_1, n_1, r_2, q_2, n_2 = params
    return (
        r_s
        + r_1 / (1.0 + r_1 * q_1 * np.power(jw, n_1))
        + r_2 / (1.0 + r_2 * q_2 * np.power(jw, n_2))
    )


def _unpack_eec_params(model: str, u_vec: Sequence[float]) -> list[float]:
    specs = _EEC_PARAM_SPECS[model]
    return [10.0 ** float(val) if is_log else float(val) for (_, _, is_log, _, _), val in zip(specs, u_vec, strict=True)]


def _pack_eec_params(model: str, phys: dict[str, float]) -> Any:
    import numpy as np  # noqa: PLC0415

    specs = _EEC_PARAM_SPECS[model]
    packed: list[float] = []
    for name, _, is_log, low, high in specs:
        val = float(phys[name])
        if is_log:
            if val <= 0.0:
                val = 10.0 ** (low + 1.0)
            packed.append(float(np.clip(math.log10(val), low + 1e-6, high - 1e-6)))
        else:
            hi = high if math.isfinite(high) else max(val, 1.0) * 1e6
            packed.append(float(np.clip(val, low, hi)))
    return np.asarray(packed, dtype=float)


def _default_eec_guesses(
    model: str,
    freq: list[float],
    real: list[float],
    imag: list[float],
) -> list[dict[str, float]]:
    r_s = max(0.0, real[-1])
    r_span = max(real[0] - real[-1], abs(max(real) - min(real)), 1.0)
    cap_idx = [idx for idx, im_v in enumerate(imag) if im_v < 0.0]
    f_c = freq[max(cap_idx, key=lambda idx: -imag[idx])] if cap_idx else math.sqrt(freq[0] * freq[-1])
    omega_c = 2.0 * math.pi * f_c

    if model == "randles_c":
        return [{"R_s": r_s, "R_ct": r_span, "C_dl": max(1e-12, 1.0 / (omega_c * r_span))}]
    if model == "randles_cpe":
        c_est = max(1e-12, 1.0 / (omega_c * r_span))
        return [{"R_s": r_s, "R_ct": r_span, "Q": c_est, "n": 0.9}]

    f_hi = max(freq[0], math.exp(0.75 * math.log(freq[-1]) + 0.25 * math.log(freq[0])))
    f_lo = min(freq[-1], math.exp(0.25 * math.log(freq[-1]) + 0.75 * math.log(freq[0])))
    candidates: list[dict[str, float]] = []
    for frac1, n_init in ((0.5, 0.9), (0.3, 0.92), (0.7, 0.85)):
        r1 = max(1e-3, r_span * frac1)
        r2 = max(1e-3, r_span * (1.0 - frac1))
        q1 = max(1e-14, 1.0 / (2.0 * math.pi * f_hi * r1))
        q2 = max(1e-14, 1.0 / (2.0 * math.pi * f_lo * r2))
        candidates.append(
            {"R_s": r_s, "R_1": r1, "Q_1": q1, "n_1": n_init, "R_2": r2, "Q_2": q2, "n_2": n_init}
        )
    return candidates


def _compute_arc_derived(r_s: float, r_val: float, q_or_c: float, n_exp: float) -> dict[str, float | None]:
    if r_val <= 0.0 or q_or_c <= 0.0 or n_exp <= 0.0:
        return {"tau_s": None, "f_c_hz": None, "c_eff_hsu_mansfeld_f": None, "c_eff_brug_f": None}
    tau_s = (r_val * q_or_c) ** (1.0 / n_exp)
    f_c_hz = 1.0 / (2.0 * math.pi * tau_s) if tau_s > 0.0 and math.isfinite(tau_s) else None
    if abs(n_exp - 1.0) <= 1e-12:
        c_hm = q_or_c
        c_brug: float | None = q_or_c
    else:
        c_hm = (q_or_c ** (1.0 / n_exp)) * (r_val ** ((1.0 - n_exp) / n_exp))
        if r_s > 0.0:
            r_par = (r_s * r_val) / (r_s + r_val)
            c_brug = (q_or_c ** (1.0 / n_exp)) * (r_par ** ((1.0 - n_exp) / n_exp))
        else:
            c_brug = None
    return {
        "tau_s": _finite_or_none(tau_s),
        "f_c_hz": _finite_or_none(f_c_hz),
        "c_eff_hsu_mansfeld_f": _finite_or_none(c_hm),
        "c_eff_brug_f": _finite_or_none(c_brug),
    }


def _svd_parameter_errors(
    model: str,
    phys_params: list[float],
    jac: Any,
    chi_squared: float,
    dof: int,
) -> tuple[list[float | None], int, float | None]:
    import numpy as np  # noqa: PLC0415

    n_params = len(phys_params)
    _, s_vals, vt = np.linalg.svd(jac, full_matrices=False)
    if s_vals.size == 0 or s_vals[0] <= 0.0:
        return [None] * n_params, 0, None
    tol = max(jac.shape) * np.finfo(float).eps * s_vals[0]
    keep = s_vals > tol
    rank = int(np.sum(keep))
    cond = (
        _finite_or_none(s_vals[0] / s_vals[rank - 1])
        if rank > 0 and s_vals[rank - 1] > 0.0
        else None
    )
    if dof <= 0 or rank == 0:
        return [None] * n_params, rank, cond

    s2 = chi_squared / dof
    v_keep = vt[:rank, :].T
    cov_u = (v_keep / (s_vals[:rank] ** 2)) @ v_keep.T
    specs = _EEC_PARAM_SPECS[model]
    errors: list[float | None] = []
    for idx, ((_, _, is_log, _, _), val) in enumerate(zip(specs, phys_params, strict=True)):
        var_u = float(cov_u[idx, idx])
        if var_u < 0.0 or not math.isfinite(var_u):
            errors.append(None)
            continue
        dp_du = val * math.log(10.0) if is_log else 1.0
        errors.append(_finite_or_none(dp_du * math.sqrt(s2 * var_u)))
    return errors, rank, cond


def _r_squared(observed: Any, predicted: Any) -> float | None:
    import numpy as np  # noqa: PLC0415

    ss_res = float(np.sum(np.abs(observed - predicted) ** 2))
    ss_tot = float(np.sum(np.abs(observed - np.mean(observed)) ** 2))
    if ss_tot <= 0.0:
        return 1.0 if ss_res <= 0.0 else None
    return _finite_or_none(1.0 - ss_res / ss_tot)


def _eec_weights(z_re: Any, z_im: Any, z_mag: Any, weighting: str) -> tuple[Any, Any]:
    import numpy as np  # noqa: PLC0415

    if weighting == "unit":
        ones = np.ones_like(z_re)
        return ones, ones
    if weighting == "proportional":
        floor = max(float(np.median(z_mag)) * 1e-12, 1e-30)
        return 1.0 / np.maximum(np.abs(z_re), floor), 1.0 / np.maximum(np.abs(z_im), floor)
    w_mod = 1.0 / np.maximum(z_mag, 1e-30)
    return w_mod, w_mod


def fit_eec(
    frequency_hz: Sequence[float],
    z_real_ohm: Sequence[float],
    z_imag_ohm: Sequence[float],
    *,
    model: str = "randles_cpe",
    outlier_mask: Sequence[bool] | None = None,
    weighting: str = "modulus",
    initial_guess: dict[str, float] | None = None,
    max_nfev: int = 2000,
    emit_progress: ProgressEmitter | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Fit an equivalent electrical circuit via CNLS (`scipy.optimize.least_squares`)."""
    import numpy as np  # noqa: PLC0415
    from scipy.optimize import least_squares  # noqa: PLC0415

    if model not in _SUPPORTED_EEC_MODELS:
        raise ValueError(f"Modelo EEC não suportado: '{model}'. Opções: {_SUPPORTED_EEC_MODELS}.")
    if weighting not in _SUPPORTED_WEIGHTINGS:
        raise ValueError(f"Ponderação não suportada: '{weighting}'. Opções: {_SUPPORTED_WEIGHTINGS}.")
    if _is_bool_like(max_nfev) or not isinstance(max_nfev, int) or max_nfev < 10:
        raise ValueError("max_nfev deve ser um inteiro >= 10.")

    min_pts = 4 if model == "two_arcs_cpe" else 3
    (
        freq,
        real,
        imag,
        mag,
        _phase,
        outlier_mask_applied,
        n_masked_excluded,
    ) = _prepare_eis_series(
        frequency_hz,
        z_real_ohm,
        z_imag_ohm,
        outlier_mask=outlier_mask,
        min_points=min_pts,
        cancel_event=cancel_event,
    )

    omega = 2.0 * np.pi * np.asarray(freq, dtype=float)
    z_re = np.asarray(real, dtype=float)
    z_im = np.asarray(imag, dtype=float)
    z_mag = np.asarray(mag, dtype=float)
    z_obs = z_re + 1j * z_im
    w_re, w_im = _eec_weights(z_re, z_im, z_mag, weighting)

    specs = _EEC_PARAM_SPECS[model]
    lower = np.asarray([spec[3] for spec in specs], dtype=float)
    upper = np.asarray([spec[4] for spec in specs], dtype=float)

    def residuals(u_vec: Any) -> Any:
        if cancel_event is not None and cancel_event.is_set():
            raise CancelledError("Ajuste EEC cancelado.")
        z_pred = _eval_eec_impedance(omega, model, _unpack_eec_params(model, u_vec))
        return np.concatenate([(z_re - z_pred.real) * w_re, (z_im - z_pred.imag) * w_im])

    if initial_guess is not None:
        if not isinstance(initial_guess, dict):
            raise ValueError("initial_guess deve ser um objeto mapeando parâmetros.")
        defaults = _default_eec_guesses(model, freq, real, imag)[0]
        merged_guess = dict(defaults)
        for name, _, is_log, _, _ in specs:
            if name in initial_guess:
                gval = _finite_or_none(initial_guess[name])
                if gval is None or (is_log and gval <= 0.0):
                    raise ValueError(f"initial_guess['{name}'] inválido.")
                merged_guess[name] = gval
        guesses = [merged_guess]
    else:
        guesses = _default_eec_guesses(model, freq, real, imag)

    best_res: Any = None
    total_nfev = 0
    for idx, guess in enumerate(guesses):
        if cancel_event is not None and cancel_event.is_set():
            raise CancelledError("Ajuste EEC cancelado.")
        if emit_progress is not None:
            emit_progress(15.0 + 70.0 * (idx / len(guesses)), f"Ajustando circuito '{model}' ({idx + 1}/{len(guesses)})...", "fit")
        u0 = _pack_eec_params(model, guess)
        res = least_squares(residuals, u0, bounds=(lower, upper), method="trf", max_nfev=max_nfev)
        total_nfev += int(res.nfev)
        if best_res is None or res.cost < best_res.cost:
            best_res = res

    assert best_res is not None
    phys_params = _unpack_eec_params(model, best_res.x)
    jac = best_res.jac

    if model == "two_arcs_cpe":
        arc1_fc = _compute_arc_derived(phys_params[0], phys_params[1], phys_params[2], phys_params[3])["f_c_hz"]
        arc2_fc = _compute_arc_derived(phys_params[0], phys_params[4], phys_params[5], phys_params[6])["f_c_hz"]
        if (arc2_fc or 0.0) > (arc1_fc or 0.0):
            perm = [0, 4, 5, 6, 1, 2, 3]
            phys_params = [phys_params[idx] for idx in perm]
            jac = jac[:, perm]

    z_fit = _eval_eec_impedance(omega, model, phys_params)
    res_vec = best_res.fun
    chi_squared = float(np.sum(res_vec * res_vec))
    n_obs = int(res_vec.size)
    n_params = len(phys_params)
    dof = max(0, n_obs - n_params)
    param_errors, jac_rank, jac_cond = _svd_parameter_errors(model, phys_params, jac, chi_squared, dof)

    parameters = {spec[0]: _finite_or_none(val) for spec, val in zip(specs, phys_params, strict=True)}
    parameter_errors = {spec[0]: err for spec, err in zip(specs, param_errors, strict=True)}
    relative_errors_pct = {
        spec[0]: (
            _finite_or_none(100.0 * err / abs(val))
            if err is not None and abs(val) > 0.0
            else None
        )
        for spec, val, err in zip(specs, phys_params, param_errors, strict=True)
    }
    parameter_units = {spec[0]: spec[1] for spec in specs}

    if model == "randles_c":
        arc_d = _compute_arc_derived(phys_params[0], phys_params[1], phys_params[2], 1.0)
        arcs = [{"index": 1, "r_ohm": _finite_or_none(phys_params[1]), "c_f": _finite_or_none(phys_params[2]), "n": 1.0, **arc_d}]
        derived = {**arc_d, "r_total_ohm": _finite_or_none(phys_params[0] + phys_params[1])}
    elif model == "randles_cpe":
        arc_d = _compute_arc_derived(phys_params[0], phys_params[1], phys_params[2], phys_params[3])
        arcs = [{"index": 1, "r_ohm": _finite_or_none(phys_params[1]), "q": _finite_or_none(phys_params[2]), "n": _finite_or_none(phys_params[3]), **arc_d}]
        derived = {**arc_d, "r_total_ohm": _finite_or_none(phys_params[0] + phys_params[1])}
    else:
        a1 = _compute_arc_derived(phys_params[0], phys_params[1], phys_params[2], phys_params[3])
        a2 = _compute_arc_derived(phys_params[0], phys_params[4], phys_params[5], phys_params[6])
        arcs = [
            {"index": 1, "r_ohm": _finite_or_none(phys_params[1]), "q": _finite_or_none(phys_params[2]), "n": _finite_or_none(phys_params[3]), **a1},
            {"index": 2, "r_ohm": _finite_or_none(phys_params[4]), "q": _finite_or_none(phys_params[5]), "n": _finite_or_none(phys_params[6]), **a2},
        ]
        derived = {
            "f_c_1_hz": a1["f_c_hz"],
            "f_c_2_hz": a2["f_c_hz"],
            "tau_1_s": a1["tau_s"],
            "tau_2_s": a2["tau_s"],
            "c_eff_1_hsu_mansfeld_f": a1["c_eff_hsu_mansfeld_f"],
            "c_eff_1_brug_f": a1["c_eff_brug_f"],
            "c_eff_2_hsu_mansfeld_f": a2["c_eff_hsu_mansfeld_f"],
            "c_eff_2_brug_f": a2["c_eff_brug_f"],
            "r_total_ohm": _finite_or_none(phys_params[0] + phys_params[1] + phys_params[4]),
        }

    mod_w = 1.0 / np.maximum(z_mag, 1e-30)
    res_re_rel = (z_re - z_fit.real) * mod_w
    res_im_rel = (z_im - z_fit.imag) * mod_w
    rms_re_pct = float(np.sqrt(np.mean(res_re_rel * res_re_rel)) * 100.0)
    rms_im_pct = float(np.sqrt(np.mean(res_im_rel * res_im_rel)) * 100.0)
    rms_pct = float(np.sqrt(np.mean(0.5 * (res_re_rel * res_re_rel + res_im_rel * res_im_rel))) * 100.0)
    max_pct = float(np.max(np.maximum(np.abs(res_re_rel), np.abs(res_im_rel))) * 100.0)
    aic = _finite_or_none(n_obs * math.log(chi_squared / n_obs) + 2.0 * n_params) if chi_squared > 0.0 else None
    bic = _finite_or_none(n_obs * math.log(chi_squared / n_obs) + n_params * math.log(n_obs)) if chi_squared > 0.0 else None

    warnings: list[str] = []
    if not bool(best_res.success):
        warnings.append(f"Otimização não convergiu completamente: {best_res.message}")
    if jac_rank < n_params:
        warnings.append(f"Jacobiana deficiente em posto ({jac_rank}/{n_params}); parâmetros podem estar acoplados.")

    return {
        "model": model,
        "weighting": weighting,
        "parameters": parameters,
        "parameter_errors": parameter_errors,
        "relative_errors_pct": relative_errors_pct,
        "parameter_units": parameter_units,
        "arcs": arcs,
        "derived": derived,
        "metrics": {
            "chi_squared": _finite_or_none(chi_squared),
            "reduced_chi_squared": _finite_or_none(chi_squared / dof) if dof > 0 else None,
            "residual_real_rms_pct": _finite_or_none(rms_re_pct),
            "residual_imag_rms_pct": _finite_or_none(rms_im_pct),
            "residual_rms_pct": _finite_or_none(rms_pct),
            "max_residual_pct": _finite_or_none(max_pct),
            "r_squared_real": _r_squared(z_re, z_fit.real),
            "r_squared_imag": _r_squared(z_im, z_fit.imag),
            "r_squared_complex": _r_squared(z_obs, z_fit),
            "aic": aic,
            "bic": bic,
            "dof": dof,
            "nfev": total_nfev,
            "converged": bool(best_res.success),
            "message": str(best_res.message),
        },
        "jacobian": {
            "rank": jac_rank,
            "condition_number": jac_cond,
        },
        "frequency_hz": freq,
        "z_real_ohm": real,
        "z_imag_ohm": imag,
        "z_fit_real_ohm": [_finite_or_none(v) for v in z_fit.real.tolist()],
        "z_fit_imag_ohm": [_finite_or_none(v) for v in z_fit.imag.tolist()],
        "neg_z_fit_imag_ohm": [_finite_or_none(-v) for v in z_fit.imag.tolist()],
        "residual_real_rel": [_finite_or_none(v) for v in res_re_rel.tolist()],
        "residual_imag_rel": [_finite_or_none(v) for v in res_im_rel.tolist()],
        "outlier_mask_applied": outlier_mask_applied,
        "n_masked_excluded": n_masked_excluded,
        "warnings": warnings,
    }


def analyze_batch(
    items: Sequence[dict[str, Any]],
    *,
    emit_progress: ProgressEmitter | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Analyze independent spectra with item fault isolation and cooperative cancel."""

    def process(item: dict[str, Any], _index: int) -> dict[str, Any]:
        if not isinstance(item, dict):
            raise ValueError("Cada item do lote deve ser um objeto.")
        return analyze_spectrum(
            item.get("frequency_hz", []),
            item.get("z_real_ohm", []),
            item.get("z_imag_ohm", []),
            item.get("phase_deg"),
            outlier_mask=item.get("outlier_mask"),
            cancel_event=cancel_event,
        )

    return run_batch(
        items,
        process,
        emit_progress=emit_progress,
        cancel_event=cancel_event,
        item_label=lambda item, index: str(item.get("name") or f"Espectro {index + 1}")
        if isinstance(item, dict)
        else f"índice:{index}",
        stage="batch",
        init_message=f"Iniciando lote EIS ({len(items)} espectro(s))...",
        done_message="Lote EIS concluído.",
        cancel_message="Processamento em lote EIS cancelado.",
    )
