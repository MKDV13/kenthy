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
        elif action == "analyze_beer_lambert":
            importlib.import_module("numpy")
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
    from engine.plugins.uv_vis.parser import parse_spectra_bytes  # noqa: PLC0415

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
            datasets.extend(parse_spectra_bytes(_read_file(item, name), name))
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
    outlier_mask = _optional_bool_list(params.get("outlier_mask"), "outlier_mask", len(wavelength))
    try:
        return analyze_spectrum(
            wavelength,
            absorbance,
            transmittance,
            outlier_mask=outlier_mask,
            thickness_cm=_optional_finite(params.get("thickness_cm"), "thickness_cm"),
            fit_min_ev=_optional_finite(params.get("fit_min_ev"), "fit_min_ev"),
            fit_max_ev=_optional_finite(params.get("fit_max_ev"), "fit_max_ev"),
            peak_prominence_au=float(params.get("peak_prominence_au", 0.01)),
            baseline_offset=bool(params.get("baseline_offset", False)),
            baseline_min_nm=float(params.get("baseline_min_nm", 780.0)),
            baseline_max_nm=float(params.get("baseline_max_nm", 880.0)),
            baseline_stat=str(params.get("baseline_stat", "mean")),
            normalization=str(params.get("normalization", "none")),
            saturation_threshold_au=float(params.get("saturation_threshold_au", 2.5)),
            derivative_window=_optional_int(params.get("derivative_window"), "derivative_window", 11),
            derivative_polyorder=_optional_int(params.get("derivative_polyorder"), "derivative_polyorder", 3),
            makula_baseline=bool(params.get("makula_baseline", False)),
            makula_baseline_min_ev=_optional_finite(params.get("makula_baseline_min_ev"), "makula_baseline_min_ev"),
            makula_baseline_max_ev=_optional_finite(params.get("makula_baseline_max_ev"), "makula_baseline_max_ev"),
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


def _interpolate_absorbance(item: dict[str, Any], target_wl: float, label: str) -> float:
    import numpy as np  # noqa: PLC0415

    wl = _finite_list(item.get("wavelength_nm"), f"{label}.wavelength_nm")
    ab = _finite_list(item.get("absorbance_au"), f"{label}.absorbance_au")
    if len(wl) != len(ab):
        raise RpcError(ErrorCode.INVALID_PARAMS, f"'{label}': comprimentos de onda e absorbâncias incompatíveis.")
    wl_arr = np.asarray(wl, dtype=float)
    ab_arr = np.asarray(ab, dtype=float)
    order = np.argsort(wl_arr)
    wl_arr = wl_arr[order]
    ab_arr = ab_arr[order]
    if target_wl < float(wl_arr[0]) or target_wl > float(wl_arr[-1]):
        raise RpcError(
            ErrorCode.INVALID_PARAMS,
            f"'{label}': wavelength_nm={target_wl:g} fora da faixa espectral ({float(wl_arr[0]):g}–{float(wl_arr[-1]):g} nm).",
        )
    return float(np.interp(target_wl, wl_arr, ab_arr))


def _resolve_beer_lambert_inputs(
    params: dict[str, Any],
) -> tuple[list[float], list[float], list[bool] | None, float | None, list[float] | None, list[str] | None]:
    wavelength_nm = _optional_finite(params.get("wavelength_nm"), "wavelength_nm")
    raw_standards = params.get("standards")
    if raw_standards is not None:
        if not isinstance(raw_standards, list) or not raw_standards:
            raise RpcError(ErrorCode.INVALID_PARAMS, "'standards' deve ser uma lista não vazia.")
        concentrations: list[float] = []
        absorbances: list[float] = []
        mask: list[bool] = []
        for idx, item in enumerate(raw_standards):
            if not isinstance(item, dict):
                raise RpcError(ErrorCode.INVALID_PARAMS, f"'standards[{idx}]' deve ser um objeto.")
            conc = _optional_finite(item.get("concentration"), f"standards[{idx}].concentration")
            if conc is None:
                raise RpcError(ErrorCode.INVALID_PARAMS, f"'standards[{idx}].concentration' é obrigatório.")
            ab = _optional_finite(item.get("absorbance_au", item.get("absorbance")), f"standards[{idx}].absorbance")
            if ab is None:
                if wavelength_nm is None:
                    raise RpcError(
                        ErrorCode.INVALID_PARAMS,
                        "'wavelength_nm' é obrigatório ao interpolar absorbância a partir de espectros.",
                    )
                ab = _interpolate_absorbance(item, wavelength_nm, f"standards[{idx}]")
            concentrations.append(conc)
            absorbances.append(ab)
            mask.append(bool(item.get("outlier", False)))
        explicit_mask = _optional_bool_list(params.get("outlier_mask"), "outlier_mask", len(concentrations))
        outlier_mask: list[bool] | None = explicit_mask if explicit_mask is not None else (mask if any(mask) else None)
    else:
        concentrations = _finite_list(params.get("concentrations"), "concentrations")
        absorbances = _finite_list(params.get("absorbances"), "absorbances")
        outlier_mask = _optional_bool_list(params.get("outlier_mask"), "outlier_mask", len(concentrations))

    unknown_absorbances: list[float] | None = None
    unknown_labels: list[str] | None = None
    raw_unknowns = params.get("unknowns")
    if raw_unknowns is not None:
        if not isinstance(raw_unknowns, list):
            raise RpcError(ErrorCode.INVALID_PARAMS, "'unknowns' deve ser uma lista.")
        unknown_absorbances = []
        unknown_labels = []
        for idx, item in enumerate(raw_unknowns):
            if not isinstance(item, dict):
                raise RpcError(ErrorCode.INVALID_PARAMS, f"'unknowns[{idx}]' deve ser um objeto.")
            label = str(item.get("label") or item.get("name") or f"Amostra {idx + 1}")
            ab = _optional_finite(item.get("absorbance_au", item.get("absorbance")), f"unknowns[{idx}].absorbance")
            if ab is None:
                if wavelength_nm is None:
                    raise RpcError(
                        ErrorCode.INVALID_PARAMS,
                        "'wavelength_nm' é obrigatório ao interpolar amostras desconhecidas.",
                    )
                ab = _interpolate_absorbance(item, wavelength_nm, f"unknowns[{idx}]")
            unknown_absorbances.append(ab)
            unknown_labels.append(label)
    elif params.get("unknown_absorbances") is not None:
        unknown_absorbances = _finite_list(params.get("unknown_absorbances"), "unknown_absorbances")
        raw_labels = params.get("unknown_labels")
        if raw_labels is not None:
            if not isinstance(raw_labels, list) or len(raw_labels) != len(unknown_absorbances):
                raise RpcError(ErrorCode.INVALID_PARAMS, "'unknown_labels' deve ter o mesmo tamanho que 'unknown_absorbances'.")
            unknown_labels = [str(label) for label in raw_labels]

    return concentrations, absorbances, outlier_mask, wavelength_nm, unknown_absorbances, unknown_labels


def _handle_analyze_beer_lambert(
    params: dict[str, Any],
    emit_progress: ProgressEmitter,
    cancel_event: threading.Event,
) -> dict[str, Any]:
    from engine.plugins.uv_vis.analysis import analyze_beer_lambert  # noqa: PLC0415

    emit_progress(10.0, "Validando padrões Beer-Lambert...", "validation")
    if cancel_event.is_set():
        raise CancelledError("Análise Beer-Lambert cancelada.")
    concentrations, absorbances, outlier_mask, wavelength_nm, unknown_abs, unknown_labels = (
        _resolve_beer_lambert_inputs(params)
    )
    if cancel_event.is_set():
        raise CancelledError("Análise Beer-Lambert cancelada.")
    emit_progress(50.0, "Ajustando reta de calibração Beer-Lambert...", "fit")
    try:
        result = analyze_beer_lambert(
            concentrations,
            absorbances,
            path_length_cm=float(params.get("path_length_cm", 1.0)),
            concentration_unit=str(params.get("concentration_unit", "mol/L")),
            wavelength_nm=wavelength_nm,
            include_intercept=bool(params.get("include_intercept", True)),
            outlier_mask=outlier_mask,
            unknown_absorbances=unknown_abs,
            unknown_labels=unknown_labels,
            blank_std_au=_optional_finite(params.get("blank_std_au"), "blank_std_au"),
            saturation_threshold_au=float(params.get("saturation_threshold_au", 2.5)),
        )
    except (ValueError, TypeError) as exc:
        raise RpcError(ErrorCode.INVALID_PARAMS, str(exc)) from exc
    if cancel_event.is_set():
        raise CancelledError("Análise Beer-Lambert cancelada.")
    emit_progress(100.0, "Análise Beer-Lambert concluída.", "done")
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
    if path_raw is not None and (not isinstance(path_raw, str) or not path_raw.strip()):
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
    emit_progress(10.0, "Renderizando espectros e gráficos Tauc...", "render")
    if cancel_event.is_set():
        raise CancelledError("Exportação UV-Vis cancelada.")
    try:
        result = render_uv_vis_figure(
            series,
            fmt=fmt_raw,
            dpi=dpi_raw,
            plot_style=params.get("plot_style") if isinstance(params.get("plot_style"), dict) else None,
            output_path=path_raw,
            return_base64=bool(params.get("return_base64", False)),
            overwrite=overwrite_raw,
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
    elif action == "analyze_beer_lambert":
        result = _handle_analyze_beer_lambert(params, emit_progress, cancel_event)
    elif action == "export_figure":
        result = _handle_export_figure(params, emit_progress, cancel_event)
    elif action == "batch_process":
        result = _handle_batch_process(params, emit_progress, cancel_event)
    else:
        raise RpcError(ErrorCode.METHOD_NOT_FOUND, f"Ação desconhecida em 'uv_vis': '{action}'.")
    return _json_safe(result)
