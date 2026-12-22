"""JSON-RPC actions for isolated chronoamperometry plugin ``i_t``."""

from __future__ import annotations

import base64
import importlib
import logging
import math
import re
import threading
from pathlib import Path
from typing import Any

from engine.core.batch import run_batch
from engine.protocol import CancelledError, ErrorCode, RpcError

logger = logging.getLogger("kenthy.plugins.i_t")
ProgressEmitter = Any
_PREPARE_LOCK = threading.Lock()


def prepare_action(action: str) -> None:
    """Load all action dependencies under a lock before worker dispatch."""
    with _PREPARE_LOCK:
        if action == "parse_files":
            from engine.plugins.i_t.parser import prepare_parse_dependencies  # noqa: PLC0415

            prepare_parse_dependencies()
        elif action == "analyze_time_series":
            importlib.import_module("numpy")
            importlib.import_module("scipy.optimize")
        elif action in {"analyze_photoresponse", "analyze_sensor_cycles"}:
            importlib.import_module("numpy")
        elif action == "export_figure":
            from engine.plugins.i_t.plotting import prepare_plotting_dependencies  # noqa: PLC0415

            prepare_plotting_dependencies()
        elif action == "batch_process":
            from engine.plugins.i_t.parser import prepare_parse_dependencies  # noqa: PLC0415
            from engine.plugins.i_t.plotting import prepare_plotting_dependencies  # noqa: PLC0415

            prepare_parse_dependencies()
            importlib.import_module("scipy.optimize")
            prepare_plotting_dependencies()


def _json_safe(value: Any) -> Any:
    if isinstance(value, bool) or value is None or isinstance(value, (str, int)):
        return value
    cls = type(value)
    if cls.__module__ == "numpy":
        if cls.__name__ == "bool_":
            return bool(value)
        if "int" in cls.__name__.lower() or "uint" in cls.__name__.lower():
            return int(value)
        if "float" in cls.__name__.lower():
            fval = float(value)
            return fval if math.isfinite(fval) else None
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    return value


def _finite_list(raw: Any, field: str) -> list[float]:
    if not isinstance(raw, list) or not raw:
        raise RpcError(ErrorCode.INVALID_PARAMS, f"'{field}' deve ser uma lista não vazia.")
    result: list[float] = []
    for index, value in enumerate(raw):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise RpcError(ErrorCode.INVALID_PARAMS, f"'{field}[{index}]' deve ser finito.")
        result.append(float(value))
    return result


def _optional_finite(raw: Any, field: str) -> float | None:
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(raw):
        raise RpcError(ErrorCode.INVALID_PARAMS, f"'{field}' deve ser finito.")
    return float(raw)


def _optional_int(raw: Any, field: str, default: int) -> int:
    if raw is None:
        return default
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise RpcError(ErrorCode.INVALID_PARAMS, f"'{field}' deve ser um inteiro.")
    return raw


def _optional_bool_list(raw: Any, field: str, expected_len: int) -> list[bool] | None:
    if raw is None:
        return None
    if not isinstance(raw, list) or len(raw) != expected_len:
        raise RpcError(
            ErrorCode.INVALID_PARAMS,
            f"'{field}' deve ser uma lista booleana de tamanho {expected_len}.",
        )
    if any(not isinstance(item, bool) for item in raw):
        raise RpcError(ErrorCode.INVALID_PARAMS, f"'{field}' deve conter apenas valores booleanos.")
    return list(raw)


def _optional_window(raw: Any, field: str) -> tuple[float, float] | None:
    if raw is None:
        return None
    if not isinstance(raw, list) or len(raw) != 2:
        raise RpcError(ErrorCode.INVALID_PARAMS, f"'{field}' deve ser uma lista [início, fim].")
    start = _optional_finite(raw[0], f"{field}[0]")
    end = _optional_finite(raw[1], f"{field}[1]")
    if start is None or end is None or start >= end:
        raise RpcError(ErrorCode.INVALID_PARAMS, f"'{field}' deve ter início < fim finitos.")
    return start, end


def _read_file(item: dict[str, Any], filename: str) -> bytes:
    if item.get("content_base64") is not None:
        return base64.b64decode(str(item["content_base64"]), validate=True)
    if item.get("content_text") is not None:
        return str(item["content_text"]).encode("utf-8")
    if item.get("path") is not None:
        return Path(str(item["path"])).read_bytes()
    raise ValueError(f"'{filename}': informe path, content_text ou content_base64.")


def _handle_parse_files(
    params: dict[str, Any],
    emit_progress: ProgressEmitter,
    cancel_event: threading.Event,
) -> dict[str, Any]:
    raw_files = params.get("files")
    if not isinstance(raw_files, list) or not raw_files:
        raise RpcError(ErrorCode.INVALID_PARAMS, "'files' deve ser uma lista não vazia.")
    from engine.plugins.i_t.parser import parse_time_current_bytes  # noqa: PLC0415

    datasets: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    total = len(raw_files)
    emit_progress(0.0, f"Lendo {total} arquivo(s) i(t)...", "init")
    for index, item in enumerate(raw_files):
        if cancel_event.is_set():
            raise CancelledError("Importação i(t) cancelada.")
        name = str(item.get("name") or item.get("filename") or f"serie_{index + 1}.csv") if isinstance(item, dict) else f"index:{index}"
        try:
            if not isinstance(item, dict):
                raise ValueError("Entrada de arquivo inválida.")
            datasets.append(parse_time_current_bytes(_read_file(item, name), name))
        except (ValueError, OSError, UnicodeError) as exc:
            logger.warning("Could not parse i(t) file '%s': %s", name, exc)
            errors.append({"file": name, "error": str(exc)})
        emit_progress((index + 1) / total * 100.0, f"Processado {index + 1}/{total}: {name}", "parsing")
    if not datasets:
        raise RpcError(ErrorCode.PLUGIN_ERROR, "Nenhuma série i(t) pôde ser lida.", {"errors": errors})
    return {"datasets": datasets, "errors": errors}


def _analyze_params(params: dict[str, Any]) -> dict[str, Any]:
    from engine.plugins.i_t.analysis import analyze_time_series  # noqa: PLC0415

    time_s = _finite_list(params.get("time_s"), "time_s")
    current_a = _finite_list(params.get("current_a"), "current_a")
    voltage_raw = params.get("voltage_v")
    voltage_v = _finite_list(voltage_raw, "voltage_v") if voltage_raw is not None else None
    outlier_mask = _optional_bool_list(params.get("outlier_mask"), "outlier_mask", len(time_s))
    try:
        return analyze_time_series(
            time_s,
            current_a,
            voltage_v=voltage_v,
            outlier_mask=outlier_mask,
            t0_bruto=_optional_finite(params.get("t0_bruto"), "t0_bruto"),
            voltage_zero_tolerance_v=_optional_finite(
                params.get("voltage_zero_tolerance_v"), "voltage_zero_tolerance_v"
            )
            if params.get("voltage_zero_tolerance_v") is not None
            else 1e-3,
            spike_mad_sigma=_optional_finite(params.get("spike_mad_sigma"), "spike_mad_sigma")
            if params.get("spike_mad_sigma") is not None
            else 5.0,
            spike_initial_window_points=_optional_int(
                params.get("spike_initial_window_points"), "spike_initial_window_points", 10
            ),
            exclude_initial_spike=bool(params.get("exclude_initial_spike", True)),
            stability_skip_initial_fraction=_optional_finite(
                params.get("stability_skip_initial_fraction"), "stability_skip_initial_fraction"
            )
            if params.get("stability_skip_initial_fraction") is not None
            else 0.0,
        )
    except (ValueError, TypeError) as exc:
        raise RpcError(ErrorCode.INVALID_PARAMS, str(exc)) from exc


def _handle_analyze(
    params: dict[str, Any],
    emit_progress: ProgressEmitter,
    cancel_event: threading.Event,
) -> dict[str, Any]:
    emit_progress(5.0, "Validando série i(t)...", "validation")
    if cancel_event.is_set():
        raise CancelledError("Análise i(t) cancelada.")
    result = _analyze_params(params)
    if cancel_event.is_set():
        raise CancelledError("Análise i(t) cancelada.")
    emit_progress(100.0, "Análise i(t) concluída.", "done")
    return result


def _handle_analyze_photoresponse(
    params: dict[str, Any],
    emit_progress: ProgressEmitter,
    cancel_event: threading.Event,
) -> dict[str, Any]:
    from engine.plugins.i_t.analysis import analyze_photoresponse  # noqa: PLC0415

    emit_progress(5.0, "Validando série de fotorresposta...", "validation")
    if cancel_event.is_set():
        raise CancelledError("Análise de fotorresposta cancelada.")
    time_s = _finite_list(params.get("time_s"), "time_s")
    current_a = _finite_list(params.get("current_a"), "current_a")
    outlier_mask = _optional_bool_list(params.get("outlier_mask"), "outlier_mask", len(time_s))
    dark_window = _optional_window(params.get("dark_window_s"), "dark_window_s")
    light_window = _optional_window(params.get("light_window_s"), "light_window_s")
    if cancel_event.is_set():
        raise CancelledError("Análise de fotorresposta cancelada.")
    emit_progress(50.0, "Calculando figuras de mérito de fotorresposta...", "analysis")
    try:
        result = analyze_photoresponse(
            time_s,
            current_a,
            outlier_mask=outlier_mask,
            t0_bruto=_optional_finite(params.get("t0_bruto"), "t0_bruto"),
            dark_window_s=dark_window,
            light_window_s=light_window,
            optical_power_w=_optional_finite(params.get("optical_power_w"), "optical_power_w"),
            irradiance_w_cm2=_optional_finite(params.get("irradiance_w_cm2"), "irradiance_w_cm2"),
            active_area_cm2=_optional_finite(params.get("active_area_cm2"), "active_area_cm2"),
            wavelength_nm=_optional_finite(params.get("wavelength_nm"), "wavelength_nm"),
            rise_low_frac=_optional_finite(params.get("rise_low_frac"), "rise_low_frac")
            if params.get("rise_low_frac") is not None
            else 0.1,
            rise_high_frac=_optional_finite(params.get("rise_high_frac"), "rise_high_frac")
            if params.get("rise_high_frac") is not None
            else 0.9,
        )
    except (ValueError, TypeError) as exc:
        raise RpcError(ErrorCode.INVALID_PARAMS, str(exc)) from exc
    if cancel_event.is_set():
        raise CancelledError("Análise de fotorresposta cancelada.")
    emit_progress(100.0, "Análise de fotorresposta concluída.", "done")
    return result


def _handle_analyze_sensor_cycles(
    params: dict[str, Any],
    emit_progress: ProgressEmitter,
    cancel_event: threading.Event,
) -> dict[str, Any]:
    from engine.plugins.i_t.analysis import analyze_sensor_cycles  # noqa: PLC0415

    emit_progress(5.0, "Validando série de ciclos de sensor...", "validation")
    if cancel_event.is_set():
        raise CancelledError("Análise de ciclos de sensor cancelada.")
    time_s = _finite_list(params.get("time_s"), "time_s")
    current_a = _finite_list(params.get("current_a"), "current_a")
    outlier_mask = _optional_bool_list(params.get("outlier_mask"), "outlier_mask", len(time_s))
    if cancel_event.is_set():
        raise CancelledError("Análise de ciclos de sensor cancelada.")
    emit_progress(50.0, "Segmentando ciclos ON/OFF...", "analysis")
    try:
        result = analyze_sensor_cycles(
            time_s,
            current_a,
            outlier_mask=outlier_mask,
            t0_bruto=_optional_finite(params.get("t0_bruto"), "t0_bruto"),
            threshold_a=_optional_finite(params.get("threshold_a"), "threshold_a"),
            hysteresis_fraction=_optional_finite(
                params.get("hysteresis_fraction"), "hysteresis_fraction"
            )
            if params.get("hysteresis_fraction") is not None
            else 0.1,
            min_cycle_points=_optional_int(params.get("min_cycle_points"), "min_cycle_points", 3),
            rise_low_frac=_optional_finite(params.get("rise_low_frac"), "rise_low_frac")
            if params.get("rise_low_frac") is not None
            else 0.1,
            rise_high_frac=_optional_finite(params.get("rise_high_frac"), "rise_high_frac")
            if params.get("rise_high_frac") is not None
            else 0.9,
        )
    except (ValueError, TypeError) as exc:
        raise RpcError(ErrorCode.INVALID_PARAMS, str(exc)) from exc
    if cancel_event.is_set():
        raise CancelledError("Análise de ciclos de sensor cancelada.")
    emit_progress(100.0, "Análise de ciclos de sensor concluída.", "done")
    return result


def _render_item(item: dict[str, Any], index: int) -> dict[str, Any]:
    time_values = _finite_list(item.get("time_s"), f"series[{index}].time_s")
    current_values = _finite_list(item.get("current_a"), f"series[{index}].current_a")
    if len(time_values) != len(current_values):
        raise RpcError(ErrorCode.INVALID_PARAMS, "Tempo e corrente devem ter o mesmo tamanho.")
    return {
        "label": str(item.get("label") or item.get("name") or f"Série {index + 1}"),
        "color": item.get("color"),
        "time_s": time_values,
        "current_a": current_values,
    }


def _handle_export(
    params: dict[str, Any],
    emit_progress: ProgressEmitter,
    cancel_event: threading.Event,
) -> dict[str, Any]:
    from engine.plugins.i_t.plotting import render_time_current_figure  # noqa: PLC0415

    raw_series = params.get("series")
    if not isinstance(raw_series, list) or not raw_series:
        raise RpcError(ErrorCode.INVALID_PARAMS, "'series' deve ser uma lista não vazia.")
    series = [_render_item(item, index) for index, item in enumerate(raw_series) if isinstance(item, dict)]
    if len(series) != len(raw_series):
        raise RpcError(ErrorCode.INVALID_PARAMS, "Cada item de 'series' deve ser um objeto.")
    output_path = params.get("output_path")
    if output_path is not None and (not isinstance(output_path, str) or not output_path.strip()):
        raise RpcError(ErrorCode.INVALID_PARAMS, "'output_path' deve ser um caminho válido.")
    fmt_raw = params.get("format")
    if fmt_raw is not None and (
        not isinstance(fmt_raw, str) or fmt_raw.strip().upper() not in {"PNG", "SVG", "PDF"}
    ):
        raise RpcError(ErrorCode.INVALID_PARAMS, "Formato deve ser PNG, SVG ou PDF.")
    dpi_raw = params.get("dpi")
    if dpi_raw is not None and (
        isinstance(dpi_raw, bool) or not isinstance(dpi_raw, int) or dpi_raw not in {150, 300, 600}
    ):
        raise RpcError(ErrorCode.INVALID_PARAMS, "DPI deve ser 150, 300 ou 600.")
    overwrite_raw = params.get("overwrite", True)
    if not isinstance(overwrite_raw, bool):
        raise RpcError(ErrorCode.INVALID_PARAMS, "Campo 'overwrite' deve ser booleano.")
    emit_progress(10.0, "Renderizando curvas i(t)...", "render")
    if cancel_event.is_set():
        raise CancelledError("Exportação i(t) cancelada.")
    try:
        result = render_time_current_figure(
            series,
            fmt=fmt_raw,
            dpi=dpi_raw,
            plot_style=params.get("plot_style") if isinstance(params.get("plot_style"), dict) else None,
            output_path=output_path,
            return_base64=bool(params.get("return_base64", False)),
            overwrite=overwrite_raw,
        )
    except (ValueError, OSError) as exc:
        raise RpcError(ErrorCode.INVALID_PARAMS, str(exc)) from exc
    emit_progress(100.0, "Figura i(t) exportada.", "done")
    return result


def _safe_stem(value: str, index: int) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(value).stem).strip("._")
    return (cleaned or f"chronoamperometry_{index + 1}")[:80]


def _handle_batch(
    params: dict[str, Any],
    emit_progress: ProgressEmitter,
    cancel_event: threading.Event,
) -> dict[str, Any]:
    items = params.get("items")
    if not isinstance(items, list):
        raise RpcError(ErrorCode.INVALID_PARAMS, "'items' deve ser uma lista.")
    export_dir_raw = params.get("export_dir")
    export_dir = Path(str(export_dir_raw)).expanduser() if export_dir_raw else None
    if export_dir is not None and not export_dir.is_dir():
        raise RpcError(ErrorCode.INVALID_PARAMS, f"Diretório de exportação inexistente: {export_dir}")

    def process(item: Any, index: int) -> dict[str, Any]:
        if not isinstance(item, dict):
            raise ValueError("Item de lote deve ser um objeto.")
        options = item.get("options") if isinstance(item.get("options"), dict) else {}
        analysis = _analyze_params({**options, **item})
        row: dict[str, Any] = {
            "name": str(item.get("name") or item.get("label") or f"Série {index + 1}"),
            "analysis": analysis,
        }
        if export_dir is not None:
            from engine.plugins.i_t.plotting import render_time_current_figure  # noqa: PLC0415

            fmt = str(params.get("format", "PNG")).upper()
            row["figure"] = render_time_current_figure(
                [{"label": row["name"], "time_s": analysis["time_s"], "current_a": analysis["current_a"]}],
                fmt=fmt,
                dpi=int(params.get("dpi", 300)),
                plot_style=params.get("plot_style") if isinstance(params.get("plot_style"), dict) else None,
                output_path=export_dir / f"{_safe_stem(row['name'], index)}.{fmt.lower()}",
                overwrite=bool(params.get("overwrite", False)),
            )
        return row

    return run_batch(
        items,
        process,
        emit_progress=emit_progress,
        cancel_event=cancel_event,
        item_label=lambda item, index: str(item.get("name") or f"serie_{index + 1}") if isinstance(item, dict) else f"index:{index}",
        stage="batch",
        init_message=f"Iniciando lote i(t) ({len(items)} série(s))...",
        cancel_message="Processamento em lote i(t) cancelado.",
    )


def handle_action(
    action: str,
    params: dict[str, Any],
    emit_progress: ProgressEmitter,
    cancel_event: threading.Event,
) -> dict[str, Any]:
    if action == "parse_files":
        result = _handle_parse_files(params, emit_progress, cancel_event)
    elif action == "analyze_time_series":
        result = _handle_analyze(params, emit_progress, cancel_event)
    elif action == "analyze_photoresponse":
        result = _handle_analyze_photoresponse(params, emit_progress, cancel_event)
    elif action == "analyze_sensor_cycles":
        result = _handle_analyze_sensor_cycles(params, emit_progress, cancel_event)
    elif action == "export_figure":
        result = _handle_export(params, emit_progress, cancel_event)
    elif action == "batch_process":
        result = _handle_batch(params, emit_progress, cancel_event)
    else:
        raise RpcError(ErrorCode.METHOD_NOT_FOUND, f"Ação desconhecida em 'i_t': '{action}'.")
    return _json_safe(result)
