"""JSON-RPC actions for the isolated EIS plugin."""

from __future__ import annotations

import base64
import importlib
import logging
import math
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
        if action in {"analyze_spectrum", "validate_kk", "batch_process"}:
            importlib.import_module("numpy")
        elif action == "fit_eec":
            importlib.import_module("numpy")
            importlib.import_module("scipy.optimize")
        elif action == "export_figure":
            from engine.plugins.eis.plotting import prepare_plotting_dependencies  # noqa: PLC0415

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


def _optional_bool_list(raw: Any, field: str) -> list[bool] | None:
    if raw is None:
        return None
    if not isinstance(raw, list):
        raise RpcError(ErrorCode.INVALID_PARAMS, f"'{field}' deve ser uma lista booleana.")
    if any(not isinstance(item, bool) for item in raw):
        raise RpcError(ErrorCode.INVALID_PARAMS, f"'{field}' deve conter apenas valores booleanos.")
    return list(raw)


def _optional_finite(raw: Any, field: str) -> float | None:
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(raw):
        raise RpcError(ErrorCode.INVALID_PARAMS, f"'{field}' deve ser finito.")
    return float(raw)


def _optional_int(raw: Any, field: str) -> int | None:
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise RpcError(ErrorCode.INVALID_PARAMS, f"'{field}' deve ser um inteiro.")
    return raw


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

    options = params.get("options") if isinstance(params.get("options"), dict) else {}
    default_dedup = bool(params.get("deduplicate_frequencies", options.get("deduplicate_frequencies", False)))
    default_auto_inv = bool(
        params.get("auto_invert_capacitive_imag", options.get("auto_invert_capacitive_imag", True))
    )

    datasets: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    total = len(raw_files)
    emit_progress(0.0, f"Lendo {total} arquivo(s) EIS...", "init")
    for index, item in enumerate(raw_files):
        if cancel_event.is_set():
            raise CancelledError("Importação EIS cancelada.")
        name = (
            str(item.get("name") or item.get("filename") or f"espectro_{index + 1}.csv")
            if isinstance(item, dict)
            else f"índice:{index}"
        )
        try:
            if not isinstance(item, dict):
                raise ValueError("Entrada de arquivo inválida.")
            datasets.append(
                parse_eis_bytes(
                    _read_content(item),
                    name,
                    deduplicate_frequencies=bool(item.get("deduplicate_frequencies", default_dedup)),
                    auto_invert_capacitive_imag=bool(
                        item.get("auto_invert_capacitive_imag", default_auto_inv)
                    ),
                )
            )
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

    outlier_mask = _optional_bool_list(params.get("outlier_mask"), "outlier_mask")
    emit_progress(5.0, "Validando espectro EIS...", "validation")
    try:
        result = analyze_spectrum(
            params.get("frequency_hz", []),
            params.get("z_real_ohm", []),
            params.get("z_imag_ohm", []),
            params.get("phase_deg"),
            outlier_mask=outlier_mask,
            cancel_event=cancel_event,
        )
    except ValueError as exc:
        raise RpcError(ErrorCode.INVALID_PARAMS, str(exc)) from exc
    if cancel_event.is_set():
        raise CancelledError("Análise EIS cancelada.")
    emit_progress(100.0, "Análise EIS concluída.", "done")
    return result


def _handle_validate_kk(
    params: dict[str, Any],
    emit_progress: ProgressEmitter,
    cancel_event: threading.Event,
) -> dict[str, Any]:
    from engine.plugins.eis.analysis import validate_kk  # noqa: PLC0415

    outlier_mask = _optional_bool_list(params.get("outlier_mask"), "outlier_mask")
    mu_threshold = _optional_finite(params.get("mu_threshold"), "mu_threshold")
    residual_threshold_pct = _optional_finite(
        params.get("residual_threshold_pct"), "residual_threshold_pct"
    )
    m_rc = _optional_int(params.get("m_rc"), "m_rc")
    max_rc_elements = _optional_int(params.get("max_rc_elements"), "max_rc_elements")

    emit_progress(5.0, "Preparando validação Kramers-Kronig...", "validation")
    if cancel_event.is_set():
        raise CancelledError("Validação Kramers-Kronig cancelada.")
    try:
        result = validate_kk(
            params.get("frequency_hz", []),
            params.get("z_real_ohm", []),
            params.get("z_imag_ohm", []),
            outlier_mask=outlier_mask,
            mu_threshold=0.85 if mu_threshold is None else mu_threshold,
            max_rc_elements=max_rc_elements,
            m_rc=m_rc,
            add_cap=bool(params.get("add_cap", True)),
            add_ind=bool(params.get("add_ind", True)),
            residual_threshold_pct=1.0 if residual_threshold_pct is None else residual_threshold_pct,
            emit_progress=emit_progress,
            cancel_event=cancel_event,
        )
    except (ValueError, TypeError) as exc:
        raise RpcError(ErrorCode.INVALID_PARAMS, str(exc)) from exc
    if cancel_event.is_set():
        raise CancelledError("Validação Kramers-Kronig cancelada.")
    emit_progress(100.0, "Validação Kramers-Kronig concluída.", "done")
    return result


def _handle_fit_eec(
    params: dict[str, Any],
    emit_progress: ProgressEmitter,
    cancel_event: threading.Event,
) -> dict[str, Any]:
    from engine.plugins.eis.analysis import fit_eec  # noqa: PLC0415

    outlier_mask = _optional_bool_list(params.get("outlier_mask"), "outlier_mask")
    max_nfev = _optional_int(params.get("max_nfev"), "max_nfev")
    initial_guess = params.get("initial_guess")
    if initial_guess is not None and not isinstance(initial_guess, dict):
        raise RpcError(ErrorCode.INVALID_PARAMS, "'initial_guess' deve ser um objeto.")

    emit_progress(5.0, "Preparando ajuste CNLS/EEC...", "validation")
    if cancel_event.is_set():
        raise CancelledError("Ajuste EEC cancelado.")
    try:
        result = fit_eec(
            params.get("frequency_hz", []),
            params.get("z_real_ohm", []),
            params.get("z_imag_ohm", []),
            model=str(params.get("model", "randles_cpe")),
            outlier_mask=outlier_mask,
            weighting=str(params.get("weighting", "modulus")),
            initial_guess=initial_guess,
            max_nfev=2000 if max_nfev is None else max_nfev,
            emit_progress=emit_progress,
            cancel_event=cancel_event,
        )
    except (ValueError, TypeError) as exc:
        raise RpcError(ErrorCode.INVALID_PARAMS, str(exc)) from exc
    if cancel_event.is_set():
        raise CancelledError("Ajuste EEC cancelado.")
    emit_progress(100.0, "Ajuste EEC concluído.", "done")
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
    overwrite_raw = params.get("overwrite", False)
    if not isinstance(overwrite_raw, bool):
        raise RpcError(ErrorCode.INVALID_PARAMS, "Campo 'overwrite' deve ser booleano.")
    if cancel_event.is_set():
        raise CancelledError("Exportação EIS cancelada.")
    emit_progress(10.0, "Renderizando Nyquist e Bode...", "render")
    try:
        result = render_eis_figure(
            raw_series,
            fmt=fmt_raw,
            dpi=dpi_raw,
            plot_style=params.get("plot_style") if isinstance(params.get("plot_style"), dict) else None,
            output_path=output_path,
            return_base64=bool(params.get("return_base64", False)),
            overwrite=overwrite_raw,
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
        result = _parse_files(params, emit_progress, cancel_event)
    elif action == "analyze_spectrum":
        result = _handle_analyze(params, emit_progress, cancel_event)
    elif action == "validate_kk":
        result = _handle_validate_kk(params, emit_progress, cancel_event)
    elif action == "fit_eec":
        result = _handle_fit_eec(params, emit_progress, cancel_event)
    elif action == "export_figure":
        result = _handle_export(params, emit_progress, cancel_event)
    elif action == "batch_process":
        result = _handle_batch(params, emit_progress, cancel_event)
    else:
        raise RpcError(ErrorCode.METHOD_NOT_FOUND, f"Ação desconhecida em 'eis': '{action}'.")
    return _json_safe(result)
