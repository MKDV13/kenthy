"""UV-Vis normalization, peak detection, and Tauc bandgap estimation."""

from __future__ import annotations

import importlib
import math
from typing import Any

PLANCK_LIGHT_EV_NM = 1239.8419843320026


def _numeric_arrays(
    wavelength_nm: list[float],
    absorbance: list[float] | None,
    transmittance: list[float] | None,
) -> tuple[Any, Any]:
    import numpy as np  # noqa: PLC0415

    wavelength = np.asarray(wavelength_nm, dtype=float)
    if absorbance is None:
        if transmittance is None:
            raise ValueError("Informe absorbância ou transmitância.")
        trans = np.asarray(transmittance, dtype=float)
        if trans.size != wavelength.size:
            raise ValueError("Transmitância e comprimento de onda devem ter o mesmo tamanho.")
        if np.any(~np.isfinite(trans)) or np.any((trans <= 0.0) | (trans > 1.0)):
            raise ValueError("Transmitância deve ser uma fração finita no intervalo (0, 1].")
        absorb = -np.log10(trans)
    else:
        absorb = np.asarray(absorbance, dtype=float)
        if absorb.size != wavelength.size:
            raise ValueError("Absorbância e comprimento de onda devem ter o mesmo tamanho.")
        if np.any(~np.isfinite(absorb)):
            raise ValueError("Absorbância deve conter valores finitos.")
    if wavelength.size < 3 or np.any(~np.isfinite(wavelength)) or np.any(wavelength <= 0.0):
        raise ValueError("Comprimentos de onda devem ser positivos, finitos e conter ao menos 3 pontos.")
    order = np.argsort(wavelength)
    wavelength = wavelength[order]
    absorb = absorb[order]
    if np.any(np.diff(wavelength) <= 0):
        raise ValueError("Comprimentos de onda devem ser únicos.")
    return wavelength, absorb


def _peak_rows(wavelength: Any, absorbance: Any, prominence: float) -> list[dict[str, float]]:
    signal = importlib.import_module("scipy.signal")
    indices, props = signal.find_peaks(absorbance, prominence=prominence)
    return [
        {
            "wavelength_nm": float(wavelength[idx]),
            "absorbance_au": float(absorbance[idx]),
            "prominence_au": float(props["prominences"][pos]),
        }
        for pos, idx in enumerate(indices)
    ]


def _tauc_fit(
    photon_energy: Any,
    absorption: Any,
    exponent: float,
    fit_min_ev: float | None,
    fit_max_ev: float | None,
) -> dict[str, Any]:
    import numpy as np  # noqa: PLC0415

    raw = np.asarray(absorption, dtype=float) * photon_energy
    valid = raw > 0
    ordinate = np.zeros_like(raw)
    ordinate[valid] = np.power(raw[valid], exponent)
    mask = valid.copy()
    if fit_min_ev is not None:
        mask &= photon_energy >= fit_min_ev
    if fit_max_ev is not None:
        mask &= photon_energy <= fit_max_ev
    if fit_min_ev is None and fit_max_ev is None and np.any(valid):
        threshold = float(np.max(ordinate[valid])) * 0.75
        mask &= ordinate <= threshold
    selected_x = photon_energy[mask]
    selected_y = ordinate[mask]
    bandgap = None
    slope = None
    intercept = None
    fit_x: list[float] = []
    fit_y: list[float] = []
    if selected_x.size >= 3:
        slope_raw, intercept_raw = np.polyfit(selected_x, selected_y, 1)
        slope, intercept = float(slope_raw), float(intercept_raw)
        if math.isfinite(slope) and math.isfinite(intercept) and slope > 0:
            estimate = -intercept / slope
            if math.isfinite(estimate) and 0.0 < estimate < float(np.max(photon_energy)):
                bandgap = estimate
                fit_x = [float(np.min(selected_x)), float(np.max(selected_x))]
                fit_y = [slope * value + intercept for value in fit_x]
    return {
        "photon_energy_ev": photon_energy.tolist(),
        "tauc_y": ordinate.tolist(),
        "fit_energy_ev": fit_x,
        "fit_y": fit_y,
        "slope": slope,
        "intercept": intercept,
        "bandgap_ev": bandgap,
        "fit_min_ev": fit_min_ev,
        "fit_max_ev": fit_max_ev,
        "exponent": exponent,
    }


def analyze_spectrum(
    wavelength_nm: list[float],
    absorbance_au: list[float] | None = None,
    transmittance_fraction: list[float] | None = None,
    *,
    thickness_cm: float | None = None,
    fit_min_ev: float | None = None,
    fit_max_ev: float | None = None,
    peak_prominence_au: float = 0.01,
) -> dict[str, Any]:
    """Analyze one spectrum; Tauc exponents are 2 (direct) and 0.5 (indirect)."""
    import numpy as np  # noqa: PLC0415

    wavelength, absorbance = _numeric_arrays(
        wavelength_nm, absorbance_au, transmittance_fraction
    )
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
    if not math.isfinite(peak_prominence_au) or peak_prominence_au < 0:
        raise ValueError("A proeminência dos picos deve ser finita e não negativa em AU.")
    if fit_min_ev is not None and not math.isfinite(fit_min_ev):
        raise ValueError("Energia mínima de ajuste deve ser finita em eV.")
    if fit_max_ev is not None and not math.isfinite(fit_max_ev):
        raise ValueError("Energia máxima de ajuste deve ser finita em eV.")
    if fit_min_ev is not None and fit_max_ev is not None and fit_min_ev >= fit_max_ev:
        raise ValueError("A energia mínima de ajuste deve ser menor que a máxima.")
    photon_energy = PLANCK_LIGHT_EV_NM / wavelength
    order = np.argsort(photon_energy)
    photon_energy = photon_energy[order]
    tauc_absorption = absorption[order]
    direct = _tauc_fit(photon_energy, tauc_absorption, 2.0, fit_min_ev, fit_max_ev)
    indirect = _tauc_fit(photon_energy, tauc_absorption, 0.5, fit_min_ev, fit_max_ev)
    return {
        "wavelength_nm": wavelength.tolist(),
        "absorbance_au": absorbance.tolist(),
        "photon_energy_ev": photon_energy.tolist(),
        "absorption_coefficient": absorption[order].tolist(),
        "absorption_unit": absorption_unit,
        "peaks": _peak_rows(wavelength, absorbance, peak_prominence_au),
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
        },
    }
