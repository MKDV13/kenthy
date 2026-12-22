"""Pure impedance normalization, basic EIS metrics, and batch analysis."""

from __future__ import annotations

import math
import threading
from collections.abc import Callable, Sequence
from typing import Any

from engine.core.batch import run_batch
from engine.protocol import CancelledError

ProgressEmitter = Callable[[float, str, str | None], None]


def _finite_series(values: Sequence[float], name: str) -> list[float]:
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence) or not values:
        raise ValueError(f"{name} deve ser uma lista não vazia.")
    output: list[float] = []
    for index, raw in enumerate(values):
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise ValueError(f"{name}[{index}] deve ser numérico.")
        value = float(raw)
        if not math.isfinite(value):
            raise ValueError(f"{name}[{index}] deve ser finito.")
        output.append(value)
    return output


def analyze_spectrum(
    frequency_hz: Sequence[float],
    z_real_ohm: Sequence[float],
    z_imag_ohm: Sequence[float],
    phase_deg: Sequence[float] | None = None,
    *,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Sort and validate an impedance spectrum; return canonical SI series and metrics."""
    if cancel_event is not None and cancel_event.is_set():
        raise CancelledError("Análise EIS cancelada.")
    frequency = _finite_series(frequency_hz, "frequency_hz")
    real = _finite_series(z_real_ohm, "z_real_ohm")
    imaginary = _finite_series(z_imag_ohm, "z_imag_ohm")
    if len({len(frequency), len(real), len(imaginary)}) != 1:
        raise ValueError("Frequência, Z' e Z'' devem ter o mesmo número de pontos.")
    if len(frequency) < 3:
        raise ValueError("O espectro precisa de pelo menos três pontos.")
    phase = _finite_series(phase_deg, "phase_deg") if phase_deg is not None else None
    if phase is not None and len(phase) != len(frequency):
        raise ValueError("A fase deve ter o mesmo número de pontos que a impedância.")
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
    if cancel_event is not None and cancel_event.is_set():
        raise CancelledError("Análise EIS cancelada.")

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
    }
    if any(not math.isfinite(value) for value in (*magnitude, *normalized_phase)):
        raise ValueError("O espectro excede os limites numéricos representáveis.")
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
        "units": {
            "frequency": "Hz",
            "impedance": "Ω",
            "phase": "°",
        },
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
