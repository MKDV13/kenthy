"""JSON-RPC actions for the isolated EIS plugin."""

from __future__ import annotations

import base64
import logging
import threading
from pathlib import Path
from typing import Any

from engine.protocol import CancelledError, ErrorCode, RpcError

logger = logging.getLogger("kenthy.plugins.eis")
ProgressEmitter = Any
_PREPARE_LOCK = threading.Lock()


def prepare_action(action: str) -> None:
    """Load optional dependencies before dispatching work to executor threads."""
    with _PREPARE_LOCK:
        if action == "export_figure":
            from engine.plugins.eis.plotting import prepare_plotting_dependencies  # noqa: PLC0415

            prepare_plotting_dependencies()


def _read_content(item: dict[str, Any]) -> bytes:
    if item.get("content_base64") is not None:
        return base64.b64decode(str(item["content_base64"]), validate=True)
    if item.get("content_text") is not None:
        return str(item["content_text"]).encode("utf-8")
    if item.get("path") is not None:
        return Path(str(item["path"])).read_bytes()
    raise ValueError("Informe path, content_text ou content_base64 para o arquivo.")


def _parse_files(
    params: dict[str, Any],
    emit_progress: ProgressEmitter,
    cancel_event: threading.Event,
) -> dict[str, Any]:
    raw_files = params.get("files")
    if not isinstance(raw_files, list) or not raw_files:
        raise RpcError(ErrorCode.INVALID_PARAMS, "'files' deve ser uma lista não vazia.")
    from engine.plugins.eis.parser import parse_eis_bytes  # noqa: PLC0415

    datasets: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    total = len(raw_files)
    emit_progress(0.0, f"Lendo {total} arquivo(s) EIS...", "init")
    for index, item in enumerate(raw_files):
        if cancel_event.is_set():
            raise CancelledError("Importação EIS cancelada.")
        name = str(item.get("name") or item.get("filename") or f"espectro_{index + 1}.csv") if isinstance(item, dict) else f"índice:{index}"
        try:
            if not isinstance(item, dict):
                raise ValueError("Entrada de arquivo inválida.")
            datasets.append(parse_eis_bytes(_read_content(item), name))
        except (ValueError, OSError, UnicodeError) as exc:
            logger.warning("Could not parse EIS file '%s': %s", name, exc)
            errors.append({"file": name, "error": str(exc)})
        emit_progress((index + 1) / total * 100.0, f"Processado {index + 1}/{total}: {name}", "parsing")
    if not datasets:
        detail = f" ({errors[0]['file']}: {errors[0]['error']})" if errors else ""
        raise RpcError(
            ErrorCode.PLUGIN_ERROR,
            f"Nenhum espectro EIS pôde ser lido.{detail}",
            {"errors": errors},
        )
    return {"datasets": datasets, "errors": errors}


def _handle_analyze(
    params: dict[str, Any],
    emit_progress: ProgressEmitter,
    cancel_event: threading.Event,
) -> dict[str, Any]:
    from engine.plugins.eis.analysis import analyze_spectrum  # noqa: PLC0415

    emit_progress(5.0, "Validando espectro EIS...", "validation")
    try:
        result = analyze_spectrum(
            params.get("frequency_hz", []),
            params.get("z_real_ohm", []),
            params.get("z_imag_ohm", []),
            params.get("phase_deg"),
            cancel_event=cancel_event,
        )
    except ValueError as exc:
        raise RpcError(ErrorCode.INVALID_PARAMS, str(exc)) from exc
    if cancel_event.is_set():
        raise CancelledError("Análise EIS cancelada.")
    emit_progress(100.0, "Análise EIS concluída.", "done")
    return result


def _handle_export(
    params: dict[str, Any],
    emit_progress: ProgressEmitter,
    cancel_event: threading.Event,
) -> dict[str, Any]:
    from engine.plugins.eis.plotting import render_eis_figure  # noqa: PLC0415

    raw_series = params.get("series")
    if not isinstance(raw_series, list) or not raw_series or any(not isinstance(item, dict) for item in raw_series):
        raise RpcError(ErrorCode.INVALID_PARAMS, "'series' deve ser uma lista não vazia de objetos.")
    output_path = params.get("output_path")
    if output_path is not None and (not isinstance(output_path, str) or not output_path.strip()):
        raise RpcError(ErrorCode.INVALID_PARAMS, "'output_path' deve ser um caminho válido.")
    if cancel_event.is_set():
        raise CancelledError("Exportação EIS cancelada.")
    emit_progress(10.0, "Renderizando Nyquist e Bode...", "render")
    try:
        result = render_eis_figure(
            raw_series,
            fmt=str(params.get("format", "PNG")),
            dpi=int(params.get("dpi", 300)),
            plot_style=params.get("plot_style") if isinstance(params.get("plot_style"), dict) else None,
            output_path=output_path,
            overwrite=bool(params.get("overwrite", False)),
        )
    except (ValueError, OSError) as exc:
        raise RpcError(ErrorCode.INVALID_PARAMS, str(exc)) from exc
    emit_progress(100.0, "Figura EIS exportada.", "done")
    return result


def _handle_batch(
    params: dict[str, Any],
    emit_progress: ProgressEmitter,
    cancel_event: threading.Event,
) -> dict[str, Any]:
    from engine.plugins.eis.analysis import analyze_batch  # noqa: PLC0415

    items = params.get("items")
    if not isinstance(items, list):
        raise RpcError(ErrorCode.INVALID_PARAMS, "'items' deve ser uma lista.")
    return analyze_batch(items, emit_progress=emit_progress, cancel_event=cancel_event)


def handle_action(
    action: str,
    params: dict[str, Any],
    emit_progress: ProgressEmitter,
    cancel_event: threading.Event,
) -> dict[str, Any]:
    """Dispatch an action declared by the EIS manifest."""
    if action == "parse_files":
        return _parse_files(params, emit_progress, cancel_event)
    if action == "analyze_spectrum":
        return _handle_analyze(params, emit_progress, cancel_event)
    if action == "export_figure":
        return _handle_export(params, emit_progress, cancel_event)
    if action == "batch_process":
        return _handle_batch(params, emit_progress, cancel_event)
    raise RpcError(ErrorCode.METHOD_NOT_FOUND, f"Ação desconhecida em 'eis': '{action}'.")
