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

    try:
        return analyze_time_series(
            _finite_list(params.get("time_s"), "time_s"),
            _finite_list(params.get("current_a"), "current_a"),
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
    if not isinstance(output_path, str) or not output_path.strip():
        raise RpcError(ErrorCode.INVALID_PARAMS, "'output_path' é obrigatório.")
    emit_progress(10.0, "Renderizando curvas i(t)...", "render")
    if cancel_event.is_set():
        raise CancelledError("Exportação i(t) cancelada.")
    try:
        result = render_time_current_figure(
            series,
            fmt=str(params.get("format", "PNG")),
            dpi=int(params.get("dpi", 300)),
            plot_style=params.get("plot_style") if isinstance(params.get("plot_style"), dict) else None,
            output_path=output_path,
            overwrite=True,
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
        analysis = _analyze_params(item)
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
    elif action == "export_figure":
        result = _handle_export(params, emit_progress, cancel_event)
    elif action == "batch_process":
        result = _handle_batch(params, emit_progress, cancel_event)
    else:
        raise RpcError(ErrorCode.METHOD_NOT_FOUND, f"Ação desconhecida em 'i_t': '{action}'.")
    return _json_safe(result)
