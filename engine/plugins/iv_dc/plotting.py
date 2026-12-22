"""OriginPro-style publication figure renderer for DC I×V and OPV curves.

All heavy scientific imports (``matplotlib``, ``numpy``, and ``analysis``)
are loaded lazily inside rendering functions so sidecar startup stays fast.
Always uses the headless ``Agg`` backend and strictly closes every figure in
``try ... finally: plt.close(fig)`` so Matplotlib state never leaks.
"""

from __future__ import annotations

import base64
import importlib
import io
import os
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.core.style import (
    SUPPORTED_EXPORT_DPI,
    apply_origin_style,
    get_palette_colors,
    normalize_plot_style,
)

if TYPE_CHECKING:
    import numpy as np
    from matplotlib.axes import Axes
    from matplotlib.figure import Figure

SUPPORTED_MODES = frozenset(
    {"linear", "semilog", "didv", "hysteresis", "opv_jv", "opv_power", "opv_combined"}
)
SUPPORTED_FORMATS = {"PNG": "image/png", "SVG": "image/svg+xml", "PDF": "application/pdf"}
VOLTAGE_SCALES = {"V": 1.0, "mV": 1e3}
CURRENT_SCALES = {"A": 1.0, "mA": 1e3, "µA": 1e6, "uA": 1e6, "nA": 1e9}
MARKERS = ("o", "s", "^", "D", "v", "P", "X")


def _load_matplotlib() -> tuple[Any, Any]:
    import matplotlib  # noqa: PLC0415

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt  # noqa: PLC0415
    from matplotlib.patches import Rectangle  # noqa: PLC0415

    return plt, Rectangle


def prepare_plotting_dependencies() -> None:
    """Load worker-facing rendering dependencies before RPC worker dispatch."""
    importlib.import_module("numpy")
    _load_matplotlib()


def _atomic_write(target: Path, content: bytes, *, overwrite: bool = False) -> None:
    if not target.parent.is_dir():
        raise ValueError(f"O diretório de destino não existe: {target.parent}")
    if not overwrite and target.exists():
        raise FileExistsError(f"O arquivo de destino já existe: {target}")

    fd, temp_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=target.parent,
    )
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        if overwrite:
            os.replace(temp_path, target)
        elif os.name == "nt":
            # Windows rename is atomic within one directory and refuses to replace
            # an existing destination.
            os.rename(temp_path, target)
        else:
            # POSIX rename replaces existing files, so use an atomic no-clobber link.
            os.link(temp_path, target)
    finally:
        temp_path.unlink(missing_ok=True)


def _scale_current_label(current_unit: str, area_cm2: float | None) -> tuple[float, str]:
    unit_key = "µA" if current_unit == "uA" else current_unit
    scale = CURRENT_SCALES.get(unit_key, 1.0)
    if area_cm2 is not None and area_cm2 > 0:
        return scale / area_cm2, f"{unit_key}/cm²"
    return scale, unit_key


def _extract_xy(series_item: dict[str, Any]) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    import numpy as np  # noqa: PLC0415

    v = np.asarray(series_item["voltage"], dtype=float)
    i = np.asarray(series_item["current"], dtype=float)
    n = len(v)
    mask_raw = series_item.get("outlier_mask")
    mask = np.asarray(mask_raw, dtype=bool) if mask_raw is not None else np.zeros(n, dtype=bool)
    sign_raw = series_item.get("sweep_sign")
    sign = np.asarray(sign_raw, dtype=float) if sign_raw is not None else np.ones(n, dtype=float)
    return v, i, mask, sign


def _render_linear(
    ax: Axes,
    series_list: list[dict[str, Any]],
    opts: dict[str, Any],
    style: dict[str, Any],
    palette: list[str],
) -> tuple[str, str]:
    import numpy as np  # noqa: PLC0415

    from engine.plugins.iv_dc.analysis import fit_ohmic_regime  # noqa: PLC0415

    v_unit = str(opts.get("voltage_unit", "V"))
    v_scale = VOLTAGE_SCALES.get(v_unit, 1.0)
    i_unit = str(opts.get("current_unit", "mA"))
    area = float(opts["area_cm2"]) if opts.get("use_density") and opts.get("area_cm2") else None
    y_scale, y_unit = _scale_current_label(i_unit, area)
    lw = float(style["line_width"])
    ms = float(style["marker_size"])

    ax.axhline(0.0, color="#222222", linewidth=0.8, zorder=1)
    ax.axvline(0.0, color="#222222", linewidth=0.8, zorder=1)

    for idx, item in enumerate(series_list):
        v, i, mask, sign = _extract_xy(item)
        color = str(item.get("color") or palette[idx % len(palette)])
        marker = MARKERS[idx % len(MARKERS)]
        label = str(item.get("label") or f"Série {idx + 1}")
        active = ~mask
        ax.plot(
            v[active] * v_scale,
            i[active] * y_scale,
            linestyle="-",
            marker=marker,
            color=color,
            linewidth=lw,
            markersize=ms,
            label=label,
            zorder=3 + idx,
        )
        if np.any(mask):
            ax.scatter(
                v[mask] * v_scale,
                i[mask] * y_scale,
                marker="x",
                s=max(20.0, ms * 9.0),
                color="#D62728",
                linewidths=1.3,
                label=f"{label} (mascarados)" if idx == 0 else None,
                zorder=6,
            )
        if opts.get("show_fit", True):
            fit = fit_ohmic_regime(
                v,
                i,
                outlier_mask=mask,
                sweep_sign=sign,
                v_min=opts.get("v_min"),
                v_max=opts.get("v_max"),
                branch=str(opts.get("branch", "all")),
                include_intercept=bool(opts.get("include_intercept", True)),
            )
            fv = np.asarray(fit["fit_curve"]["voltage_v"], dtype=float) * v_scale
            fi = np.asarray(fit["fit_curve"]["current_fit_a"], dtype=float) * y_scale
            r_txt = f"{fit['r_ohms']:.3g} Ω" if fit["r_ohms"] is not None else "—"
            r2_txt = f"{fit['r2']:.4f}" if fit["r2"] is not None else "—"
            ax.plot(
                fv,
                fi,
                linestyle="--",
                color="#111111" if len(series_list) == 1 else color,
                linewidth=lw * 1.08,
                label=f"Ajuste ({r_txt}, R²={r2_txt})",
                zorder=5 + idx,
            )

    y_prefix = "Densidade de Corrente, J" if area is not None else "Corrente, I"
    return f"Tensão, V ({v_unit})", f"{y_prefix} ({y_unit})"


def _render_semilog(
    ax: Axes,
    series_list: list[dict[str, Any]],
    opts: dict[str, Any],
    style: dict[str, Any],
    palette: list[str],
) -> tuple[str, str]:
    import numpy as np  # noqa: PLC0415

    from engine.plugins.iv_dc.analysis import prepare_semilog  # noqa: PLC0415

    v_unit = str(opts.get("voltage_unit", "V"))
    v_scale = VOLTAGE_SCALES.get(v_unit, 1.0)
    i_unit = str(opts.get("current_unit", "A"))
    area = float(opts["area_cm2"]) if opts.get("use_density") and opts.get("area_cm2") else None
    y_scale, y_unit = _scale_current_label(i_unit, area)
    lw = float(style["line_width"])
    ms = max(1.8, float(style["marker_size"]) * 0.9)

    ax.set_yscale("log")
    for idx, item in enumerate(series_list):
        v, i, mask, _ = _extract_xy(item)
        semi = prepare_semilog(v, i, outlier_mask=mask)
        if not semi["voltage_v"]:
            continue
        color = str(item.get("color") or palette[idx % len(palette)])
        marker = MARKERS[idx % len(MARKERS)]
        ax.plot(
            np.asarray(semi["voltage_v"], dtype=float) * v_scale,
            np.asarray(semi["abs_current_a"], dtype=float) * y_scale,
            linestyle="-",
            marker=marker,
            color=color,
            linewidth=lw,
            markersize=ms,
            label=str(item.get("label") or f"Série {idx + 1}"),
        )

    v0 = opts.get("v0_rectification")
    if v0 is not None and float(v0) > 0:
        ax.axvline(float(v0) * v_scale, color="#555555", linestyle=":", linewidth=1.0)
        ax.axvline(-float(v0) * v_scale, color="#555555", linestyle=":", linewidth=1.0)

    y_prefix = "|J|" if area is not None else "|I|"
    return f"Tensão, V ({v_unit})", f"{y_prefix} ({y_unit})"


def _render_didv(
    ax: Axes,
    series_list: list[dict[str, Any]],
    opts: dict[str, Any],
    style: dict[str, Any],
    palette: list[str],
) -> tuple[str, str]:
    import numpy as np  # noqa: PLC0415

    from engine.plugins.iv_dc.analysis import compute_differential_conductance  # noqa: PLC0415

    v_unit = str(opts.get("voltage_unit", "V"))
    v_scale = VOLTAGE_SCALES.get(v_unit, 1.0)
    smooth_win = int(opts.get("didv_smooth_window", 0))
    lw = float(style["line_width"])
    ms = max(1.8, float(style["marker_size"]) * 0.85)

    ax.axhline(0.0, color="#666666", linestyle="--", linewidth=0.8)
    ax.axvline(0.0, color="#666666", linestyle=":", linewidth=0.8)

    for idx, item in enumerate(series_list):
        v, i, mask, _ = _extract_xy(item)
        res = compute_differential_conductance(v, i, outlier_mask=mask, smooth_window=smooth_win)
        g_vals = np.asarray(
            [np.nan if g is None else float(g) for g in res["g_diff_s"]], dtype=float
        )
        v_vals = np.asarray(res["voltage_v"], dtype=float) * v_scale
        fin = np.isfinite(v_vals) & np.isfinite(g_vals)
        color = str(item.get("color") or palette[idx % len(palette)])
        ax.plot(
            v_vals[fin],
            g_vals[fin],
            linestyle="-",
            marker=MARKERS[idx % len(MARKERS)],
            color=color,
            linewidth=lw,
            markersize=ms,
            label=str(item.get("label") or f"Série {idx + 1}"),
        )
    return f"Tensão, V ({v_unit})", "Condutância Diferencial, dI/dV (S)"


def _render_hysteresis(
    ax: Axes,
    series_list: list[dict[str, Any]],
    opts: dict[str, Any],
    style: dict[str, Any],
    palette: list[str],
) -> tuple[str, str]:
    import numpy as np  # noqa: PLC0415

    from engine.plugins.iv_dc.analysis import analyze_hysteresis  # noqa: PLC0415

    v_unit = str(opts.get("voltage_unit", "V"))
    v_scale = VOLTAGE_SCALES.get(v_unit, 1.0)
    i_unit = str(opts.get("current_unit", "mA"))
    area = float(opts["area_cm2"]) if opts.get("use_density") and opts.get("area_cm2") else None
    y_scale, y_unit = _scale_current_label(i_unit, area)
    lw = float(style["line_width"])
    c_fwd = palette[0]
    c_rev = palette[1 % len(palette)]
    c_fill = palette[2 % len(palette)]

    ax.axhline(0.0, color="#222222", linewidth=0.8)
    ax.axvline(0.0, color="#222222", linewidth=0.8)

    item = series_list[0]
    v, i, mask, sign = _extract_xy(item)
    hist = analyze_hysteresis(v, i, sign, outlier_mask=mask, area_cm2=area)
    if hist["available"]:
        vg = np.asarray(hist["v_grid_v"], dtype=float) * v_scale
        fwd = np.asarray(hist["i_forward_a"], dtype=float) * y_scale
        rev = np.asarray(hist["i_reverse_a"], dtype=float) * y_scale
        ax.plot(vg, fwd, color=c_fwd, linewidth=lw * 1.05, label="Ida (ΔV > 0)")
        ax.plot(vg, rev, color=c_rev, linestyle="--", linewidth=lw * 1.05, label="Volta (ΔV < 0)")
        ax.fill_between(vg, fwd, rev, color=c_fill, alpha=0.18, label="Área de Histerese")
    else:
        ax.plot(v[~mask] * v_scale, i[~mask] * y_scale, color=c_fwd, linewidth=lw, label="Curva (sem ciclo)")

    y_prefix = "Densidade de Corrente, J" if area is not None else "Corrente, I"
    return f"Tensão, V ({v_unit})", f"{y_prefix} ({y_unit})"


def _render_opv(
    ax: Axes,
    series_list: list[dict[str, Any]],
    opts: dict[str, Any],
    style: dict[str, Any],
    palette: list[str],
    rectangle_cls: Any,
    *,
    power_only: bool,
) -> tuple[str, str]:
    import numpy as np  # noqa: PLC0415

    from engine.plugins.iv_dc.analysis import extract_opv_parameters  # noqa: PLC0415

    v_unit = str(opts.get("voltage_unit", "V"))
    v_scale = VOLTAGE_SCALES.get(v_unit, 1.0)
    area_cm2 = float(opts.get("area_cm2", 0.1))
    irradiance = float(opts.get("irradiance_mw_cm2", 100.0))
    invert = bool(opts.get("invert_current", False))
    input_is_j = bool(opts.get("input_is_j", False))
    input_j_unit = str(opts.get("input_j_unit", "mA/cm²"))
    lw = float(style["line_width"])
    ms = max(1.8, float(style["marker_size"]) * 0.85)

    if not power_only:
        ax.axhline(0.0, color="#222222", linewidth=0.8)
        ax.axvline(0.0, color="#222222", linewidth=0.8)

    for idx, item in enumerate(series_list):
        v, i, mask, sign = _extract_xy(item)
        pv = extract_opv_parameters(
            v,
            i,
            outlier_mask=mask,
            sweep_sign=sign,
            area_cm2=area_cm2,
            irradiance=irradiance,
            input_is_j=bool(item.get("input_is_j", input_is_j)),
            input_j_unit=str(item.get("input_j_unit", input_j_unit)),
            invert_current=invert,
        )
        color = str(item.get("color") or palette[idx % len(palette)])
        label = str(item.get("label") or f"Célula {idx + 1}")
        if power_only:
            if not pv["valid_pv"]:
                continue
            xq = np.asarray(pv["curves"]["q4_voltage_v"], dtype=float) * v_scale
            pq = np.asarray(pv["curves"]["q4_power_mw_cm2"], dtype=float)
            ax.plot(xq, pq, color=color, linewidth=lw * 1.05, label=f"{label} (P)")
            if pv["metrics"]["v_mp_v"] is not None and pv["metrics"]["p_max_mw_cm2"] is not None:
                ax.plot(
                    [pv["metrics"]["v_mp_v"] * v_scale],
                    [pv["metrics"]["p_max_mw_cm2"]],
                    marker="*",
                    markersize=max(7.0, ms * 3.0),
                    color=color,
                    markeredgecolor="#111111",
                    linestyle="None",
                )
        else:
            xv = np.asarray(pv["curves"]["voltage_v"], dtype=float) * v_scale
            jv = np.asarray(pv["curves"]["j_ma_cm2"], dtype=float)
            ax.plot(
                xv,
                jv,
                linestyle="-" if pv["valid_pv"] else "--",
                marker=MARKERS[idx % len(MARKERS)],
                markersize=ms,
                color=color,
                linewidth=lw,
                label=label,
            )
            if pv["valid_pv"] and pv["metrics"]["v_mp_v"] is not None and pv["metrics"]["j_mp_signed_ma_cm2"] is not None:
                v_mpp = pv["metrics"]["v_mp_v"] * v_scale
                j_mpp = pv["metrics"]["j_mp_signed_ma_cm2"]
                if len(series_list) == 1:
                    ax.add_patch(
                        rectangle_cls((0.0, j_mpp), v_mpp, abs(j_mpp), facecolor=color, alpha=0.12, edgecolor="none")
                    )
                ax.plot([0.0, v_mpp, v_mpp], [j_mpp, j_mpp, 0.0], linestyle=":", color=color, linewidth=1.0)
                ax.plot(
                    [v_mpp],
                    [j_mpp],
                    marker="*",
                    markersize=max(7.0, ms * 3.0),
                    color=color,
                    markeredgecolor="#111111",
                    linestyle="None",
                    label="MPP" if len(series_list) == 1 else None,
                )

    ylabel = "Densidade de Potência, P (mW/cm²)" if power_only else "Densidade de Corrente, J (mA/cm²)"
    return f"Tensão, V ({v_unit})", ylabel


def render_iv_figure(
    series_list: list[dict[str, Any]],
    *,
    mode: str = "linear",
    fmt: str | None = None,
    dpi: int | None = None,
    options: dict[str, Any] | None = None,
    plot_style: dict[str, Any] | None = None,
    output_path: str | Path | None = None,
    return_base64: bool = False,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Render publication-grade OriginPro figure to file and/or base64 bytes."""
    if not series_list:
        raise ValueError("Nenhuma série fornecida para exportação da figura.")
    mode_norm = str(mode).strip().lower()
    if mode_norm not in SUPPORTED_MODES:
        raise ValueError(f"Modo de figura inválido: '{mode}'. Suportados: {sorted(SUPPORTED_MODES)}.")

    opts = dict(options or {})
    style_input: dict[str, Any] = dict(plot_style) if isinstance(plot_style, dict) else {}
    merged_style = dict(style_input)
    if plot_style is None and "grid" in opts:
        merged_style["grid"] = bool(opts["grid"])
    requested_format = fmt if fmt is not None else style_input.get("format")
    if requested_format is not None:
        fmt_upper = str(requested_format).strip().upper()
        if fmt_upper not in SUPPORTED_FORMATS:
            raise ValueError(
                f"Formato inválido: '{fmt_upper}'. Suportados: {sorted(SUPPORTED_FORMATS)}."
            )
        merged_style["format"] = fmt_upper

    requested_dpi = dpi if dpi is not None else style_input.get("dpi")
    if requested_dpi is not None:
        if isinstance(requested_dpi, bool) or not isinstance(requested_dpi, int):
            raise ValueError("DPI deve ser um inteiro entre 150, 300 ou 600.")
        if requested_dpi not in SUPPORTED_EXPORT_DPI:
            raise ValueError("DPI inválido. Valores suportados: 150, 300 ou 600.")
        merged_style["dpi"] = requested_dpi

    style = normalize_plot_style(merged_style)
    fmt_upper = str(style["format"]).strip().upper()
    if fmt_upper not in SUPPORTED_FORMATS:
        raise ValueError(f"Formato inválido: '{fmt_upper}'. Suportados: {sorted(SUPPORTED_FORMATS)}.")
    dpi_val = int(style["dpi"])
    if dpi_val not in SUPPORTED_EXPORT_DPI:
        raise ValueError("DPI inválido. Valores suportados: 150, 300 ou 600.")
    target: Path | None = None
    if output_path is not None:
        if not str(output_path).strip():
            raise ValueError("O caminho de exportação não pode estar vazio.")
        target = Path(str(output_path))
        expected_suffix = f".{fmt_upper.lower()}"
        if target.suffix.lower() != expected_suffix:
            raise ValueError(
                f"A extensão do arquivo deve corresponder ao formato {fmt_upper} ({expected_suffix})."
            )
        if not target.parent.is_dir():
            raise ValueError(f"O diretório de destino não existe: {target.parent}")
        if not overwrite and target.exists():
            raise FileExistsError(f"O arquivo de destino já existe: {target}")
    palette = get_palette_colors(style)
    fig_w = float(style["figure_width_in"])
    fig_h = float(style["figure_height_in"])
    legend_loc = (
        str(opts["legend_loc"])
        if opts.get("legend_loc") is not None
        else str(style.get("legend_loc", "best"))
    )
    title = str(opts["title"]) if opts.get("title") else None

    plt, rectangle_cls = _load_matplotlib()
    fig: Figure | None = None
    try:
        if mode_norm == "opv_combined":
            fig, (ax_jv, ax_p) = plt.subplots(
                2,
                1,
                figsize=(fig_w, round(fig_h * 1.36, 2)),
                dpi=dpi_val,
                sharex=True,
                gridspec_kw={"height_ratios": [1.3, 1.0]},
            )
            xl, yl_jv = _render_opv(
                ax_jv, series_list, opts, style, palette, rectangle_cls, power_only=False
            )
            _, yl_p = _render_opv(
                ax_p, series_list, opts, style, palette, rectangle_cls, power_only=True
            )
            apply_origin_style(
                fig, ax_jv, style, xlabel="", ylabel=yl_jv, title=title, legend_loc=legend_loc
            )
            apply_origin_style(fig, ax_p, style, xlabel=xl, ylabel=yl_p, legend_loc="none")
        else:
            fig, ax = plt.subplots(figsize=(fig_w, fig_h), dpi=dpi_val)
            if mode_norm == "linear":
                xl, yl = _render_linear(ax, series_list, opts, style, palette)
            elif mode_norm == "semilog":
                xl, yl = _render_semilog(ax, series_list, opts, style, palette)
            elif mode_norm == "didv":
                xl, yl = _render_didv(ax, series_list, opts, style, palette)
            elif mode_norm == "hysteresis":
                xl, yl = _render_hysteresis(ax, series_list, opts, style, palette)
            elif mode_norm == "opv_jv":
                xl, yl = _render_opv(
                    ax, series_list, opts, style, palette, rectangle_cls, power_only=False
                )
            else:
                xl, yl = _render_opv(
                    ax, series_list, opts, style, palette, rectangle_cls, power_only=True
                )
            apply_origin_style(
                fig,
                ax,
                style,
                xlabel=xl,
                ylabel=yl,
                title=title,
                log_y=(mode_norm == "semilog"),
                legend_loc=legend_loc,
            )

        fig.tight_layout(pad=1.0)
        buf = io.BytesIO()
        fig.savefig(
            buf,
            format=fmt_upper.lower(),
            dpi=dpi_val,
            bbox_inches="tight",
            facecolor="white",
        )
        raw_bytes = buf.getvalue()
    finally:
        if fig is not None:
            plt.close(fig)

    saved_path: str | None = None
    if target is not None:
        _atomic_write(target, raw_bytes, overwrite=overwrite)
        saved_path = str(target)

    payload: dict[str, Any] = {
        "plugin_id": "iv_dc",
        "mode": mode_norm,
        "format": fmt_upper,
        "mime_type": SUPPORTED_FORMATS[fmt_upper],
        "dpi": dpi_val,
        "byte_size": len(raw_bytes),
        "output_path": saved_path,
        "plot_style": style,
    }
    if return_base64 or saved_path is None:
        encoded = base64.b64encode(raw_bytes).decode("ascii")
        payload["image_base64"] = encoded
        payload["base64"] = encoded
    return payload
