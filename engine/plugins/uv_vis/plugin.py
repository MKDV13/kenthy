"""JSON-RPC actions for the isolated ``uv_vis`` plugin."""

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

logger = logging.getLogger("kenthy.plugins.uv_vis")
ProgressEmitter = Any
_PREPARE_LOCK = threading.Lock()


def prepare_action(action: str) -> None:
    """Prepare all action dependencies serially before executor-thread dispatch."""
    with _PREPARE_LOCK:
        if action == "parse_files":
            from engine.plugins.uv_vis.parser import prepare_parse_dependencies  # noqa: PLC0415

            prepare_parse_dependencies()
        elif action == "analyze_spectrum":
            importlib.import_module("numpy")
            importlib.import_module("scipy.signal")
        elif action == "export_figure":
            from engine.plugins.uv_vis.plotting import prepare_plotting_dependencies  # noqa: PLC0415

            prepare_plotting_dependencies()
        elif action == "batch_process":
            from engine.plugins.uv_vis.parser import prepare_parse_dependencies  # noqa: PLC0415
            from engine.plugins.uv_vis.plotting import prepare_plotting_dependencies  # noqa: PLC0415

            prepare_parse_dependencies()
            importlib.import_module("scipy.signal")
            prepare_plotting_dependencies()


def _json_safe(value: Any) -> Any:
    if isinstance(value, bool) or value is None or isinstance(value, (str, int)):
        return value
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
    values: list[float] = []
    for index, item in enumerate(raw):
        if isinstance(item, bool) or not isinstance(item, (int, float)) or not math.isfinite(item):
            raise RpcError(ErrorCode.INVALID_PARAMS, f"'{field}[{index}]' deve ser finito.")
        values.append(float(item))
    return values


def _optional_finite(raw: Any, field: str) -> float | None:
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(raw):
        raise RpcError(ErrorCode.INVALID_PARAMS, f"'{field}' deve ser finito.")
    return float(raw)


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
    from engine.plugins.uv_vis.parser import parse_spectrum_bytes  # noqa: PLC0415

    datasets: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    total = len(raw_files)
    emit_progress(0.0, f"Lendo {total} arquivo(s) UV-Vis...", "init")
    for index, item in enumerate(raw_files):
        if cancel_event.is_set():
            raise CancelledError("Importação UV-Vis cancelada.")
        name = str(item.get("name") or item.get("filename") or f"espectro_{index + 1}.csv") if isinstance(item, dict) else f"index:{index}"
        try:
            if not isinstance(item, dict):
                raise ValueError("Entrada de arquivo inválida.")
            datasets.append(parse_spectrum_bytes(_read_file(item, name), name))
        except (ValueError, OSError, UnicodeError) as exc:
            logger.warning("Could not parse UV-Vis file '%s': %s", name, exc)
            errors.append({"file": name, "error": str(exc)})
        emit_progress((index + 1) / total * 100.0, f"Processado {index + 1}/{total}: {name}", "parsing")
    if not datasets:
        raise RpcError(ErrorCode.PLUGIN_ERROR, "Nenhum espectro UV-Vis pôde ser lido.", {"errors": errors})
    return {"datasets": datasets, "errors": errors}


def _analyze_params(params: dict[str, Any]) -> dict[str, Any]:
    from engine.plugins.uv_vis.analysis import analyze_spectrum  # noqa: PLC0415

    wavelength = _finite_list(params.get("wavelength_nm"), "wavelength_nm")
    absorbance_raw = params.get("absorbance_au")
    transmittance_raw = params.get("transmittance_fraction")
    absorbance = _finite_list(absorbance_raw, "absorbance_au") if absorbance_raw is not None else None
    transmittance = (
        _finite_list(transmittance_raw, "transmittance_fraction")
        if transmittance_raw is not None
        else None
    )
    try:
        return analyze_spectrum(
            wavelength,
            absorbance,
            transmittance,
            thickness_cm=_optional_finite(params.get("thickness_cm"), "thickness_cm"),
            fit_min_ev=_optional_finite(params.get("fit_min_ev"), "fit_min_ev"),
            fit_max_ev=_optional_finite(params.get("fit_max_ev"), "fit_max_ev"),
            peak_prominence_au=float(params.get("peak_prominence_au", 0.01)),
        )
    except (ValueError, TypeError) as exc:
        raise RpcError(ErrorCode.INVALID_PARAMS, str(exc)) from exc


def _handle_analyze_spectrum(
    params: dict[str, Any],
    emit_progress: ProgressEmitter,
    cancel_event: threading.Event,
) -> dict[str, Any]:
    emit_progress(5.0, "Validando espectro UV-Vis...", "validation")
    if cancel_event.is_set():
        raise CancelledError("Análise UV-Vis cancelada.")
    result = _analyze_params(params)
    if cancel_event.is_set():
        raise CancelledError("Análise UV-Vis cancelada.")
    emit_progress(100.0, "Análise UV-Vis concluída.", "done")
    return result


def _render_series_item(item: dict[str, Any], idx: int) -> dict[str, Any]:
    wavelength = _finite_list(item.get("wavelength_nm"), f"items[{idx}].wavelength_nm")
    absorbance = _finite_list(item.get("absorbance_au"), f"items[{idx}].absorbance_au")
    if len(wavelength) != len(absorbance):
        raise RpcError(ErrorCode.INVALID_PARAMS, "Comprimento de onda e absorbância incompatíveis.")
    return {
        "label": str(item.get("label") or item.get("name") or f"Espectro {idx + 1}"),
        "color": item.get("color"),
        "wavelength_nm": wavelength,
        "absorbance_au": absorbance,
        "thickness_cm": item.get("thickness_cm"),
        "fit_min_ev": item.get("fit_min_ev"),
        "fit_max_ev": item.get("fit_max_ev"),
    }


def _handle_export_figure(
    params: dict[str, Any],
    emit_progress: ProgressEmitter,
    cancel_event: threading.Event,
) -> dict[str, Any]:
    from engine.plugins.uv_vis.plotting import render_uv_vis_figure  # noqa: PLC0415

    raw_series = params.get("series")
    if not isinstance(raw_series, list) or not raw_series:
        raise RpcError(ErrorCode.INVALID_PARAMS, "'series' deve ser uma lista não vazia.")
    series = [
        _render_series_item(item, idx)
        for idx, item in enumerate(raw_series)
        if isinstance(item, dict)
    ]
    if len(series) != len(raw_series):
        raise RpcError(ErrorCode.INVALID_PARAMS, "Cada item de 'series' deve ser um objeto.")
    path_raw = params.get("output_path")
    if not isinstance(path_raw, str) or not path_raw.strip():
        raise RpcError(ErrorCode.INVALID_PARAMS, "'output_path' é obrigatório.")
    emit_progress(10.0, "Renderizando espectros e gráficos Tauc...", "render")
    if cancel_event.is_set():
        raise CancelledError("Exportação UV-Vis cancelada.")
    try:
        result = render_uv_vis_figure(
            series,
            fmt=str(params.get("format", "PNG")),
            dpi=int(params.get("dpi", 300)),
            plot_style=params.get("plot_style") if isinstance(params.get("plot_style"), dict) else None,
            output_path=path_raw,
            overwrite=bool(params.get("overwrite", True)),
        )
    except (ValueError, OSError) as exc:
        raise RpcError(ErrorCode.INVALID_PARAMS, str(exc)) from exc
    emit_progress(100.0, "Figura UV-Vis exportada.", "done")
    return result


def _safe_stem(value: str, index: int) -> str:
    stem = Path(value).stem
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._")
    return (cleaned or f"spectrum_{index + 1}")[:80]


def _handle_batch_process(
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

    def _process(item: Any, index: int) -> dict[str, Any]:
        if not isinstance(item, dict):
            raise ValueError("Item de lote deve ser um objeto.")
        options = item.get("options") if isinstance(item.get("options"), dict) else {}
        analysis = _analyze_params({**options, **item})
        row: dict[str, Any] = {
            "name": str(item.get("name") or item.get("label") or f"Espectro {index + 1}"),
            "analysis": analysis,
        }
        if export_dir is not None:
            from engine.plugins.uv_vis.plotting import render_uv_vis_figure  # noqa: PLC0415

            stem = _safe_stem(row["name"], index)
            fmt = str(params.get("format", "PNG")).upper()
            ext = fmt.lower()
            row["figure"] = render_uv_vis_figure(
                [{
                    "label": row["name"],
                    "wavelength_nm": analysis["wavelength_nm"],
                    "absorbance_au": analysis["absorbance_au"],
                    "thickness_cm": _optional_finite(options.get("thickness_cm"), "thickness_cm"),
                    "fit_min_ev": _optional_finite(options.get("fit_min_ev"), "fit_min_ev"),
                    "fit_max_ev": _optional_finite(options.get("fit_max_ev"), "fit_max_ev"),
                }],
                fmt=fmt,
                dpi=int(params.get("dpi", 300)),
                plot_style=params.get("plot_style") if isinstance(params.get("plot_style"), dict) else None,
                output_path=export_dir / f"{stem}.{ext}",
                overwrite=bool(params.get("overwrite", False)),
            )
        return row

    return run_batch(
        items,
        _process,
        emit_progress=emit_progress,
        cancel_event=cancel_event,
        item_label=lambda item, idx: str(item.get("name") or f"espectro_{idx + 1}") if isinstance(item, dict) else f"index:{idx}",
        stage="batch",
        init_message=f"Iniciando lote UV-Vis ({len(items)} espectro(s))...",
        cancel_message="Processamento em lote UV-Vis cancelado.",
    )


def handle_action(
    action: str,
    params: dict[str, Any],
    emit_progress: ProgressEmitter,
    cancel_event: threading.Event,
) -> dict[str, Any]:
    """Dispatch supported ``uv_vis`` JSON-RPC actions."""
    if action == "parse_files":
        result = _handle_parse_files(params, emit_progress, cancel_event)
    elif action == "analyze_spectrum":
        result = _handle_analyze_spectrum(params, emit_progress, cancel_event)
    elif action == "export_figure":
        result = _handle_export_figure(params, emit_progress, cancel_event)
    elif action == "batch_process":
        result = _handle_batch_process(params, emit_progress, cancel_event)
    else:
        raise RpcError(ErrorCode.METHOD_NOT_FOUND, f"Ação desconhecida em 'uv_vis': '{action}'.")
    return _json_safe(result)
