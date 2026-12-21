"""Layer-2 JSON-RPC dispatcher for the isolated ``iv_dc`` Kenthy plugin.

Exposes ``handle_action(action, params, emit_progress, cancel_event)`` covering:
- ``parse_files``
- ``analyze_linear``
- ``analyze_opv``
- ``export_figure``
"""

from __future__ import annotations

import base64
import logging
import math
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from engine.protocol import CancelledError, ErrorCode, RpcError

logger = logging.getLogger("kenthy.plugins.iv_dc")
ProgressEmitter = Callable[[float, str, str | None], None]


def prepare_action(action: str) -> None:
    """Load parser dependencies on the RPC reader thread before worker dispatch."""
    if action == "parse_files":
        from engine.plugins.iv_dc.parser import prepare_parse_dependencies  # noqa: PLC0415

        prepare_parse_dependencies()
    elif action == "export_figure":
        from engine.plugins.iv_dc.plotting import prepare_plotting_dependencies  # noqa: PLC0415

        prepare_plotting_dependencies()


def _sanitize_json_numbers(value: Any) -> Any:
    """Guarantee zero NaN/Infinity values anywhere in the returned payload."""
    if isinstance(value, bool) or value is None or isinstance(value, (str, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, list):
        return [_sanitize_json_numbers(item) for item in value]
    if isinstance(value, dict):
        return {str(k): _sanitize_json_numbers(v) for k, v in value.items()}
    return value


def _require_float_list(raw: Any, field: str) -> list[float]:
    if not isinstance(raw, list) or not raw:
        raise RpcError(ErrorCode.INVALID_PARAMS, f"Campo '{field}' deve ser uma lista não vazia.")
    out: list[float] = []
    for idx, val in enumerate(raw):
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            raise RpcError(ErrorCode.INVALID_PARAMS, f"Campo '{field}[{idx}]' deve ser numérico.")
        fval = float(val)
        if not math.isfinite(fval):
            raise RpcError(ErrorCode.INVALID_PARAMS, f"Campo '{field}[{idx}]' deve ser finito.")
        out.append(fval)
    return out


def _optional_bool_list(raw: Any, expected_len: int) -> list[bool] | None:
    if raw is None:
        return None
    if not isinstance(raw, list) or len(raw) != expected_len:
        raise RpcError(
            ErrorCode.INVALID_PARAMS,
            f"Campo 'outlier_mask' deve ser lista booleana de tamanho {expected_len}.",
        )
    return [bool(item) for item in raw]


def _optional_float(raw: Any, field: str) -> float | None:
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise RpcError(ErrorCode.INVALID_PARAMS, f"Campo '{field}' deve ser numérico ou nulo.")
    fval = float(raw)
    if not math.isfinite(fval):
        raise RpcError(ErrorCode.INVALID_PARAMS, f"Campo '{field}' deve ser finito.")
    return fval


def _handle_parse_files(
    params: dict[str, Any],
    emit_progress: ProgressEmitter,
    cancel_event: threading.Event,
) -> dict[str, Any]:
    raw_files = params.get("files")
    if not isinstance(raw_files, list) or not raw_files:
        raise RpcError(ErrorCode.INVALID_PARAMS, "Campo 'files' deve ser uma lista não vazia.")

    from engine.plugins.iv_dc.parser import ParseOptions, parse_iv_bytes  # noqa: PLC0415

    opts_raw = params.get("options") if isinstance(params.get("options"), dict) else {}
    options = ParseOptions(
        sep=str(opts_raw.get("sep", "auto")),
        decimal=str(opts_raw.get("decimal", "auto")),
        encoding=str(opts_raw.get("encoding", "auto")),
        skip_extra=int(opts_raw.get("skip_extra", 0)),
        col_v=opts_raw.get("col_v"),
        col_i=opts_raw.get("col_i"),
        col_t=opts_raw.get("col_t"),
        voltage_scale_override=_optional_float(opts_raw.get("voltage_scale_override"), "voltage_scale_override"),
        current_scale_override=_optional_float(opts_raw.get("current_scale_override"), "current_scale_override"),
        convert_header_units=bool(opts_raw.get("convert_header_units", True)),
        sheet_name=opts_raw.get("sheet_name"),
    )

    datasets: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    total = len(raw_files)
    emit_progress(0.0, f"Iniciando leitura de {total} arquivo(s) I×V...", "init")

    for idx, item in enumerate(raw_files):
        if cancel_event.is_set():
            raise CancelledError("Leitura de arquivos I×V cancelada.")
        if not isinstance(item, dict):
            errors.append({"file": f"index:{idx}", "error": "Entrada inválida em 'files'."})
            continue

        filename = str(item.get("name") or item.get("filename") or f"curva_{idx + 1}.csv")
        try:
            if item.get("content_base64") is not None:
                content = base64.b64decode(str(item["content_base64"]), validate=True)
            elif item.get("content_text") is not None:
                content = str(item["content_text"]).encode("utf-8")
            elif item.get("path") is not None:
                path_obj = Path(str(item["path"]))
                filename = str(item.get("name") or path_obj.name)
                content = path_obj.read_bytes()
            else:
                raise ValueError("Informe 'path', 'content_text' ou 'content_base64'.")

            dataset = parse_iv_bytes(content, filename=filename, options=options)
            datasets.append(dataset)
        except (ValueError, OSError) as exc:
            logger.warning("Failed to parse I×V file '%s': %s", filename, exc)
            errors.append({"file": filename, "error": str(exc)})

        pct = round(((idx + 1) / total) * 100.0, 2)
        emit_progress(pct, f"Lido {idx + 1}/{total}: {filename}", "parsing")

    if not datasets and errors:
        raise RpcError(
            ErrorCode.PLUGIN_ERROR,
            f"Nenhum arquivo I×V pôde ser lido: {errors[0]['error']}",
            data={"errors": errors},
        )
    return {"datasets": datasets, "errors": errors}


def _handle_analyze_linear(
    params: dict[str, Any],
    emit_progress: ProgressEmitter,
    cancel_event: threading.Event,
) -> dict[str, Any]:
    voltage = _require_float_list(params.get("voltage"), "voltage")
    current = _require_float_list(params.get("current"), "current")
    if len(voltage) != len(current):
        raise RpcError(ErrorCode.INVALID_PARAMS, "'voltage' e 'current' devem ter o mesmo tamanho.")

    outlier_mask = _optional_bool_list(params.get("outlier_mask"), len(voltage))
    sweep_sign_raw = params.get("sweep_sign")
    sweep_sign = _require_float_list(sweep_sign_raw, "sweep_sign") if sweep_sign_raw is not None else None
    v_min = _optional_float(params.get("v_min"), "v_min")
    v_max = _optional_float(params.get("v_max"), "v_max")
    area_cm2 = _optional_float(params.get("area_cm2"), "area_cm2")
    geom_factor = _optional_float(params.get("geom_factor"), "geom_factor")
    thickness_cm = _optional_float(params.get("thickness_cm"), "thickness_cm")
    v0_rect = _optional_float(params.get("v0_rectification"), "v0_rectification")
    branch = str(params.get("branch", "all"))
    include_intercept = bool(params.get("include_intercept", True))
    smooth_window = int(params.get("didv_smooth_window", 0))

    emit_progress(10.0, "Calculando ajuste ôhmico...", "fit")
    if cancel_event.is_set():
        raise CancelledError("Análise linear cancelada.")

    from engine.plugins.iv_dc.analysis import (  # noqa: PLC0415
        analyze_hysteresis,
        compute_differential_conductance,
        compute_rectification_ratio,
        fit_ohmic_regime,
        prepare_semilog,
    )

    try:
        ohmic = fit_ohmic_regime(
            voltage,
            current,
            outlier_mask=outlier_mask,
            sweep_sign=sweep_sign,
            v_min=v_min,
            v_max=v_max,
            branch=branch,
            include_intercept=include_intercept,
            geom_factor=geom_factor if geom_factor is not None else 5.1,
            thickness_cm=thickness_cm,
            area_cm2=area_cm2,
        )
        emit_progress(45.0, "Preparando semi-log e razão de retificação...", "semilog")
        semilog = prepare_semilog(voltage, current, outlier_mask=outlier_mask)
        rect_v0 = v0_rect if (v0_rect is not None and v0_rect > 0.0) else max(
            0.1, min(abs(min(voltage)), abs(max(voltage))) * 0.8
        )
        rectification = compute_rectification_ratio(
            voltage, current, rect_v0, outlier_mask=outlier_mask
        )

        if cancel_event.is_set():
            raise CancelledError("Análise linear cancelada.")
        emit_progress(75.0, "Calculando dI/dV e histerese...", "differential")
        didv: dict[str, Any] | None = None
        if len(voltage) >= 3:
            try:
                didv = compute_differential_conductance(
                    voltage, current, outlier_mask=outlier_mask, smooth_window=smooth_window
                )
            except ValueError as exc:
                logger.info("Skipping dI/dV for dataset: %s", exc)

        hysteresis = analyze_hysteresis(
            voltage, current, sweep_sign=sweep_sign, outlier_mask=outlier_mask, area_cm2=area_cm2
        )
    except ValueError as exc:
        raise RpcError(ErrorCode.INVALID_PARAMS, str(exc)) from exc

    emit_progress(100.0, "Análise linear concluída.", "done")
    return {
        "ohmic": ohmic,
        "semilog": semilog,
        "rectification": rectification,
        "didv": didv,
        "hysteresis": hysteresis,
        "units": {
            "voltage": "V",
            "current": "A",
            "resistance": "Ω",
            "conductance": "S",
            "conductivity": "S/m",
            "resistivity": "Ω·m",
            "didv": "S",
            "hysteresis_area": "W",
        },
    }


def _handle_analyze_opv(
    params: dict[str, Any],
    emit_progress: ProgressEmitter,
    cancel_event: threading.Event,
) -> dict[str, Any]:
    voltage = _require_float_list(params.get("voltage"), "voltage")
    current = _require_float_list(params.get("current"), "current")
    if len(voltage) != len(current):
        raise RpcError(ErrorCode.INVALID_PARAMS, "'voltage' e 'current' devem ter o mesmo tamanho.")

    outlier_mask = _optional_bool_list(params.get("outlier_mask"), len(voltage))
    sweep_sign_raw = params.get("sweep_sign")
    sweep_sign = _require_float_list(sweep_sign_raw, "sweep_sign") if sweep_sign_raw is not None else None
    area_cm2 = _optional_float(params.get("area_cm2"), "area_cm2")
    irradiance = _optional_float(params.get("irradiance"), "irradiance")
    v_min = _optional_float(params.get("v_min"), "v_min")
    v_max = _optional_float(params.get("v_max"), "v_max")

    emit_progress(20.0, "Extraindo parâmetros fotovoltaicos (OPV)...", "opv")
    if cancel_event.is_set():
        raise CancelledError("Análise OPV cancelada.")

    from engine.plugins.iv_dc.analysis import (  # noqa: PLC0415
        AM15G_IRRADIANCE_MW_CM2,
        extract_opv_parameters,
    )

    try:
        result = extract_opv_parameters(
            voltage,
            current,
            outlier_mask=outlier_mask,
            sweep_sign=sweep_sign,
            v_min=v_min,
            v_max=v_max,
            branch=str(params.get("branch", "all")),
            area_cm2=area_cm2,
            area_unit=str(params.get("area_unit", "cm²")),
            irradiance=irradiance if irradiance is not None else AM15G_IRRADIANCE_MW_CM2,
            irradiance_unit=str(params.get("irradiance_unit", "mW/cm²")),
            input_is_j=bool(params.get("input_is_j", False)),
            input_j_unit=str(params.get("input_j_unit", "mA/cm²")),
            invert_current=bool(params.get("invert_current", False)),
        )
    except ValueError as exc:
        raise RpcError(ErrorCode.INVALID_PARAMS, str(exc)) from exc

    emit_progress(100.0, "Análise OPV concluída.", "done")
    return result


def _handle_export_figure(
    params: dict[str, Any],
    emit_progress: ProgressEmitter,
    cancel_event: threading.Event,
) -> dict[str, Any]:
    series_list = params.get("series")
    if not isinstance(series_list, list) or not series_list:
        raise RpcError(ErrorCode.INVALID_PARAMS, "Campo 'series' deve ser uma lista não vazia.")

    emit_progress(15.0, "Renderizando figura OriginPro...", "render")
    if cancel_event.is_set():
        raise CancelledError("Exportação de figura cancelada.")

    from engine.plugins.iv_dc.plotting import render_iv_figure  # noqa: PLC0415

    plot_style_raw = params.get("plot_style") if isinstance(params.get("plot_style"), dict) else None
    fmt_raw = params.get("format")
    dpi_raw = params.get("dpi")
    if fmt_raw is not None and (
        not isinstance(fmt_raw, str) or fmt_raw.strip().upper() not in {"PNG", "SVG", "PDF"}
    ):
        raise RpcError(ErrorCode.INVALID_PARAMS, "Formato deve ser PNG, SVG ou PDF.")
    if dpi_raw is not None and (
        isinstance(dpi_raw, bool) or not isinstance(dpi_raw, int) or dpi_raw not in {150, 300, 600}
    ):
        raise RpcError(ErrorCode.INVALID_PARAMS, "DPI deve ser 150, 300 ou 600.")
    output_path = params.get("output_path")
    if output_path is not None and (
        not isinstance(output_path, str) or not output_path.strip()
    ):
        raise RpcError(ErrorCode.INVALID_PARAMS, "output_path deve ser um caminho de arquivo válido.")
    try:
        result = render_iv_figure(
            series_list,
            mode=str(params.get("mode", "linear")),
            fmt=fmt_raw,
            dpi=dpi_raw,
            options=params.get("options") if isinstance(params.get("options"), dict) else {},
            plot_style=plot_style_raw,
            output_path=params.get("output_path"),
            return_base64=bool(params.get("return_base64", False)),
        )
    except (ValueError, OSError) as exc:
        raise RpcError(ErrorCode.PLUGIN_ERROR, f"Falha ao exportar figura: {exc}") from exc

    emit_progress(100.0, "Figura exportada com sucesso.", "done")
    return result


def handle_action(
    action: str,
    params: dict[str, Any],
    emit_progress: ProgressEmitter,
    cancel_event: threading.Event,
) -> dict[str, Any]:
    """Dispatch JSON-RPC action for ``iv_dc`` plugin."""
    if action == "parse_files":
        raw = _handle_parse_files(params, emit_progress, cancel_event)
    elif action == "analyze_linear":
        raw = _handle_analyze_linear(params, emit_progress, cancel_event)
    elif action == "analyze_opv":
        raw = _handle_analyze_opv(params, emit_progress, cancel_event)
    elif action == "export_figure":
        raw = _handle_export_figure(params, emit_progress, cancel_event)
    else:
        raise RpcError(ErrorCode.METHOD_NOT_FOUND, f"Ação desconhecida em 'iv_dc': '{action}'.")
    return _sanitize_json_numbers(raw)
